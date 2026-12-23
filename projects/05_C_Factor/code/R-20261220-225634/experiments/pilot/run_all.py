"""Run the pipeline stages in order; stages that do not depend on each other run at the same time.

    python -I run_all.py --config config_pilot.json --out <folder> [--sim <folder>] [--open-test] [--from <wave>]
Without --open-test the run stops after the freeze. Finished checkpoints are reused, so an interrupted run can be repeated.
"""
import argparse, os, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
WAVES = [["cubes", "fine"], ["formula", "thresholds", "viirs"], ["splice"], ["freeze"], ["open"], ["cubes", "fine"], ["viirs_open"], ["evaluate", "splice_open", "erosion", "extra"], ["judge"]]

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--config", default="config_pilot.json")
    a.add_argument("--out")
    a.add_argument("--sim")
    a.add_argument("--open-test", action="store_true")
    a.add_argument("--from", dest="start", type=int, default=0)
    a = a.parse_args()
    env = dict(os.environ)
    if a.out:
        env["AIP_OUT"] = str(Path(a.out).resolve())
    if a.sim:
        env["AIP_SIM"] = str(Path(a.sim).resolve())
    out = Path(env.get("AIP_OUT", Path("08_Results/R-20261220-225634/experiments")))
    os.environ["AIP_OUT"] = env["AIP_OUT"] = str(out)
    sys.path.insert(0, str(HERE))
    from core import out_dir
    out_dir()                 # refuses a folder with results of other code before anything is written
    (out / "logs").mkdir(parents=True, exist_ok=True)
    cfg = a.config if Path(a.config).exists() else str(HERE / a.config)
    for i, wave in enumerate(WAVES):
        if i < a.start:
            continue
        if i == WAVES.index(["open"]) and not a.open_test:
            print("stopped after the freeze; the test period stays closed")
            break
        t = time.monotonic()
        ps = []
        for s in wave:
            fh = open(out / "logs" / f"{i}_{s}.log", "w", encoding="utf-8")
            ps.append((s, fh, subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "pipeline.py"), cfg, s], env=env, stdout=fh, stderr=subprocess.STDOUT)))
        bad = [s for s, fh, p in ps if p.wait() != 0]
        for *_, fh, _ in ps:
            fh.close()
        print(f"wave {i} {wave}: {time.monotonic() - t:.1f} s", "FAILED " + str(bad) if bad else "ok", flush=True)
        if bad:
            for s in bad:
                print("---", s, "\n" + "\n".join((out / "logs" / f"{i}_{s}.log").read_text(encoding="utf-8").splitlines()[-14:]))
            sys.exit(1)
