"""VIIRS monthly medoids for development months (2018-01 to 2023-12), two QA rules, and the V310-grid mosaic.

Every 8th day is used; all bands of a date must be valid together; the medoid minimises the summed Euclidean
distance over the bands, earliest date wins ties. Reflectance is never averaged or interpolated.
Usage: python -I viirs_month.py VJ143MA4 | VJ143IA4 | check | mosaic
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
import functools
import netCDF4
from concurrent.futures import ProcessPoolExecutor
from rasterio.warp import reproject, transform_geom, Resampling
from rasterio.features import rasterize
import shapely
BANDS = {"VJ143IA4": ["I1", "I2", "I3"], "VJ143MA4": ["M5", "M7", "M10", "M11"]}
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"
FIELDS = "HDFEOS/GRIDS/VIIRS_Grid_BRDF/Data Fields"
ND = -32768


def folder(product):
    return OUT / f"{product}_development"


def wkb(name):
    csv.field_size_limit(100000000)
    return {int(r["id"]): shapely.from_wkb(r["wkb_hex"]) for r in rows(SP / f"{name}_3577.csv")}


@functools.lru_cache(maxsize=20)
def region(n, tr, fit):
    """Eligible native cells: nearest V310 eligibility, minus any cell touching held-out land (fit: plus 5 km)."""
    with rio.open(SP / "split.tif") as s:
        ok = np.zeros((n, n), "uint8")
        reproject(s.read(5 if fit else 6), ok, src_transform=s.transform, src_crs=s.crs, dst_crs=SINU, dst_transform=tr, resampling=Resampling.nearest)
    if fit:
        geoms = list(wkb("exclusion_5km").values())
    else:
        held = {int(r["id"]) for r in rows(SP / "basins.csv") if r["held"] == "True"}
        geoms = [g for i, g in wkb("basins").items() if i in held]
    shapes = [(transform_geom("EPSG:3577", SINU, shapely.geometry.mapping(g)), 1) for g in geoms]
    ok[rasterize(shapes, out_shape=(n, n), transform=tr, dtype="uint8", all_touched=True) > 0] = 0
    y, x = np.nonzero(ok)
    if not y.size:
        return None
    y0, x0 = int(y.min()), int(x.min())
    ix = np.s_[y0:int(y.max()) + 1, x0:int(x.max()) + 1]
    return ix, ok[ix] > 0, tr * Affine.translation(x0, y0)


def medoid(ref, good, days):
    n, nb = ref.shape[:2]
    out = np.full((nb + 2, *good.shape[1:]), ND, "int16")
    score = np.zeros(good.shape, "float64")
    for i in range(n):
        for j in range(i + 1, n):
            d = np.sqrt(((ref[i].astype("float64") - ref[j]) ** 2).sum(axis=0))
            np.add(score[i], d, where=good[j], out=score[i])
            np.add(score[j], d, where=good[i], out=score[j])
    score[~good] = np.inf
    best = score.argmin(axis=0)
    some = good.any(axis=0)
    for b in range(nb):
        out[b][some] = np.take_along_axis(ref[:, b], best[None], axis=0)[0][some]
    out[nb][some] = np.asarray(days, "int16")[best][some]
    out[nb + 1] = good.sum(axis=0)
    return out


def compute(batch):
    r, bands = batch[0], BANDS[batch[0]["product"]]
    assert all(a["date"][:7] == r["date"][:7] and a["date"] < "2024" and a["tile"] == r["tile"] for a in batch)
    step = float(r["step"])
    reg = region(int(r["n"]), Affine(step, 0, float(r["x"]), 0, -step, float(r["y"])), r["date"] < "2022")
    if reg is None:
        return None
    ix, allowed, tr = reg
    ref, qa = [], []
    for a in batch:
        with netCDF4.Dataset(a["path"]) as f:
            f.set_auto_maskandscale(False)
            g = f[FIELDS]
            v = np.stack([g[f"Nadir_Reflectance_{b}"][ix] for b in bands])
            q = np.max([g[f"BRDF_Albedo_Band_Mandatory_Quality_{b}"][ix] for b in bands], axis=0)
        q[~allowed | (v.min(axis=0) < 0) | (v.max(axis=0) > 10000)] = 255
        ref.append(v)
        qa.append(q)
    ref, qa, days = np.stack(ref), np.stack(qa), [int(a["date"][-2:]) for a in batch]
    out = np.concatenate([medoid(ref, qa <= k, days) for k in (1, 0)])
    out[:, ~allowed] = ND
    return out, allowed, tr


def job(batch):
    batch = sorted(batch, key=lambda r: r["date"])
    r, bands = batch[0], BANDS[batch[0]["product"]]
    month, tile, nb = r["date"][:7], r["tile"], len(bands)
    res = dict(month=month, tile=tile, n_dates=len(batch), path="", eligible=0, valid01=0, valid0=0)
    got = compute(batch)
    if got is None:
        return res
    out, allowed, tr = got
    path = folder(r["product"]) / f"{month}_{tile}.tif"
    tmp = path.with_suffix(".tmp")
    with rio.open(tmp, "w", driver="GTiff", height=out.shape[1], width=out.shape[2], count=len(out), dtype="int16", transform=tr, crs=SINU,
                  nodata=ND, compress="deflate", predictor=2, tiled=True) as d:
        d.write(out)
        d.descriptions = [f"{q}_{b}" for q in ("QA01", "QA0") for b in bands + ["day", "n"]]
        d.scales = ([0.0001] * nb + [1.0, 1.0]) * 2
    os.replace(tmp, path)
    res.update(path=path.as_posix(), eligible=int(allowed.sum()), valid01=int((out[nb + 1][allowed] > 0).sum()), valid0=int((out[-1][allowed] > 0).sum()))
    return res


def batches(product):
    jobs = {}
    for p in sorted((OUT / "viirs_qc").glob(product + "_*.csv")):
        for r in rows(p):
            if r["date"] < "2024":
                jobs.setdefault((r["date"][:7], r["tile"]), []).append(r)
    return jobs


def run(product):
    folder(product).mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=12) as ex:
        res = list(ex.map(job, batches(product).values()))
    table(OUT / f"{product}_development.csv", res)
    e = sum(r["eligible"] for r in res)
    print(product, "tile-months", len(res), "valid share QA<=1", round(sum(r["valid01"] for r in res) / e, 5), "QA=0", round(sum(r["valid0"] for r in res) / e, 5))


def same(item):
    (month, tile), batch = item
    got = compute(sorted(batch, key=lambda r: r["date"]))
    path = folder("VJ143IA4") / f"{month}_{tile}.tif"
    if got is None:
        return (month, tile, int(path.exists()), 0)
    with rio.open(path) as d:
        return month, tile, int((d.read() != got[0]).sum()), got[0].size


def check():
    """Recompute 1 in 9 existing VJ143IA4 tile-months from the raw files and compare every value."""
    items = sorted(batches("VJ143IA4").items())[::9]
    with ProcessPoolExecutor(max_workers=12) as ex:
        res = list(ex.map(same, items))
    report=dict(tile_months=len(res),values=sum(r[3] for r in res),different=sum(r[2] for r in res),
                sample=[dict(month=m,tile=t,different=v,values=n) for m,t,v,n in res])
    save(OUT/"checks/viirs_recompute.json",report)
    print("compared",len(res),"values",report["values"],"different",report["different"])
    if report["different"]:raise RuntimeError("VJ143IA4 recheck failed")


def mosaic():
    """Nearest VIIRS cell centre for each eligible V310 cell; no averaging."""
    dest = OUT / "VJ143IA4_V310grid"
    dest.mkdir(exist_ok=True)
    y, x = np.nonzero(eligible(6))
    lon, lat = V_TR.c + (x + 0.5) * V_TR.a, V_TR.f + (y + 0.5) * V_TR.e
    sx, sy = (np.asarray(v) for v in project(V_CRS, SINU, lon, lat))
    by_month = {}
    for r in rows(OUT / "VJ143IA4_development.csv"):
        if r["path"]:
            by_month.setdefault(r["month"], []).append(r["path"])
    fit = eligible(5)[y, x] > 0

    def one(item):
        month, paths = item
        out = np.full((10, V_H, V_W), ND, "int16")
        for p in paths:
            with rio.open(p) as d:
                a, tr, names, scales = d.read(), d.transform, d.descriptions, d.scales
            c, r = np.floor((sx - tr.c) / tr.a).astype(int), np.floor((sy - tr.f) / tr.e).astype(int)
            k = (c >= 0) & (r >= 0) & (c < a.shape[2]) & (r < a.shape[1])
            if month < "2022":
                k &= fit
            k[k] = a[4, r[k], c[k]] != ND
            out[:, y[k], x[k]] = a[:, r[k], c[k]]
        path = dest / f"{month}.tif"
        tmp = path.with_suffix(".tmp")
        with rio.open(tmp, "w", driver="GTiff", width=V_W, height=V_H, count=10, dtype="int16", nodata=ND, crs=V_CRS, transform=V_TR,
                      compress="deflate", predictor=2, tiled=True) as d:
            d.write(out)
            d.descriptions, d.scales = names, scales
        os.replace(tmp, path)
        n = fit.sum() if month < "2022" else y.size
        return dict(month=month, path=path.as_posix(), eligible=int(n), in_native_domain=int((out[4] != ND).sum()), valid01=int((out[4] > 0).sum()), valid0=int((out[9] > 0).sum()))
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(one, sorted(by_month.items())))
    table(OUT / "VJ143IA4_V310grid.csv", res)
    print("months", len(res), "share of eligible cells with data", min(round(r["valid01"] / r["eligible"], 4) for r in res), max(round(r["valid01"] / r["eligible"], 4) for r in res))


if __name__ == "__main__":
    t = time.monotonic()
    {"check": check, "mosaic": mosaic}.get(sys.argv[1], lambda: run(sys.argv[1]))()
    print("seconds", round(time.monotonic() - t, 1))
