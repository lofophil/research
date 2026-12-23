"""Time the expensive steps at NSW size with random cells, plus one 37.7 million pixel window of a real fit-period file.

About 3.5 million V310 cells (801 000 km2 / 0.231 km2) and 90 million K-LS cells are assumed. python -I bench.py <report folder>
"""
import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("NUMBA_NUM_THREADS", "12")
from core import *
import time
import boot, erosion, fine, splice, trend, viirs
from rasterio.windows import Window

N, KLS = 3_500_000, 90_000_000
rng = np.random.default_rng(0)
T = {}


def clock(name, fn, rep=1):
    t = time.perf_counter()
    for _ in range(rep):
        r = fn()
    T[name] = (time.perf_counter() - t) / rep
    print(f"{name}: {T[name]:.3f} s", flush=True)
    return r


# 30 m step on a real file, one process
with rio.open("01_Raw_Data/CSIRO_TC/LS_S2_FC_2019_07_AUST_TC.tif") as d, rio.open("01_Raw_Data/V310/C6/FC.v310.MCD43A4.A2019.07.aust.006.Tot.tif") as v:
    class G:
        tr, crs, shape = v.transform, v.crs, v.shape
    index = np.arange(v.shape[0] * v.shape[1], dtype="int32").reshape(v.shape)
    tabs = np.stack([f(np.linspace(0, 100, fine.TAB)) for f in FORMULAS.values()])
    acc = np.zeros((index.size, 11))
    B = fine.BLOCK

    def block(k):
        c0, r0 = 18000 + (k % 8) * B, 12000 + (k // 8) * B
        x = percent(d.read(1, window=Window(c0, r0, B, B)), {}).astype("float64")
        idx = np.empty((B, B), "int32")
        fine.assign(*fine.nodes(d.transform, d.crs, G, c0, r0, B, B), B, B, index, idx)
        fine.reduce(x, idx, tabs, acc, np.empty((0, 0)))
    block(0)
    clock("fine_37.7_Mpx", lambda: [block(k) for k in range(64)])
    # share of 768-pixel blocks of the file that hold NSW cells is about the area ratio of NSW to the file extent, plus edges
    T["file_Mpx"] = d.width * d.height / 1e6
x = rng.uniform(20, 95, (1, N)).astype("float32")
lu, w = rng.integers(1, 7, N), rng.uniform(.2, .24, N)
pos = rng.integers(-1, 250, N)
clock("unit_mean_one_month", lambda: by_unit(x, w, pos, 250), 5)
ms = months("2019-01", "2019-12")
c = np.repeat(x, 12, 0)
use = rng.random(N) < .55
par = clock("fit_splice_12_months", lambda: splice.fit(c, c + 1, ms, lu, use))
clock("apply_linear_12_months", lambda: splice.apply(c, ms, lu, par, "linear"))
clock("apply_quantile_12_months", lambda: splice.apply(c, ms, lu, par, "quantile"))
r = rng.uniform(.05, .5, (1, N, 3)).astype("float32")
q = r[0, :200000].astype("float64")
y = 90 - 120 * q[:, 0] + rng.normal(0, 5, len(q))
yr = np.repeat([2018, 2019, 2020, 2021], 50000)
for k, p in (("ridge3", dict(alpha=1e-6)), ("ridgeX", dict(alpha=1e-6)), ("gbt", dict(max_leaf_nodes=31, max_iter=200))):
    m = clock(f"train_{k}_200k", lambda: viirs.Model(k, p, 0).fit(q, y))
    clock(f"predict_{k}_one_month", lambda: m(r))
F = object.__new__(erosion.Factors)
F.cell, F.kls, F.area = rng.integers(0, N, KLS), rng.lognormal(-3, 1, KLS).astype("float32"), np.full(KLS, .01)
C = rng.uniform(0, .03, (12, N)).astype("float32")
R = np.full((12, N), 100., "float32")
a = clock("erosion_one_year", lambda: F.annual(C, R))
b = a * rng.uniform(.8, 1.3, KLS)
g = rng.integers(0, 60, KLS)
clock("erosion_compare", lambda: erosion.compare(a, b, F.area, .5, .05, g, 60))
s = rng.normal(60, 5, (311, 25000))
trend.smk(s[:, :10])
clock("trend_25k_series_no_slope", lambda: trend.smk(s, False))
clock("trend_25k_series_slope", lambda: trend.smk(s))
save(Path(sys.argv[1]) / "bench.json", T)
