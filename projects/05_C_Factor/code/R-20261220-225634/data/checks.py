"""Independent checks. Each mode writes its result to OUT/checks/<mode>.json. Run modes side by side.

hash    re-hash a random sample of raw files against download_log.json
dea     recompute random 30 m pixels directly from the scenes (exact point transform, no raster warp, plain Python)
agg     recompute 500 m means with GDAL's area-weighted average
mask    no staged file contains locked months or held-out cells
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
from rasterio.warp import reproject, Resampling
from rasterio.windows import Window, from_bounds
import calendar
RNG = np.random.default_rng(20261222)
DEV = [f"{y}-{m:02d}" for y in range(2016, 2024) for m in range(1, 13)]


def hash_():
    log = read(BASE / "download_log.json")["files"]
    small = [r for r in log if r["bytes"] < 200e6]
    big = [r for r in log if r["bytes"] >= 200e6]
    pick = [small[i] for i in RNG.choice(len(small), 1500, replace=False)] + [big[i] for i in RNG.choice(len(big), 12, replace=False)]
    with ThreadPoolExecutor(12) as ex:
        ok = list(ex.map(lambda r: digest(Path(r["path"])) == r["sha256"], pick))
    return dict(files=len(pick), gigabytes=round(sum(r["bytes"] for r in pick) / 1e9, 1), mismatches=len(ok) - sum(ok))


def dea(months=("2016-02", "2019-09", "2021-12", "2023-08"), points=150):
    detail = []
    for month in months:
        elig = eligible(5 if month < "2022" else 6)
        with rio.open(OUT / f"DEA_30m/{month}.tif") as d:
            cells = np.argwhere(elig)
            rc = cells[RNG.choice(len(cells), points, replace=False)] + RNG.random((points, 2))
            x, y = project(V_CRS, "EPSG:3577", V_TR.c + rc[:, 1] * V_TR.a, V_TR.f + rc[:, 0] * V_TR.e)
            c, r = np.floor(np.array(x) / 30), np.floor(-np.array(y) / 30)
            px, py = (c + 0.5) * 30, -(r + 0.5) * 30
            lon, lat = project("EPSG:3577", V_CRS, px, py)
            inside = elig[np.floor((np.array(lat) - V_TR.f) / V_TR.e).astype(int), np.floor((np.array(lon) - V_TR.c) / V_TR.a).astype(int)] > 0
            got = np.array([d.read(window=Window(int(a - d.transform.c / 30), int(b + d.transform.f / 30), 1, 1))[:, 0, 0] for a, b in zip(c, r)])
        scenes = sorted((s for s in rows(OUT / "dea_development.csv") if s["date"][:7] == month), key=lambda s: (s["pathrow"], s["satellite"]))

        def sample(s):
            with rio.open(s["bs"]) as b, rio.open(s["water"]) as w:
                sx, sy = project("EPSG:3577", b.crs, px, py)
                fc, fr = (np.array(sx) - b.transform.c) / 30, (b.transform.f - np.array(sy)) / 30
                hit = []
                for i in np.nonzero((fc >= 0) & (fr >= 0) & (fc < b.width) & (fr < b.height) & inside)[0]:
                    win = Window(int(fc[i]), int(fr[i]), 1, 1)
                    v, q = int(b.read(1, window=win)[0, 0]), int(w.read(1, window=win)[0, 0])
                    edge = min(fc[i] % 1, 1 - fc[i] % 1, fr[i] % 1, 1 - fr[i] % 1) < 0.15
                    hit.append((i, s["overpass"], 100 - v if v <= 100 and q in (0, 16) else None, edge))
                return hit
        with ThreadPoolExecutor(12) as ex:
            hits = [h for b in ex.map(sample, scenes) for h in b]
        mid = (calendar.monthrange(int(month[:4]), int(month[5:]))[1] + 1) / 2
        n = same = clear = clear_same = 0
        for i in np.nonzero(inside)[0]:
            obs, near = {}, False
            for j, key, v, edge in hits:
                if j == i:
                    near |= bool(edge)
                    if v is not None:
                        obs.setdefault(key, v)

            def composite(o):
                o = sorted(o, key=lambda k: (abs(int(k[8:10]) - mid), k))
                if not o:
                    return 255
                return obs[o[0]] if len(o) < 3 else obs[min(o, key=lambda k: (sum(abs(obs[k] - obs[z]) for z in o), o.index(k)))]
            no7 = [k for k in obs if "_L7_" not in k]
            want = [composite(list(obs)), len(obs), composite(no7), len(no7)]
            match = want == [int(got[i][k]) for k in (0, 1, 3, 4)]
            n, same = n + 1, same + match
            if not near:
                clear, clear_same = clear + 1, clear_same + match
        detail.append(dict(month=month, points=n, identical=same, points_away_from_pixel_edges=clear, identical_away=clear_same))
        print(detail[-1], flush=True)
    return dict(months=detail, points=sum(d["points"] for d in detail), identical=sum(d["identical"] for d in detail),
                away=sum(d["points_away_from_pixel_edges"] for d in detail), identical_away=sum(d["identical_away"] for d in detail))


def agg(month="2019-09"):
    """Reference: every 30 m pixel split 4 x 4, each sub-centre projected exactly, then area-weighted per cell.
    GDAL's average is listed too: it uses the axis-aligned bounding box of each rotated cell."""
    out = []
    h = w = 50
    for r0, c0 in ((650, 1550), (300, 2300), (950, 450), (500, 2050)):
        tr = V_TR * Affine.translation(c0, r0)
        box = transform_bounds(V_CRS, "EPSG:3577", tr.c, tr.f + h * tr.e, tr.c + w * tr.a, tr.f, densify_pts=21)
        with rio.open(OUT / f"DEA_30m/{month}.tif") as d:
            win = from_bounds(*box, d.transform).round_offsets().round_lengths()
            win = Window(win.col_off - 5, win.row_off - 5, win.width + 10, win.height + 10)
            a, ta = d.read(1, window=win, boundless=True, fill_value=255), d.window_transform(win)
        total = np.zeros((3, h * w))
        for i in range(4):
            for j in range(4):
                x, y = np.meshgrid(ta.c + (np.arange(a.shape[1]) + (j + 0.5) / 4) * 30, ta.f - (np.arange(a.shape[0]) + (i + 0.5) / 4) * 30)
                lon, lat = project("EPSG:3577", V_CRS, x.ravel(), y.ravel())
                c, r = np.floor((np.asarray(lon) - tr.c) / tr.a).astype(int), np.floor((np.asarray(lat) - tr.f) / tr.e).astype(int)
                k = (c >= 0) & (r >= 0) & (c < w) & (r < h)
                cell, v = r[k] * w + c[k], a.ravel()[k]
                g = v != 255
                total += np.stack([np.bincount(cell, minlength=h * w), np.bincount(cell[g], minlength=h * w), np.bincount(cell[g], v[g].astype(float), h * w)])
        gdal = np.full((h, w), -9999, "float32")
        reproject(a.astype("float32"), gdal, src_nodata=255, dst_nodata=-9999, src_transform=ta, src_crs="EPSG:3577", dst_transform=tr,
                  dst_crs=V_CRS, resampling=Resampling.average, tolerance=0)
        with rio.open(OUT / f"DEA_500m/{month}.tif") as d:
            m, f = (z.ravel() for z in d.read([1, 2], window=Window(c0, r0, w, h)))
        k = (f >= 0.7) & (total[1] > 0)
        if not k.any():
            out.append(dict(origin=[r0, c0], cells=0))
            continue
        ref = total[2, k] / total[1, k]
        d1, d2 = np.abs(m[k] - ref), np.abs(gdal.ravel()[k] - ref)
        out.append(dict(origin=[r0, c0], cells=int(k.sum()), ours_mean_abs=float(d1.mean()), ours_p99=float(np.quantile(d1, 0.99)), ours_max=float(d1.max()),
                        ours_bias=float((m[k] - ref).mean()), gdal_mean_abs=float(d2.mean()), gdal_max=float(d2.max()),
                        fraction_max_abs=float(np.abs(f[k] - total[1, k] / total[0, k]).max())))
    return dict(month=month, windows=out)


def mask():
    with rio.open(SP / "split.tif") as d:
        held, margin = d.read(3) > 0, d.read(4) > 0
    files = dict(V310=sorted((OUT / "V310_development").glob("20*.tif")), VIIRS=sorted((OUT / "VJ143IA4_V310grid").glob("*.tif")), DEA=sorted((OUT / "DEA_500m").glob("*.tif")))

    def one(p):
        assert p.stem[:7] < "2024", p
        band = 5 if "VJ143" in p.parts[-2] else 1
        with rio.open(p) as d:
            assert d.shape == (V_H, V_W) and d.transform == V_TR
            data = d.read(band) != d.nodata
        return int((data & (margin if p.stem[:7] < "2022" and "V310_dev" not in p.parts[-2] else held)).sum())
    res = {}
    for k, v in files.items():
        with ThreadPoolExecutor(12) as ex:
            res[k] = dict(files=len(v), held_out_cells_with_data=sum(ex.map(one, v)))
    names = sorted(p.stem for p in (OUT / "DEA_30m").glob("*.tif"))
    res["DEA_30m"] = dict(files=len(names), complete=names == DEV)
    res["tmp_left"] = [p.as_posix() for p in OUT.rglob("*.tmp")]
    return res


if __name__ == "__main__":
    t = time.monotonic()
    mode = sys.argv[1]
    (OUT / "checks").mkdir(exist_ok=True)
    res = {"hash": hash_, "dea": dea, "agg": agg, "mask": mask}[mode]()
    res["seconds"] = round(time.monotonic() - t, 1)
    save(OUT / f"checks/{mode}.json", res)
    print(mode, json.dumps(res))
