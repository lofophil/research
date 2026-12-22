"""DEA monthly total cover, 30 m and V310 grid, development months only (2016-01 to 2023-12).

Cover = 100 - BS. DEA stores each fraction truncated to an integer, so this value is on average 0.5
points above, and stored PV+NPV about 1.0 point below, the untruncated cover (see data card).
No offset is applied here. Rule (protocol 4.1): pixels without cloud, cloud shadow or water; terrain shadow, low
sun and missing data are excluded too. The WO high-slope flag (bit 4) is ignored, as in GA's own cover percentiles
(odc-stats fc_percentiles.py): it is not a cloud or water flag and would permanently remove steep, erosion-prone land.
One value per overpass; >=3 observations take the medoid, 1-2 take the one closest to mid-month.
Usage: python -I dea_monthly.py 2016 2017      (existing months are skipped)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
from rasterio.warp import reproject, Resampling
from rasterio.windows import Window
from concurrent.futures import ProcessPoolExecutor
from collections import defaultdict
import calendar
D30, D500 = OUT / "DEA_30m", OUT / "DEA_500m"
THREADS = 8
RULE = "water & ~16 == 0"
NAMES30 = ["cover percent, 100-BS", "valid overpasses", "day of selected overpass",
           "cover percent without Landsat 7", "valid overpasses without Landsat 7"]
NAMES500 = ["mean cover percent", "valid area fraction", "mean cover, pixels with >=3 overpasses", "area fraction, >=3 overpasses",
            "mean cover without Landsat 7", "valid area fraction without Landsat 7", "mean valid overpasses"]


def warp(r):
    with rio.open(r["bs"]) as s, rio.open(r["water"]) as w:
        assert s.crs == w.crs and s.transform == w.transform and s.shape == w.shape and s.nodata == 255
        crs, tr, bounds = s.crs, s.transform, s.bounds
        a = s.read(1)
        ok = ((w.read(1) & ~np.uint8(16)) == 0) & (a <= 100)
    a = np.where(ok, 100 - a, 255).astype("uint8")
    x0, y0, x1, y1 = transform_bounds(crs, "EPSG:3577", *bounds, densify_pts=31)
    c, t = math.floor(x0 / 30) - 1, math.floor(-y1 / 30) - 1
    out = np.full((math.ceil(-y0 / 30) + 1 - t, math.ceil(x1 / 30) + 1 - c), 255, "uint8")
    reproject(a, out, src_transform=tr, src_crs=crs, dst_transform=Affine(30, 0, 30 * c, 0, -30, -30 * t),
              dst_crs="EPSG:3577", src_nodata=255, dst_nodata=255, resampling=Resampling.nearest)
    return r["overpass"], c, t, out


@njit(nogil=True)
def pick(vals, n):
    if n < 3:
        return 0
    best, loss = 0, 1 << 30
    for i in range(n):
        s = 0
        for j in range(n):
            s += abs(vals[i] - vals[j])
        if s < loss:
            best, loss = i, s
    return best


@njit(nogil=True)
def reduce(stack, day, l7, nr, nc, elig, r0, c0, out, agg):
    # Stack order = preference order (distance to mid-month, then overpass id); it also breaks ties.
    n, h, w = stack.shape
    v, u, d = np.empty(n, np.int32), np.empty(n, np.int32), np.empty(n, np.int32)
    for y in range(h):
        for x in range(w):
            r, c = locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= elig.shape[0] or c >= elig.shape[1] or elig[r, c] == 0:
                continue
            a = agg[r - r0, c - c0]
            a[0] += 1
            k = m = 0
            for i in range(n):
                z = stack[i, y, x]
                if z != 255:
                    v[k], d[k] = z, day[i]
                    k += 1
                    if not l7[i]:
                        u[m] = z
                        m += 1
            out[1, y, x], out[4, y, x] = k, m
            if k:
                b = pick(v, k)
                out[0, y, x], out[2, y, x] = v[b], d[b]
                a[1] += v[b]
                a[2] += 1
                a[7] += k
                if k >= 3:
                    a[3] += v[b]
                    a[4] += 1
            if m:
                b = pick(u, m)
                out[3, y, x] = u[b]
                a[5] += u[b]
                a[6] += 1


def save_tif(path, data, names, **kw):
    tmp = path.with_suffix(".tmp")
    with rio.open(tmp, "w", driver="GTiff", count=len(names), tiled=True, blockxsize=512, blockysize=512, **kw) as d:
        d.descriptions = names
        data(d)
    os.replace(tmp, path)


def month_job(month):
    low_priority()
    assert "2016-01" <= month <= "2023-12", "test period is locked"
    t = time.monotonic()
    dest, coarse, meta = D30 / f"{month}.tif", D500 / f"{month}.tif", D500 / f"{month}.json"
    if dest.exists() and coarse.exists() and meta.exists() and read(meta).get("rule") == RULE:
        return month, "exists"
    scenes = sorted((r for r in rows(OUT / "dea_development.csv") if r["date"][:7] == month), key=lambda r: (r["pathrow"], r["satellite"]))
    elig = eligible(5 if month < "2022" else 6)
    layout, c0, r0, w, h = blocks(elig)
    mid = (calendar.monthrange(int(month[:4]), int(month[5:]))[1] + 1) / 2
    order = sorted({r["overpass"] for r in scenes}, key=lambda s: (abs(int(s[8:10]) - mid), s))
    rank = {k: i for i, k in enumerate(order)}
    day = np.array([int(s[8:10]) for s in order], "int32")
    l7 = np.array(["_L7_" in s for s in order])
    refs = defaultdict(list)
    total = np.zeros((V_H, V_W, 8), "int64")
    with ThreadPoolExecutor(THREADS) as pool:
        for key, x, y, arr in pool.map(warp, scenes):
            for bx in range(x // B * B, x + arr.shape[1], B):
                for by in range(y // B * B, y + arr.shape[0], B):
                    if (bx, by) in layout:
                        xx, yy = max(bx, x), max(by, y)
                        v = arr[yy - y:by + B - y, xx - x:bx + B - x]
                        if (v != 255).any():
                            refs[bx, by].append((rank[key], xx - bx, yy - by, v))
        t_warp = time.monotonic() - t

        def run(b):
            nr, nc, (a0, a1, b0, b1) = layout[b]
            idx = sorted({e[0] for e in refs.get(b, [])})
            stack = np.full((len(idx), B, B), 255, "uint8")
            for k, x, y, v in refs.get(b, []):
                view = stack[idx.index(k), y:y + v.shape[0], x:x + v.shape[1]]
                np.copyto(view, v, where=view == 255)
            out = np.full((5, B, B), 255, "uint8")
            agg = np.zeros((a1 - a0, b1 - b0, 8), "int64")
            reduce(stack, day[idx], l7[idx], nr, nc, elig, a0, b0, out, agg)
            return b, out, agg

        def write30(d):
            keys = sorted(layout, key=lambda b: (b[1], b[0]))
            for i in range(0, len(keys), 4 * THREADS):
                for (x, y), out, agg in pool.map(run, keys[i:i + 4 * THREADS]):
                    d.write(out, window=Window(x - c0, y - r0, B, B))
                    a0, a1, b0, b1 = layout[x, y][2]
                    total[a0:a1, b0:b1] += agg
                    refs.pop((x, y), None)
        save_tif(dest, write30, NAMES30, width=w, height=h, dtype="uint8", nodata=255, crs="EPSG:3577",
                 transform=Affine(30, 0, c0 * 30, 0, -30, -r0 * 30), compress="deflate", zlevel=1, predictor=2,
                 sparse_ok=True, bigtiff="YES", num_threads=4)
    n = total[..., 0]
    res = np.full((7, V_H, V_W), -9999, "float32")
    for b, (s, k) in enumerate([(1, 2), (3, 4), (5, 6)]):
        np.divide(total[..., s], total[..., k], out=res[2 * b], where=total[..., k] > 0, casting="unsafe")
        np.divide(total[..., k], n, out=res[2 * b + 1], where=n > 0, casting="unsafe")
    np.divide(total[..., 7], n, out=res[6], where=n > 0, casting="unsafe")
    save_tif(coarse, lambda d: d.write(res), NAMES500, width=V_W, height=V_H, dtype="float32", nodata=-9999, crs=V_CRS,
             transform=V_TR, compress="deflate", predictor=3)
    f = res[1][n > 0]
    save(meta, dict(month=month, rule=RULE, scenes=len(scenes), overpasses=len(order), landsat7_overpasses=int(l7.sum()), eligible_cells=int(elig.sum()),
                    cells_with_centres=int((n > 0).sum()), pixels=int(n.sum()), valid=int(total[..., 2].sum()), valid_n3=int(total[..., 4].sum()),
                    valid_noL7=int(total[..., 6].sum()), sum_n=int(total[..., 7].sum()),
                    cells_ge50=int((f >= 0.5).sum()), cells_ge70=int((f >= 0.7).sum()), cells_ge90=int((f >= 0.9).sum())))
    return month, f"{len(scenes)} scenes, warp {t_warp:.0f}s, total {time.monotonic() - t:.0f}s"


if __name__ == "__main__":
    for p in (D30, D500):
        p.mkdir(exist_ok=True)
    todo = [a if "-" in a else f"{a}-{m:02d}" for a in sys.argv[1:] for m in (range(1, 13) if "-" not in a else [0])]
    with ProcessPoolExecutor(max_workers=min(2, len(todo))) as ex:
        for m, note in ex.map(month_job, todo):
            print(m, note, flush=True)
