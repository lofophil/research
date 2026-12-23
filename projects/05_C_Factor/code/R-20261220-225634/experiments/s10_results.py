"""Apply the frozen decision rules and write results.json. Every number is read from a table written by the script named beside it.

    python -I s10_results.py final|rehearsal
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
import pandas as pd
DEP = {"fusion": "not established (auxiliary dependence inferred)", "DEA": "auxiliary dependence", "VIIRS": "not established"}
UP = {"fusion": "GA Landsat/Sentinel-2", "DEA": "GA Landsat/Sentinel-2", "VIIRS": "NASA VIIRS"}


def tier(pass_area, complete, splice):
    """Protocol section 6, rule 3."""
    if pass_area < .5:
        return "not recommended"
    if pass_area >= .9 and complete and splice:
        return "may serve as primary"
    return "backup or regional use only"


def h2_block(h2):
    """Registered outcome beside the outcome with the dependence-keeping test. The integrated reading needs both to agree."""
    get = lambda t, b: {r.candidate: r.verdict for r in h2[(h2.test == t) & (h2.background_used == b)].itertuples()}
    reg, dep, dep0 = get("registered", "frozen"), get("dependent", "frozen"), get("dependent", "recomputed")
    read_ = {n: "precondition_not_met" if reg[n] == "precondition_not_met" else reg[n] if reg[n] == dep[n] == dep0[n] else "insufficient" for n in reg}
    return dict(by_candidate=read_, registered_rule_and_test=reg, dependent_test_frozen_background=dep, dependent_test_recomputed_background=dep0, table="s8_H2.csv", rows=h2.to_dict("records"),
                reading="The registered test rejects far too often when years are correlated (trend_test.json), so its outcome is kept as a record and not used as evidence. With the test that keeps serial dependence the shares are close to zero; "
                        "'supported' for one candidate appears only because the recomputed background is exactly 0. H2 is therefore reported as insufficient evidence unless all three outcomes agree. Close to zero mostly reflects low power (trend_test.power_at_nsw_correlation).")


TERMS = dict(new_or_reversed="share of testable area whose trend is significant only after splicing, or significant in both series with opposite sign; the 'spurious trend' of protocol 4.5 and column spurious_area of the tables",
             lost="share of testable area whose trend is significant in V310 and no longer significant after splicing; not part of the protocol criterion, reported beside it",
             changed="the area whose significance changes in any way is the sum of the two")


def window_block(ctx, rd, decision):
    """Post hoc, 2024-2025 only (amendment A27), beside the registered window. The registered rows must equal the decision table."""
    b, a, st = rd("s16_window_bias"), rd("s16_decision_areas"), rd("s16_year_steps")
    P = {(d["candidate"], d["formula"], d["variant"], d["geography"]): d for d in decision}
    for r in a[a.window == "registered"].itertuples():
        d = P[r.candidate, r.formula, r.variant, r.geography]
        assert all(abs(getattr(r, k) - d[k]) < 1e-6 for k in ("pass_area", "bias_ok_area", "C_ok_area", "cross_ok_area", "assessed_area")), r
    s = b[(b.window == "2024-2025") & (b.geography == "all")]
    return dict(status="post hoc (amendment A27); registered metrics, limits and verdicts stay as they are", script=(CODE / "s16_two_years.py").as_posix(), bias_by_window=b.to_dict("records"), decision_areas=a.to_dict("records"), year_steps=st.to_dict("records"),
                H2_precondition_2024_2025={r.candidate: bool(r.bias_ok) for r in s.itertuples()}, H2_precondition_registered={r.candidate: bool(r.bias_ok) for r in b[(b.window == "registered") & (b.geography == "all")].itertuples()})


def main(mode):
    ctx = Ctx(mode)
    V, D = ctx.V, ctx.tables()
    rd = lambda n: pd.read_csv(D / f"{n}.csv")
    ov, dec, h1, h2, h3, un, sp, er, eu, su, cp = (rd(n) for n in ("s7_overall", "s7_decomposition", "s7_H1", "s8_H2", "s9_H3", "s7_units_test", "s8_splice", "s9_erosion", "s9_erosion_units", "s8_splice_units", "s7_completeness"))
    M = []

    def add(metric, value, unit, n, n_unit, script, tab, **k):
        M.append(dict(metric=metric, value=value, unit=unit, n=n, n_unit=n_unit, **{a: b for a, b in k.items() if b is not None}, script=(CODE / script).as_posix(), table=(D / f"{tab}.csv").as_posix()))
    choice = read(RES / "splice_choice.json")["candidates"]
    form = read(FORMULA)
    # ---- decision areas
    decision, excl = [], []
    for n in CANDS:
        q = un[un.candidate == n].copy()
        for f in FORMULAS:
            for var, new, col in (("primary", n, "source"), ("30m_C", f"{n}_30m", "total"), ("S4_corrected", f"{n}_corrected", None)):
                if var == "30m_C" and n == "VIIRS":
                    continue
                e = eu[(eu.formula == f) & (eu.new == new)][["basin", "landuse", "assessed", "cross_pct", "cross_limit_pct", "cross_ok", "erosion_change_pct"]].rename(columns=dict(assessed="cross_known"))
                z = q.merge(e, on=["basin", "landuse"], how="left")
                if var == "S4_corrected":
                    s = su[(su.candidate == n) & (su.switch == "S4") & (su.method == (choice[n]["chosen"] or choice[n]["least_bad"]))][["basin", "landuse", "mean_diff", f"C_rel_{f}"]]
                    z = z.merge(s, on=["basin", "landuse"], how="left")
                    b_ok, c_ok = z.mean_diff.abs() <= V["T"], z[f"C_rel_{f}"].abs() <= z[f"C_rel_limit_{f}"]
                    a_ok = z.mean_diff.notna() & z[f"C_rel_{f}"].notna()
                else:
                    a_ok = z.assessed.astype(bool)
                    b_ok, c_ok = z.bias_ok.astype(bool), z[f"C_rel_{col}_{f}"].abs() <= z[f"C_rel_limit_{f}"]
                x_ok = z.cross_ok == True      # noqa: E712  (missing counts as not met)
                x_known = z.cross_known == True      # noqa: E712
                ok = b_ok & c_ok & x_ok
                known = a_ok & x_known               # cover and C bias need the monthly gate, crossing the yearly one
                for geo, k in (("held", z.held), ("other", ~z.held), ("all", z.held | ~z.held)):
                    a = z.km2[k]
                    sh = lambda o: float((a * o[k]).sum() / a.sum())
                    decision.append(dict(candidate=n, formula=f, variant=var, geography=geo, units=int(k.sum()), km2=float(a.sum()), pass_area=sh(ok), bias_ok_area=sh(b_ok), C_ok_area=sh(c_ok), cross_ok_area=sh(x_ok), assessed_area=sh(known), not_assessed_area=1 - sh(known), pass_of_assessed=float((a * ok[k]).sum() / (a * known[k]).sum())))
                if f == "Yang" and var == "primary":
                    z = z.merge(eu[(eu.formula == f) & (eu.new == new)][["basin", "landuse", "cells_2024", "cells_2025"]], on=["basin", "landuse"], how="left")
                    for i, r in z.iterrows():
                        excl.append(dict(candidate=n, basin=r.basin, landuse=r.landuse, held=bool(r.held), km2=r.km2, passes=bool(ok[i]), assessed=bool(known[i]), months_used=int(r.months_used), months=int(r.months), cells_2024=r.cells_2024, cells_2025=r.cells_2025, bias=r.bias, bias_ok=bool(b_ok[i]), C_rel=r[f"C_rel_source_{f}"], C_ok=bool(c_ok[i]), cross_pct=r.cross_pct, cross_ok=bool(x_ok[i]), unsuitable_for_trend=bool(r.signal_flag == True)))      # noqa: E712
    ctx.table("s10_decision_areas", decision)
    # ---- how much land each statement covers
    c, u, acc = ctx.cells, Units(ctx.cells, ctx.keep), []
    static = np.bincount(np.maximum(c.ucode, 0), minlength=len(c.units))
    small = (c.unit >= 0) & (static[c.ucode] < 100)
    for geo, k in (("all", ctx.keep), ("held", ctx.held)):
        tot = float(c.w[k].sum())
        q = np.isin(u.basin, ctx.held_ids) if geo == "held" else np.ones(u.n, bool)
        acc.append(dict(geography=geo, area="all assessable land (water, urban and mining removed)", km2=tot, share_of_land=1.))
        acc.append(dict(geography=geo, area="cells without a dominant land use or basin (state totals only)", km2=float(c.w[k & (c.unit < 0)].sum()), share_of_land=float(c.w[k & (c.unit < 0)].sum()) / tot))
        acc.append(dict(geography=geo, area="basin x land-use groups with fewer than 100 cells", km2=float(c.w[k & small].sum()), share_of_land=float(c.w[k & small].sum()) / tot))
        acc.append(dict(geography=geo, area=f"qualified units ({int(q.sum())})", km2=float(u.area[q].sum()), share_of_land=float(u.area[q].sum()) / tot))
        for n in CANDS:
            d = next(r for r in decision if (r["candidate"], r["formula"], r["variant"], r["geography"]) == (n, "Yang", "primary", geo))
            acc.append(dict(geography=geo, area=f"{n}: units assessed in every part of the decision rule", km2=d["km2"] * d["assessed_area"], share_of_land=d["km2"] * d["assessed_area"] / tot, not_assessed_share_of_units=d["not_assessed_area"]))
    ctx.table("s10_area_accounting", acc)
    ctx.table("s10_units_pass_fail", excl)
    P = {(d["candidate"], d["formula"], d["variant"], d["geography"]): d for d in decision}
    rec = {}
    for n in CANDS:
        com = bool(cp[(cp["product"] == n) & (cp.period == "test")].ok.iloc[0])
        spl = choice[n]["chosen"] is not None
        d = P[n, "Yang", "primary", "held"]
        al = P[n, "Yang", "primary", "all"]
        rec[n] = dict(pass_area_held_out=d["pass_area"], pass_area_all_NSW=al["pass_area"], assessed_area_held_out=d["assessed_area"], assessed_area_all_NSW=al["assessed_area"], pass_of_assessed_held_out=d["pass_of_assessed"], pass_of_assessed_all_NSW=al["pass_of_assessed"], completeness_met=com, usable_splice_method=choice[n]["chosen"], tier=tier(d["pass_area"], com, spl), modis_dependency=DEP[n], upstream=UP[n],
                      dependency_gate="at most conditional recommendation", tier_with_other_settings={f"{f}|{v}": dict(pass_area=P[n, f, v, "held"]["pass_area"], tier=tier(P[n, f, v, "held"]["pass_area"], com, spl)) for f in FORMULAS for v in ("primary", "30m_C", "S4_corrected") if (n, f, v, "held") in P})
    primary = [n for n in CANDS if rec[n]["tier"] == "may serve as primary"]
    # ---- metrics
    for r in ov.itertuples():
        for m, v, u, lim, ok, lo, hi in (("cover mean bias", r.bias, "percentage points", V["T"], r.bias_ok, r.bias_lo, r.bias_hi), ("cover pixel RMSD", r.rmsd, "percentage points", V["pixel_rmsd"], r.rmsd_ok, None, None), ("skill against 2001-2015 climatology", r.skill, "1", 0, r.skill_ok, r.skill_lo, r.skill_hi)):
            add(m, v, u, r.n_cell_months, "500 m cell-months", "s7_agreement.py", "s7_overall", candidate=r.candidate, period=r.period, geography=r.geography, limit=lim, within_limit=bool(ok), ci98_3=None if lo is None else [lo, hi], basins=int(r.basins), blocks=int(r.blocks))
    for r in dec[dec.period == "test"].itertuples():
        for k in ("source", "resolution", "resolution_noise_corrected", "total", "total_noise_corrected"):
            v = getattr(r, f"{k}_rel", np.nan)
            if np.isfinite(v):
                add(f"C {k.replace('_', ' ')} effect, relative to C(V310)", v, "fraction", r.n_cell_months, "500 m cell-months", "s7_agreement.py", "s7_decomposition", candidate=r.candidate, period="test", geography=r.geography, formula=r.formula, absolute=getattr(r, f"{k}_abs"), limit=r.limit_rel, within_limit=bool(abs(v) <= r.limit_rel), ci98_3=[getattr(r, f"{k}_rel_lo"), getattr(r, f"{k}_rel_hi")])
    for r in cp.itertuples():
        add("monthly valid coverage, median", r.median, "share of land cells", r.months, "months", "s7b_extra.py", "s7_completeness", candidate=r.product, period=r.period, minimum=r.minimum, minimum_month=r.minimum_month, within_limit=bool(r.ok))
    for r in sp[sp.geography == "all"].itertuples():
        base = dict(candidate=r.candidate, switch=r.switch, method=r.method)
        add("splice: area passing all switch tests", r.pass_area, "share of unit area", r.units, "units", "s8_splice.py", "s8_splice", **base, limit=.9, within_limit=bool(r.pass_area >= .9), assessed_area=r.assessed_area, pass_of_assessed=r.pass_of_assessed, with_dependent_trend_test=r.pass_area_dep)
        add("splice: mean jump", r.mean_jump, "percentage points", r.units, "units", "s8_splice.py", "s8_splice", **base, limit=V["T"], mean_absolute=r.mean_abs_jump, area_within_limit=r.jump_ok_area)
        for t, name in (("", "registered test (false-positive rate too high when years are correlated)"), ("_dep", "test that keeps serial dependence (post hoc)")):
            g = r._asdict()
            add("splice: area with a newly significant or reversed trend against V310", g[f"spurious_area{t}"], "share of testable unit area", r.units, "units", "s8_splice.py", "s8_splice", **base, trend_test=name, limit=r.spurious_limit, within_limit=bool(g[f"spurious_area{t}"] <= r.spurious_limit and g[f"reversal_area{t}"] == 0),
                ci98_3=[g[f"spurious_lo{t}"], g[f"spurious_hi{t}"]], resampling="basins and same-season 3-month blocks of the post-switch difference", valid_replicates=int(g[f"valid_replicates{t}"]), reversal_area=g[f"reversal_area{t}"], testable_area=g[f"testable_area{t}"], significant_in_V310=g[f"significant_ref_area{t}"])
            add("splice: area where a trend significant in V310 is no longer significant", g[f"lost_area{t}"], "share of testable unit area", r.units, "units", "s8_splice.py", "s8_splice", **base, trend_test=name, ci98_3=[g[f"lost_lo{t}"], g[f"lost_hi{t}"]], resampling="basins and same-season 3-month blocks of the post-switch difference", testable_area=g[f"testable_area{t}"], significant_in_V310=g[f"significant_ref_area{t}"], note="not part of the protocol criterion")
        add("splice: mean absolute trend-slope difference", r.mean_abs_slope_diff, "percentage points per year", r.units, "units", "s8_splice.py", "s8_splice", **base, limit=r.slope_limit, area_within_limit=r.slope_ok_area)
        if r.switch == "S1":
            add("splice: recovery amplitude, spliced minus reference", r.amp_new - r.amp_ref, "percentage points", r.units, "units", "s8_splice.py", "s8_splice", **base, limit=V["T"], area_within_limit=r.amp_ok_area, reference_amplitude=r.amp_ref)
            add("splice: recovery time, spliced minus reference", r.time_diff, "months", r.units, "units", "s8_splice.py", "s8_splice", **base, limit=2, area_within_limit=r.time_ok_area, assessed_area=r.time_assessed_area, within_limit_of_assessed=r.time_ok_of_assessed, reference_time=r.time_ref)
    for r in er[(er.geography == "all") & (er.year.astype(str).isin(["mean", "2024", "2025", "to_2026_11", "2024_actual_R", "2024_mean_R_same_cells"]))].itertuples():
        base = dict(formula=r.formula, year=str(r.year), reference=r.reference, new=r.new)
        g = r._asdict()
        cols = list(er.columns)
        val = dict(zip(cols, list(r)[1:]))
        for m, k, u, lim, ok in (("annual erosion change", "erosion_change_pct", "%", "erosion_limit_pct", "erosion_ok"), ("area above 0.5 t/ha/yr, change", "exceed_change_pts_0.5", "percentage points of area", "exceed_limit_pts", "exceed_ok"), ("area crossing 0.5 t/ha/yr", "cross_pct_0.5", "% of area", "cross_limit_pct", "cross_ok"), ("hotspot Dice, top 5 %", "dice_hot5", "1", "dice_limit", "hotspot_ok")):
            extra = dict(erosion_ref=val["erosion_ref"], erosion_new=val["erosion_new"]) if k == "erosion_change_pct" else dict(up=val["up_pct_0.5"], down=val["down_pct_0.5"]) if k == "cross_pct_0.5" else dict(reference_share=val["exceed_ref_pct_0.5"], change_at_0_2=val["exceed_change_pts_0.2"]) if k.startswith("exceed") else dict(top10=val["dice_hot10"])
            add(m, val[k], u, val["km2"], "km2 assessed", "s9_erosion.py", "s9_erosion", **base, limit=val[lim], within_limit=bool(val[ok]) if r.reference == "V310" else None, **extra)
    if ctx.final:
        two = window_block(ctx, rd, decision)
        for r in two["bias_by_window"]:
            if r["window"] != "registered":
                base = dict(candidate=r["candidate"], period=r["window"], geography=r["geography"], basins=r["basins"], blocks=r["blocks"], status="post hoc")
                add("cover mean bias", r["bias"], "percentage points", r["n_cell_months"], "500 m cell-months", "s16_two_years.py", "s16_window_bias", **base, limit=r["limit"], within_limit=bool(r["bias_ok"]), ci98_3=[r["bias_lo"], r["bias_hi"]])
                for f in FORMULAS:
                    add("C source effect, relative to C(V310)", r[f"C_source_rel_{f}"], "fraction", r["n_cell_months"], "500 m cell-months", "s16_two_years.py", "s16_window_bias", **base, formula=f, limit=r[f"C_limit_rel_{f}"], within_limit=bool(abs(r[f"C_source_rel_{f}"]) <= r[f"C_limit_rel_{f}"]), ci98_3=[r[f"C_source_rel_{f}_lo"], r[f"C_source_rel_{f}_hi"]])
        for r in two["decision_areas"]:
            if r["window"] == "2024-2025":
                add("area meeting all three limits, cover and C bias of 2024-2025 only", r["pass_area"], "share of unit area", r["units"], "units", "s16_two_years.py", "s16_decision_areas", candidate=r["candidate"], formula=r["formula"], variant=r["variant"], geography=r["geography"], bias_ok_area=r["bias_ok_area"], C_ok_area=r["C_ok_area"], cross_ok_area=r["cross_ok_area"], status="post hoc")
        for r in rd("s16_dea_observations").itertuples():
            add("clear DEA observations per pixel and month", r.mean_observations, "observations", r.months, "months", "s16_two_years.py", "s16_dea_observations", candidate="DEA", period=r.period, geography=r.geography, pixels_observed=r.pixels_observed, pixels_with_3_or_more=r.pixels_with_3)
    yr = rd("s9_crossing_by_year")
    for r in yr[(yr.basis == "mean of 2024 and 2025 shares")].itertuples():
        add("area crossing 0.5 t/ha/yr, mean of the yearly shares", r.cross_pct, "% of area", r.km2_assessed, "km2 assessed", "s9_erosion.py", "s9_crossing_by_year", formula=r.formula, year="2024 and 2025", reference="V310", new=r.new, limit=r.cross_limit_pct, within_limit=bool(r.cross_ok), up=r.up_pct, down=r.down_pct)
    fs = pd.read_csv(TAB / "s1_formula_summary.csv")
    for r in fs.itertuples():
        add("SEED annual C reproduction", r.rel_diff_of_means, "relative difference of statewide means", r.years, "years", "s1_formula.py", "s1_formula_summary", formula=r.formula, algorithm=r.algorithm, use=r.use, geography="non-held-out basins", share_within_10pct=r.share_within_10pct, share_within_tolerance=r.share_within_tol, spearman=r.spearman, all_three_met=bool(r.all_three))
    if ctx.final:
        for r in rd("s7_seed_monthly_summary").itertuples():
            add("SEED monthly C check", r.median_rel_diff_of_means, "median relative difference of statewide means", r.months, "months", "s7b_extra.py", "s7_seed_monthly_summary", formula=r.formula, form=r.form, median_share_within_10pct=r.median_share_within_10pct, median_spearman=r.median_spearman, geography="all NSW", months_all_three_met=int(r.months_all_three), months_all_three_met_with_version_tolerance=int(r.months_all_three_tolerance), version_tolerance_added_afterwards=r.tolerance, months_mean_within_5pct=int(r.months_mean_ok), months_90pct_of_cells_within_10pct=int(r.months_cells_ok_10pct), months_rank_correlation_met=int(r.months_rank_ok))
        r = rd("s7_noaa21").iloc[0]
        add("NOAA-21 minus NOAA-20 cover, same model", r.state_mean_diff, "percentage points", int(r.units), "units", "s7b_extra.py", "s7_noaa21", rmsd=r.state_rmsd, worst_unit=r.worst_unit_abs, limit=V["T"], within_limit=bool(r.share_area_within_T == 1))
    for r in pd.read_csv(TAB / "s3_band_sensitivity.csv").itertuples():
        add("VIIRS 1 km band sensitivity, selection RMSE", r.selection_rmse, "percentage points", int(r.cell_months), "1 km cell-months", "s3b_bands.py", "s3_band_sensitivity", bands=r.bands, structure=r.structure, target=r.target, change_from_M11=r.rmse_change_from_adding_M11)
    for r in pd.read_csv(TAB / "s3_viirs_structures.csv").itertuples():
        add("VIIRS model selection RMSE 2022-2023", r.selection_rmse, "percentage points", int(ctx.cells.sel.sum()) * 24, "500 m cell-months (upper bound, before missing data)", "s3_viirs.py", "s3_viirs_structures", structure=r.structure, seed=int(r.seed), cv_rmse=r.cv_rmse, bias=r.selection_bias)
    for r in rd("s7_field_plots").itertuples():
        add("agreement with SLATS plots (not accuracy)", r.bias, "percentage points", r.plots, "plots", "s7b_extra.py", "s7_field_plots", candidate=r.product, sample=r.sample, rmse=r.rmse, ci95=[r.bias_lo95, r.bias_hi95], sites=int(r.sites))
    for r in pd.read_csv(TAB / "s3_controls.csv").itertuples():
        add("auxiliary control: cover RMSD", r.rmsd, "percentage points", int(r.n_cell_months), "500 m cell-months", "s3c_controls.py", "s3_controls", comparison=r.comparison, period=r.period, geography=r.geography, bias=r.bias)
    # ---- key numbers under fixed names (used by reproduce.json)
    key = {}
    for n in CANDS:
        o = {g: ov[(ov.candidate == n) & (ov.period == "test") & (ov.geography == g)].iloc[0] for g in ("held", "all")}
        k = key[n] = {}
        for g, w in (("held", "held_out"), ("all", "all_nsw")):
            k[f"cover_bias_{w}"], k[f"cover_rmsd_{w}"], k[f"skill_{w}"] = o[g].bias, o[g].rmsd, o[g].skill
            for f in FORMULAS:
                r = dec[(dec.candidate == n) & (dec.period == "test") & (dec.geography == g) & (dec.formula == f)].iloc[0]
                k[f"C_source_rel_{f}_{w}"] = r.source_rel
                if n != "VIIRS":
                    k[f"C_resolution_rel_{f}_{w}"], k[f"C_resolution_noise_corrected_rel_{f}_{w}"], k[f"C_total_rel_{f}_{w}"] = r.resolution_rel, r.resolution_noise_corrected_rel, r.total_rel
        for f in FORMULAS:
            for new in [n] + ([f"{n}_30m"] if n != "VIIRS" else []):
                r = er[(er.formula == f) & (er.year.astype(str) == "mean") & (er.geography == "all") & (er.reference == "V310") & (er.new == new)].iloc[0]
                z = f"{f}{'_30m' if new != n else ''}"
                k[f"erosion_change_pct_{z}"], k[f"exceed_change_pts_{z}"], k[f"cross_pct_{z}"], k[f"dice_hot5_{z}"] = r["erosion_change_pct"], r["exceed_change_pts_0.5"], r["cross_pct_0.5"], r["dice_hot5"]
            k[f"pass_area_held_out_{f}"] = P[n, f, "primary", "held"]["pass_area"]
        for r in sp[(sp.candidate == n) & (sp.geography == "all")].itertuples():
            k[f"splice_{r.switch}_{r.method}_jump"], k[f"splice_{r.switch}_{r.method}_new_or_reversed_trend_area"], k[f"splice_{r.switch}_{r.method}_lost_trend_area"], k[f"splice_{r.switch}_{r.method}_pass_area"] = r.mean_jump, r.spurious_area, r.lost_area, r.pass_area
            k[f"splice_{r.switch}_{r.method}_new_or_reversed_trend_area_dependent_test"], k[f"splice_{r.switch}_{r.method}_lost_trend_area_dependent_test"], k[f"splice_{r.switch}_{r.method}_pass_area_dependent_test"] = r.spurious_area_dep, r.lost_area_dep, r.pass_area_dep
        for y in ("2024", "2025", "to_2026_11", "2024_actual_R"):
            r = er[(er.formula == "Yang") & (er.year.astype(str) == y) & (er.geography == "all") & (er.reference == "V310") & (er.new == n)].iloc[0]
            k[f"erosion_change_pct_Yang_{y}"], k[f"cross_pct_Yang_{y}"] = r["erosion_change_pct"], r["cross_pct_0.5"]
        k["cross_pct_Yang_mean_of_years"] = yr[(yr.formula == "Yang") & (yr.new == n) & (yr.basis == "mean of 2024 and 2025 shares")].cross_pct.iloc[0]
        k["pass_area_held_out_Yang_30m_C"] = P[n, "Yang", "30m_C", "held"]["pass_area"] if n != "VIIRS" else None
        if ctx.final:
            for r in two["bias_by_window"]:
                if r["candidate"] == n and r["geography"] in ("held", "all") and r["window"] != "registered":
                    q = f"{'held_out' if r['geography'] == 'held' else 'all_nsw'}_{r['window'].replace('-', '_').replace(' to November', '')}"
                    k[f"cover_bias_{q}"], k[f"C_source_rel_Yang_{q}"] = r["bias"], r["C_source_rel_Yang"]
            for r in two["decision_areas"]:
                if r["candidate"] == n and r["formula"] == "Yang" and r["window"] == "2024-2025" and r["geography"] in ("held", "all"):
                    k[f"pass_area_{'held_out' if r['geography'] == 'held' else 'all_nsw'}_Yang{'_30m_C' if r['variant'] == '30m_C' else ''}_2024_2025"] = r["pass_area"]
    if ctx.final:
        for r in rd("s16_dea_observations").itertuples():
            if r.geography == "all" and " " in r.period:
                key["DEA"][f"clear_observations_{r.period.split()[0]}"], key["DEA"][f"pixels_with_3_observations_{r.period.split()[0]}"] = r.mean_observations, r.pixels_with_3
    for f in FORMULAS:
        r = er[(er.formula == f) & (er.year.astype(str) == "mean") & (er.geography == "all") & (er.reference == "V310") & (er.new == "DEA")].iloc[0]
        key.setdefault("V310", {})[f"erosion_{f}"], key["V310"][f"exceed_pct_{f}"] = r["erosion_ref"], r["exceed_ref_pct_0.5"]
    key["thresholds"] = {q: V[q] for q in ("V", "S", "T", "pixel_rmsd")}
    # ---- hypotheses
    v1 = {r.candidate: r.verdict for r in h1[(h1.period == "test") & (h1.geography == "held") & (h1.cover_classes_by == "mean_of_both")].itertuples()}
    v3 = {f: {r.candidate: r.verdict for r in h3[h3.formula == f].itertuples()} for f in FORMULAS}
    comb = lambda d: d["DEA"] if d["DEA"] == d["fusion"] else "depends on the data source"
    hyp = dict(H1=dict(verdict=comb(v1), by_candidate=v1, table="s7_H1.csv", rows=h1[(h1.period == "test") & (h1.geography == "held")].to_dict("records")),
               H2=h2_block(h2),
               H3=dict(verdict=comb(v3["Yang"]), by_candidate=v3["Yang"], note="intervals resample basins of all NSW; the registered interval keeps the hotspot limits of the full sample, columns ending in redefined find them again in every replicate", other_formulas={f: v3[f] for f in FORMULAS if f != "Yang"}, table="s9_H3.csv", rows=h3.to_dict("records")))
    out = dict(run_id=RUN, mode=mode, generated_utc=now(), status="method sensitivity only: the SEED C benchmark was not reproduced with either registered formula" if not form["reproduced"] else "benchmark reproduced",
               timeline=dict(thresholds_frozen=read(THRESH)["frozen_utc"], code_frozen=read(FREEZE)["utc"] if FREEZE.exists() else None, test_opened=read(OPENED)["utc"] if OPENED.exists() else None),
               hashes=dict(protocol=sha(REQ / "protocol.json"), thresholds=sha(THRESH), formula=sha(FORMULA), code_freeze=sha(FREEZE) if FREEZE.exists() else None),
               thresholds={k: V[k] for k in ("V", "S", "T", "pixel_rmsd", "completeness", "signal_flag")}, benchmark=dict(reproduced=form["reproduced"], main_formula=form["main_formula"], best_registered=form["best_registered"], confirmation=form["confirmation"], back_inferred=form["back_inferred"]),
               hypotheses=hyp, decisions=dict(by_candidate=rec, may_serve_as_primary=primary, statement="no candidate meets the frozen rule for a primary source" if not primary else "see by_candidate", backup_rule="fusion and DEA share the GA upstream and cannot back each other up"),
               splice_choice=choice, seeds=SEEDS, definitions=TERMS, key=key, metrics=M)
    dest = RES / "results.json" if ctx.final else ctx.out / "results.json"
    if ctx.final:
        num = lambda n: json.loads(rd(n).to_json(orient="records"))
        out["trend_test"] = {k: v for k, v in read(RES / "trend_test.json").items() if k not in ("utc", "run")}
        out["splice_recheck"] = {k: v for k, v in read(RES / "splice_recheck.json").items() if k not in ("utc", "run")}
        out["area_accounting"], out["crossing_by_year"], out["actual_R_windows"] = num("s10_area_accounting"), num("s9_crossing_by_year"), num("s9_actual_R_windows")
        out["dea_definition"] = dict(status="four months of 2020, fit geography; not transferable to 2024-2026", script=(CODE / "s14_dea_definition.py").as_posix(), cover_and_C=num("s14_dea_definition"), erosion=num("s14_dea_definition_erosion"), units=num("s14_dea_definition_units"))
        out["two_year_window"] = two
        out["hypotheses"]["H2"]["precondition_with_2024_2025_only"] = two["H2_precondition_2024_2025"]
        out["dea_observations"] = dict(status="protocol section 8, item 5; added with amendment A30", script=(CODE / "s16_two_years.py").as_posix(), rows=num("s16_dea_observations"))
        g = rd("s7_groups")
        g = g[(g.period == "test") & g.group.str.fullmatch(r"C_\w+_bin")]
        out["C_bias_by_cover_class"] = [dict(candidate=r.candidate, geography=r.geography, formula=r.group.split("_")[1], cover_class=r.level, absolute=r.bias, relative=r.rel) for r in g.itertuples()]
        out["area_excluded_for_long_gaps"] = num("s9_excluded")
        out["strata"] = dict(script=(CODE / "s15_strata.py").as_posix(), trends=num("s15_strata_trends"), beyond_2_points=num("s15_signal_area"))
        out["exploratory"] = dict(status="written after the test period was opened (amendments A15, A17 and A24); replaces no registered metric or verdict", script=(CODE / "s12_baseline.py").as_posix(),
                                  low_cover_events=[r for r in num("s12_low_cover_events") if r["month"] >= "2018"], erosion_without_events=num("s12_erosion_without_events"), bias_change=num("s12_bias_change"),
                                  end_year_script=(CODE / "s13_end_year.py").as_posix(), trend_significance_by_end_year=num("s13_end_year"), version_background_by_end_year=num("s13_version_background"))
        ex = read(RES / "extra_notes.json") if (RES / "extra_notes.json").exists() else {}
        cur, f = code_hashes(), read(FREEZE)["code"]
        out["code_changed_after_freeze"] = [k for k in cur if f.get(k) != cur[k]]
        out["amendments"] = read(RES / "amendments.json")
        out.update(ex)
    save(dest, out)
    log("metrics", len(M), "H1", hyp["H1"]["verdict"], v1, "H2", hyp["H2"]["by_candidate"], "H3", v3)
    for n in CANDS:
        log(n, {k: rec[n][k] for k in ("pass_area_held_out", "pass_area_all_NSW", "completeness_met", "usable_splice_method", "tier")}, {k: round(v["pass_area"], 3) for k, v in rec[n]["tier_with_other_settings"].items()})


if __name__ == "__main__":
    main(sys.argv[1])
