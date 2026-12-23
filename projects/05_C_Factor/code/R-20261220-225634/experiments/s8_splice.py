"""Final splice tests: S1-S4, three methods, every unit in NSW, series to the end of the reference (2026-11).

    python -I s8_splice.py run final DEA|fusion|VIIRS S1|S2|S3|S4
    python -I s8_splice.py report final
Corrections are the ones fitted in s4_splice_dev.py (S4 shares its fit months with S3). H2 uses the direct splice.
Column names: spurious_* is the protocol term (4.5) for a trend that is significant only after splicing, or significant in both series with opposite
sign. lost_* is a trend that is significant in V310 only. The two together, not spurious_* alone, are the area whose significance changes.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from s2_thresholds import seasonal_adjust
from s7_agreement import REPS
SPLICE = RES / "splice_choice.json"


def boot_spurious(ref_full, d, k, tr, p_ref_dep, u, seed):
    """Replicates of shares of testable area. Rows 0 and 1: new or reversed significant trends, registered and dependence-keeping test; rows 2 and 3: lost
    significance, same order. The post-switch difference is resampled in 3-month blocks of the same season
    (time order of the reference is kept, otherwise the trend itself would be destroyed) and basins are resampled."""
    rng = np.random.default_rng(seed)
    n = d.shape[0]
    nb_ = (n + 2) // 3
    bas, bi = np.unique(u.basin, return_inverse=True)
    out = np.empty((4, REPS))
    for r0 in range(0, REPS, 250):
        R = min(250, REPS - r0)
        x = np.empty((ref_full.shape[0], R, u.n), "float32")
        x[:] = ref_full[:, None]
        for r in range(R):
            for b in range(nb_):
                same = [q for q in range(b % 4, nb_, 4) if 3 * q + 3 <= n] or [b]
                q = same[rng.integers(len(same))]
                m = min(3, n - 3 * b, n - 3 * q)
                x[k + 3 * b:k + 3 * b + m, r] += d[3 * q:3 * q + m]
        t = trends(x.reshape(x.shape[0], -1), False)
        w = rng.multinomial(bas.size, np.full(bas.size, 1 / bas.size), R)[:, bi] * u.area
        for q, (pr, pn) in enumerate(((tr[1], t[1]), (p_ref_dep, p_dependent(t[0], x.reshape(x.shape[0], -1))))):
            ok, sp, _, lost = compare_significance(tr[:, None, :], t.reshape(4, R, u.n), pr[None], pn.reshape(R, u.n))
            with np.errstate(invalid="ignore"):
                out[q, r0:r0 + R], out[q + 2, r0:r0 + R] = ((w * v).sum(axis=1) / (w * ok).sum(axis=1) for v in (sp, lost))
    return out


def run(ctx, name, sw):
    t = time.monotonic()
    nb.set_num_threads(16)
    c, V = ctx.cells, ctx.V
    allm, end = ctx.allm, ctx.end
    with ThreadPoolExecutor(16) as ex:
        ref = np.stack(list(ex.map(ctx.ref, allm)))
    ref[:, ~ctx.keep] = np.nan
    u = Units(c, ctx.keep if ctx.final else c.fit)
    held = np.isin(u.basin, ctx.held_ids)
    ref_u = u.mean(ref, c.w, MINCELLS)
    clim = np.stack([np.nanmean(ref_u[m:180:12], axis=0) for m in range(12)])
    pars = pickle.load(open(WORK / f"splice_par_{name}.pkl", "rb"))
    pars["S4"] = pars["S3"]
    choice = read(SPLICE)["candidates"][name]
    ms = [m for m in ctx.post if m >= START[name]]
    # version-adjusted correction for S3 and S4, whose evaluation lies wholly in C6.1: C6 targets shifted by each cell's seasonal overlap difference
    adj = seasonal_adjust(c, np.asarray(ctx.c6), np.asarray(ctx.c61))
    fm = [m for m in ms if m <= "2021-12"] if sw in ("S3", "S4") else []
    dev = np.asarray(np.load(WORK / (f"cubes/dev_{name}.npy" if name != "VIIRS" else f"cubes/dev_VJ1_pred_{sw}.npy"), mmap_mode="r")[:len(fm)])
    vadj = fit_correction(dev, np.stack([np.clip(ref[allm.index(m)] + adj[season(m)], 0, 100) for m in fm]), fm, "2021-12", c, c.fit) if fm else None
    recs, unit, h2, series = [], [], [], []
    wk = c.w[ctx.keep]
    log(name, "ready", round(time.monotonic() - t))
    for sw in [sw]:
        k, post = allm.index(SWITCH[sw]), [m for m in allm if m >= SWITCH[sw]]
        with ThreadPoolExecutor(16) as ex:
            x = np.stack(list(ex.map(lambda m: ctx.cover(name, m, sw if name == "VIIRS" else None).astype("float32"), post)))
        x[:, ~ctx.keep] = np.nan
        y = np.where(np.isfinite(x), ref[k:], np.nan)
        x[~np.isfinite(y)] = np.nan
        pair_u = u.mean(y, c.w, MINCELLS)
        rp = np.concatenate([ref[:k, ctx.keep], y[:, ctx.keep]])      # reference on the months that the candidate has as well
        tr_px = trends(rp, False)
        px_dep = p_dependent(tr_px[0], rp)
        del rp
        lim = V["trend"]["slope_points_per_year"].get(f"{sw}_{end}", V["trend"]["slope_points_per_year"]["S4_2026-11"])["limit"]
        for method in METHODS + (["linear_version_adjusted", "quantile_version_adjusted"] if sw in ("S3", "S4") else []):
            par = vadj if "version" in method else pars[sw]
            with ThreadPoolExecutor(16) as ex:
                z = np.stack(list(ex.map(lambda i: apply(x[i], post[i], par, method.split("_")[0], c), range(len(post)))))
            new_u = u.mean(z, c.w, MINCELLS)
            o, r, s = evaluate_paired(ref_u, new_u, pair_u, u, sw, end, V["T"], lim, clim)
            state = [float(wmean(z[i] - y[i], np.where(ctx.keep, c.w, 0))) for i in range(len(post))]
            if sw == "S4":                     # C bias of the corrected product in the test period, by unit
                for fn, f in FORMULAS.items():
                    a, b = (np.where(np.isfinite(pair_u), usum(f(q), c.w, u.code, u.n)[0], 0).sum(axis=0) for q in (z, y))
                    o[f"C_rel_{fn}"] = np.where(b > 0, a / np.where(b > 0, b, 1), np.nan) - 1
            tr = trends(r)
            tr[1][~o["testable"]] = np.nan
            b = boot_spurious(r, new_u - pair_u, k, tr, o["p_ref_dep"], u, SEEDS[0])
            (lo, hi), (lo2, hi2), (lo3, hi3), (lo4, hi4) = map(ci, b)
            for geo, q in (("all", np.ones(u.n)), ("held", held), ("other", ~held)):
                recs.append(dict(candidate=name, switch=sw, method=method, geography=geo, end=end, state_mean_diff=float(np.mean(state)) if geo == "all" else float("nan"), **summary_paired(o, u, q),
                                 spurious_lo=lo if geo == "all" else float("nan"), spurious_hi=hi if geo == "all" else float("nan"), spurious_lo_dep=lo2 if geo == "all" else float("nan"), spurious_hi_dep=hi2 if geo == "all" else float("nan"),
                                 **{q_: v if geo == "all" else float("nan") for q_, v in (("lost_lo", lo3), ("lost_hi", hi3), ("lost_lo_dep", lo4), ("lost_hi_dep", hi4))},
                                 valid_replicates=int(np.isfinite(b[0]).sum()), valid_replicates_dep=int(np.isfinite(b[1]).sum()), spurious_limit=V["trend"]["spurious_area_limit"], jump_limit=V["T"], slope_limit=lim, chosen=choice["chosen"] == method, least_bad=choice["least_bad"] == method))
            if method == "direct" or method == choice["least_bad"]:
                sp_ = np.concatenate([ref[:k, ctx.keep], z[:, ctx.keep]])
                ts = trends(sp_, False)
                bg = read(RES / "trend_test.json")["version_background_to_2023_12"]
                for test, a, b_ in (("registered", tr_px[1], ts[1]), ("dependent", px_dep, p_dependent(ts[0], sp_))):
                    h2.append(dict(candidate=name, switch=sw, method=method, level="cell, false-discovery rate 0.10", test=test, **pixel_change(tr_px, ts, a, b_, wk), background=bg[f"pixel_{test}"]["new_or_reversed_area"], background_lost=bg[f"pixel_{test}"]["lost_area"]))
                del sp_
            for j in range(u.n):
                unit.append(dict(candidate=name, switch=sw, method=method, basin=u.names[j], landuse=LU[int(u.lu[j])], held=bool(held[j]), km2=u.area[j], **{q: (v[j] if v.dtype != bool else int(v[j])) for q, v in o.items()}))
            if sw in ("S1", "S4"):
                mon = np.array([int(m[5:]) - 1 for m in allm])
                an_r, an_s = r - clim[mon], s - clim[mon]
                for l in range(0, 6):
                    a = u.area * (1 if l == 0 else u.lu == l)
                    for i, m in enumerate(allm):
                        if m >= "2018-01":
                            series.append(dict(candidate=name, switch=sw, method=method, landuse="all_units" if l == 0 else LU[l], month=m, reference_anomaly=float(np.nansum(a * an_r[i]) / (a * np.isfinite(an_r[i])).sum()), spliced_anomaly=float(np.nansum(a * an_s[i]) / (a * np.isfinite(an_s[i])).sum())))
            log(name, sw, method, {q: round(recs[-3][q], 3) for q in ("pass_area", "assessed_area", "mean_jump", "spurious_area", "spurious_lo", "spurious_hi", "lost_area", "lost_lo", "lost_hi", "lost_area_dep", "spurious_area_dep", "spurious_lo_dep", "spurious_hi_dep", "pass_area_dep")}, round(time.monotonic() - t))
    ctx.table(f"parts/s8_{name}_{sw}", recs)
    ctx.table(f"parts/s8_units_{name}_{sw}", unit)
    ctx.table(f"parts/s8_pixel_{name}_{sw}", h2)
    if series:
        ctx.table(f"parts/s8_series_{name}_{sw}", series)


def report(ctx):
    part = lambda n: ctx.tables() / (f"parts/{n}.csv" if ctx.final else f"{n}.csv")
    recs = [r for n in CANDS for w in SWITCH for r in rows(part(f"s8_{n}_{w}"))]
    ctx.table("s8_splice", recs)
    for a, b in (("s8_units", "s8_splice_units"), ("s8_pixel", "s8_splice_pixel"), ("s8_series", "s8_anomaly_series")):
        ctx.table(b, [r for n in CANDS for w in SWITCH if a != "s8_series" or w in ("S1", "S4") for r in rows(part(f"{a}_{n}_{w}"))])
    ov = {(r["candidate"], r["geography"]): float(r["bias"]) for r in rows(ctx.tables() / "s7_overall.csv") if r["period"] == "test"}
    T, tt = ctx.V["T"], read(RES / "trend_test.json")["version_background_to_2023_12"]
    frozen = ctx.V["trend"]["spurious_area_version_unit"]
    # the recomputed background of the dependence-keeping test is 0, a comparator that any positive bound exceeds; the frozen one is shown as well
    tests = (("registered", "frozen", "", frozen), ("registered", "recomputed", "", tt["unit_registered"]["new_or_reversed_area"]), ("dependent", "recomputed", "_dep", tt["unit_dependent"]["new_or_reversed_area"]), ("dependent", "frozen", "_dep", frozen))
    out = []
    for n in CANDS:
        q = [r for r in recs if r["candidate"] == n and r["method"] == "direct" and r["geography"] == "all"]
        pre = abs(ov[n, "all"]) <= T
        for test, which, t, back in tests:
            above = [r["switch"] for r in q if float(r[f"spurious_lo{t}"]) > back]
            limit = [r["switch"] for r in q if float(r[f"spurious_lo{t}"]) > .05]
            part = "supported" if len(above) >= 2 else "rejected" if all(float(r[f"spurious_area{t}"]) == 0 for r in q) else "insufficient"
            text = lambda c_: " ".join(f"{r['switch']}:{float(r[c_ + t]):.4f}" for r in q)
            out.append(dict(candidate=n, test=test, state_mean_bias_test=ov[n, "all"], T=T, precondition=pre, spurious_area=text("spurious_area"), lower_bounds=text("spurious_lo"), upper_bounds=text("spurious_hi"), lost_area_beside_it=text("lost_area"), background_used=which, background=back,
                            switches_above_background=" ".join(above), switches_above_5pct=" ".join(limit), verdict=part if pre else "precondition_not_met", trend_part_alone=part))
            log(out[-1])
    ctx.table("s8_H2", out)


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    run(ctx, sys.argv[3], sys.argv[4]) if sys.argv[1] == "run" else report(ctx)
