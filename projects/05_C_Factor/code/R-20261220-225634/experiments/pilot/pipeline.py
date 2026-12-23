"""Staged pipeline of the locked protocol. Each stage writes its results to AIP_OUT and can be rerun on its own.

    python -I pipeline.py <config.json> <stage>
Stages without a common dependency can run at the same time:
    cubes | fine  ->  formula | thresholds | viirs  ->  splice  ->  freeze  ->  open
    ->  cubes | fine  ->  viirs_open  ->  evaluate | splice_open | erosion | extra  ->  judge
The input folder of the simulated data is passed in the environment variable AIP_SIM.
"""
import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("NUMBA_NUM_THREADS", "12")
from core import *
import pickle, time
from concurrent.futures import ProcessPoolExecutor
import boot, erosion, fine, splice, trend, viirs

CAND = ["DEA", "fusion", "VIIRS"]


class Run:
    def __init__(s, cfg_path):
        s.cfg_path = cfg_path
        s.cfg = load_config(cfg_path)
        s.p, s.per = s.cfg["params"], s.cfg["periods"]
        s.out = out_dir()
        s.tab = s.out / "tables"
        s.guard = Guard(s.cfg, cfg_path, s.out)
        s.cells = Cells(s.cfg)
        s.f = FORMULAS[s.p["main_formula"]]
        s.use = np.ones(s.cells.n, bool) if s.guard.is_open() else ~s.cells.held
        s.end = s.per["test"][1] if s.guard.is_open() else s.per["select"][1]
        s.phase = s.out / "checkpoints" / ("open" if s.guard.is_open() else "dev")

    def cube(s, name, bands=None):
        """Raster stack with a checkpoint, so later stages do not read the rasters again."""
        q = s.phase / "cubes" / f"{name}.npz"
        if not q.exists():
            ms, a = cube(s.cfg, s.guard, s.cells, name, bands)
            keep = [i for i, m in enumerate(ms) if s.guard.allowed(m)]
            savez(q, months=np.array(ms)[keep], a=a[keep])
        z = np.load(q)
        return list(z["months"]), z["a"]

    def reference(s):
        """C6 to 2021-12 and C6.1 from 2022-01, plus the version in which C6 is shifted to C6.1 (version background)."""
        m6, a6 = s.cube("V310_C6")
        m61, a61 = s.cube("V310_C61")
        ms = months(m6[0], s.end)
        i6, i61 = {m: i for i, m in enumerate(m6)}, {m: i for i, m in enumerate(m61)}
        cut = s.per["overlap"][0]
        ref = np.stack([a6[i6[m]] if m < cut else a61[i61[m]] for m in ms])
        ov = months(*s.per["overlap"])
        o6, o61 = a6[[i6[m] for m in ov]], a61[[i61[m] for m in ov]]
        shift = np.zeros((7, 4))
        se = season_of(ov)
        for c in range(1, 7):
            for k in range(4):
                shift[c, k] = np.nanmean((o61 - o6)[se == k][:, (s.cells.lu == c) & s.use & ~s.cells.held])
        adj = ref.copy()
        for i, m in enumerate(ms):
            if m < cut:
                adj[i] = np.clip(ref[i] + shift[s.cells.lu, season_of([m])[0]], 0, 100)
        return ms, ref, adj, ov, o6, o61

    def climatology(s, ms, x):
        a, b = s.per["climatology"]
        k = [i for i, m in enumerate(ms) if a <= m <= b]
        mon = month_of(np.array(ms)[k])
        with np.errstate(invalid="ignore"):
            return np.stack([np.nanmean(x[k][mon == j + 1], 0) for j in range(12)])

    def r_clim(s):
        """12 x cells, from one 12-band file or from twelve files with {m} in the path."""
        q = s.cfg["inputs"]["R_clim"]
        if "{m}" in q["path"]:
            return np.stack([sample_at(path_of(q, f"2001-{m:02d}"), *s.cells.xy(), s.cells.crs) for m in range(1, 13)])
        return sample_at(path_of(q), *s.cells.xy(), s.cells.crs, list(range(1, 13)))


def st_cubes(r):
    """Read the rasters that several stages share once, before those stages start side by side."""
    r.reference()
    r.cube("VIIRS", r.cfg["inputs"]["VIIRS"]["bands"])


# ------------------------------------------------------------------ protocol 4.2
def st_formula(r):
    ms, ref, _, ov, o6, o61 = r.reference()
    w = r.cells.area
    use = r.use
    xy, rc = r.cells.xy(), r.r_clim()
    pos = {m: i for i, m in enumerate(ms)}
    y0, y1 = r.cfg["inputs"]["SEED_annual_C"]["years"]
    fallback = []

    def annual(g, share):
        out = {}
        for f, fn in FORMULAS.items():
            c = fn(g)
            out[f, "annual_mean_cover"] = fn(g.mean(0))
            out[f, "mean_monthly_C"] = c.mean(0)
            out[f, "R_weighted_monthly_C"] = (c * share).sum(0)
        return out
    recs = []
    for y in range(y0, y1 + 1):
        g = ref[[pos[f"{y}-{m:02d}"] for m in range(1, 13)]]
        R = np.empty_like(rc)
        for m in range(12):
            p = path_of(r.cfg["inputs"]["R_month"], f"{y}-{m + 1:02d}")
            if p.exists():
                R[m] = sample_at(p, *xy, r.cells.crs)
            else:
                R[m] = rc[m]
                fallback.append(f"{y}-{m + 1:02d}")
        seed = sample_at(Path(r.cfg["inputs"]["SEED_annual_C"]["path"].format(y=y)), *xy, r.cells.crs)
        for (f, a), c in annual(g, R / R.sum(0)).items():
            ok = use & np.isfinite(c) & np.isfinite(seed) & (seed > 0)
            rel = c[ok] / seed[ok] - 1
            rk = lambda v: np.argsort(np.argsort(v))
            recs.append(dict(year=y, formula=f, algorithm=a, n=int(ok.sum()), state_rel_diff=wmean(c[ok], w[ok]) / wmean(seed[ok], w[ok]) - 1,
                             rmse_lnC=np.sqrt(wmean(np.log(c[ok] / seed[ok]) ** 2, w[ok])), spearman=np.corrcoef(rk(c[ok]), rk(seed[ok]))[0, 1],
                             **{f"within_{k}pct": np.average(np.abs(rel) <= k / 100, weights=w[ok]) for k in (10,)}))
    v = np.abs(yang(o61[:12]).mean(0) / yang(o6[:12]).mean(0) - 1)[use]
    ver = float(np.nanpercentile(v, 95))
    a, b = r.per["formula_select"]
    score = {}
    for q in recs:
        if a <= q["year"] <= b:
            score.setdefault((q["formula"], q["algorithm"]), []).append(q["rmse_lnC"] ** 2)
    score = {k: float(np.sqrt(np.mean(x))) for k, x in score.items()}
    best = min(score, key=score.get)
    a, b = r.per["formula_confirm"]
    c = [q for q in recs if (q["formula"], q["algorithm"]) == best and a <= q["year"] <= b]
    chk = dict(state_rel_diff_max=max(abs(q["state_rel_diff"]) for q in c), within_10pct_min=min(q["within_10pct"] for q in c), spearman_min=min(q["spearman"] for q in c))
    ok = chk["state_rel_diff_max"] <= .05 and chk["within_10pct_min"] >= .9 and chk["spearman_min"] >= .95
    table(r.tab / "formula_years.csv", recs)
    save(r.out / "formula.json", dict(chosen=best, scores={" | ".join(k): x for k, x in sorted(score.items(), key=lambda t: t[1])}, confirm=chk, reproduced=ok, version_rel_diff_p95=ver,
                                      pixel_limit="10 % used; the version difference is reported beside it", R_from_climatology=fallback))
    log("formula", best, "reproduced", ok)


# ------------------------------------------------------------------ protocol 5.1
def st_thresholds(r):
    """Reads V310 and field plots only. No candidate product is opened here."""
    if r.guard.fr.exists():
        raise PermissionError("thresholds are frozen")
    c, p = r.cells, r.p
    ms, ref, adj, ov, o6, o61 = r.reference()
    use = ~c.held
    u, pos = unit_index(c, use, p["min_cells"])
    pos[~use] = -1
    n, lu = len(u), u % 10
    w = c.area
    ua = np.bincount(pos[pos >= 0], w[pos >= 0], n)
    d = by_unit(o61 - o6, w, pos, n)
    V = float(np.nanpercentile(np.abs(d), 95))
    # Field plots: site bootstrap of the mean bias
    pr = rows(r.cfg["inputs"]["plots"]["path"])
    m6, a6 = r.cube("V310_C6")
    mi = {m: i for i, m in enumerate(m6)}
    e, site = [], []
    for q in pr:
        k = c.index[int(q["row"]), int(q["col"])]
        if q["month"] in mi and k >= 0 and use[k] and np.isfinite(a6[mi[q["month"]], k]):
            e.append(a6[mi[q["month"]], k] - float(q["total_cover"]))
            site.append(q["site"])
    e, (us, si) = np.array(e), np.unique(site, return_inverse=True)
    k = boot.counts(us.size, p["reps"], np.random.default_rng(r.cfg["seeds"][0]))
    lo, hi, _ = boot.interval(k @ np.bincount(si, e) / (k @ np.bincount(si)), .95)
    S = float(hi - lo) / 2
    T = max(V, S)
    pix = dict(plot_rmse=float(np.sqrt(np.mean(e ** 2))), version_rmse=float(np.sqrt(np.nanmean((o61 - o6)[:, use] ** 2))))
    by_lu = lambda x: {int(k): float(wmean(x[lu == k], ua[lu == k])) for k in np.unique(lu)}
    # C, per unit over the 12 months of 2022
    f, g6, g61 = r.f, erosion.fill_gaps(o6)[:12], erosion.fill_gaps(o61)[:12]
    mc = lambda g: np.nanmean(by_unit(f(g), w, pos, n), 0)
    c0 = mc(g6)
    alt = dict(version=mc(g61), plus_T=mc(np.clip(g6 + T, 0, 100)), minus_T=mc(np.clip(g6 - T, 0, 100)))
    worst = lambda fn: np.max([np.abs(fn(x)) for x in alt.values()], axis=0)
    # Erosion with fixed R, K, LS
    fac, rc = erosion.Factors(r.cfg, c), r.r_clim()
    ero = lambda g: fac.annual(f(g), rc)
    a0 = ero(np.where(use, g6, np.nan))
    sub = pos[fac.cell]
    tot, unit = {}, {}
    for k, g in dict(version=g61, plus_T=np.clip(g6 + T, 0, 100), minus_T=np.clip(g6 - T, 0, 100)).items():
        a1 = ero(np.where(use, g, np.nan))
        for lim, hot, tag in ((p["exceed"], p["hot"], "main"), (p["exceed_sensitivity"], p["hot"], "limit_sensitivity")):
            tot[k, tag] = erosion.summarise(erosion.compare(a0, a1, fac.area, lim, hot))
            unit[k, tag] = erosion.summarise({x: y[:, None] for x, y in erosion.compare(a0, a1, fac.area, lim, hot, sub, n).items()})
    lim = {}
    for tag in ("main", "limit_sensitivity"):
        lim[tag] = dict(state={m: max(abs(tot[k, tag][m]) for k in alt) for m in ("erosion_change_pct", "exceed_change_pct", "cross_pct")},
                        dice=min(tot[k, tag]["dice"] for k in alt),
                        unit={m: by_lu(np.max([np.abs(unit[k, tag][m]) for k in alt], axis=0)) for m in ("erosion_change_pct", "exceed_change_pct", "cross_pct")})
    # Trend: the reference is continued with its climatology after the development period, so no test month is needed
    last = r.per["test"][1]
    full = months(ms[0], last)
    U0, U1 = by_unit(ref, w, pos, n), by_unit(adj, w, pos, n)
    clim = r.climatology(ms, U0)
    ext = lambda x: np.vstack([x, clim[month_of(full[len(ms):]) - 1]])
    slope, back = {}, {}
    for end, X0, X1 in ((r.per["select"][1], U0, U1), (last, ext(U0), ext(U1))):
        t = trend.false_trend(X0, X1, p["alpha"])
        back[end] = 100 * float(ua[t["false"]].sum() / ua.sum())
        for s, sw in r.cfg["switches"].items():
            i = full.index(sw)
            if i >= len(X0):
                continue
            z = [np.abs(t["slope_new"] - t["slope_ref"])]
            for sign in (1, -1):
                Y = X0.copy()
                Y[i:] += sign * T
                z.append(np.abs(trend.smk(Y)[3] - t["slope_ref"]))
            slope[f"{s}|{end}"] = by_lu(np.max(z, axis=0))
    save(r.guard.th, dict(label=r.cfg["label"], utc=now(), V=V, S=S, T=T, plots=dict(n=e.size, sites=us.size, mean_bias=float(e.mean())), pixel_rmse_limit=max(pix.values()), pixel_rmse=pix,
                          C_abs=by_lu(worst(lambda x: x - c0)), C_rel_pct=by_lu(worst(lambda x: 100 * (x / c0 - 1))), erosion=lim,
                          version_erosion={f"{a}|{b}": v for (a, b), v in tot.items()}, slope=slope, version_false_trend_pct=back, signal_flag=2.0,
                          rule="area-weighted means over the non-held-out units of a land-use class; held-out units use the limit of their class"))
    log("thresholds V %.2f S %.2f T %.2f" % (V, S, T))


# ------------------------------------------------------------------ 30 m step
def st_fine(r):
    ph, n = fine.run(r.cfg, r.cfg_path, r.guard, ["DEA", "fusion"], r.out / "checkpoints/fine", r.p["workers"])
    log("fine: new product-months", n)
    if r.guard.is_open():
        return
    # Noise of single DEA dates on fit cells
    q, c = r.cfg["inputs"]["noise_pairs"], r.cells
    a, b, s = [], [], []
    for m in q["month_list"]:
        if not r.per["fit_30m"][0] <= m <= r.per["fit_30m"][1]:
            raise ValueError("noise months must lie in the fit period")
        with rio.open(path_of(q, m, "path30")) as d:
            nr, nc = fine.nodes(d.transform, d.crs, c, 0, 0, d.height, d.width)
            idx = np.empty(d.shape, "int32")
            fine.assign(nr, nc, d.height, d.width, np.where(c.index >= 0, np.where(np.append(c.fit, False)[c.index], c.index, -1), -1).astype("int32"), idx)
            v = percent(d.read(), q)[:, idx >= 0]
        a.append(v[0]), b.append(v[1]), s.append(np.full(v.shape[1], season_of([m])[0]))
    a, b, s = map(np.concatenate, (a, b, s))
    save(r.out / "noise.json", dict(unit="variance of one date, percent^2", season_x_cover_bin=[fine.pair_noise(a[s == k], b[s == k]) for k in range(4)], pairs=int((np.isfinite(a) & np.isfinite(b)).sum())))


def noise_cube(r, g, ms, factor=1.):
    """Noise variance of the composite: single-date variance by season and cover, times the medoid factor of each cell."""
    t = np.array(read(r.out / "noise.json")["season_x_cover_bin"], "float64")
    t = np.where(np.isfinite(t), t, np.nanmean(t, axis=0))
    return np.where(np.isfinite(g), t[season_of(ms)[:, None], np.digitize(np.nan_to_num(g), BINS)] * factor, np.nan)


# ------------------------------------------------------------------ protocol 4.4
def pick(ms, a, b):
    return [i for i, m in enumerate(ms) if a <= m <= b]


def st_viirs(r):
    c, seeds = r.cells, r.cfg["seeds"]
    ms, ref, *_ = r.reference()
    vm, X = r.cube("VIIRS", r.cfg["inputs"]["VIIRS"]["bands"])
    y = ref[[ms.index(m) for m in vm]]
    fit, sel = pick(vm, *r.per["fit_viirs"]), pick(vm, *r.per["select"])
    n = r.p["samples_per_month"]
    fm = [vm[i] for i in fit]
    use = c.sel & ~c.held
    recs, keep = [], {}
    # S1-S3 use only data before the switch. Five seeds and three switches are independent fits: 8 processes x 4 threads.
    early = {}
    for s, sw in r.cfg["switches"].items():
        if s != "S4":
            k = pick(vm, r.per["fit_viirs"][0], min(months("2001-01", sw)[-2], r.per["fit_viirs"][1]))
            early[s] = k, [vm[i] for i in k]
    jobs = [viirs.draw(X[fit], y[fit], fm, c.basin, c.fit, n, sd) for sd in seeds]
    jobs += [viirs.draw(X[k], y[k], km, c.basin, c.fit, n, seeds[0]) for k, km in early.values()]
    with ProcessPoolExecutor(8) as ex:
        fits = dict(zip([*seeds, *early], ex.map(viirs.fit_all, jobs)))
    for sd in seeds:
        mod, cv, par = fits[sd]
        ok = np.isfinite(y[sel]) & use
        for k in viirs.ORDER:
            d = (mod[k](X[sel]) - y[sel])[ok]
            recs.append(dict(seed=sd, structure=k, cv_rmse=cv[k], select_rmse=np.sqrt(np.nanmean(d ** 2)), select_bias=np.nanmean(d), setting=json.dumps(par[k])))
        keep[sd] = mod, par
    e = {k: next(q["select_rmse"] for q in recs if q["seed"] == seeds[0] and q["structure"] == k) for k in viirs.ORDER}
    kind = viirs.simplest(e)
    stable = {sd: viirs.simplest({q["structure"]: q["select_rmse"] for q in recs if q["seed"] == sd}) for sd in seeds}
    main = {sd: keep[sd][0][kind] for sd in seeds}
    par = keep[seeds[0]][1][kind]
    oof = viirs.out_of_year(X[fit], y[fit], fm, c.basin, c.fit, n, seeds[0], kind, par)
    pred = main[seeds[0]](X)
    savez(r.phase / "viirs_S4.npz", months=np.array(vm), cover=pred, fit_months=np.array(fm), oof=oof)
    choice = dict(S4=kind)
    for s, (k, km) in early.items():
        mod, cv, pr = fits[s]
        q = viirs.simplest(cv)
        savez(r.phase / f"viirs_{s}.npz", months=np.array(vm), cover=mod[q](X), fit_months=np.array(km), oof=viirs.out_of_year(X[k], y[k], km, c.basin, c.fit, n, seeds[0], q, pr[q]))
        choice[s] = q
        main[s] = mod[q]
    # Band sensitivity on one common sample: M5, M7, M10 against the same plus M11
    bm, B = r.cube("VIIRS_1km", r.cfg["inputs"]["VIIRS_1km"]["bands"])
    yb = ref[[ms.index(m) for m in bm]]
    f, q = pick(bm, *r.per["fit_viirs"]), pick(bm, *r.per["select"])
    t, i = viirs.sample(B[f], yb[f], c.basin, c.fit, n, seeds[0])
    band = {}
    for tag, bb in (("M5_M7_M10", [0, 1, 2]), ("plus_M11", [0, 1, 2, 3])):
        m = viirs.Model("ridgeX", dict(alpha=1e-4), seeds[0]).fit(B[f][t, i][:, bb], yb[f][t, i].astype("float64"))
        v = np.isfinite(B[q]).all(-1) & np.isfinite(yb[q]) & use
        band[tag] = viirs.rmse(m(B[q][..., bb])[v], yb[q][v])
    table(r.tab / "viirs_models.csv", recs)
    with open(r.out / "viirs_models.pkl", "wb") as fh:
        pickle.dump({str(k): v for k, v in main.items()}, fh)
    save(r.out / "viirs.json", dict(chosen=choice, chosen_by_seed=stable, select_rmse=e, seed_range=[min(q["select_rmse"] for q in recs if q["structure"] == kind), max(q["select_rmse"] for q in recs if q["structure"] == kind)],
                                    setting=par, band_sensitivity_rmse=band))
    log("viirs", choice, "stable over seeds", set(stable.values()))


def st_viirs_open(r):
    """Apply the frozen models to every month after the opening. Nothing is fitted here."""
    vm, X = r.cube("VIIRS", r.cfg["inputs"]["VIIRS"]["bands"])
    with open(r.out / "viirs_models.pkl", "rb") as fh:
        mod = pickle.load(fh)
    dev = r.out / "checkpoints/dev"
    for s in r.cfg["switches"]:
        z = np.load(dev / f"viirs_{s}.npz")
        savez(r.phase / f"viirs_{s}.npz", months=np.array(vm), cover=mod[str(r.cfg["seeds"][0]) if s == "S4" else s](X), fit_months=z["fit_months"], oof=z["oof"])
    jm, J = r.cube("VIIRS_J2", r.cfg["inputs"]["VIIRS_J2"]["bands"])
    k = [i for i, m in enumerate(jm) if m >= r.per["test"][0]]
    m0 = mod[str(r.cfg["seeds"][0])]
    d = m0(J[k]) - m0(X[[vm.index(jm[i]) for i in k]])
    u, pos = unit_index(r.cells, np.ones(r.cells.n, bool), r.p["min_cells"])
    b = np.nanmean(by_unit(d, r.cells.area, pos, len(u)), 0)
    T = read(r.guard.th)["T"]
    save(r.out / "noaa21.json", dict(units=len(u), max_abs_unit_diff=np.abs(b).max(), T=T, all_within_T=bool((np.abs(b) <= T).all())))
    log("noaa21 max unit difference %.3f" % np.abs(b).max())


# ------------------------------------------------------------------ protocol 4.5
def candidate(r, name, s="S4", min_frac=None):
    """Months, 500 m cover, and for VIIRS the leave-one-year-out cover used to fit corrections."""
    if name == "VIIRS":
        z = np.load(r.phase / f"viirs_{s}.npz")
        return list(z["months"]), z["cover"], (list(z["fit_months"]), z["oof"])
    ms = [m for m in months(*r.cfg["inputs"][name]["months"]) if r.guard.allowed(m)]
    g, *_ = fine.load(r.out / "checkpoints/fine" / r.phase.name, name, ms, r.cells, min_frac or r.p["min_frac"])
    return ms, g, (ms, g)


def splice_all(r, params=None):
    """Every candidate x switch x method. Parameters are fitted when params is None, otherwise the frozen ones are used."""
    c, p, th = r.cells, r.p, read(r.guard.th)
    ms, ref, adj, *_ = r.reference()
    u, pos = unit_index(c, r.use, p["min_cells"])
    pos[~r.use] = -1
    n = len(u)
    w = c.area
    ua = np.bincount(pos[pos >= 0], w[pos >= 0], n)
    U0, UA = by_unit(ref, w, pos, n), by_unit(adj, w, pos, n)
    hu = np.bincount(pos[pos >= 0], c.held[pos >= 0], n) > 0
    clim = r.climatology(ms, U0)
    back = trend.false_trend(U0, UA, p["alpha"])
    back_pct = 100 * ua[back["false"]].sum() / ua.sum()
    fitted, sums, recs, series, base = {}, [], [], {}, {}
    for name in CAND:
        for s, sw in r.cfg["switches"].items():
            if sw > r.end:
                continue
            cm, g, (fm, gf) = candidate(r, name, s)
            if params is None:
                per = r.per["fit_viirs" if name == "VIIRS" else "fit_30m"]
                hi = min(months("2001-01", sw)[-2], per[1])
                k = [i for i, m in enumerate(fm) if per[0] <= m <= hi]
                fitted[name, s] = splice.fit(gf[k], ref[[ms.index(fm[i]) for i in k]], [fm[i] for i in k], c.lu, c.fit, min(500, 5 * c.fit.sum()))
            par = fitted[name, s] if params is None else params[name, s]
            for meth in splice.METHODS:
                i, j0 = ms.index(sw), cm.index(sw)       # earlier months equal the reference
                R0 = ref[i:]
                new = splice.join(R0, splice.apply(g[j0:], cm[j0:], c.lu, par, meth), ms[i:], sw, cm[j0:])
                # Both series use the cells that are valid in both, so gaps of one product cannot look like a change
                U1 = np.vstack([U0[:i], by_unit(np.where(np.isfinite(R0), new, np.nan), w, pos, n)])
                Ur = np.vstack([U0[:i], by_unit(np.where(np.isfinite(new), R0, np.nan), w, pos, n)])
                t = trend.false_trend(Ur, U1, p["alpha"])
                j = splice.jump(Ur, U1, ms, sw)
                ok_j, ok_f = np.abs(j) <= th["T"], ~t["false"]
                lim = np.array([th["slope"][f"{s}|{r.end}"].get(str(k), np.nan) for k in u % 10])
                sl = t["slope_new"] - t["slope_ref"]
                ok_r, da, dt = np.ones(n, bool), np.full(n, np.nan), np.full(n, np.nan)
                if s == "S1":
                    a0, a1, t0, t1 = splice.recovery(splice.anomaly(Ur, ms, clim), splice.anomaly(U1, ms, clim), ms, sw)
                    da, dt = a1 - a0, t1 - t0
                    never = np.isfinite(t0) != np.isfinite(t1)
                    ok_r = (np.abs(da) <= th["T"]) & ~never & ~(np.abs(dt) > 2)
                good = ok_j & ok_f & ok_r
                share = lambda b: 100 * ua[b].sum() / ua.sum()
                limit = max(5., back_pct)
                q = dict(candidate=name, switch=s, method=meth, end=r.end, units=n, jump_mean=wmean(j, ua), jump_max_abs=np.nanmax(np.abs(j)), jump_ok_pct=share(ok_j), false_trend_pct=share(t["false"]),
                         flips=int(t["flip"].sum()), version_background_pct=back_pct, slope_diff_mean=wmean(sl, ua), slope_ok_pct=share(np.abs(sl) <= lim), recovery_ok_pct=share(ok_r) if s == "S1" else np.nan,
                         all_ok_pct=share(good), usable=bool(share(good) >= 90 and share(t["false"]) <= limit and not t["flip"].any()))
                sums.append(q)
                recs += [dict(candidate=name, switch=s, method=meth, unit=int(u[i]), held_out=bool(hu[i]), area_km2=ua[i], jump=j[i], false_trend=bool(t["false"][i]), slope_ref=t["slope_ref"][i], slope_new=t["slope_new"][i],
                              recovery_amp_diff=da[i], recovery_time_diff=dt[i], ok=bool(good[i])) for i in range(n)]
                series[name, s, meth], base[name, s, meth] = U1, Ur
    return dict(sums=sums, recs=recs, fitted=fitted, series=series, base=base, U0=U0, ms=ms, units=u, area=ua, back=back, back_pct=back_pct, pos=pos)


def st_splice(r):
    q = splice_all(r)
    choice = {}
    for name in CAND:
        ok = [m for m in splice.METHODS if all(x["usable"] for x in q["sums"] if x["candidate"] == name and x["method"] == m)]
        choice[name] = ok[0] if ok else None
    # S4 has the same fit months as S3 for the 30 m candidates; it is fitted now and frozen, but not evaluated.
    c = r.cells
    ms, ref, adj, *_ = r.reference()
    alt = {}
    for name in CAND:
        fm, gf = candidate(r, name, "S4")[2]
        per = r.per["fit_viirs" if name == "VIIRS" else "fit_30m"]
        k = [i for i, m in enumerate(fm) if per[0] <= m <= per[1]]
        q["fitted"][name, "S4"] = splice.fit(gf[k], ref[[ms.index(fm[i]) for i in k]], [fm[i] for i in k], c.lu, c.fit)
        alt[name] = splice.fit(gf[k], adj[[ms.index(fm[i]) for i in k]], [fm[i] for i in k], c.lu, c.fit)      # C6 shifted to C6.1
    with open(r.out / "splice_parameters.pkl", "wb") as f:
        pickle.dump(q["fitted"], f)
    with open(r.out / "splice_parameters_c61.pkl", "wb") as f:
        pickle.dump(alt, f)
    table(r.tab / "splice_dev.csv", q["sums"])
    table(r.tab / "splice_dev_units.csv", q["recs"])
    save(r.out / "splice_choice.json", dict(chosen=choice, rule="simplest method usable at S1, S2 and S3; null means none, i.e. recommend a full recalculation of the history"))
    log("splice choice", choice)


def st_splice_open(r):
    with open(r.out / "splice_parameters.pkl", "rb") as f:
        q = splice_all(r, pickle.load(f))
    p, ms, ua = r.p, q["ms"], q["area"]
    basin = q["units"] // 10
    ub, bi = np.unique(basin, return_inverse=True)
    res = []
    for name in CAND:
        for s, sw in r.cfg["switches"].items():
            i, U0 = ms.index(sw), q["base"][name, s, "direct"]
            d, se = (q["series"][name, s, "direct"] - U0)[i:], season_of(ms[i:])
            blk = boot.blocks3(ms[i:])
            full = [b for b in np.unique(blk) if (blk == b).sum() == 3]
            of = {k: [b for b in full if se[blk == b][0] == k] for k in range(4)}
            rng = np.random.default_rng(r.cfg["seeds"][0])
            R = p["reps"]
            s0, _, p0, _ = trend.smk(U0, False)
            s0, sig0 = np.sign(s0), p0 < p["alpha"]
            hit = np.empty((R, U0.shape[1]), bool)
            for a in range(0, R, 100):
                m = min(100, R - a)
                D = np.repeat(d[:, None], m, 1)
                for k in range(m):
                    for b in full:
                        D[blk == b, k] = d[blk == rng.choice(of[se[blk == b][0]])]
                X = np.repeat(U0[:, None], m, 1)
                X[i:] += D
                S1, _, p1, _ = trend.smk(X.reshape(len(ms), -1), False)
                g1, S1 = (p1 < p["alpha"]).reshape(m, -1), np.sign(S1).reshape(m, -1)
                hit[a:a + m] = (~sig0 & g1) | (sig0 & g1 & (S1 != s0))
            k = boot.counts(ub.size, R, rng)[:, bi] * ua
            lo, hi, _ = boot.interval(100 * (k * hit).sum(1) / k.sum(1), p["level"])
            x = next(x for x in q["sums"] if (x["candidate"], x["switch"], x["method"]) == (name, s, "direct"))
            res.append(dict(candidate=name, switch=s, false_trend_pct=x["false_trend_pct"], lo=lo, hi=hi, version_background_pct=q["back_pct"], above_background=bool(lo > q["back_pct"])))
    table(r.tab / "splice_test.csv", q["sums"])
    table(r.tab / "splice_test_units.csv", q["recs"])
    save(r.out / "splice_test.json", dict(direct=res))
    savez(r.phase / "series.npz", months=np.array(ms), ref=q["U0"], units=q["units"], area=ua, **{"|".join(k): v for k, v in q["series"].items()})
    log("splice test done")


# ------------------------------------------------------------------ protocol 4.3, 5.2, 7
def st_evaluate(r):
    c, p, th = r.cells, r.p, read(r.guard.th)
    ms, ref, adj, ov, o6, o61 = r.reference()
    w, f = c.area, r.f
    test = months(*r.per["test"])
    y = ref[[ms.index(m) for m in test]]
    clim = r.climatology(ms, ref)[month_of(test) - 1]
    blk, se = boot.blocks3(test), season_of(test)
    lu = np.where(c.lu <= 5, c.lu - 1, -1)
    lohi = lambda v: dict(zip(("lo", "hi", "dropped"), boot.interval(v, p["level"])))
    # Version difference of the H1 statistics
    dv, sv = o61 - o6, season_of(ov)
    rng_of = lambda v: np.ptp(np.array(v))
    vs = dict(season=rng_of([wmean(dv[sv == k], np.broadcast_to(w, dv[sv == k].shape)) for k in range(4)]),
              landuse=rng_of([wmean(dv[:, lu == k], np.broadcast_to(w[lu == k], dv[:, lu == k].shape)) for k in range(5) if (lu == k).any()]))
    u, pos = unit_index(c, np.ones(c.n, bool), p["min_cells"])
    res, groups, urec = {}, [], []
    for name in CAND:
        cm, g, _ = candidate(r, name)
        i = [cm.index(m) for m in test]
        g = g[i]
        d = g - y
        C0, C1 = f(y), f(g)
        q = res[name] = {}
        sets = dict(primary=c.held, other_basins=~c.held, state=np.ones(c.n, bool))
        cov = np.isfinite(g).mean(1)
        q["coverage"] = dict(median=np.median(cov), minimum=cov.min(), V310_median=np.median(np.isfinite(y).mean(1)), ok=bool(np.median(cov) >= .95 and cov.min() >= .8))
        for tag, z in sets.items():
            a, b, W = d[:, z], np.where(np.isfinite(d), 0, np.nan)[:, z], np.broadcast_to(w[z], (len(test), z.sum()))
            zero = np.zeros(a.shape, int)
            e2 = [boot.sums(x[:, z], w[z], c.basin[z], blk, zero, 1) for x in (d ** 2, (clim - y) ** 2 + np.where(np.isfinite(d), 0, np.nan))]
            s1, r1 = boot.replicate(*e2[0], p["reps"], r.cfg["seeds"][0])
            s2, r2 = boot.replicate(*e2[1], p["reps"], r.cfg["seeds"][0])
            m, rep = boot.replicate(*boot.sums(a, w[z], c.basin[z], blk, zero, 1), p["reps"], r.cfg["seeds"][0])
            q[tag] = dict(bias=m[0], bias_ci=lohi(rep[:, 0]), rmse=np.sqrt(s1[0]), rmse_ok=bool(np.sqrt(s1[0]) <= th["pixel_rmse_limit"]), skill=1 - s1[0] / s2[0], skill_ci=lohi(1 - r1[:, 0] / r2[:, 0]))
        # H1 on the primary test
        z = c.held
        cb = np.digitize((np.nan_to_num(g) + np.nan_to_num(y)) / 2, BINS)
        cc = np.digitize(np.nan_to_num(clim), BINS)
        G = {"season": np.repeat(se[:, None], c.n, 1), "landuse": np.repeat(lu[None], len(test), 0), "cover": cb, "cover_by_climatology": cc}
        h = q["H1"] = {}
        for k, gr in G.items():
            ng = 4 if k == "season" else 5
            m, rep = boot.replicate(*boot.sums(d[:, z], w[z], c.basin[z], blk, gr[:, z], ng), p["reps"], r.cfg["seeds"][0])
            mc, _ = boot.replicate(*boot.sums((C1 - C0)[:, z], w[z], c.basin[z], blk, gr[:, z], ng), 1, 0)
            m0, _ = boot.replicate(*boot.sums(np.where(np.isfinite(C1), C0, np.nan)[:, z], w[z], c.basin[z], blk, gr[:, z], ng), 1, 0)
            lo, hi, dr = boot.interval(rep, p["level"])
            groups += [dict(candidate=name, grouping=k, group=j, bias=m[j], lo=lo[j], hi=hi[j], dropped=dr[j], C_diff=mc[j], C_rel_pct=100 * mc[j] / m0[j]) for j in range(ng) if np.isfinite(m[j])]
            if k in ("season", "landuse"):
                has = np.isfinite(m)
                full = np.isfinite(rep[:, has]).all(1)
                h[k] = dict(range=np.ptp(m[has]), **lohi(np.where(full, np.ptp(np.where(full[:, None], rep[:, has], 0), axis=1), np.nan)), version=vs[k])
        for k, gr in (("low_minus_other", cb), ("low_minus_other_climatology", cc)):
            g4 = np.maximum(gr - 1, 0)      # <50, 50-70, 70-90, >=90
            m, rep = boot.replicate(*boot.sums(d[:, z], w[z], c.basin[z], blk, g4[:, z], 4), p["reps"], r.cfg["seeds"][0])
            has = np.isfinite(m[1:])
            st = lambda v: np.abs(v[..., 0]) - np.where(np.isfinite(v[..., 1:][..., has]), np.abs(v[..., 1:][..., has]), np.nan).max(-1)
            h[k] = dict(value=st(m), **lohi(st(rep)))
        # Units: bias of cover and C, for the decision
        U, Uc, U0 = (by_unit(x, w, pos, len(u)) for x in (d, C1 - C0, np.where(np.isfinite(C1), C0, np.nan)))
        ub, uc = np.nanmean(U, 0), 100 * np.nanmean(Uc, 0) / np.nanmean(U0, 0)
        for j, k in enumerate(u):
            urec.append(dict(candidate=name, unit=int(k), basin=c.names[int(k) // 10], landuse=LU_NAMES[int(k) % 10], held_out=bool(c.held[pos == j][0]), area_km2=w[pos == j].sum(), bias=ub[j], C_rel_pct=uc[j],
                             bias_ok=bool(abs(ub[j]) <= th["T"]), C_ok=bool(abs(uc[j]) <= th["C_rel_pct"][str(k % 10)]), trend_flag=bool(abs(ub[j]) > th["signal_flag"])))
        if name == "VIIRS":
            continue
        # Decomposition and the ladder of scales, whole test period and state
        G30, var, fac, C30 = fine.load(r.out / "checkpoints/fine/open", name, test, c, p["min_frac"])
        jia, yi = f(G30), C30[p["main_formula"]]
        nv, nv1 = noise_cube(r, G30, test, fac), noise_cube(r, G30, test)
        src, resn, tot = jia - C0, yi[0] - jia, yi[0] - C0
        W = np.broadcast_to(w, jia.shape)
        ok = np.isfinite(tot)
        mean = lambda v: wmean(np.where(ok, v, np.nan), W)
        q["decomposition"] = dict(closure_max=np.nanmax(np.abs(src + resn - tot)), C_ref=mean(C0), source=mean(src), resolution=mean(resn), total=mean(tot),
                                  jia=mean(jia), mean_noise_factor=mean(fac), resolution_noise_removed={**{k: mean(fine.remove_noise(jia, yi[0], var, nv, k)) for k in ("share", "lognormal")},
                                                            **{k + "_single_date": mean(fine.remove_noise(jia, yi[0], var, nv1, k)) for k in ("share", "lognormal")}},
                                  ladder={str(s): mean(x) for s, x in zip([30, 90, 240, 500], [*yi, jia])})
        q["min_frac"] = {str(k): (lambda e: dict(bias=wmean(e, W), valid=float(np.isfinite(e).mean())))(candidate(r, name, min_frac=k)[1][i] - y) for k in (*p["min_frac_sensitivity"], p["min_frac"])}
    table(r.tab / "groups_test.csv", groups)
    table(r.tab / "units_test.csv", urec)
    save(r.out / "agreement.json", dict(version_statistics=vs, candidates=res))
    log("agreement done")


# ------------------------------------------------------------------ protocol 4.6
def st_erosion(r):
    c, p, th = r.cells, r.p, read(r.guard.th)
    ms, ref, *_ , ov, o6, o61 = r.reference()
    fac, rc = erosion.Factors(r.cfg, c), r.r_clim()
    test = months(*r.per["test"])
    ctx = [m for m in ms if m >= "2023-10"]
    series = dict(V310=erosion.fill_gaps(ref[[ms.index(m) for m in ctx]]))
    C = dict(V310=r.f(series["V310"]))
    for name in CAND:
        cm, g, _ = candidate(r, name)
        k = [cm.index(m) for m in ctx]
        series[name] = erosion.fill_gaps(g[k])
        C[name] = r.f(series[name])
        if name != "VIIRS":
            G, var, fcs, C30 = fine.load(r.out / "checkpoints/fine/open", name, ctx, c, p["min_frac"])
            jia, yi = r.f(G), C30[p["main_formula"]][0]
            C[name + "|30m"] = erosion.fill_gaps(yi)
            C[name + "|30m_noise_removed"] = erosion.fill_gaps(jia + fine.remove_noise(jia, yi, var, noise_cube(r, G, ctx, fcs), p["noise_method"]))
    y1, y2 = [f"2024-{m:02d}" for m in range(1, 13)], [f"2025-{m:02d}" for m in range(1, 13)]
    windows = {"2024": y1, "2025": y2, "last12": test[-12:]}
    ann, dropped = {}, {}
    u, pos = unit_index(c, np.ones(c.n, bool), p["min_cells"])
    for t, mm in windows.items():
        k = [ctx.index(m) for m in mm]
        bad = np.any([~np.isfinite(v[k]).all(0) for v in C.values()], axis=0)     # leaves every product, so areas stay comparable
        dropped[t] = 100 * c.area[bad].sum() / c.area.sum()
        R = rc[month_of(mm) - 1]
        for n, v in C.items():
            ann[n, t] = fac.annual(np.where(bad, np.nan, v[k]), R)
    for n in C:
        ann[n, "mean"] = (ann[n, "2024"] + ann[n, "2025"]) / 2
    ub, bi = np.unique(c.basin, return_inverse=True)
    gb = bi[fac.cell]
    k = boot.counts(ub.size, p["reps"], np.random.default_rng(r.cfg["seeds"][0]))
    pairs = [("V310", n) for n in CAND] + [(n, n + x) for n in ("DEA", "fusion") for x in ("|30m", "|30m_noise_removed")] + [("V310", n + "|30m") for n in ("DEA", "fusion")]
    recs, h3, crossing = [], {}, {}
    for a, b in pairs:
        yr = []
        for t in (*windows, "mean"):
            for lim, hot, tag in ((p["exceed"], p["hot"], "main"), (p["exceed_sensitivity"], .10, "sensitivity")):
                q = erosion.compare(ann[a, t], ann[b, t], fac.area, lim, hot, gb, ub.size)
                m, rep = erosion.summarise(q), erosion.summarise(q, k)
                e = dict(reference=a, product=b, window=t, limit=lim, hot_share=hot)
                for x in m:
                    lo, hi, _ = boot.interval(rep[x], p["level"])
                    e.update({x: m[x], x + "_lo": lo, x + "_hi": hi})
                recs.append(e)
                if tag == "main" and t in ("2024", "2025"):
                    yr.append(rep["exceed_change_pct"])
                    yr.append(m["exceed_change_pct"])
                if tag == "main" and t == "mean":
                    dm, dr = 1 - m["dice"], 1 - rep["dice"]
        if a in ("DEA", "fusion"):
            lo, hi, _ = boot.interval(np.abs((yr[0] + yr[2]) / 2), p["level"])
            l2, h2, _ = boot.interval(dr, p["level"])
            h3[b] = dict(exceed=dict(value=abs(yr[1] + yr[3]) / 2, lo=lo, hi=hi), hotspot=dict(value=dm, lo=l2, hi=h2))
        if a == "V310" and b in CAND:
            q = [erosion.summarise({x: v[:, None] for x, v in erosion.compare(ann[a, t], ann[b, t], fac.area, p["exceed"], p["hot"], pos[fac.cell], len(u)).items()})["cross_pct"] for t in ("2024", "2025")]
            crossing[b] = {str(int(x)): v for x, v in zip(u, np.mean(q, 0))}
    # The version statistic is recomputed here on every basin, as the tests are statewide
    g6, g61 = (np.where(np.isfinite(erosion.fill_gaps(o6)[:12]).all(0) & np.isfinite(erosion.fill_gaps(o61)[:12]).all(0), erosion.fill_gaps(x)[:12], np.nan) for x in (o6, o61))
    v = erosion.summarise(erosion.compare(fac.annual(r.f(g6), rc), fac.annual(r.f(g61), rc), fac.area, p["exceed"], p["hot"]))
    table(r.tab / "erosion_test.csv", recs)
    save(r.out / "erosion.json", dict(dropped_area_pct=dropped, H3=h3, version=dict(exceed=abs(v["exceed_change_pct"]), hotspot=1 - v["dice"]), unit_crossing_pct=crossing))
    log("erosion done")


# ------------------------------------------------------------------ sensitivity and secondary checks
def st_extra(r):
    """Reported beside the main results; nothing here changes a decision."""
    c, p, th = r.cells, r.p, read(r.guard.th)
    ms, ref, adj, *_ = r.reference()
    w, xy, out = c.area, c.xy(), {}
    test = months(*r.per["test"])
    tm = [ms.index(m) for m in test]
    y = ref[tm]
    # Monthly SEED C, one look with the frozen formula
    q, rec = r.cfg["inputs"]["SEED_monthly_C"], []
    for m in months(*q["months"]):
        if path_of(q, m).exists():
            a, b = r.f(ref[ms.index(m)]), sample_at(path_of(q, m), *xy, c.crs)
            ok = np.isfinite(a) & np.isfinite(b) & (b > 0)
            rk = lambda v: np.argsort(np.argsort(v))
            rec.append(dict(month=m, state_rel_diff=wmean(a[ok], w[ok]) / wmean(b[ok], w[ok]) - 1, within_10pct=np.average(np.abs(a[ok] / b[ok] - 1) <= .1, weights=w[ok]), spearman=np.corrcoef(rk(a[ok]), rk(b[ok]))[0, 1]))
    table(r.tab / "seed_monthly_check.csv", rec)
    out["seed_monthly"] = dict(months=len(rec), state_rel_diff_max=max(abs(x["state_rel_diff"]) for x in rec), spearman_min=min(x["spearman"] for x in rec))
    fac, rc = erosion.Factors(r.cfg, c), r.r_clim()
    y24 = [f"2024-{m:02d}" for m in range(1, 13)]
    R = [sample_at(path_of(r.cfg["inputs"]["R_month"], m), *xy, c.crs) if path_of(r.cfg["inputs"]["R_month"], m).exists() else rc[i] for i, m in enumerate(y24)]
    k24 = [ms.index(m) for m in y24]
    g0 = erosion.fill_gaps(ref[k24[0] - 2:k24[-1] + 3])[2:14]
    with open(r.out / "splice_parameters_c61.pkl", "rb") as f:
        alt = pickle.load(f)
    u, pos = unit_index(c, r.use, p["min_cells"])
    for name in CAND:
        cm, g, _ = candidate(r, name)
        z = out[name] = {}
        # Pixel trends with FDR control, direct splice
        for s, sw in r.cfg["switches"].items():
            new = splice.join(ref, g, ms, sw, cm)
            v = np.isfinite(ref[:ms.index(sw)]).any(0) & np.isfinite(new[ms.index(sw):]).any(0)
            t = trend.false_trend(ref[:, v], new[:, v], fdr=p["fdr_q"], slope=False)
            z[f"pixel_false_trend_pct_{s}"] = 100 * w[v][t["false"]].sum() / w[v].sum()
        # Correction aimed at C6.1 instead of C6
        i = [cm.index(m) for m in test]
        for meth in splice.METHODS[1:]:
            j = splice.jump(by_unit(y, w, pos, len(u)), by_unit(splice.apply(g[i], test, c.lu, alt[name], meth), w, pos, len(u)), test, test[0])
            z[f"S4_jump_c61_target_{meth}"] = dict(mean=np.nanmean(j), max_abs=np.nanmax(np.abs(j)), T=th["T"])
        # Other formula and actual R, change of statewide erosion in 2024
        a = cm.index(y24[0])
        g1 = erosion.fill_gaps(g[a - 2:a + 14])[2:14]
        good = np.isfinite(g0).all(0) & np.isfinite(g1).all(0)
        for tag, fn, rr in [(k, FORMULAS[k], rc) for k in FORMULAS] + [("actual_R", r.f, np.stack(R))]:
            e = erosion.summarise(erosion.compare(fac.annual(np.where(good, fn(g0), np.nan), rr), fac.annual(np.where(good, fn(g1), np.nan), rr), fac.area, p["exceed"], p["hot"]))
            z[f"erosion_2024_{tag}"] = {k: e[k] for k in ("erosion_ref", "erosion_change_pct", "exceed_change_pct", "dice")}
        # Field plots: only plots observed after the algorithm was fixed, at new sites, may support a statement on accuracy
        d = r.cfg["algorithm_frozen"][name]
        pr = rows(r.cfg["inputs"]["plots"]["path"])
        old = {x["site"] for x in pr if d is None or x["month"] <= d}
        new = {x["site"] for x in pr if d is not None and x["month"] > d} - old
        z["independent_sites"] = dict(n=len(new), algorithm_date=d, accuracy_statement_allowed=len(new) >= 30)
    # Range over the five sampling seeds
    vm, X = r.cube("VIIRS", r.cfg["inputs"]["VIIRS"]["bands"])
    with open(r.out / "viirs_models.pkl", "rb") as f:
        mod = pickle.load(f)
    b = []
    for sd in r.cfg["seeds"]:
        d = (mod[str(sd)](X[[vm.index(m) for m in test]]) - y)[:, c.held]
        b.append(float(wmean(d, np.broadcast_to(w[c.held], d.shape))))
    out["VIIRS"]["primary_bias_by_seed"] = b
    save(r.out / "extra.json", out)
    log("extra done")


# ------------------------------------------------------------------ protocol 1 and 6
def st_judge(r):
    a, e, s, th = (read(r.out / f) for f in ("agreement.json", "erosion.json", "splice_test.json", "thresholds.json"))
    ch = read(r.out / "splice_choice.json")["chosen"]
    final = rows(r.tab / "splice_test.csv")
    H1, H2, H3, rec = {}, {}, {}, {}
    for n in ("DEA", "fusion"):
        h = a["candidates"][n]["H1"]
        low = h["low_minus_other"]
        rg = [h["season"], h["landuse"]]
        H1[n] = "support" if all(x["lo"] > x["version"] for x in rg) and low["lo"] > 0 else ("reject" if all(x["hi"] <= x["version"] for x in rg) or low["hi"] < 0 else "insufficient")
        v, x, y = e["version"], e["H3"][n + "|30m"], e["H3"][n + "|30m_noise_removed"]
        up = lambda q: all(q[k]["lo"] > v[k] for k in v)
        H3[n] = "support" if up(x) and up(y) else ("reject" if all(x[k]["hi"] <= v[k] for k in v) else "insufficient")
    for n in CAND:
        d = [q for q in s["direct"] if q["candidate"] == n]
        H2[n] = ("premise fails" if abs(a["candidates"][n]["state"]["bias"]) > th["T"] else "support" if sum(q["above_background"] for q in d) >= 2 else "reject" if all(q["false_trend_pct"] == 0 for q in d) else "insufficient")
        U = [q for q in rows(r.tab / "units_test.csv") if q["candidate"] == n and q["held_out"] == "True"]
        ok = [q["bias_ok"] == q["C_ok"] == "True" and e["unit_crossing_pct"][n][q["unit"]] <= th["erosion"]["main"]["unit"]["cross_pct"][str(int(q["unit"]) % 10)] for q in U]
        ar = np.array([float(q["area_km2"]) for q in U])
        area = 100 * ar[ok].sum() / ar.sum()
        full = a["candidates"][n]["coverage"]["ok"]
        conf = ch[n] is not None and all(q["usable"] == "True" for q in final if (q["candidate"], q["method"], q["switch"]) == (n, ch[n], "S4"))
        dep = r.cfg["dependency"][n]
        lack = 2 - full - conf
        tier = "not recommended" if area < 50 or dep == "direct" or lack == 2 else ("primary" if area >= 90 and not lack else "backup or partial")
        if tier != "not recommended" and dep in ("auxiliary", "unclear"):
            tier += " (conditional)"
        rec[n] = dict(pass_area_pct=area, complete=full, splice_method=ch[n], splice_confirmed_S4=conf, dependency=dep, result=tier, failed_units=[int(q["unit"]) for q, k in zip(U, ok) if not k])
    save(r.out / "results.json", dict(label=r.cfg["label"], utc=now(), H1=H1, H2=H2, H3=H3, recommendation=rec, note="DEA and fusion share the GA upstream and cannot back each other up"))
    log("H1", H1, "H2", H2, "H3", H3)


def st_freeze(r):
    r.guard.freeze([r.out / f for f in ("formula.json", "splice_choice.json", "splice_parameters.pkl", "splice_parameters_c61.pkl", "viirs_models.pkl", "noise.json")])
    log("frozen")


def st_open(r):
    r.guard.open()
    log("test period opened")


if __name__ == "__main__":
    t = time.monotonic()
    run = Run(sys.argv[1])
    for st in sys.argv[2:]:
        if st in ("evaluate", "extra", "erosion", "splice_open", "viirs_open", "judge") and not run.guard.is_open():
            raise PermissionError("test period is closed")
        globals()["st_" + st](run)
        sec = round(time.monotonic() - t, 1)
        with open(run.out / "timing.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(stage=st, seconds=sec, utc=now())) + "\n")
        log(st, sec, "s")
        t = time.monotonic()
