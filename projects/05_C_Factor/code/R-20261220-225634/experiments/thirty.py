"""30 m pass for DEA and the CSIRO fusion product: per 500 m cell cover, C computed at 30 m, variance and noise.

    python -I thirty.py noise                 development only: DEA same-month pairs, 2016-2021, fit geography
    python -I thirty.py dev dea|fusion A_B     rehearsal: development cells only, months A..B before 2024
    python -I thirty.py run dea|fusion A_B     all NSW, months A..B (needs the test period to be open)

Compositing, masks and the pixel-to-cell assignment are imported from the data step, so results can be compared with
DEA_500m and fusion_500m value by value.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
sys.path.insert(0, str(DATACODE.resolve()))
import grid30 as g30
import dea_monthly as dm
import calendar
import numba as nb
from numba import njit
from rasterio.windows import Window
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from collections import defaultdict
B = g30.B
OUTD = WORK / "m30"
NOISE = RES / "noise_model.json"
LUT = np.stack([f(np.arange(101, dtype="float64")) for f in FORMULAS.values()], axis=1)
COLS = {"dea": ["pixels", "valid", "cover", "variance", "C30_Yang", "C30_Rosewell", "C30_SEEDlike", "mean_n", "mean_f", "cover_n3", "frac_n3", "cover_noL7", "frac_noL7"],
        "fusion": ["pixels", "valid", "cover", "variance", "C30_Yang", "C30_Rosewell", "C30_SEEDlike", "n_101_110"]}
MAXN = 16


def medoid_factor():
    """Variance of the medoid of n independent normal errors relative to one observation (n = 1, 2: one observation is used)."""
    rng = np.random.default_rng(SEEDS[0])
    f = np.ones(MAXN + 1)
    x = np.round(rng.normal(size=(40000, MAXN)) * 1000).astype("int32")
    for n in range(3, MAXN + 1):
        f[n] = _medvar(x, n) / 1e6
    return f


@njit
def _medvar(x, n):
    s = 0.
    for i in range(x.shape[0]):
        s += float(x[i, dm_pick(x[i], n)]) ** 2
    return s / x.shape[0]


dm_pick = dm.pick


@njit(nogil=True)
def composite(stack, day, l7, nr, nc, idx, out):
    """out: 0 cover, 1 n, 2 cover without L7, 3 n without L7; 255 outside the eligible cells. Same order and ties as the data step."""
    n, h, w = stack.shape
    v, u = np.empty(n, np.int32), np.empty(n, np.int32)
    for y in range(h):
        for x in range(w):
            r, c = g30_locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= idx.shape[0] or c >= idx.shape[1] or idx[r, c] < 0:
                continue
            k = m = 0
            for i in range(n):
                z = stack[i, y, x]
                if z != 255:
                    v[k] = z
                    k += 1
                    if not l7[i]:
                        u[m] = z
                        m += 1
            out[1, y, x], out[3, y, x] = k, m
            if k:
                out[0, y, x] = v[dm_pick(v, k)]
            if m:
                out[2, y, x] = u[dm_pick(u, m)]


g30_locate = g30.locate


@njit(nogil=True)
def gather(comp, nr, nc, idx, r0, c0, lut, fac, agg, dea):
    """Accumulate per cell. agg columns: 0 pixels, 1 valid, 2 sum, 3 sum sq, 4-6 C30, 7-9 C90, 10-12 C240,
    then DEA: 13 sum n, 14 sum f, 15 sum n>=3, 16 count n>=3, 17 sum noL7, 18 count noL7; fusion: 13 count 101-110."""
    h, w = comp.shape[1:]
    a = comp[0]
    for y in range(h):
        for x in range(w):
            r, c = g30_locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= idx.shape[0] or c >= idx.shape[1] or idx[r, c] < 0:
                continue
            g = agg[r - r0, c - c0]
            g[0] += 1
            v = a[y, x]
            if not dea and 100 < v <= 110:
                g[13] += 1
            if v > 100:
                continue
            g[1] += 1
            g[2] += v
            g[3] += float(v) * v
            for f in range(3):
                g[4 + f] += lut[v, f]
            if dea:
                k = comp[1, y, x]
                g[13] += k
                g[14] += fac[min(k, fac.size - 1)]
                if k >= 3:
                    g[15] += v
                    g[16] += 1
            if dea and comp[3, y, x] > 0 and comp[3, y, x] != 255:
                g[17] += comp[2, y, x]
                g[18] += 1
    for s, col in ((3, 7), (8, 10)):
        for by in range(0, h, s):
            for bx in range(0, w, s):
                t = n = 0
                for y in range(by, by + s):
                    for x in range(bx, bx + s):
                        if a[y, x] <= 100:
                            t += a[y, x]
                            n += 1
                if n == 0:
                    continue
                q = t / n / 100.
                e = (np.exp(-.799 - 7.74 * q + .0449 * q * q), np.exp(-.799 - 4.74 * q + 4.49 * q * q - 5.2 * q ** 3), np.exp(-.799 - 4.74 * q + .0449 * q * q - .0052 * q ** 3))
                for y in range(by, by + s):
                    for x in range(bx, bx + s):
                        if a[y, x] <= 100:
                            r, c = g30_locate(nr, nc, y, x)
                            if r < 0 or c < 0 or r >= idx.shape[0] or c >= idx.shape[1] or idx[r, c] < 0:
                                continue
                            for f in range(3):
                                agg[r - r0, c - c0, col + f] += e[f]


@njit(nogil=True)
def pairs(stack, day, nr, nc, idx, r0, c0, nrows, ncols, tab, med):
    """Within-cell variance of same-month differences / 2, by 10-point cover class; tab[class] = [sum var*(n-1), sum (n-1), cells]."""
    n, h, w = stack.shape
    loc = np.full((h, w), -1, np.int32)
    for y in range(h):
        for x in range(w):
            r, c = g30_locate(nr, nc, y, x)
            if 0 <= r < idx.shape[0] and 0 <= c < idx.shape[1] and idx[r, c] >= 0:
                loc[y, x] = (r - r0) * ncols + (c - c0)
    acc = np.zeros((nrows * ncols, 4))
    for i in range(n):
        for j in range(i + 1, n):
            gap = abs(day[i] - day[j])
            if gap < 1 or gap > 9:
                continue
            acc[:] = 0
            for y in range(h):
                for x in range(w):
                    p, q = stack[i, y, x], stack[j, y, x]
                    if p != 255 and q != 255 and loc[y, x] >= 0:
                        g = acc[loc[y, x]]
                        d = float(p) - float(q)
                        g[0] += 1
                        g[1] += d
                        g[2] += d * d
                        g[3] += (float(p) + float(q)) / 2
            for k in range(acc.shape[0]):
                m = acc[k, 0]
                if m >= 100:
                    var = (acc[k, 2] - acc[k, 1] ** 2 / m) / (m - 1) / 2
                    b = min(9, int(acc[k, 3] / m // 10))
                    e = 0 if gap <= 2 else 1
                    tab[e, b, 0] += var * (m - 1)
                    tab[e, b, 1] += m - 1
                    tab[e, b, 2] += 1
                    med[e, b, min(499, int(var))] += 1


def scenes_of(month):
    if month < "2024":
        return [r for r in rows(DATA / "dea_development.csv") if r["date"][:7] == month], []
    need_open()
    good, bad = [], []
    for r in rows(DATA / "scene_pairs.csv"):
        if r["date"][:7] == month:
            with rio.open(r["bs"]) as a, rio.open(r["water"]) as b:
                (good if a.crs == b.crs and a.transform == b.transform and a.shape == b.shape else bad).append(r)
    return good, bad


def index_for(mode, month, cells):
    """V310 index grid limited to the cells that may be read in this mode."""
    if mode == "all":
        need_open()
        return cells.index
    idx = cells.index.copy()
    keep = cells.fit if month < "2022" else cells.sel
    idx[cells.r[~keep], cells.c[~keep]] = -1
    return idx


def load_dea(month, layout, pool):
    good, bad = scenes_of(month)
    good.sort(key=lambda r: (r["pathrow"], r["satellite"]))
    mid = (calendar.monthrange(int(month[:4]), int(month[5:]))[1] + 1) / 2
    order = sorted({r["overpass"] for r in good}, key=lambda s: (abs(int(s[8:10]) - mid), s))
    rank = {k: i for i, k in enumerate(order)}
    refs = defaultdict(list)
    for key, x, y, arr in pool.map(dm.warp, good):
        for bx in range(x // B * B, x + arr.shape[1], B):
            for by in range(y // B * B, y + arr.shape[0], B):
                if (bx, by) in layout:
                    xx, yy = max(bx, x), max(by, y)
                    v = arr[yy - y:by + B - y, xx - x:bx + B - x]
                    if (v != 255).any():
                        refs[bx, by].append((rank[key], xx - bx, yy - by, v))
    return refs, np.array([int(s[8:10]) for s in order], "int32"), np.array(["_L7_" in s for s in order]), dict(scenes=len(good), dropped_pairs=len(bad), overpasses=len(order))


def stack_of(refs, b):
    idx = sorted({e[0] for e in refs.get(b, [])})
    st = np.full((len(idx), B, B), 255, "uint8")
    for k, x, y, v in refs.get(b, []):
        view = st[idx.index(k), y:y + v.shape[0], x:x + v.shape[1]]
        np.copyto(view, v, where=view == 255)
    return idx, st


def month_job(a):
    product, month, mode, threads = a
    g30.low_priority()
    t = time.monotonic()
    outd = OUTD if mode == "all" else WORK / "m30_dev"
    dest = outd / f"{product}_{month}.npy"
    if mode != "noise" and dest.exists() and (outd / f"{product}_{month}.json").exists():
        return month, "exists"
    cells = Cells()
    idx = index_for(mode, month, cells)
    layout = g30.blocks((idx >= 0).astype("uint8"))[0]
    fac = medoid_factor()
    nc_ = 19 if product == "dea" else 14
    agg = np.zeros((cells.n, nc_)) if mode != "noise" else None
    tab, med = np.zeros((2, 10, 3)), np.zeros((2, 10, 500))
    info = {}
    with ThreadPoolExecutor(threads) as pool:
        if product == "dea":
            refs, day, l7, info = load_dea(month, layout, pool)
        else:
            path = RAW / f"CSIRO_TC/LS_S2_FC_{month.replace('-', '_')}_AUST_TC.tif"
            with rio.open(path) as d:
                assert d.crs.to_epsg() == 3577 and d.nodata == 255 and d.transform.c % 30 == 0 and d.transform.f % 30 == 0
                fc, fr, fw, fh = int(d.transform.c / 30), int(-d.transform.f / 30), d.width, d.height

        def run(b):
            nr, nc, (a0, a1, b0, b1) = layout[b]
            comp = np.full((4, B, B), 255, "uint8")
            if product == "dea":
                ix, st = stack_of(refs, b)
                if mode == "noise":
                    tb, md = np.zeros((2, 10, 3)), np.zeros((2, 10, 500))
                    if len(ix) > 1:
                        pairs(st, day[ix], nr, nc, idx, a0, b0, a1 - a0, b1 - b0, tb, md)
                    refs.pop(b, None)
                    return b, tb, md
                composite(st, day[ix], l7[ix], nr, nc, idx, comp)
                refs.pop(b, None)
            else:
                x0, y0 = b[0] - fc, b[1] - fr
                xa, ya, xb, yb = max(0, x0), max(0, y0), min(fw, x0 + B), min(fh, y0 + B)
                if xa < xb and ya < yb:
                    with rio.open(path) as d:
                        comp[0, ya - y0:yb - y0, xa - x0:xb - x0] = d.read(1, window=Window(xa, ya, xb - xa, yb - ya))
            part = np.zeros((a1 - a0, b1 - b0, nc_))
            gather(comp, nr, nc, idx, a0, b0, LUT, fac, part, product == "dea")
            return b, part, None
        for b, p, q in pool.map(run, sorted(layout, key=lambda b: (b[1], b[0]))):
            if mode == "noise":
                tab += p
                med += q
            else:
                a0, a1, b0, b1 = layout[b][2]
                k = idx[a0:a1, b0:b1]
                agg[k[k >= 0]] += p[k >= 0]
    if mode == "noise":
        return month, tab, med
    n, v = agg[:, 0], np.where(agg[:, 1] > 0, agg[:, 1], np.nan)
    out = [n, agg[:, 1], agg[:, 2] / v, np.maximum(agg[:, 3] / v - (agg[:, 2] / v) ** 2, 0)] + [agg[:, 4 + f] / v for f in range(3)]
    if product == "dea":
        k3, k7, m = np.where(agg[:, 16] > 0, agg[:, 16], np.nan), np.where(agg[:, 18] > 0, agg[:, 18], np.nan), np.where(n > 0, n, np.nan)
        out += [agg[:, 13] / m, agg[:, 14] / v, agg[:, 15] / k3, agg[:, 16] / m, agg[:, 17] / k7, agg[:, 18] / m]
    else:
        out += [agg[:, 13]]
    # scale curve: means by basin x land use over cells with at least 70 % valid area
    ok = (n > 0) & (agg[:, 1] >= .7 * n)
    grp = cells.basin.astype("int32") * 10 + cells.lu
    gi, gc = np.unique(grp, return_inverse=True)
    curve = np.zeros((gi.size, 13))
    curve[:, 0] = np.bincount(gc[ok], cells.w[ok], gi.size)
    c500 = [f(out[2]) for f in FORMULAS.values()]
    for f in range(3):
        for s, col in enumerate((agg[:, 4 + f] / v, agg[:, 7 + f] / v, agg[:, 10 + f] / v, c500[f])):
            curve[:, 1 + 4 * f + s] = np.bincount(gc[ok], (cells.w * col)[ok], gi.size)
    tmp = dest.with_suffix(".tmp.npy")
    np.save(tmp, np.stack(out).astype("float32"))
    os.replace(tmp, dest)
    np.save(outd / f"curve_{product}_{month}.npy", np.column_stack([gi, curve]))
    save(outd / f"{product}_{month}.json", dict(month=month, columns=COLS[product], pixels=float(n.sum()), valid=float(agg[:, 1].sum()), **info, seconds=round(time.monotonic() - t, 1)))
    return month, f"{time.monotonic() - t:.0f}s"


def check(product, month, folder=OUTD):
    """Compare a full-NSW result with the data step on the development cells it covers."""
    cells = Cells()
    a = np.load(folder / f"{product}_{month}.npy", mmap_mode="r")
    with rio.open(DATA / f"{'DEA' if product == 'dea' else 'fusion'}_500m/{month}.tif") as d:
        r = d.read()[:, cells.r, cells.c]
    keep = cells.fit if month < "2022" else cells.sel
    mine = [a[2], a[1] / a[0]] + ([a[9], a[10], a[11], a[12]] if product == "dea" else [])
    worst = 0.
    extra = {}
    if product == "fusion":
        # The data step anchors its projection nodes at the file origin, this script at the fixed 1536-pixel layout, so a few
        # pixels lying on a cell border fall into the neighbouring cell. Bounds instead of equality (amendment A14).
        d = np.abs(np.where(np.isfinite(a[2][keep]), a[2][keep] - r[0][keep], 0))
        use = (a[1][keep] >= .7 * a[0][keep]) & (r[1][keep] >= .7)
        extra = dict(max_pixel_count_difference=float(np.abs(a[0][keep] - r[3][keep]).max()), cells_different_share=float((d > 1e-3).mean()), mean_abs_difference=float(d.mean()), max_abs_difference_usable_cells=float(d[use].max()))
    for i, m in enumerate(mine):
        x, y = np.where(np.isfinite(m[keep]), m[keep], -9999), r[i][keep]
        worst = max(worst, float(np.abs(x - y).max()))
    return dict(product=product, month=month, cells=int(keep.sum()), layers=len(mine), max_abs_difference=worst, **extra)


def noise():
    ms = months("2016-01", "2021-12")
    pick = [m for m in ms if int(m[5:]) in ((1, 4, 7, 10) if int(m[:4]) % 2 == 0 else (2, 5, 8, 11))]   # 24 months, 6 per season, fixed in advance
    t = time.monotonic()
    tab, med = np.zeros((4, 2, 10, 3)), np.zeros((4, 2, 10, 500))
    with ProcessPoolExecutor(12) as ex:
        for m, a, b in ex.map(month_job, [("dea", m, "noise", 12) for m in pick]):
            tab[season(m)] += a
            med[season(m)] += b
    # sigma2 by season and cover class from all pairs 1-9 days apart; sparse classes borrow the class total
    s, n = tab.sum(axis=1)[..., 0], tab.sum(axis=1)[..., 1]
    total = s.sum(axis=0) / np.maximum(n.sum(axis=0), 1)
    sig = np.where(tab.sum(axis=1)[..., 2] >= 200, s / np.maximum(n, 1), total)
    pooled = [float(tab[:, e, :, 0].sum() / tab[:, e, :, 1].sum()) for e in (0, 1)]
    fac = medoid_factor()
    recs = [dict(season=SEASON_NAMES[q], cover_class=f"{10 * b}-{10 * b + 10}", sigma2=float(sig[q, b]), sigma=float(np.sqrt(sig[q, b])), cell_pairs=int(tab[q, :, b, 2].sum()),
                 median_variance=float(np.searchsorted(med[q, :, b].sum(axis=0).cumsum(), med[q, :, b].sum() / 2))) for q in range(4) for b in range(10)]
    table("s3_noise_by_class", recs)
    save(NOISE, dict(run=RUN, utc=now(), months=pick, geography="fit geography, no held-out basin", sigma2=sig, medoid_variance_factor=fac, sigma_pooled_gap_1_2_days=np.sqrt(pooled[0]), sigma_pooled_gap_3_9_days=np.sqrt(pooled[1]),
                     definition="Half the within-cell variance of differences between two clear observations 1-9 days apart; removes shifts shared by the whole 500 m cell. Includes real change within 9 days and misregistration, so it is an upper-side estimate.",
                     correction="resolution effect x max(0, 1 - sigma2 x mean medoid factor / within-cell variance)", fusion="borrows the DEA sigma2 and the DEA mean factor of the same class and season"))
    log("noise sigma", np.round(np.sqrt(sig), 2).tolist(), "gap", np.sqrt(pooled), "factor", np.round(fac, 3), round(time.monotonic() - t))


if __name__ == "__main__":
    OUTD.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "noise":
        noise()
    elif sys.argv[1] == "check":
        print(check(sys.argv[2], sys.argv[3], WORK / "m30_dev"))
    else:
        mode = {"run": "all", "dev": "dev"}[sys.argv[1]]
        (WORK / "m30_dev").mkdir(exist_ok=True)
        if mode == "all":
            need_open()
        ms = months(*sys.argv[3].split("_"))
        t = time.monotonic()
        with ProcessPoolExecutor(int(sys.argv[4]) if len(sys.argv) > 4 else 10) as ex:
            for m, note in ex.map(month_job, [(sys.argv[2], m, mode, 8) for m in ms]):
                print(m, note, flush=True)
        log("months", len(ms), round(time.monotonic() - t))
