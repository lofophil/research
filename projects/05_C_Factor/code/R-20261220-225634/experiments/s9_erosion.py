"""Protocol 4.6: erosion consequences with fixed R, K, LS and P = 1. Only C differs between runs.

    python -I s9_erosion.py run final Yang|Rosewell|SEEDlike
    python -I s9_erosion.py report final
Annual runs: 2024, 2025 and the 12 months to 2026-11. Averages, hotspots and the decision rule use 2024 and 2025.
Amendments A18 (month pairing), A20 (at least 100 cells with a complete year per unit), A21 (each year shown on its own; actual R of 2024 taken at
the fine cells and compared with mean R on the same mask) and A23 (hotspots redefined in every bootstrap replicate, a sensitivity).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from erosion import *
from s7_agreement import REPS, rate
SPLICE = RES / "splice_choice.json"


def series(ctx, form):
    """Monthly C cubes (window x cells) per product, gaps of at most two months filled, and coverage of each year."""
    f, c = FORMULAS[form], ctx.cells
    first = min(m for y in ctx.years.values() for m in y)
    win = [m for m in ctx.allm if m >= first]
    pad = [m for m in ctx.allm if m < first][-3:]
    ms = pad + win
    choice = read(SPLICE)["candidates"]
    out = {}

    def cube(get, log_scale=False):
        with ThreadPoolExecutor(12) as ex:
            v = np.stack(list(ex.map(get, ms))).astype("float32")
        v[:, ~ctx.keep] = np.nan
        if log_scale:                          # 30 m C: ln C is close to linear in cover, so gaps match the cover-based series
            v = np.log(v)
        fill_gaps(v, 2)
        return np.exp(v) if log_scale else v
    cov = {"V310": cube(ctx.ref)}
    for n in CANDS:
        cov[n] = cube(lambda m, n=n: ctx.cover(n, m))
        par = pickle.load(open(WORK / f"splice_par_{n}.pkl", "rb"))["S3"]
        meth = choice[n]["chosen"] or choice[n]["least_bad"]
        cov[f"{n}_corrected"] = cube(lambda m, n=n: apply(ctx.cover(n, m).astype("float32"), m, par, meth, c))
    for k, v in cov.items():
        out[k] = f(v)
    q = 4 + list(FORMULAS).index(form)
    for n in ("DEA", "fusion"):
        def fine_c(m, corr):
            a = ctx.raw30(n, m) if ctx.final or m >= "2022-01" else None
            if a is None:                      # rehearsal only: no 30 m pass before 2022
                return f(ctx.cover(n, m))
            x = ctx.cover(n, m)
            c30 = np.where(np.isfinite(x), a[q], np.nan)
            if corr:
                cx = f(x)
                c30 = cx + (c30 - cx) * (1 - ctx.noise_share(n, m, x, np.asarray(a[3])))
            return c30
        out[f"{n}_30m"] = cube(lambda m: fine_c(m, False), True)
        out[f"{n}_30m_noise_corrected"] = cube(lambda m: fine_c(m, True), True)
    return ms, cov, out


def hotspot_replicates(fine, a, b, share=.05, nbin=1200):
    """1 - Dice of the most eroded `share` of area, with both hotspot limits found again in every basin replicate.
    Erosion is binned on a log scale between the median and the top 0.02 %; the joint area above any pair of limits comes from cumulative sums."""
    lo, hi = min(fine.top(a, .5), fine.top(b, .5)), max(fine.top(a, .0002), fine.top(b, .0002))
    ub, bi = np.unique(fine.gbasin, return_inverse=True)
    if not hasattr(fine, "by_basin"):
        q = bi[fine.code].astype("int16")[fine.cell]
        fine.by_basin = np.argsort(q, kind="stable"), np.concatenate([[0], np.bincount(q, minlength=ub.size).cumsum()])
    H, tot = _joint(a, b, fine.area, *fine.by_basin, np.log(max(lo, 1e-8)), np.log(hi), nbin)
    H = H[:, ::-1, ::-1].cumsum(axis=1).cumsum(axis=2)          # [basin, i, j]: area in the i + 1 highest bins of a and the j + 1 highest of b
    rng = np.random.default_rng(SEEDS[0])
    w = np.vstack([np.ones((1, ub.size)), rng.multinomial(ub.size, np.full(ub.size, 1 / ub.size), REPS)])
    A, B_, T = w @ H[:, :, -1], w @ H[:, -1, :], share * (w @ tot)
    out = np.empty(len(w))
    for r in range(len(w)):
        i, j = np.searchsorted(A[r], T[r]), np.searchsorted(B_[r], T[r])
        i, j = min(i, nbin - 1), min(j, nbin - 1)
        out[r] = 1 - 2 * float(w[r] @ H[:, i, j]) / (A[r, i] + B_[r, j])
    return out[0], out[1:]


@njit(parallel=True)
def _joint(a, b, area, order, first, lo, hi, nbin):
    nbas = first.size - 1
    H, tot = np.zeros((nbas, nbin, nbin)), np.zeros(nbas)
    f = nbin / (hi - lo)
    for q in prange(nbas):                      # one thread per basin, so no two threads write the same bins
        for k in range(first[q], first[q + 1]):
            i = order[k]
            x, y = a[i], b[i]
            if x != x or y != y:
                continue
            tot[q] += area[i]
            u, v = min(nbin - 1, max(0, int((np.log(max(x, 1e-8)) - lo) * f))), min(nbin - 1, max(0, int((np.log(max(y, 1e-8)) - lo) * f)))
            H[q, u, v] += area[i]
    return H, tot


def run(ctx, form):
    t = time.monotonic()
    nb.set_num_threads(48)
    c = ctx.cells
    ms, cov, C = series(ctx, form)
    log(form, "C cubes", len(C), round(time.monotonic() - t))
    fine = Fine(c)
    names = list(C)
    G, tops, excl = {}, {}, []
    mean = {}
    ix = {y: [ms.index(m) for m in mm] for y, mm in ctx.years.items()}
    full = {y: np.all([np.isfinite(C[n][i]).all(axis=0) for n in names], axis=0) & ctx.keep for y, i in ix.items()}
    for y in full:
        rec = dict(year=y, formula=form, excluded_share=float(1 - c.w[full[y]].sum() / c.w[ctx.keep].sum()))
        rec.update({f"incomplete_{n}": float(1 - c.w[np.isfinite(cov[n][ix[y]]).all(axis=0) & ctx.keep].sum() / c.w[ctx.keep].sum()) for n in ("V310", "DEA", "fusion", "VIIRS")})
        excl.append(rec)
    use = full
    cell_code = np.full(c.n, -1, "int32")
    cell_code[fine.cell] = fine.code[fine.cell]          # only cells that hold at least one fine cell
    count = {y: np.bincount(cell_code[(cell_code >= 0) & use[y]], minlength=fine.groups.size) for y in use}
    count["all"] = np.bincount(cell_code[cell_code >= 0], minlength=fine.groups.size)
    share = np.bincount(fine.cell, fine.area, c.n)
    km2 = np.bincount(cell_code[cell_code >= 0], share[cell_code >= 0], fine.groups.size)
    for y, i in ix.items():
        A = {n: fine.run(C[n][i], use[y], ctx.years[y]) for n in names}
        if y != "to_2026_11":
            for n in names:
                mean[n] = A[n] / 2 if n not in mean else mean[n] + A[n] / 2
        h = {n: [fine.top(A[n], .05), fine.top(A[n], .10)] for n in names}
        tops[y] = h
        for n in names[1:]:
            G[y, "V310", n] = fine.pair(A["V310"], A[n], h["V310"], h[n])
        for n in ("DEA", "fusion"):
            for v in ("30m", "30m_noise_corrected"):
                G[y, n, f"{n}_{v}"] = fine.pair(A[n], A[f"{n}_{v}"], h[n], h[f"{n}_{v}"])
        log(form, y, "excluded", round(excl[list(ix).index(y)]["excluded_share"], 4), round(time.monotonic() - t))
    h = {n: [fine.top(mean[n], .05), fine.top(mean[n], .10)] for n in names}
    for n in names[1:]:
        G["mean", "V310", n] = fine.pair(mean["V310"], mean[n], h["V310"], h[n])
    for n in ("DEA", "fusion"):
        for v in ("30m", "30m_noise_corrected"):
            G["mean", n, f"{n}_{v}"] = fine.pair(mean[n], mean[f"{n}_{v}"], h[n], h[f"{n}_{v}"])
    redo = {}
    for n in ("DEA", "fusion"):
        for v in ("30m", "30m_noise_corrected"):
            point, reps = hotspot_replicates(fine, mean[n], mean[f"{n}_{v}"])
            redo[n, v] = dict(shift=point, ci=ci(reps), replicates=int(np.isfinite(reps).sum()))
    log(form, "hotspots redefined", redo, round(time.monotonic() - t))
    if form == "Yang":
        # where erosion crosses 0.5 t/ha/yr (yearly runs) and where the hotspot moves (mean run), as km2 per 500 m cell
        P = {}
        for n in CANDS:
            for y in ("2024", "2025"):
                a, b = fine.run(C["V310"][ix[y]], use[y], ctx.years[y]), fine.run(C[n][ix[y]], use[y], ctx.years[y])
                P[f"up_{n}_{y}"], P[f"down_{n}_{y}"] = (np.bincount(fine.cell[k], fine.area[k], c.n).astype("float32") for k in ((b > .5) & (a <= .5), (a > .5) & (b <= .5)))
            p, q = mean["V310"] >= h["V310"][0], mean[n] >= h[n][0]
            for tag, k in (("lost", p & ~q), ("gained", q & ~p), ("kept", p & q)):
                P[f"hot_{tag}_{n}"] = np.bincount(fine.cell[k], fine.area[k], c.n).astype("float32")
        np.savez_compressed(ctx.out / "map_crossing_Yang.npz", km2=share.astype("float32"), **P)
        # maps of the mean run at 500 m (area-weighted) and the actual-R sensitivity for 2024
        maps = {}
        for n in ("V310", "DEA", "fusion", "VIIRS", "DEA_30m", "fusion_30m"):
            ok = np.isfinite(mean[n])
            s, k = np.bincount(fine.cell[ok], (mean[n] * fine.area)[ok], c.n), np.bincount(fine.cell[ok], fine.area[ok], c.n)
            maps[n] = np.where(k > 0, s / np.where(k > 0, k, 1), np.nan).astype("float32")
        np.savez_compressed(ctx.out / "map_erosion_Yang.npz", **maps)
    if form == "Yang" and ctx.final:
        rp = r_paths()
        act = fine.actual_R([rp[m] for m in ctx.years["2024"]])
        good = np.isfinite(act).all(axis=1)
        log("actual R 2024: fine cells without a value", int((~good).sum()), "of", fine.n)
        for tag, R in (("2024_actual_R", act), ("2024_mean_R_same_cells", None)):
            A = {n: np.where(good, fine.run(C[n][ix["2024"]], use["2024"], ctx.years["2024"], R), np.float32(np.nan)) for n in ("V310", "DEA", "fusion", "VIIRS", "DEA_30m", "fusion_30m")}
            h = {n: [fine.top(A[n], .05), fine.top(A[n], .10)] for n in A}
            for n in list(A)[1:]:
                G[tag, "V310", n] = fine.pair(A["V310"], A[n], h["V310"], h[n])
    pickle.dump(dict(G=G, groups=fine.groups, excluded=excl, count=count, km2=km2, redo=redo, factor_hash={k: sha(F / k) for k in ("kls.npy", "R.npy", "area.npy", "cell.npy")} if ctx.final else {}), open(ctx.out / f"erosion_{form}.pkl", "wb"))
    ctx.table(f"parts/s9_excluded_{form}", excl)
    log(form, "done", round(time.monotonic() - t))


def r_paths():
    return {r["month"]: r["R"] for r in rows(DATA / "months.csv")}


def report(ctx):
    V, c = ctx.V, ctx.cells
    state, units, h3 = [], [], []
    rp = r_paths()
    ctx.table("s9_actual_R_windows", [dict(window=y, first=ms[0], last=ms[-1], months_without_actual_R=" ".join(m for m in ms if not rp.get(m)), testable=all(rp.get(m) for m in ms)) for y, ms in ctx.years.items()])
    for form in FORMULAS:
        p = pickle.load(open(ctx.out / f"erosion_{form}.pkl", "rb"))
        G, g = p["G"], p["groups"]
        bas, lu = g // 10, g % 10
        held = np.isin(bas, ctx.held_ids)
        lim = V["erosion"][form]["limits"]
        for (y, a, b), S in G.items():
            for geo, k in (("all", np.ones(g.size, bool)), ("held", held), ("other", ~held)):
                s = summarise(S[k].sum(axis=0))
                r = dict(formula=form, year=y, reference=a, new=b, geography=geo, **s)
                L = lim["all"]
                r.update(erosion_ok=abs(s["erosion_change_pct"]) <= L["erosion_change_pct"], exceed_ok=abs(s["exceed_change_pts_0.5"]) <= L["exceed_change_pts_0.5"], cross_ok=s["cross_pct_0.5"] <= L["cross_pct_0.5"], hotspot_ok=s["dice_hot5"] >= L["dice_hot5"],
                         erosion_limit_pct=L["erosion_change_pct"], exceed_limit_pts=L["exceed_change_pts_0.5"], cross_limit_pct=L["cross_pct_0.5"], dice_limit=L["dice_hot5"])
                state.append(r)
        # units: mean of the 2024 and 2025 crossing shares, matching the single-year threshold run
        for (y, a, b) in [k for k in G if k[0] == "2024" and k[1] == "V310"]:
            for j in range(g.size):
                if lu[j] > 5 or bas[j] <= 0:
                    continue
                if p["count"]["all"][j] < 100:
                    continue
                s1, s2 = summarise(G["2024", a, b][j]), summarise(G["2025", a, b][j])
                n1, n2 = int(p["count"]["2024"][j]), int(p["count"]["2025"][j])
                known = min(n1, n2) >= 100 and min(s1["km2"], s2["km2"]) >= .5 * p["km2"][j]          # protocol 4.1, checked in each year
                L = lim[LU[int(lu[j])]]
                m = lambda q: (s1[q] + s2[q]) / 2 if known else float("nan")
                units.append(dict(formula=form, new=b, basin=c.basin_name[int(bas[j])], landuse=LU[int(lu[j])], held=bool(held[j]), km2=m("km2"), cells_total=int(p["count"]["all"][j]), cells_2024=n1, cells_2025=n2, assessed=known, erosion_ref=m("erosion_ref"), erosion_change_pct=m("erosion_change_pct"), exceed_change_pts=m("exceed_change_pts_0.5"),
                                  cross_pct_2024=s1.get("cross_pct_0.5", float("nan")) if known else float("nan"), cross_pct_2025=s2.get("cross_pct_0.5", float("nan")) if known else float("nan"), up_pct=m("up_pct_0.5"), down_pct=m("down_pct_0.5"), cross_pct=m("cross_pct_0.5"), cross_limit_pct=L["cross_pct_0.5"], cross_ok=known and m("cross_pct_0.5") <= L["cross_pct_0.5"]))
        # H3: fine-scale C against aggregated C, basin bootstrap
        v = V["erosion"][form]["H3_version"]
        ub, bi = np.unique(bas, return_inverse=True)
        rng = np.random.default_rng(SEEDS[0])
        w = rng.multinomial(ub.size, np.full(ub.size, 1 / ub.size), REPS)[:, bi].astype("float64")
        ci_ = COLS.index
        for n in ("DEA", "fusion"):
            res = {}
            for tag in ("30m", "30m_noise_corrected"):
                S = [G[y, n, f"{n}_{tag}"] for y in ("2024", "2025")]
                M_ = G["mean", n, f"{n}_{tag}"]
                ex = lambda W: np.mean([100 * np.abs(W @ s[:, ci_("above_new_0.5")] - W @ s[:, ci_("above_ref_0.5")]) / (W @ s[:, 0]) for s in S], axis=0)
                hs = lambda W: 1 - 2 * (W @ M_[:, ci_("both_hot5")]) / (W @ M_[:, ci_("ref_hot5")] + W @ M_[:, ci_("new_hot5")])
                one = np.ones((1, g.size))
                res[tag] = dict(exceed=float(ex(one)[0]), exceed_ci=ci(ex(w)), shift=float(hs(one)[0]), shift_ci=ci(hs(w)))
            sup = lambda r: r["exceed_ci"][0] > v["exceed_change_abs_pts"] and r["shift_ci"][0] > v["hotspot_shift"]
            r, q = res["30m"], res["30m_noise_corrected"]
            rej = r["exceed_ci"][1] <= v["exceed_change_abs_pts"] and r["shift_ci"][1] <= v["hotspot_shift"]
            h3.append(dict(formula=form, candidate=n, exceed_change_pts=r["exceed"], exceed_lo=r["exceed_ci"][0], exceed_hi=r["exceed_ci"][1], hotspot_shift=r["shift"], shift_lo=r["shift_ci"][0], shift_hi=r["shift_ci"][1],
                           exceed_change_pts_noise_corrected=q["exceed"], exceed_lo_corrected=q["exceed_ci"][0], exceed_hi_corrected=q["exceed_ci"][1], hotspot_shift_noise_corrected=q["shift"], shift_lo_corrected=q["shift_ci"][0], shift_hi_corrected=q["shift_ci"][1],
                           hotspot_shift_redefined=p["redo"][n, "30m"]["shift"], shift_lo_redefined=p["redo"][n, "30m"]["ci"][0], shift_hi_redefined=p["redo"][n, "30m"]["ci"][1],
                           hotspot_shift_noise_corrected_redefined=p["redo"][n, "30m_noise_corrected"]["shift"], shift_lo_corrected_redefined=p["redo"][n, "30m_noise_corrected"]["ci"][0], shift_hi_corrected_redefined=p["redo"][n, "30m_noise_corrected"]["ci"][1],
                           resampling="basins, all NSW, 2000 replicates; registered interval keeps the hotspot limits of the full sample, 'redefined' finds them again in each replicate", version_exceed=v["exceed_change_abs_pts"], version_shift=v["hotspot_shift"], verdict="supported" if sup(r) and sup(q) else "rejected" if rej else "insufficient"))
            log({k: (round(x, 4) if isinstance(x, float) else x) for k, x in clean(h3[-1]).items()})
    # one line per year: ups, downs, net, total crossing, the area they refer to and the limit; plus the mean of the yearly shares and the map of the two-year mean
    by = []
    for form in FORMULAS:
        for n in CANDS + ["DEA_30m", "fusion_30m"]:
            q = {r["year"]: r for r in state if r["formula"] == form and r["new"] == n and r["reference"] == "V310" and r["geography"] == "all"}
            keys = dict(km2_assessed="km2", up_pct="up_pct_0.5", down_pct="down_pct_0.5", net_pts="exceed_change_pts_0.5", cross_pct="cross_pct_0.5", erosion_change_pct="erosion_change_pct", exceed_ref_pct="exceed_ref_pct_0.5", dice_hot5="dice_hot5", cross_pct_at_0_2="cross_pct_0.2", net_pts_at_0_2="exceed_change_pts_0.2")
            line = {y: {a: r[b] for a, b in keys.items()} for y, r in q.items()}
            line["mean of 2024 and 2025 shares"] = {a: (line["2024"][a] + line["2025"][a]) / 2 for a in keys}
            line["two-year mean erosion"] = line.pop("mean")
            L = V["erosion"][form]["limits"]["all"]
            for y in ("2024", "2025", "mean of 2024 and 2025 shares", "two-year mean erosion", "to_2026_11", "2024_mean_R_same_cells", "2024_actual_R"):
                if y in line:
                    e = line[y]
                    by.append(dict(formula=form, new=n, basis=y, **e, up_km2=e["km2_assessed"] * e["up_pct"] / 100, down_km2=e["km2_assessed"] * e["down_pct"] / 100, cross_limit_pct=L["cross_pct_0.5"], cross_ok=e["cross_pct"] <= L["cross_pct_0.5"], net_limit_pts=L["exceed_change_pts_0.5"], net_ok=abs(e["net_pts"]) <= L["exceed_change_pts_0.5"],
                                   erosion_limit_pct=L["erosion_change_pct"], erosion_ok=abs(e["erosion_change_pct"]) <= L["erosion_change_pct"], dice_limit=L["dice_hot5"], dice_ok=e["dice_hot5"] >= L["dice_hot5"]))
    ctx.table("s9_crossing_by_year", by)
    for r in by:
        if r["formula"] == "Yang" and "30m" not in r["new"]:
            log({k: (round(x, 3) if isinstance(x, float) else x) for k, x in clean({q: r[q] for q in ("new", "basis", "up_pct", "down_pct", "net_pts", "cross_pct", "cross_ok", "erosion_change_pct", "dice_hot5")}).items()})
    ctx.table("s9_erosion", state)
    ctx.table("s9_erosion_units", units)
    ctx.table("s9_H3", h3)
    ctx.table("s9_excluded", [r for f in FORMULAS for r in rows(ctx.tables() / (f"parts/s9_excluded_{f}.csv" if ctx.final else f"s9_excluded_{f}.csv"))])
    for r in state:
        if r["formula"] == "Yang" and r["year"] == "mean" and r["geography"] == "all" and r["reference"] == "V310":
            log({k: (round(x, 3) if isinstance(x, float) else x) for k, x in clean({q: r[q] for q in ("new", "erosion_ref", "erosion_change_pct", "exceed_ref_pct_0.5", "exceed_change_pts_0.5", "up_pct_0.5", "down_pct_0.5", "dice_hot5")}).items()})


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    run(ctx, sys.argv[3]) if sys.argv[1] == "run" else report(ctx)
