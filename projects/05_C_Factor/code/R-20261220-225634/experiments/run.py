"""One command for the whole experiment. Finished stages are skipped, so an interrupted run continues where it stopped.

    python -I run.py                everything: development, freeze, opening of the test period, final run, figures
    python -I run.py dev            formula, thresholds, VIIRS model, noise and splice choice (test period stays closed)
    python -I run.py freeze|open    freeze code and configuration; open the test period once
    python -I run.py final          everything after the opening, including results.json and figures

With AIP_OUT set (or run.py --out FOLDER ...), every output goes to that folder (it should be new and empty) and the order development -> freeze ->
opening -> final is repeated there. Large working files are deleted at the end unless KEEP_WORK=1.
"""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
if sys.argv[1:2] == ["--out"]:                 # same as setting AIP_OUT
    os.environ["AIP_OUT"] = sys.argv[2]
    del sys.argv[1:3]
import par
from common import *
C3 = ["DEA", "fusion", "VIIRS"]
F3 = ["Yang", "Rosewell", "SEEDlike"]
# (stage, commands at the same time, commands); a stage only needs the stages above it. At most 48 processes in total.
DEV = [
    ("s1", 1, ["s1_formula.py"]),
    ("inputs", 4, ["erosion.py", "s3_viirs.py cube", "s1b_registration.py", "thirty.py noise"]),
    ("s2_select", 6, ["s2_thresholds.py"] + [f"s3_viirs.py select {i}" for i in range(5)] + ["stats.py", "check_erosion.py kernel", "check_erosion.py pulse"]),
    ("s3_choose", 1, ["s3_viirs.py choose"]),
    ("s3_switch", 5, [f"s3_viirs.py switch S{i}" for i in (1, 2, 3, 4)] + ["s3_viirs.py parts", "s3b_bands.py", "s3c_controls.py"]),
    ("s4", 3, [f"s4_splice_dev.py run {c}" for c in C3]),
    ("s4_choose", 1, ["s4_splice_dev.py choose"]),
    # added after the test period was opened, development data only; they change no frozen choice
    ("s2b", 3, ["s2b_trend_test.py diagnose", "s2b_trend_test.py simulate 23", "s2b_trend_test.py simulate 26"]),
    ("s2b_choose", 1, ["s2b_trend_test.py choose"]),
    ("s4b", 3, [f"s4b_splice_recheck.py run {c} S{i}" for i in (1, 2, 3) for c in C3]),
    ("s4b_choose", 1, ["s4b_splice_recheck.py choose"])]
FINAL = [
    ("s6_v310", 1, ["s6_full.py v310 final"]),
    ("s6_inputs", 3, ["thirty.py run dea 2016-01_2021-06 14", "thirty.py run dea 2021-07_2026-11 14", "thirty.py run fusion 2016-01_2026-11 8", "s6_full.py viirs final VJ143IA4", "s6_full.py viirs final VJ243IA4"]),
    ("s6_predict", 4, ["s6_full.py check final"] + [f"s6_full.py predict final {k}" for k in ("main", "S1", "S2", "qa0", "seed1", "seed2", "seed3", "seed4", "vj2")]),
    ("analysis", 8, [f"s9_erosion.py run final {f}" for f in F3] + [f"s8_splice.py run final {c} S{i}" for c in C3 for i in (1, 2, 3, 4)]
     + [f"s7_agreement.py {k} final {c}" for k in ("acc", "sens") for c in C3] + [f"s7b_extra.py {k} final" for k in ("complete", "noaa21", "seed", "plots", "curve", "version")]),
    ("s7_report", 1, ["s7_agreement.py report final"]),
    ("s8_s9_report", 2, ["s8_splice.py report final", "s9_erosion.py report final"]),
    ("s12", 3, ["s12_baseline.py final", "check_s3_model.py", "s16_two_years.py final"]),
    ("s13_s14_s15", 6, [f"s13_end_year.py run final {c} S{i}" for c in C3 for i in (1, 2, 3, 4)] + ["s13_end_year.py background final"] + [f"s15_strata.py run final {c}" for c in C3] + [f"s14_dea_definition.py month final 2020-{m}" for m in ("01", "04", "07", "10")]),
    ("reports", 3, ["s13_end_year.py report final", "s14_dea_definition.py report final", "s15_strata.py report final"]),
    ("s10", 1, ["s10_results.py final"]),
    ("figures", 2, ["s11_figures.py final", "check_headline.py"])]
DONE = WORK / "run"


def stages(todo):
    from concurrent.futures import ThreadPoolExecutor
    par.LOGS.mkdir(parents=True, exist_ok=True)
    DONE.mkdir(parents=True, exist_ok=True)
    for name, n, cmds in todo:
        if (DONE / f"{name}.done").exists():
            continue
        t = time.monotonic()
        with ThreadPoolExecutor(n) as ex:
            codes = list(ex.map(par.run, cmds))
        if any(codes):
            raise SystemExit(f"stage {name} failed; finished stages are kept, run the same command again to continue")
        (DONE / f"{name}.done").write_text(f"{now()} {time.monotonic() - t:.0f} s\n")
        print(f"== {name} {time.monotonic() - t:.0f} s", flush=True)


if __name__ == "__main__":
    what, t0 = (sys.argv[1] if len(sys.argv) > 1 else "all"), time.monotonic()
    if AIP_OUT:
        RES.mkdir(parents=True, exist_ok=True)
    if what in ("dev", "all"):
        stages(DEV)
    if what in ("freeze", "all"):
        stages([("freeze", 1, ["s5_freeze.py freeze"])])
    if what in ("open", "all"):
        stages([("open", 1, ["s5_freeze.py open"])])
    if what in ("final", "all"):
        stages(FINAL)
        if AIP_OUT and os.environ.get("KEEP_WORK") != "1":
            import shutil
            for d in ("cubes", "m30", "fine", "final"):
                shutil.rmtree(WORK / d, ignore_errors=True)
    print(f"finished {what} in {(time.monotonic() - t0) / 60:.1f} min")
