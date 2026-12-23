"""Completeness, NOAA-21 succession, SEED monthly C check, field-plot agreement, scale curve and observation counts.

    python -I s7b_extra.py complete|noaa21|seed|plots|curve|version final
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *


def complete(ctx):
    """Share of NSW land cells (water, urban and mining removed) with a valid 500 m value, by month and by basin."""
    c, k = ctx.cells, ctx.keep
    bas, bi = np.unique(c.basin[k], return_inverse=True)
    nb_ = np.bincount(bi)

    def one(job):
        n, m = job
        v = np.isfinite(ctx.ref(m) if n == "V310" else ctx.cover(n, m))[k]
        r = dict(product=n, month=m, valid_share=float(v.mean()))
        if n == "DEA" and (ctx.final or m >= "2022-01"):
            a = ctx.raw30("DEA", m)
            r.update(mean_overpasses=float(np.nanmean(np.asarray(a[7])[k])), share_pixels_3plus=float(np.nansum(np.asarray(a[10])[k] * np.asarray(a[0])[k]) / np.asarray(a[0])[k].sum()))
        return r, np.bincount(bi, v, bas.size) / nb_
    jobs = [(n, m) for n in ["V310"] + CANDS for m in ctx.post if n == "V310" or m >= START[n]]
    with ThreadPoolExecutor(24) as ex:
        res = list(ex.map(one, jobs))
    ctx.table("s7_completeness_months", [r[0] for r in res])
    out, by = [], []
    for n in ["V310"] + CANDS:
        for pn, sel in (("all", lambda m: True), ("test", lambda m: m in ctx.test)):
            q = [r for r in res if r[0]["product"] == n and sel(r[0]["month"])]
            v = [r[0]["valid_share"] for r in q]
            i = int(np.argmin(v))
            lim = ctx.V["completeness"]
            out.append(dict(product=n, period=pn, months=len(v), median=float(np.median(v)), minimum=float(v[i]), minimum_month=q[i][0]["month"], ok=bool(np.median(v) >= lim["median"] and v[i] >= lim["minimum"])))
        mat = np.stack([r[1] for r in res if r[0]["product"] == n and r[0]["month"] in ctx.test])
        by += [dict(product=n, basin=c.basin_name.get(int(b), "none"), cells=int(nb_[j]), median=float(np.median(mat[:, j])), minimum=float(mat[:, j].min())) for j, b in enumerate(bas)]
    ctx.table("s7_completeness", out)
    ctx.table("s7_completeness_basins", by)
    for r in out:
        log(r)


def noaa21(ctx):
    """Same model applied to VJ243IA4 and VJ143IA4. The model is not retrained."""
    c, u = ctx.cells, Units(ctx.cells, ctx.keep)
    d = np.zeros((2, u.n))
    tot = np.zeros(3)
    for m in ctx.test:
        x = ctx.viirs(m, "vj2") - ctx.viirs(m, "main")
        x[~ctx.keep] = np.nan
        s, n = usum(x[None], c.w, u.code, u.n)
        d += np.stack([s[0], n[0]])
        ok = np.isfinite(x)
        tot += [(c.w[ok] * x[ok]).sum(), (c.w[ok] * x[ok] ** 2).sum(), c.w[ok].sum()]
    mean = d[0] / d[1]
    ctx.table("s7_noaa21_units", [dict(basin=u.names[j], landuse=LU[int(u.lu[j])], km2=u.area[j], diff=mean[j], ok=bool(abs(mean[j]) <= ctx.V["T"])) for j in range(u.n)])
    r = dict(months=len(ctx.test), state_mean_diff=tot[0] / tot[2], state_rmsd=np.sqrt(tot[1] / tot[2]), units=u.n, share_area_within_T=float((u.area * (np.abs(mean) <= ctx.V["T"])).sum() / u.area.sum()), worst_unit_abs=float(np.abs(mean).max()), T=ctx.V["T"])
    ctx.table("s7_noaa21", [r])
    log(r)


def seed(ctx):
    """One check of the frozen formula against the 31 SEED monthly C grids (2024-2026), and the 2024 annual grid."""
    from s1_formula import seed_sample, compare
    c = ctx.cells
    R = np.load(WORK / "cubes/R_month.npy", mmap_mode="r")
    clim_R = np.stack([np.nanmean(np.stack([R[ALL.index(f"{y}-{q:02d}")] for y in range(2001, 2021)]), axis=0) for q in range(1, 13)])
    share = clim_R / clim_R.sum(axis=0)
    path = {r["month"]: r["monthly_C_locked"] for r in rows(DATA / "months.csv") if r["monthly_C_locked"]}
    # Protocol 5.2 allows the larger of 10 % and the version difference. Only the annual version difference was frozen, so the monthly one
    # (95th area percentile of |C6.1 / C6 - 1| over the 13 overlap months, all NSW) is a check added afterwards (amendment A22).
    tol, vers = {}, []
    for f, fn in FORMULAS.items():
        z, w = [], []
        for i, m in enumerate(months("2022-01", "2023-01")):
            a, b = (np.where(x <= 100, x, np.nan).astype("float32") for x in (ctx.c6[C6M.index(m)], ctx.c61[i]))
            d = np.abs(fn(b) / fn(a) - 1)
            ok = np.isfinite(d)
            z.append(d[ok])
            w.append(c.w[ok])
        z, w = np.concatenate(z), np.concatenate(w)
        o = np.argsort(z)
        cw = np.cumsum(w[o])
        p95 = float(z[o][np.searchsorted(cw, .95 * cw[-1])])
        tol[f] = max(.10, p95)
        vers.append(dict(formula=f, p95_abs_rel_version_difference=p95, tolerance=tol[f], months=13, geography="all NSW", status="computed after the test period was opened"))
    ctx.table("s7_seed_monthly_tolerance", vers)
    log(vers)

    def one(m):
        s, g = seed_sample(path[m], c), ctx.ref(m)
        out = []
        for f, fn in FORMULAS.items():
            v = fn(g)
            for kind, w in (("plain", 1.), ("times_12_x_R_share", 12 * share[int(m[5:]) - 1])):
                q = compare(v * w, s, c.w, tol[f])
                q.update(tolerance=tol[f], mean_ok=abs(q["rel_diff_of_means"]) <= .05, cells_ok_10pct=q["share_within_10pct"] >= .9, cells_ok_tolerance=q["share_within_tol"] >= .9, rank_ok=q["spearman"] >= .95)
                ok = np.isfinite(v) & np.isfinite(s) & (s > 0)
                out.append(dict(month=m, formula=f, form=kind, **q, median_ratio=float(np.median((v * w)[ok] / s[ok]))))
        return out
    with ThreadPoolExecutor(8) as ex:
        res = [r for b in ex.map(one, sorted(path)) for r in b]
    y24 = seed_sample(DATA / "extracted/SEED/C_year/annualcovermanagement2024/c_2024.tif", c)
    g = np.stack([ctx.ref(m) for m in months("2024-01", "2024-12")])
    for f, fn in FORMULAS.items():
        res.append(dict(month="2024 annual", formula=f, form="mean_monthly_C", **compare(fn(g).mean(axis=0), y24, c.w, .10)))
    ctx.table("s7_seed_monthly_check", res)
    maps = {}
    for f in ("Yang", "SEEDlike"):
        a, n = np.zeros(c.n), np.zeros(c.n)
        for m in sorted(path):
            r = FORMULAS[f](ctx.ref(m)) / seed_sample(path[m], c) - 1
            if f == "Yang":
                maps[f"{f}_{m}"] = r.astype("float16")
            ok = np.isfinite(r)
            a[ok] += r[ok]
            n += ok
        maps[f] = np.where(n > 0, a / np.maximum(n, 1), np.nan).astype("float32")
    np.savez(ctx.out / "map_seed_monthly_rel_diff.npz", **maps)
    out = []
    for f in FORMULAS:
        for k in ("plain", "times_12_x_R_share"):
            q = [r for r in res if r["formula"] == f and r["form"] == k]
            out.append(dict(formula=f, form=k, months=len(q), median_rel_diff_of_means=float(np.median([r["rel_diff_of_means"] for r in q])), min_rel=min(float(r["rel_diff_of_means"]) for r in q), max_rel=max(float(r["rel_diff_of_means"]) for r in q),
                            median_share_within_10pct=float(np.median([r["share_within_10pct"] for r in q])), median_spearman=float(np.median([r["spearman"] for r in q])),
                            months_all_three=sum(r["mean_ok"] and r["cells_ok_10pct"] and r["rank_ok"] for r in q), tolerance=tol[f], median_share_within_tolerance=float(np.median([r["share_within_tol"] for r in q])),
                            months_mean_ok=sum(r["mean_ok"] for r in q), months_cells_ok_10pct=sum(r["cells_ok_10pct"] for r in q), months_cells_ok_tolerance=sum(r["cells_ok_tolerance"] for r in q), months_rank_ok=sum(r["rank_ok"] for r in q),
                            months_all_three_tolerance=sum(r["mean_ok"] and r["cells_ok_tolerance"] and r["rank_ok"] for r in q), geography="all NSW"))
            log(out[-1])
    ctx.table("s7_seed_monthly_summary", out)


def plots(ctx):
    """Agreement with SLATS plots visited from 2016 on. Independence is unknown, so this is not an accuracy result."""
    import pandas as pd
    s = pd.read_csv(DATA / "slats_development.csv").merge(pd.read_csv(RAW / "SLATS/star_transects.csv", usecols=["obs_key", "over_g", "over_d", "over_b", "mid_g", "mid_d", "mid_b"]), on="obs_key")
    g = (s.green + s.dead + s.litter).clip(0, 100) / 100
    o, d = (s[[f"{k}_{j}" for j in "gdb"]].fillna(0).sum(axis=1).clip(0, 100) / 100 for k in ("over", "mid"))
    s["field"], s["m"], s["cell"] = 100 * (1 - (1 - o) * (1 - d) * (1 - g)), s.date.str[:7], ctx.cells.index[s.row, s.col]
    s = s[s.m >= "2016-01"].reset_index(drop=True)
    for n in ["V310"] + CANDS:
        s[n] = [float((ctx.ref(m) if n == "V310" else ctx.cover(n, m))[i]) if n == "V310" or m >= START[n] else np.nan for m, i in zip(s.m, s.cell)]
    out = []
    for name, cols in (("all products, common plots", ["V310"] + CANDS), ("V310, DEA, fusion", ["V310", "DEA", "fusion"])):
        q = s[np.isfinite(s[cols]).all(axis=1)]
        rng = np.random.default_rng(SEEDS[0])
        code, uq = pd.factorize(q.site)
        for n in cols:
            e = (q[n] - q.field).to_numpy()
            S, k = np.bincount(code, e), np.bincount(code)
            i = rng.integers(0, len(uq), (5000, len(uq)))
            lo, hi = np.percentile(S[i].sum(axis=1) / k[i].sum(axis=1), [2.5, 97.5])
            out.append(dict(sample=name, product=n, plots=len(q), sites=len(uq), bias=float(e.mean()), bias_lo95=float(lo), bias_hi95=float(hi), rmse=float(np.sqrt((e ** 2).mean())), qualified_independent_sites=0, use="agreement only; no plot meets protocol 5.3, so no accuracy claim"))
    ctx.table("s7_field_plots", out)
    for r in out:
        log(r)


def version(ctx):
    """C6.1 minus C6 by month over the overlap, statewide: cover, pixel RMSD and relative C difference per formula."""
    c, out = ctx.cells, []
    for i, m in enumerate(months("2022-01", "2023-01")):
        a, b = (np.where(x <= 100, x, np.nan).astype("float32") for x in (ctx.c6[C6M.index(m)], ctx.c61[i]))
        d = b - a
        ok = np.isfinite(d)
        w = c.w[ok]
        r = dict(month=m, cells=int(ok.sum()), cover_diff=float((w * d[ok]).sum() / w.sum()), cover_rmsd=float(np.sqrt((w * d[ok].astype("float64") ** 2).sum() / w.sum())))
        for f, fn in FORMULAS.items():
            r[f"C_rel_diff_{f}"] = float((w * fn(b[ok].astype("float64"))).sum() / (w * fn(a[ok].astype("float64"))).sum() - 1)
        out.append(r)
    ctx.table("s7_version_by_month", out)
    log(out[0], out[-1])


def curve(ctx):
    """Mean C against the scale at which cover is averaged before C is computed (30, 90, 240, 500 m), cells with >= 70 % valid."""
    out = []
    for n in ("dea", "fusion"):
        a = np.stack([np.load(ctx.m30 / f"curve_{n}_{m}.npy") for m in ctx.test])
        g = a[0, :, 0].astype(int)
        for l in range(0, 7):
            k = np.ones(g.size, bool) if l == 0 else g % 10 == l
            q = a[:, k, 1:].sum(axis=(0, 1))
            for f, fn in enumerate(FORMULAS):
                v = q[1 + 4 * f:5 + 4 * f] / q[0]
                out.append(dict(candidate="DEA" if n == "dea" else "fusion", landuse="all" if l == 0 else LU[l], formula=fn, C_30m=v[0], C_90m=v[1], C_240m=v[2], C_500m=v[3], ratio_30_to_500=v[0] / v[3], ratio_90_to_500=v[1] / v[3], ratio_240_to_500=v[2] / v[3]))
    ctx.table("s7_scale_curve", out)
    for r in out:
        if r["landuse"] == "all":
            log(r)


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    {"complete": complete, "noaa21": noaa21, "seed": seed, "plots": plots, "curve": curve, "version": version}[sys.argv[1]](ctx)
