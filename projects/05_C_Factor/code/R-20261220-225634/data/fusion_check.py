"""Checks of fusion_500m. The two modes are independent and can run side by side.

outputs    -> checks/fusion_500m.json: 96 development months only, grid, ranges, excluded cells empty, pixel counts against
              fusion_valid and fusion_codes, size of the seasonal effect of the code rule (fusion product alone).
recompute  -> checks/fusion_recompute.json: six months again from the raw 30 m files, written without grid30.locate or
              fusion_prepare.add. Every pixel centre gets the closed-form inverse Albers projection (GRS80, Snyder 1987).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import *
os.environ.update(GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", PROJ_NETWORK="OFF", OPENBLAS_NUM_THREADS="1", GDAL_CACHEMAX="256")
import numpy as np
import rasterio as rio
from rasterio.windows import Window
from rasterio.warp import transform as project
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
SP, DEST = OUT / "spatial", OUT / "fusion_500m"
MONTHS = [f"{y}-{m:02d}" for y in range(2016, 2024) for m in range(1, 13)]
SAMPLE = ["2016-09", "2018-12", "2019-09", "2020-06", "2022-10", "2023-08"]
H, W = 512, 11264


@lru_cache(None)
def geography():
    with rio.open(SP / "split.tif") as s, rio.open(SP / "landuse.tif") as l:
        b, land = s.read(), l.read(1) > 0
        return dict(fit=(b[4] > 0) & land, selection=(b[5] > 0) & land, touched=b[2] > 0, buffer=b[3] > 0, transform=s.transform, crs=s.crs, shape=s.shape)


def need(ok, what):
    if not ok:
        raise ValueError(what)


def outputs():
    g = geography()
    codes = read(OUT / "checks/fusion_codes.json")["by_month"]
    legacy = {r["month"]: r for r in rows(OUT / "fusion_months.csv")}
    names = sorted(p.stem for p in DEST.glob("*.tif"))
    need(names == MONTHS and max(names) < "2024-01", "months")
    need(sorted(p.name for p in DEST.iterdir()) == sorted([m + e for m in MONTHS for e in (".tif", ".json")] + ["authorisation.json"]), "unexpected files")

    def one(m):
        ok = g["fit"] if m < "2022" else g["selection"]
        out = g["buffer"] | g["touched"] if m < "2022" else g["touched"]
        meta = read(DEST / f"{m}.json")
        with rio.open(DEST / f"{m}.tif") as d:
            need((d.shape, d.transform, d.crs, d.count, d.nodata) == (g["shape"], g["transform"], g["crs"], 4, -9999), m)
            mean, frac, high, n = d.read().astype("float64")
        held = int((mean[out] != -9999).sum() + (frac[out] != -9999).sum() + (n[out] != -9999).sum())
        outside = int((mean[~ok] != -9999).sum() + (frac[~ok] != -9999).sum())
        need((n[ok] > 0).all() and np.isfinite(mean).all(), m)
        has = mean != -9999
        need(np.array_equal(has, frac > 0) and (mean[has] >= 0).all() and (mean[has] <= 100).all() and (frac[ok] >= 0).all() and (frac[ok] <= 1).all(), m)
        valid = np.rint(frac[ok] * n[ok])
        need(np.abs(frac[ok] * n[ok] - valid).max() < 1e-3, m)
        with rio.open(OUT / f"fusion_valid/{m}.tif") as d:
            pct = d.read(1)[ok].astype("float64")
        gap = 100 * valid / n[ok] - pct
        total = dict(pixels=int(n[ok].sum()), valid=int(valid.sum()), codes_101_110=int(high[ok].sum()))
        need(all(total[k] == meta[k] for k in total), m)
        need((total["pixels"], total["valid"], total["codes_101_110"], meta["codes_111_254"]) == tuple(codes[m][k] for k in ("pixels", "valid_0_100", "codes_101_110", "codes_111_254")), m)
        # Same product, two code rules: what does treating 101-110 as missing do to the area mean of cells with >= 70 % valid?
        use = valid / n[ok] >= 0.7
        need(int(use.sum()) == meta["cells_ge70"], m)
        v, h, c = valid[use], high[ok][use], mean[ok][use]
        clipped = (c * v + 100 * h) / (v + h)
        d = clipped - c
        return dict(month=m, held_values=held, outside_values=outside, pct_gap_min=float(gap.min()), pct_gap_max=float(gap.max()), legacy_floor_equal=int((np.floor(100 * valid / n[ok] + 1e-9) == pct).sum()),
                    cells=int(ok.sum()), cells_ge70=int(use.sum()), legacy_cells_all_nsw=int(legacy[m]["eligible_cells"]), mean_cover=float(c.mean()),
                    clip_minus_missing=float(d.mean()), clip_minus_missing_p99=float(np.quantile(d, 0.99)), clip_minus_missing_max=float(d.max()), cells_shift_ge2=int((d >= 2).sum()),
                    cells_ge70_if_clipped=int(((valid + high[ok]) / n[ok] >= 0.7).sum()))
    with ThreadPoolExecutor(32) as pool:
        r = list(pool.map(one, MONTHS))
    need(all(x["held_values"] == x["outside_values"] == 0 for x in r), "excluded cells")
    need(all(-1e-6 <= x["pct_gap_min"] and x["pct_gap_max"] < 1 for x in r), "valid fraction")
    season = dict(spring=("09", "10", "11"), summer=("12", "01", "02"), autumn=("03", "04", "05"), winter=("06", "07", "08"))
    shift = {k: round(float(np.mean([x["clip_minus_missing"] for x in r if x["month"][5:] in v])), 4) for k, v in season.items()}
    top = sorted(r, key=lambda x: -x["clip_minus_missing"])[:5]
    return dict(months=len(r), first=r[0]["month"], last=r[-1]["month"], excluded_cells_with_values=0, cells_compared=sum(x["cells"] for x in r),
                valid_fraction_vs_fusion_valid=dict(rule="codes above 100 missing in both, fusion_valid is rounded down", min_gap_points=min(x["pct_gap_min"] for x in r), max_gap_points=max(x["pct_gap_max"] for x in r),
                                                    cells_equal_after_rounding=sum(x["legacy_floor_equal"] for x in r)),
                pixel_counts_equal_fusion_codes=True,
                code_rule_effect=dict(definition="cell mean if 101-110 were clipped to 100, minus cell mean with them missing, percentage points, cells >= 70 % valid. Fusion product only.",
                                      season_mean=shift, all_months_mean=round(float(np.mean([x["clip_minus_missing"] for x in r])), 4),
                                      largest={x["month"]: dict(mean=round(x["clip_minus_missing"], 4), p99=round(x["clip_minus_missing_p99"], 3), max=round(x["clip_minus_missing_max"], 3), share_cells_ge2=round(x["cells_shift_ge2"] / x["cells_ge70"], 5)) for x in top}),
                by_month=r)


def inverse_albers(x, y):
    a, f = 6378137.0, 1 / 298.257222101
    e2 = f * (2 - f)
    e = e2 ** 0.5
    q_ = lambda s: (1 - e2) * (s / (1 - e2 * s * s) - np.log((1 - e * s) / (1 + e * s)) / (2 * e))
    m2 = lambda p: np.cos(p) ** 2 / (1 - e2 * np.sin(p) ** 2)
    p1, p2 = np.radians(-18.0), np.radians(-36.0)
    n = (m2(p1) - m2(p2)) / (q_(np.sin(p2)) - q_(np.sin(p1)))
    c = m2(p1) + n * q_(np.sin(p1))
    rho0 = a * np.sqrt(c) / n
    s = np.sign(n)
    q = (c - (x * x + (rho0 - y) ** 2) * n * n / a ** 2) / n
    lon = 132.0 + np.degrees(np.arctan2(s * x, s * (rho0 - y)) / n)
    p = np.arcsin(q / 2)
    for _ in range(4):
        z = np.sin(p)
        w = 1 - e2 * z * z
        p = p + w * w / (2 * np.cos(p)) * (q / (1 - e2) - z / w + np.log((1 - e * z) / (1 + e * z)) / (2 * e))
    return lon, np.degrees(p)


def tile(item):
    """Counts per V310 cell of one window: [pixels, sum, valid, 101-110] for every sampled month."""
    col, row, months = item
    g = geography()
    tr, (nr, nc) = g["transform"], g["shape"]
    with rio.open(RAW / "CSIRO_TC" / f"LS_S2_FC_{months[0].replace('-', '_')}_AUST_TC.tif") as d:
        t, h, w = d.transform, min(H, d.height - row), min(W, d.width - col)
    x, y = np.meshgrid(t.c + (col + np.arange(w) + 0.5) * 30.0, t.f - (row + np.arange(h) + 0.5) * 30.0)
    lon, lat = inverse_albers(x.ravel(), y.ravel())
    c, r = np.floor((lon - tr.c) / tr.a).astype("int64"), np.floor((lat - tr.f) / tr.e).astype("int64")
    k = np.nonzero((c >= 0) & (r >= 0) & (c < nc) & (r < nr))[0]
    if not k.size:
        return None
    lo, hi = int(r[k].min()), int(r[k].max()) + 1
    cell, size, out = (r[k] - lo) * nc + c[k], (hi - lo) * nc, {}
    if not g["selection"][lo:hi].ravel()[cell].any():
        return None
    for m in months:
        ok = (g["fit"] if m < "2022" else g["selection"])[lo:hi].ravel()[cell]
        with rio.open(RAW / "CSIRO_TC" / f"LS_S2_FC_{m.replace('-', '_')}_AUST_TC.tif") as d:
            v = d.read(1, window=Window(col, row, w, h)).ravel()[k][ok]
        j, good, high = cell[ok], v < 101, (v > 100) & (v < 111)
        out[m] = np.stack([np.bincount(j, minlength=size), np.bincount(j[good], v[good].astype("float64"), size), np.bincount(j[good], minlength=size), np.bincount(j[high], minlength=size)]).astype("int64")
    return lo, hi, out


def recompute():
    g = geography()
    nr, nc = g["shape"]
    rng = np.random.default_rng(20261222)
    x, y = rng.uniform(8e5, 2.1e6, 20000), rng.uniform(-4.2e6, -3.1e6, 20000)
    lon, lat = inverse_albers(x, y)
    lon2, lat2 = project("EPSG:3577", g["crs"], x, y)
    degrees = float(max(np.abs(lon - np.asarray(lon2)).max(), np.abs(lat - np.asarray(lat2)).max()))
    with rio.open(RAW / "CSIRO_TC/LS_S2_FC_2016_09_AUST_TC.tif") as d:
        jobs = [(c, r, SAMPLE) for r in range(0, d.height, H) for c in range(0, d.width, W)]
    total = {m: np.zeros((4, nr, nc), "int64") for m in SAMPLE}
    with ProcessPoolExecutor(60) as ex:  # Windows allows at most 61
        for got in ex.map(tile, jobs):
            if got:
                for m, a in got[2].items():
                    total[m][:, got[0]:got[1]] += a.reshape(4, got[1] - got[0], nc)
    detail = []
    for m in SAMPLE:
        n, s, v, h = total[m]
        with rio.open(DEST / f"{m}.tif") as d:
            mean, frac, high, count = d.read().astype("float64")
        inside = count != -9999
        need(np.array_equal(inside, n > 0), m)
        use = inside & (frac.astype("float32") >= np.float32(0.7)) & (v > 0)
        ref = np.divide(s, v, where=v > 0, out=np.zeros(s.shape))
        dm, df = np.abs(mean - ref)[use], np.abs(frac - v / np.maximum(n, 1))[inside]
        detail.append(dict(month=m, cells=int(inside.sum()), pixels_original=int(count[inside].sum()), pixels_recomputed=int(n.sum()), cells_with_other_pixel_count=int((count != n)[inside].sum()),
                           codes_101_110_original=int(high[inside].sum()), codes_101_110_recomputed=int(h.sum()), cells_ge70=int(use.sum()), mean_cover_max_abs=float(dm.max()), mean_cover_mean_abs=float(dm.mean()),
                           cells_differ_over_0_001=int((dm > 1e-3).sum()), valid_fraction_max_abs=float(df.max())))
    return dict(method="closed-form inverse Albers at every 30 m pixel centre, whole development geography", projection_check_max_degrees=degrees, months=detail,
                max_abs_points=max(d["mean_cover_max_abs"] for d in detail))


if __name__ == "__main__":
    t = time.monotonic()
    mode, name = dict(outputs=(outputs, "fusion_500m"), recompute=(recompute, "fusion_recompute"))[sys.argv[1]]
    res = mode()
    res["seconds"] = round(time.monotonic() - t, 1)
    save(OUT / f"checks/{name}.json", res)
    print(json.dumps({k: v for k, v in res.items() if k != "by_month"}, indent=1))
