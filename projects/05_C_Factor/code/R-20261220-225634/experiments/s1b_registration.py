"""Diagnostic for AC2: compare on SEED's own grid instead of the V310 grid, so nearest-neighbour resampling cannot blur the result.

Reports all three relations, and 2022 with both V310 versions. It does not change the formula decision.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
from s1_formula import compare, FORMULAS
from concurrent.futures import ThreadPoolExecutor


def one(job):
    y, v = job
    cube, ms = (C6, C6M) if v == "C6" else (C61, months("2022-01", "2023-12"))
    with rio.open(DATA / f"extracted/SEED/C_year/annualcovermanagement{y}/c_{y}.tif") as d:
        a, t = d.read(1), d.transform
    if a.shape[1] > 5000:       # 0.001 degree copies of 0.005 degree cells
        a, t = a[2::5, 2::5], t * t.scale(5)
    r, c = np.nonzero(np.isfinite(a) & (a > 0))
    lon, lat = t.c + (c + .5) * t.a, t.f + (r + .5) * t.e
    row, col = np.floor((lat - cells.tr.f) / cells.tr.e).astype(int), np.floor((lon - cells.tr.c) / cells.tr.a).astype(int)
    k = cells.index[row, col]
    s, k = a[r, c][k >= 0], k[k >= 0]
    keep = cells.sel[k]
    s, k = s[keep], k[keep]
    i = ms.index(f"{y}-01")
    g = cube[i:i + 12][:, k].astype("float32")
    g[g == 255] = np.nan
    out = []
    for name, f in FORMULAS.items():
        for alg, o in (("mean_monthly_C", f(g).mean(axis=0)), ("annual_mean_cover", f(g.mean(axis=0)))):
            m = compare(o, s, cells.w[k], .10)
            ok = np.isfinite(o)
            m["share_within_1pct"] = float(np.mean(np.abs(o[ok] / s[ok] - 1) <= .01))
            m["median_ratio"] = float(np.median(o[ok] / s[ok]))
            out.append(dict(year=y, v310=v, formula=name, algorithm=alg, grid="SEED", **m))
    return out


if __name__ == "__main__":
    cells = Cells()
    C6, C61 = (np.asarray(x) for x in dev_v310(cells))
    jobs = [(y, "C6") for y in range(2001, 2023)] + [(2022, "C61"), (2023, "C61")]
    with ThreadPoolExecutor(12) as ex:
        res = [r for b in ex.map(one, jobs) for r in b]
    table("s1_registration_check", res)
    for r in res:
        if r["year"] in (2003, 2015, 2019, 2022, 2023) and r["algorithm"] == "mean_monthly_C":
            print(r["year"], r["v310"], r["formula"], {k: round(float(r[k]), 4) for k in ("rel_diff_of_means", "share_within_1pct", "share_within_10pct", "spearman", "rmse_ln", "median_ratio")})
