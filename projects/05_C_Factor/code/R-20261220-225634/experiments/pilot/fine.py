"""30 m step: assign pixels to V310 cells, aggregate cover, and compute C at 30, 90 and 240 m before aggregation.

EPSG:3577 is equal-area, so an equal count of 30 m pixel centres is the area weighting of the protocol. One checkpoint
per product and month; finished months are skipped. Held-out cells are dropped before any block mean is formed, so
their values cannot leak into neighbouring cells while the test is closed.
"""
import math
from functools import lru_cache
from concurrent.futures import ProcessPoolExecutor
from numba import njit
from rasterio.windows import Window
from core import *

BLOCK, STEP = 768, 32          # 768 is divisible by 3 (90 m) and 8 (240 m)
SCALES = [30, 90, 240]
TAB = 10001                    # C lookup in steps of 0.01 percent, linear in between


def nodes(tr, crs, cells, c0, r0, h, w):
    """Fractional V310 row / col of pixel centres, projected exactly every 32 pixels."""
    kx, ky = np.arange(0, w + STEP, STEP), np.arange(0, h + STEP, STEP)
    x, y = np.meshgrid(tr.c + (c0 + kx + .5) * tr.a, tr.f + (r0 + ky + .5) * tr.e)
    lon, lat = map(np.asarray, project(crs, cells.crs, x.ravel(), y.ravel()))
    return ((lat - cells.tr.f) / cells.tr.e).reshape(x.shape), ((lon - cells.tr.c) / cells.tr.a).reshape(x.shape)


@njit(nogil=True)
def assign(nr, nc, h, w, index, out):
    for y in range(h):
        i = y // STEP
        fy = (y - i * STEP) / STEP
        for x in range(w):
            j = x // STEP
            fx = (x - j * STEP) / STEP
            a, b, c, d = (1 - fy) * (1 - fx), (1 - fy) * fx, fy * (1 - fx), fy * fx
            r = int(np.floor(a * nr[i, j] + b * nr[i, j + 1] + c * nr[i + 1, j] + d * nr[i + 1, j + 1]))
            q = int(np.floor(a * nc[i, j] + b * nc[i, j + 1] + c * nc[i + 1, j] + d * nc[i + 1, j + 1]))
            out[y, x] = index[r, q] if 0 <= r < index.shape[0] and 0 <= q < index.shape[1] else -1


@njit(nogil=True)
def lookup(tab, g):
    p = min(max(g, 0.), 100.) * 100
    i = min(int(p), TAB - 2)
    return tab[i] + (p - i) * (tab[i + 1] - tab[i])


@njit(nogil=True)
def reduce(v, idx, tabs, acc, fac):
    """acc[cell]: total, valid, sum g, sum g^2, sum C for each formula x scale, sum of the noise factor (fac empty: 1)."""
    h, w = v.shape
    nf = tabs.shape[0]
    for y in range(h):
        for x in range(w):
            k = idx[y, x]
            if k < 0:
                v[y, x] = np.nan
                continue
            acc[k, 0] += 1
            g = v[y, x]
            if np.isnan(g):
                continue
            acc[k, 1] += 1
            acc[k, 2] += g
            acc[k, 3] += g * g
            acc[k, -1] += fac[y, x] if fac.size else 1.
            for f in range(nf):
                acc[k, 4 + 3 * f] += lookup(tabs[f], g)
    for s, size in ((1, 3), (2, 8)):
        for y0 in range(0, h, size):
            for x0 in range(0, w, size):
                t, n = 0., 0
                for y in range(y0, min(y0 + size, h)):
                    for x in range(x0, min(x0 + size, w)):
                        if not np.isnan(v[y, x]):
                            t += v[y, x]
                            n += 1
                if n == 0:
                    continue
                for f in range(nf):
                    c = lookup(tabs[f], t / n)
                    for y in range(y0, min(y0 + size, h)):
                        for x in range(x0, min(x0 + size, w)):
                            if not np.isnan(v[y, x]):
                                acc[idx[y, x], 4 + 3 * f + s] += c


@lru_cache
def medoid_factor(top=12):
    """Error variance of the monthly composite relative to one date, by number of usable dates (independent normal errors).

    One or two dates: a single date is used, factor 1. Three or more: the medoid averages part of the noise out.
    """
    rng = np.random.default_rng(0)
    out = np.ones(256)
    for n in range(3, top + 1):
        x = rng.normal(size=(n, 100000))
        d = np.abs(x[:, None] - x[None]).sum(1)
        out[n:] = np.take_along_axis(x, d.argmin(0)[None], 0).var()
    return out


def month_job(a):
    cfg_path, product, month, dest = a
    dest = Path(dest)
    if dest.exists():
        return month, "exists"
    cfg = load_config(cfg_path)
    guard = Guard(cfg, cfg_path, out_dir())
    if not guard.allowed(month):
        return month, "closed"
    cells = Cells(cfg)
    spec = cfg["inputs"][product]
    index = cells.index if guard.is_open() else np.where(cells.index >= 0, np.where(np.append(cells.held, True)[cells.index], -1, cells.index), -1).astype("int32")
    tabs = np.stack([f(np.linspace(0, 100, TAB)) for f in FORMULAS.values()])
    acc = np.zeros((cells.n, 5 + 3 * len(tabs)))
    with rio.open(path_of(spec, month, "path30")) as d:
        for r0 in range(0, d.height, BLOCK):
            for c0 in range(0, d.width, BLOCK):
                h, w = min(BLOCK, d.height - r0), min(BLOCK, d.width - c0)
                nr, nc = nodes(d.transform, d.crs, cells, c0, r0, h, w)
                if nr.max() < 0 or nc.max() < 0 or nr.min() >= cells.shape[0] or nc.min() >= cells.shape[1]:
                    continue
                idx = np.empty((h, w), "int32")
                assign(nr, nc, h, w, index, idx)
                if (idx < 0).all():
                    continue
                v = percent(d.read(spec.get("band30", 1), window=Window(c0, r0, w, h)), spec).astype("float64")
                fac = medoid_factor()[d.read(spec["band30_n"], window=Window(c0, r0, w, h))] if "band30_n" in spec else np.empty((0, 0))
                reduce(v, idx, tabs, acc, fac)
    n = acc[:, 1]
    with np.errstate(invalid="ignore", divide="ignore"):
        g = acc[:, 2] / n
        savez(dest, total=acc[:, 0].astype("float32"), frac=(n / acc[:, 0]).astype("float32"), g=g.astype("float32"),
              var=np.maximum(acc[:, 3] / n - g * g, 0).astype("float32"), factor=(acc[:, -1] / n).astype("float32"), C=(acc[:, 4:-1] / n[:, None]).reshape(-1, len(tabs), 3).astype("float32"))
    return month, "done"


def run(cfg, cfg_path, guard, products, folder, workers):
    """Phase folders keep masked development files apart from files made after the test was opened."""
    phase = Path(folder) / ("open" if guard.is_open() else "dev")
    jobs = [(str(cfg_path), p, m, str(phase / p / f"{m}.npz")) for p in products for m in months(*cfg["inputs"][p]["months"]) if guard.allowed(m)]
    todo = [j for j in jobs if not Path(j[3]).exists()]
    if todo:
        with ProcessPoolExecutor(min(workers, len(todo))) as ex:
            list(ex.map(month_job, todo, chunksize=max(1, len(todo) // (workers * 4))))
    return phase, len(todo)


def load(phase, product, ms, cells, min_frac=.7):
    """Months x cells: cover (jia), within-cell variance, noise factor, and C computed below 500 m (yi): formula -> scales x months x cells."""
    g, var, fac = (np.full((len(ms), cells.n), np.nan, "float32") for _ in range(3))
    c = {f: np.full((3, len(ms), cells.n), np.nan, "float32") for f in FORMULAS}
    for i, m in enumerate(ms):
        p = Path(phase) / product / f"{m}.npz"
        if not p.exists():
            continue
        z = np.load(p)
        ok = z["frac"] >= min_frac
        g[i, ok], var[i, ok], fac[i, ok] = z["g"][ok], z["var"][ok], z["factor"][ok]
        for k, f in enumerate(FORMULAS):
            c[f][:, i, ok] = z["C"][ok, k].T
    return g, var, fac, c


def pair_noise(a, b, sd_bins=BINS):
    """Single-date noise variance from two clear dates in one month: var(a - b) / 2 by cover bin of their mean.

    Real change between the two dates is included, so this is an upper estimate of retrieval noise.
    """
    ok = np.isfinite(a) & np.isfinite(b)
    d, k = (a - b)[ok], np.digitize((a + b)[ok] / 2, sd_bins)
    return np.array([d[k == i].var() / 2 if (k == i).sum() > 30 else np.nan for i in range(len(sd_bins) + 1)])


def remove_noise(jia, yi, var, noise_var, how):
    """Resolution effect yi - jia with the part created by 30 m retrieval noise removed.

    share: keep the share of within-cell variance that is not noise.
    lognormal: divide yi by exp(b^2 s^2 / 2), the inflation of exp(-b g) under independent normal noise (Yang only).
    """
    if how == "share":
        with np.errstate(invalid="ignore", divide="ignore"):
            return (yi - jia) * np.clip(1 - noise_var / var, 0, 1)
    if how == "lognormal":
        return yi / np.exp(.5 * .0774 ** 2 * noise_var) - jia
    raise ValueError(how)
