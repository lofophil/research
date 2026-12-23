"""Hillslope erosion on the 0.001 degree SEED R grid: A = sum over months of R x K x LS x C x P, P = 1 (assumed).

Monthly 500 m C is given to the fine cells whose centre falls inside. R is the 2001-2020 monthly mean unless actual R is
passed. Every run names its 12 months: C may start in any month, and the R column is chosen by calendar month (amendment A18;
the first version paired C and R by position, which was wrong for the 12 months to 2026-11). Fine-cell areas are scaled by the eligible share of the 500 m cell (water, urban and mining sub-cells removed).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import *
F = WORK / "fine"
LEVELS = (.5, .2)


def build(cells):
    """Flat arrays of fine cells with K, LS and all 12 mean R values. Reused by every scenario."""
    if (F / "meta.json").exists():
        return
    F.mkdir(parents=True, exist_ok=True)
    src = [DATA / "KLS_on_R_grid.tif"] + [DATA / f"R_2001_2020/R_{m:02d}.tif" for m in range(1, 13)]
    from concurrent.futures import ThreadPoolExecutor
    with rio.open(src[0]) as d:
        t, shape, kls = d.transform, d.shape, d.read()
    with ThreadPoolExecutor(12) as ex:
        R = list(ex.map(lambda p: rio.open(p).read(1), src[1:]))
    row = np.floor((t.f + (np.arange(shape[0]) + .5) * t.e - cells.tr.f) / cells.tr.e).astype(int)
    col = np.floor((t.c + (np.arange(shape[1]) + .5) * t.a - cells.tr.c) / cells.tr.a).astype(int)
    ix = cells.index[np.clip(row, 0, cells.shape[0] - 1)[:, None], np.clip(col, 0, cells.shape[1] - 1)[None]]
    ok = (ix >= 0) & (kls > -1).all(axis=0)
    for r in R:
        ok &= r >= 0
    np.save(F / "cell.npy", ix[ok].astype("int32"))
    np.save(F / "kls.npy", (kls[0] * kls[1])[ok].astype("float32"))
    np.save(F / "R.npy", np.stack([r[ok] for r in R], axis=1).astype("float32"))
    lat = t.f + (np.arange(shape[0]) + .5) * t.e
    full = rio.open(DATA / "spatial/cell_area_m2.tif").read(1)[cells.r, cells.c] / 1e6
    n_fine = np.bincount(ix[ix >= 0], minlength=cells.n)          # fine centres in the 500 m cell
    share = cells.w / full
    a = (111.32 ** 2 * np.cos(np.radians(lat)) * abs(t.a * t.e))[:, None] * np.ones(shape[1])[None]
    np.save(F / "area.npy", (a[ok] * share[ix[ok]]).astype("float32"))
    save(F / "meta.json", dict(fine_cells=int(ok.sum()), km2=float((a[ok] * share[ix[ok]]).sum()), cells_with_fine=int((n_fine > 0).sum()),
                               inputs={p.as_posix(): sha(p) for p in src}, P=1))


class Fine:
    def __init__(s, cells):
        build(cells)
        s.cell, s.kls, s.R, s.area = (np.load(F / f"{k}.npy") for k in ("cell", "kls", "R", "area"))
        s.n = s.cell.size
        # group = basin x land use (all six groups), used for totals and for the basin bootstrap
        g = cells.basin.astype("int32") * 10 + cells.lu
        s.groups, code = np.unique(g, return_inverse=True)
        s.code = code.astype("int32")
        s.gbasin, s.glu = s.groups // 10, s.groups % 10

    def run(s, C, use, ms, R=None):
        """C: 12 x cells for the months ms ("YYYY-MM", any order). use: cells with a complete year in every product compared.
        R: actual R with one column per entry of ms. Returns t/ha/yr per fine cell, NaN outside."""
        col = r_columns(ms)
        assert C.shape[0] == 12 and (R is None or R.shape == (s.n, 12))
        c = np.ascontiguousarray(np.where(use, C, np.nan).T.astype("float32"))
        return _annual(s.cell, s.kls, s.R if R is None else R, c, col if R is None else np.arange(12))

    def actual_R(s, paths):
        """Actual monthly R read from the SEED rasters at the fine cells themselves (same grid and mask as the mean R). NaN where missing."""
        t, shape, pos = positions(s)
        out = np.empty((s.n, 12), "float32")
        lon, lat = t.c + (np.arange(shape[1]) + .5) * t.a, t.f + (np.arange(shape[0]) + .5) * t.e

        def one(j):
            with rio.open(paths[j]) as d:
                a, q = d.read(1), d.transform
            r, c = np.floor((lat - q.f) / q.e).astype(int), np.floor((lon - q.c) / q.a).astype(int)
            y, x = r[pos // shape[1]], c[pos % shape[1]]
            ok = (y >= 0) & (x >= 0) & (y < a.shape[0]) & (x < a.shape[1])
            v = np.full(s.n, np.nan, "float32")
            v[ok] = a[y[ok], x[ok]]
            v[~np.isfinite(v) | (v < 0)] = np.nan
            out[:, j] = v
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(one, range(12)))
        return out

    def top(s, A, share):
        """Threshold such that the most eroded `share` of the assessed area lies above it."""
        return _top(A, s.area, share)

    def pair(s, a, b, ha, hb):
        """Group sums for reference a and candidate b; ha, hb are the hotspot thresholds for 5 % and 10 %.
        Columns: area, erosion a, erosion b, then per level: above a, above b, up, down; then per hotspot share: a, b, both."""
        return _pair(s.cell, s.code, s.area, a, b, np.array(LEVELS), np.asarray(ha), np.asarray(hb), s.groups.size)


def r_columns(ms):
    """Columns of the mean-R table (January first) for 12 dated months. Each calendar month must occur once."""
    col = np.array([int(m[5:]) - 1 for m in ms])
    assert sorted(col) == list(range(12)), ms
    return col


def positions(fine):
    """Flat positions of the fine cells on the K, LS and mean-R grid (cached)."""
    src = [DATA / "KLS_on_R_grid.tif"] + [DATA / f"R_2001_2020/R_{m:02d}.tif" for m in range(1, 13)]
    with rio.open(src[0]) as d:
        t, shape = d.transform, d.shape
    p = F / "pos.npy"
    if not p.exists():
        cells = Cells()
        row = np.floor((t.f + (np.arange(shape[0]) + .5) * t.e - cells.tr.f) / cells.tr.e).astype(int)
        col = np.floor((t.c + (np.arange(shape[1]) + .5) * t.a - cells.tr.c) / cells.tr.a).astype(int)
        ix = cells.index[np.clip(row, 0, cells.shape[0] - 1)[:, None], np.clip(col, 0, cells.shape[1] - 1)[None]]
        ok = ix >= 0
        for q in src:
            with rio.open(q) as d:
                ok &= (d.read() > -1).all(axis=0) if q == src[0] else d.read(1) >= 0
        pos = np.flatnonzero(ok)
        assert np.array_equal(ix.ravel()[pos], fine.cell)
        np.save(p, pos)
    return t, shape, np.load(p)


@njit(parallel=True)
def _annual(cell, kls, R, C, col):
    out = np.empty(cell.size, np.float32)
    for i in prange(cell.size):
        k, t = cell[i], 0.
        for m in range(12):
            t += R[i, col[m]] * C[k, m]
        out[i] = t * kls[i]
    return out


@njit(parallel=True)
def _hist(A, w, nbin):
    nt = nb.get_num_threads()
    h = np.zeros((nt, nbin))
    step = A.size // nt + 1
    for t in prange(nt):
        for i in range(t * step, min(A.size, (t + 1) * step)):
            x = A[i]
            if x == x:
                h[t, min(nbin - 1, max(0, int((np.log10(max(x, 1e-8)) + 8) * nbin / 12)))] += w[i]
    return h.sum(axis=0)


def _top(A, w, share, nbin=1200000):
    h = _hist(A, w, nbin)[::-1].cumsum()
    k = np.searchsorted(h, share * h[-1])
    return float(10 ** ((nbin - 1 - k) * 12 / nbin - 8))


@njit(parallel=True)
def _pair(cell, code, w, a, b, lev, ha, hb, ng):
    nt = nb.get_num_threads()
    nc = 3 + 4 * lev.size + 3 * ha.size
    out = np.zeros((nt, ng, nc))
    step = a.size // nt + 1
    for t in prange(nt):
        for i in range(t * step, min(a.size, (t + 1) * step)):
            x, y, v = a[i], b[i], w[i]
            if x != x or y != y:
                continue
            o = out[t, code[cell[i]]]
            o[0] += v
            o[1] += v * x
            o[2] += v * y
            for l in range(lev.size):
                p, q = x > lev[l], y > lev[l]
                j = 3 + 4 * l
                o[j] += v * p
                o[j + 1] += v * q
                o[j + 2] += v * (q and not p)
                o[j + 3] += v * (p and not q)
            for l in range(ha.size):
                p, q = x >= ha[l], y >= hb[l]
                j = 3 + 4 * lev.size + 3 * l
                o[j] += v * p
                o[j + 1] += v * q
                o[j + 2] += v * (p and q)
    return out.sum(axis=0)


COLS = ["km2", "erosion_ref_x_km2", "erosion_new_x_km2"] + [f"{k}_{l}" for l in LEVELS for k in ("above_ref", "above_new", "up", "down")] + [f"{k}_{h}" for h in ("hot5", "hot10") for k in ("ref", "new", "both")]


def summarise(g):
    """g: group rows summed to one vector in COLS order."""
    d = dict(zip(COLS, g))
    A = d["km2"]
    if A <= 0:
        return dict(km2=0.)
    out = dict(km2=A, erosion_ref=d["erosion_ref_x_km2"] / A, erosion_new=d["erosion_new_x_km2"] / A)
    out["erosion_change"] = out["erosion_new"] - out["erosion_ref"]
    out["erosion_change_pct"] = 100 * (out["erosion_new"] / out["erosion_ref"] - 1) if out["erosion_ref"] > 0 else float("nan")
    for l in LEVELS:
        out[f"exceed_ref_pct_{l}"], out[f"exceed_new_pct_{l}"] = 100 * d[f"above_ref_{l}"] / A, 100 * d[f"above_new_{l}"] / A
        out[f"exceed_change_pts_{l}"] = out[f"exceed_new_pct_{l}"] - out[f"exceed_ref_pct_{l}"]
        out[f"up_pct_{l}"], out[f"down_pct_{l}"] = 100 * d[f"up_{l}"] / A, 100 * d[f"down_{l}"] / A
        out[f"cross_pct_{l}"] = out[f"up_pct_{l}"] + out[f"down_pct_{l}"]
    for h in ("hot5", "hot10"):
        s = d[f"ref_{h}"] + d[f"new_{h}"]
        out[f"dice_{h}"] = 2 * d[f"both_{h}"] / s if s > 0 else float("nan")
    return out


if __name__ == "__main__":
    t = time.monotonic()
    cells = Cells()
    build(cells)
    log(read(F / "meta.json"), round(time.monotonic() - t))
