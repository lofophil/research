"""Put K and LS on the 0.001 degree R grid by nearest cell. R itself is unchanged.

K and LS are GDA94 (EPSG:4283), R is WGS 84 (EPSG:4326); the two datums are treated as identical (metre level,
far below the ~100 m cell). The grids differ only by a sub-cell offset, reported below.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *

if __name__ == "__main__":
    t = time.monotonic()
    with rio.open(OUT / "R_2001_2020/R_01.tif") as d:
        tr, crs, shape, rok = d.transform, d.crs, d.shape, d.read(1) != d.nodata
    out = np.full((2, *shape), -9999, "float32")
    info = dict(rows=shape[0], cols=shape[1], R_cells=int(rok.sum()))
    for b, r in enumerate(rows(OUT / "kls_comparison.csv")):
        with rio.open(r["main"]) as d:
            a, s, nd = d.read(1), d.transform, d.nodata
        fc, fr = (tr.c + (np.arange(shape[1]) + 0.5) * tr.a - s.c) / s.a, (tr.f + (np.arange(shape[0]) + 0.5) * tr.e - s.f) / s.e
        c, q = np.floor(fc).astype(int), np.floor(fr).astype(int)
        kc, kr = (c >= 0) & (c < a.shape[1]), (q >= 0) & (q < a.shape[0])
        v = a[np.ix_(q[kr], c[kc])]
        good = np.isfinite(v) & (v != nd) & (v >= 0)
        view = np.full(shape, -9999, "float32")
        view[np.ix_(kr, kc)] = np.where(good, v, -9999)
        out[b] = view
        ok = view != -9999
        info[r["factor"]] = dict(source_valid=int((np.isfinite(a) & (a != nd)).sum()), on_grid=int(ok.sum()), R_without_factor=int((rok & ~ok).sum()),
                                 offset_cells=[round(float(fc[0] % 1 - 0.5), 4), round(float(fr[0] % 1 - 0.5), 4)], min=float(v[good].min()), max=float(v[good].max()))
    info["R_K_LS_all_valid"] = int((rok & (out != -9999).all(axis=0)).sum())
    path = OUT / "KLS_on_R_grid.tif"
    tmp = path.with_suffix(".tmp")
    with rio.open(tmp, "w", driver="GTiff", width=shape[1], height=shape[0], count=2, dtype="float32", nodata=-9999, crs=crs, transform=tr,
                  compress="deflate", predictor=3, tiled=True, num_threads=8) as d:
        d.write(out)
        d.descriptions = ["K", "LS"]
    os.replace(tmp, path)
    save(OUT / "KLS_on_R_grid.json", info)
    print(info, "seconds", round(time.monotonic() - t, 1))
