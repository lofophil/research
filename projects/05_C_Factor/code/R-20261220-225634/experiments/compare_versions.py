"""Before and after the revision: first version (v1_superseded) against the current tables, for every statement the results review asked about.

    python -I compare_versions.py        writes tables/before_after.csv
Not part of run.py, because the first version contains the errors that were corrected and is kept only as a record.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import pandas as pd
OLD = RES / "v1_superseded/tables"
C3 = ["DEA", "fusion", "VIIRS"]


def main():
    out = []
    old, new = (lambda n: pd.read_csv(OLD / f"{n}.csv")), (lambda n: pd.read_csv(TAB / f"{n}.csv"))

    def add(section, item, cand, a, b, dep=None, cause=""):
        same = a == b if isinstance(a, str) else bool(np.isclose(a, b, rtol=1e-6, atol=1e-9))
        out.append(dict(section=section, item=item, candidate=cand, before=a, after=b, after_with_dependent_test=dep, same_value=same, cause=cause))
    one = lambda d, **k: d[np.logical_and.reduce([d[a].astype(str) == str(b) for a, b in k.items()])].iloc[0]

    a, b = pd.DataFrame(read(RES / "v1_superseded/results.json")["hypotheses"]["H1"]["rows"]), new("s7_H1")
    for c in C3[:2]:
        k = dict(candidate=c, period="test", geography="held", cover_classes_by="mean_of_both")
        add("H1", "verdict", c, one(a, **k).verdict, one(b, **k).verdict)
    a, b = old("s8_H2"), new("s8_H2")
    for c in C3:
        o, r, d = one(a, candidate=c), one(b, candidate=c, test="registered", background_used="frozen"), one(b, candidate=c, test="dependent", background_used="frozen")
        add("H2", "verdict, frozen background", c, o.verdict, r.verdict, d.verdict, "trend test that keeps serial dependence")
        add("H2", "verdict, recomputed background", c, o.verdict, one(b, candidate=c, test="registered", background_used="recomputed").verdict, one(b, candidate=c, test="dependent", background_used="recomputed").verdict, "trend test that keeps serial dependence")
    a, b = old("s9_H3"), new("s9_H3")
    for f in ("Yang", "Rosewell", "SEEDlike"):
        for c in C3[:2]:
            o, r = one(a, formula=f, candidate=c), one(b, formula=f, candidate=c)
            add("H3", f"verdict, {f}", c, o.verdict, r.verdict)
            add("H3", f"hotspot shift after noise removal, {f}", c, o.hotspot_shift_noise_corrected, r.hotspot_shift_noise_corrected)
            add("H3", f"its lower bound, {f}", c, o.shift_lo_corrected, r.shift_lo_corrected)
    a, b = old("s8_splice"), new("s8_splice")
    for c in C3:
        for s in ("S1", "S2", "S3", "S4"):
            for m in ("direct", "linear", "quantile"):
                k = dict(candidate=c, switch=s, method=m, geography="all")
                o, r = one(a, **k), one(b, **k)
                add("splice", f"{s} {m}: area with a newly significant or reversed trend", c, o.spurious_area, r.spurious_area, r.spurious_area_dep, "valid-cell gate and paired months; test")
                add("splice", f"{s} {m}: area passing all switch tests", c, o.pass_area, r.pass_area, r.pass_area_dep, "valid-cell gate and paired months; test")
                if s == "S1":
                    add("splice", f"{s} {m}: area with recovery time in limit", c, o.time_ok_area, r.time_ok_area, None, "units without an assessable recovery no longer pass")
    a, b = old("s10_decision_areas"), new("s10_decision_areas")
    tier = lambda n: "not recommended" if n < .5 else ">= 50 %"
    for c in C3:
        for f in ("Yang", "Rosewell", "SEEDlike"):
            for g in ("held", "all"):
                k = dict(candidate=c, formula=f, variant="primary", geography=g)
                add("tier", f"area meeting all three limits, {f}, {g}", c, one(a, **k).pass_area, one(b, **k).pass_area, None, "valid-cell gate")
        k = dict(candidate=c, formula="Yang", variant="primary", geography="held")
        add("tier", "tier", c, tier(one(a, **k).pass_area), tier(one(b, **k).pass_area))
    a, b = old("s9_erosion"), new("s9_erosion")
    for f in ("Yang", "Rosewell", "SEEDlike"):
        for y in ("2024", "2025", "mean", "2024_actual_R", "to_2026_11"):
            for c in C3:
                k = dict(formula=f, year=y, reference="V310", new=c, geography="all")
                if y == "2024_actual_R" and f != "Yang":          # the first version had actual R for the Yang relation only
                    continue
                o, r = one(a, **k), one(b, **k)
                why = "month pairing of R and C" if y == "to_2026_11" else "actual R read on the fine grid" if y == "2024_actual_R" else ""
                for col, t in (("erosion_change_pct", "erosion change (%)"), ("cross_pct_0.5", "area crossing 0.5 t/ha/yr (%)"), ("dice_hot5", "hotspot Dice, top 5 %")):
                    add("erosion", f"{f} {y}: {t}", c, o[col], r[col], None, why)
    a, b = old("s12_erosion_without_events"), new("s12_erosion_without_events")
    for y in ("2024", "2025", "to_2026_11"):
        for q in ("all cells", "without contradicted cells"):
            for c in C3:
                k = dict(year=y, cells=q, candidate=c)
                add("low V310 values", f"{y}, {q}: erosion change (%)", c, one(a, **k).erosion_change_pct, one(b, **k).erosion_change_pct, None, "month pairing of R and C" if y == "to_2026_11" else "")
    table("before_after", out)
    d = pd.DataFrame(out)
    pd.set_option("display.width", 220, "display.max_rows", 400, "display.max_colwidth", 60)
    show = d[(d.section.isin(["H1", "H2", "tier", "low V310 values"])) | d.item.str.contains("Yang|time in limit|direct|quantile")]
    print(show.drop(columns=["cause"]).to_string())
    print(d.groupby("section").same_value.agg(["sum", "size"]))


if __name__ == "__main__":
    main()
