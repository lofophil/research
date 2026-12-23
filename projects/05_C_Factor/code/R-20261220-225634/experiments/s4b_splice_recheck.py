"""POST HOC (amendments A19, A20): the development choice of the splicing method repeated with the monthly valid-cell gate, paired months and both trend tests.

    python -I s4b_splice_recheck.py run DEA|fusion|VIIRS S1|S2|S3
    python -I s4b_splice_recheck.py choose
Same data, corrections and rule as s4_splice_dev.py (S1-S3 to 2023-12, fit geography). The frozen choice in splice_choice.json is not replaced.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from s4_splice_dev import *


def one(name, sw):
    t = time.monotonic()
    nb.set_num_threads(16)
    cells, V = Cells(), read(THRESH)["values"]
    c6, c61 = dev_v310(cells)
    ref = reference(np.asarray(c6), np.asarray(c61), END)
    u = Units(cells, cells.fit)
    ref_u = u.mean(ref, cells.w, MINCELLS)
    clim = np.stack([np.nanmean(ref_u[m:180:12], axis=0) for m in range(12)])
    allm, recs = months("2001-01", END), []
    ms, x = candidate(cells, name, sw)
    par = pickle.load(open(WORK / f"splice_par_{name}.pkl", "rb"))[sw]
    off, k = allm.index(ms[0]), ms.index(SWITCH[sw])
    x = np.asarray(x[k:])
    for method in METHODS:
        with ThreadPoolExecutor(12) as ex:
            z = np.stack(list(ex.map(lambda i: apply(x[i - k], ms[i], par, method, cells), range(k, len(ms)))))
        y = np.where(np.isfinite(z), ref[off + k:off + len(ms)], np.nan)
        z = np.where(np.isfinite(y), z, np.nan)
        o, _, _ = evaluate_paired(ref_u, u.mean(z, cells.w, MINCELLS), u.mean(y, cells.w, MINCELLS), u, sw, END, V["T"], V["trend"]["slope_points_per_year"][f"{sw}_{END}"]["limit"], clim)
        recs.append(dict(candidate=name, switch=sw, method=method, end=END, **summary_paired(o, u)))
        log(name, sw, method, {q: round(recs[-1][q], 3) for q in ("pass_area", "assessed_area", "spurious_area", "spurious_area_dep", "pass_area_dep")}, round(time.monotonic() - t))
    table(f"parts/s4b_{name}_{sw}", recs)


def choose():
    V = read(THRESH)["values"]
    recs = [r for n in CANDS for w in ("S1", "S2", "S3") for r in rows(TAB / f"parts/s4b_{n}_{w}.csv")]
    table("s4b_splice_recheck", recs)
    out = {}
    for tag, t in (("registered_test", ""), ("dependent_test", "_dep")):
        for n in CANDS:
            use = {}
            for m in METHODS:
                q = [r for r in recs if r["candidate"] == n and r["method"] == m]
                fine = [float(r[f"spurious_area{t}"]) <= V["trend"]["spurious_area_limit"] and float(r[f"reversal_area{t}"]) == 0 and float(r[f"pass_area{t}"]) >= .9 for r in q]
                use[m] = dict(usable=all(fine), switches_met=sum(fine), min_pass_area=min(float(r[f"pass_area{t}"]) for r in q), min_pass_of_assessed=min(float(r[f"pass_of_assessed{t}"]) for r in q), max_spurious_area=max(float(r[f"spurious_area{t}"]) for r in q))
            good = [m for m in METHODS if use[m]["usable"]]
            out.setdefault(tag, {})[n] = dict(methods=use, chosen=good[0] if good else None, least_bad=max(METHODS, key=lambda m: use[m]["min_pass_area"]))
    frozen = read(SPLICE)["candidates"]
    save(RES / "splice_recheck.json", dict(run=RUN, utc=now(), status="post hoc; the frozen choice in splice_choice.json stays in force", rule="as splice_choice.json; units that cannot be assessed count as not met", **out,
                                           same_outcome_as_frozen={t: {n: dict(chosen=out[t][n]["chosen"] == frozen[n]["chosen"], least_bad=out[t][n]["least_bad"] == frozen[n]["least_bad"]) for n in CANDS} for t in out}))
    for t in out:
        for n in CANDS:
            log(t, n, out[t][n])


if __name__ == "__main__":
    (TAB / "parts").mkdir(parents=True, exist_ok=True)
    one(sys.argv[2], sys.argv[3]) if sys.argv[1] == "run" else choose()
