"""Protocol 4.2 (AC2): reproduce SEED annual C from V310, choose on 2001-2015, confirm on 2016-2023, freeze.

Six pre-registered combinations (two formulas x three annual algorithms). The score that ranks combinations is the
area-weighted RMSE of ln(C) and was fixed before the six were compared. SEED C is sampled at the V310 cell centre.
Held-out basins are masked. A back-inferred relation is fitted afterwards only to explain the gap.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
from concurrent.futures import ThreadPoolExecutor
from scipy.optimize import least_squares
from scipy.stats import spearmanr

ALGO = {"annual_mean_cover": "C(mean of 12 monthly covers)", "mean_monthly_C": "mean of 12 monthly C", "R_weighted_monthly_C": "sum of monthly C x monthly share of that year's R"}


def r_cube(cells):
    """Monthly R averaged from the 0.001 degree grid to the V310 cells; months x cells float32, NaN when the month is absent."""
    p = WORK / "cubes/R_month.npy"
    if p.exists():
        return np.load(p, mmap_mode="r")
    maps = {}
    out = np.lib.format.open_memmap(WORK / "cubes/R_month.tmp.npy", "w+", "float32", (len(ALL), cells.n))
    path = {r["month"]: r["R"] for r in rows(DATA / "months.csv")}

    def grid_map(d):
        key = (tuple(np.round(d.transform[:6], 9)), d.shape)
        if key not in maps:
            col = np.floor((d.transform.c + (np.arange(d.width) + .5) * d.transform.a - cells.tr.c) / cells.tr.a).astype(int)
            row = np.floor((d.transform.f + (np.arange(d.height) + .5) * d.transform.e - cells.tr.f) / cells.tr.e).astype(int)
            maps[key] = (cells.index[np.clip(row, 0, cells.shape[0] - 1)[:, None], np.clip(col, 0, cells.shape[1] - 1)[None]] + 1).ravel()
        return maps[key]

    def one(i):
        if not path[ALL[i]]:
            out[i] = np.nan
            return
        with rio.open(path[ALL[i]]) as d:
            a, m = d.read(1).ravel(), grid_map(d)
        ok = np.isfinite(a) & (a >= 0)
        s = np.bincount(m[ok], a[ok].astype("float64"), cells.n + 1)[1:]
        k = np.bincount(m[ok], minlength=cells.n + 1)[1:]
        with np.errstate(invalid="ignore", divide="ignore"):
            out[i] = np.where(k > 0, s / k, np.nan)
    for i in (0, ALL.index("2023-01"), ALL.index("2024-01"), ALL.index("2025-01"), ALL.index("2026-01")):
        one(i)
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(one, range(len(ALL))))
    out.flush()
    del out
    os.replace(WORK / "cubes/R_month.tmp.npy", p)
    return np.load(p, mmap_mode="r")


def seed_sample(path, cells):
    """SEED raster at V310 cell centres (nearest)."""
    with rio.open(path) as d:
        a, t = d.read(1).astype("float32"), d.transform
    a[~np.isfinite(a) | (a < 0)] = np.nan
    col, row = np.floor((cells.lon - t.c) / t.a).astype(int), np.floor((cells.lat - t.f) / t.e).astype(int)
    ok = (row >= 0) & (row < a.shape[0]) & (col >= 0) & (col < a.shape[1])
    v = np.full(cells.n, np.nan, "float32")
    v[ok] = a[row[ok], col[ok]]
    return v


def annual(cov, R, f):
    """Three annual algorithms for one formula. cov: 12 x cells float32 percent with NaN."""
    c = f(cov)
    out = {"annual_mean_cover": f(cov.mean(axis=0)), "mean_monthly_C": c.mean(axis=0)}
    out["R_weighted_monthly_C"] = (c * R).sum(axis=0) / R.sum(axis=0)
    return out


def compare(ours, seed, w, tol):
    ok = np.isfinite(ours) & np.isfinite(seed) & (seed > 0) & (w > 0)
    o, s, w = ours[ok].astype("float64"), seed[ok].astype("float64"), w[ok]
    rel = np.abs(o / s - 1)
    return dict(n=int(ok.sum()), mean_ours=np.average(o, weights=w), mean_seed=np.average(s, weights=w),
                rel_diff_of_means=np.average(o, weights=w) / np.average(s, weights=w) - 1,
                share_within_10pct=np.average(rel <= .10, weights=w), share_within_tol=np.average(rel <= tol, weights=w),
                spearman=spearmanr(o, s)[0], rmse_ln=np.sqrt(np.average(np.log(o / s) ** 2, weights=w)))


def passed(m):
    return bool(abs(m["rel_diff_of_means"]) <= .05 and m["share_within_tol"] >= .90 and m["spearman"] >= .95)


def main():
    t = time.monotonic()
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "cubes").mkdir(exist_ok=True)
    cells = Cells()
    c6, c61 = dev_v310(cells)
    R = r_cube(cells)
    log("cubes ready", round(time.monotonic() - t))
    w = np.where(cells.sel, cells.w, 0)
    years = list(range(2001, 2024))

    def cover(y, version=None):
        v = version or ("C6" if y <= 2021 else "C61")
        ms = [f"{y}-{m:02d}" for m in range(1, 13)]
        a = (c6[[C6M.index(m) for m in ms]] if v == "C6" else c61[[C61M.index(m) for m in ms]]).astype("float32")
        a[a == 255] = np.nan
        return a

    def rain(y):
        i = ALL.index(f"{y}-01")
        return np.asarray(R[i:i + 12])

    # version difference of annual C in 2022, per formula and algorithm (95th percentile of |relative difference|)
    a, b, r22 = cover(2022, "C6"), cover(2022, "C61"), rain(2022)
    tol, vers = {}, []
    for k, f in FORMULAS.items():
        x, y = annual(a, r22, f), annual(b, r22, f)
        for g in ALGO:
            z = np.abs(y[g] / x[g] - 1)
            ok = np.isfinite(z) & (w > 0)
            o = np.argsort(z[ok])
            cw = np.cumsum(w[ok][o])
            p95 = float(z[ok][o][np.searchsorted(cw, .95 * cw[-1])])
            tol[k, g] = max(.10, p95)
            vers.append(dict(formula=k, algorithm=g, p95_abs_rel_diff_2022=p95, rel_diff_of_means=float(wmean(y[g], w) / wmean(x[g], w) - 1)))
    table("s1_version_difference_annual_C_2022", vers)
    log("version tolerance", vers[:3])

    def year(y, which=tuple(FORMULAS)):
        seed = seed_sample(DATA / f"extracted/SEED/C_year/annualcovermanagement{y}/c_{y}.tif", cells)
        cov, r = cover(y), rain(y)
        out = []
        for k in which:
            for g, v in annual(cov, r, FORMULAS[k]).items():
                out.append(dict(year=y, formula=k, algorithm=g, tolerance=tol[k, g], **compare(v, seed, w, tol[k, g])))
        return out
    with ThreadPoolExecutor(12) as ex:
        recs = [r for block in ex.map(year, years) for r in block]
    for r in recs:
        r["use"] = "select" if r["year"] <= 2015 else "confirm"
        r["registered"] = r["formula"] != "SEEDlike"
        r["pass"] = passed(r)
    table("s1_formula_by_year", recs)

    def pool(k, g, use):
        q = [r for r in recs if (r["formula"], r["algorithm"], r["use"]) == (k, g, use)]
        out = {c: float(np.mean([r[c] for r in q])) for c in ("rel_diff_of_means", "share_within_10pct", "share_within_tol", "spearman", "tolerance")}
        out["rel_diff_of_means"] = float(np.sum([r["mean_ours"] for r in q]) / np.sum([r["mean_seed"] for r in q]) - 1)
        out["rmse_ln"] = float(np.sqrt(np.mean([r["rmse_ln"] ** 2 for r in q])))
        return dict(formula=k, algorithm=g, use=use, years=len(q), years_passed=sum(r["pass"] for r in q), worst_abs_rel_diff=max(abs(r["rel_diff_of_means"]) for r in q), **out, all_three=passed(out))
    summary = [pool(k, g, u) for k in FORMULAS for g in ALGO for u in ("select", "confirm")]
    table("s1_formula_summary", summary)
    six = sorted((s for s in summary if s["use"] == "select" and s["formula"] != "SEEDlike"), key=lambda s: s["rmse_ln"])
    best = six[0]
    conf = next(s for s in summary if s["use"] == "confirm" and (s["formula"], s["algorithm"]) == (best["formula"], best["algorithm"]))
    ok = best["all_three"] and conf["all_three"]
    log("best registered", best)
    log("confirm", conf, "reproduced", ok)

    # Back-inferred relation: ln C = a + b g + c g^2, fitted through each annual algorithm on 2001-2015 samples.
    rng = np.random.default_rng(SEEDS[0])
    G, S, W = [], [], []
    for y in range(2001, 2016):
        cov, seed, r = cover(y), seed_sample(DATA / f"extracted/SEED/C_year/annualcovermanagement{y}/c_{y}.tif", cells), rain(y)
        good = np.flatnonzero(np.isfinite(cov).all(axis=0) & np.isfinite(seed) & (seed > 0) & np.isfinite(r).all(axis=0) & (w > 0))
        # equal numbers per 10-point cover class so sparse cover is represented
        cl = np.clip(cov[:, good].mean(axis=0) // 10, 0, 9).astype(int)
        pick = np.concatenate([rng.choice(good[cl == q], min(2000, (cl == q).sum()), replace=False) for q in range(10) if (cl == q).any()])
        G.append(cov[:, pick] / 100.)
        S.append(seed[pick])
        W.append(r[:, pick] / r[:, pick].sum(axis=0))
    G, S, W = np.concatenate(G, axis=1).astype("float64"), np.log(np.concatenate(S).astype("float64")), np.concatenate(W, axis=1).astype("float64")
    fits = []
    for g in ALGO:
        for terms in (2, 3):
            def model(p):
                f = lambda x: np.exp(p[0] + p[1] * x + (p[2] * x * x if terms == 3 else 0))
                return np.log(f(G.mean(axis=0)) if g == "annual_mean_cover" else f(G).mean(axis=0) if g == "mean_monthly_C" else (f(G) * W).sum(axis=0))
            q = least_squares(lambda p: model(p) - S, [-.8, -5, 0][:terms], loss="soft_l1", f_scale=.05)
            res = model(q.x) - S
            fits.append(dict(algorithm=g, a=q.x[0], b=q.x[1], c=q.x[2] if terms == 3 else 0., rmse_ln=float(np.sqrt(np.mean(res ** 2))), median_abs_ln=float(np.median(np.abs(res))), samples=S.size))
    table("s1_back_inferred", fits)
    log("back-inferred", min(fits, key=lambda r: r["median_abs_ln"]))
    like = sorted((s for s in summary if s["use"] == "select" and s["formula"] == "SEEDlike"), key=lambda s: s["rmse_ln"])[0]
    save(FORMULA, dict(run=RUN, utc=now(), ranking_score="area-weighted RMSE of ln(C), 2001-2015",
        best_registered=best, confirmation=conf, reproduced=ok,
        main_formula=best["formula"] if ok else "Yang", annual_algorithm=best["algorithm"],
        rule="Protocol 4.2.4: if no registered combination passes, Yang stays the main formula and all results are method sensitivity only",
        back_inferred=dict(best_free_fit=min(fits, key=lambda r: r["median_abs_ln"]), fixed="exp(-0.799 - 4.74 GC + 0.0449 GC^2 - 0.0052 GC^3), GC 0-1",
                           algorithm=like["algorithm"], select=like, confirm=next(s for s in summary if s["use"] == "confirm" and s["formula"] == "SEEDlike" and s["algorithm"] == like["algorithm"]),
                           status="explains the gap; extra sensitivity registered before the test period was opened; never a benchmark"),
        held_out_basins_used=False, test_period_used=False))
    log("done", round(time.monotonic() - t))


if __name__ == "__main__":
    main()
