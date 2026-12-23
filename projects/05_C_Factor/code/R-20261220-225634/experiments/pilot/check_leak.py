"""Leakage and restart test on the simulated data.

Makes a copy in which every held-out cell holds garbage and no file of the test period exists, starts the 30 m step, kills it
half way, starts again, and runs everything up to the freeze. All development results must equal those of the intact data.
    python -I check_leak.py <sim folder> <finished pilot output> <work folder> <report folder>
"""
import sys, os, shutil, subprocess, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from concurrent.futures import ProcessPoolExecutor
from core import *


def spoil(a):
    src, dst, held = a
    with rio.open(src) as d:
        v, prof = d.read(), d.profile
        if d.shape == held.shape:
            m = held
        else:           # 30 m lattice: garbage in every pixel whose centre lies in a held-out cell
            from fine import nodes, assign
            import simulate as sim
            idx = np.empty(d.shape, "int32")
            assign(*nodes(d.transform, d.crs, sim.Grid, 0, 0, *d.shape), *d.shape, np.where(held, 1, 0).astype("int32"), idx)
            m = idx == 1
    v[:, m] = {"uint8": 7, "int16": 1234}.get(v.dtype.name, 9.9)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with rio.open(dst, "w", **prof) as d:
        d.write(v)


if __name__ == "__main__":
    S, O, W, D = map(Path, sys.argv[1:5])
    sim2, out = W / "sim_spoiled", W / "out_spoiled"
    if W.exists():
        sys.exit("the work folder must not exist yet")
    held = rio.open(S / "spatial/split.tif").read(2) > 0
    jobs, skipped = [], 0
    for p in S.rglob("*.*"):
        q = sim2 / p.relative_to(S)
        month = p.stem if re.fullmatch(r"\d{4}-\d\d", p.stem) else None
        if month and month >= "2024-01" and p.parent.name != "R":
            skipped += 1
        elif p.suffix == ".tif" and (month or p.parent.name == "SEED_C") and p.parent.name != "R":
            jobs.append((str(p), str(q), held))
        else:
            q.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, q)
    with ProcessPoolExecutor(40) as ex:
        list(ex.map(spoil, jobs, chunksize=8))
    env = dict(os.environ, AIP_SIM=str(sim2.resolve()), AIP_OUT=str(out.resolve()))
    here = Path(__file__).resolve().parent
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(here / "pipeline.py"), str(here / "config_pilot.json")]
    # Interrupt the 30 m step once some months are finished
    import psutil
    p = subprocess.Popen(cmd + ["fine"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fold = out / "checkpoints/fine/dev"
    while p.poll() is None and len(list(fold.rglob("[12]*[0-9].npz"))) < 20:
        time.sleep(.05)
    for c in [*psutil.Process(p.pid).children(recursive=True), psutil.Process(p.pid)] if p.poll() is None else []:
        c.kill()
    p.wait()
    before = len([x for x in fold.rglob("*.npz") if "tmp" not in x.name])
    # An evaluation stage must refuse to run before the opening
    refused = subprocess.run(cmd + ["evaluate"], env=env, capture_output=True, text=True)
    r = subprocess.run([sys.executable, "-I", "-B", str(here / "run_all.py"), "--sim", str(sim2), "--out", str(out)], capture_output=True, text=True)
    print(r.stdout[-700:], r.stderr[-700:])
    drop = lambda x: {k: v for k, v in x.items() if k not in ("utc",)}
    same = {f: drop(read(out / f)) == drop(read(O / f)) for f in ("formula.json", "thresholds.json", "noise.json", "viirs.json", "splice_choice.json")}
    same["splice_dev.csv"] = (out / "tables/splice_dev.csv").read_bytes() == (O / "tables/splice_dev.csv").read_bytes()
    n, bad = 0, 0
    keep = ~held[np.nonzero(np.ones_like(held))]
    for q in fold.rglob("*.npz"):
        if "tmp" in q.name:
            continue
        a, b = np.load(q), np.load(O / "checkpoints/fine/dev" / q.relative_to(fold))
        n += 1
        bad += any(not np.array_equal(a[k][keep], b[k][keep], equal_nan=True) for k in a.files)
    rep = dict(spoiled_files=len(jobs), test_files_left_out=skipped, months_done_before_kill=before, months_total=n, fine_checkpoints_different=bad, evaluate_refused="PermissionError" in refused.stderr, equal_results=same,
               stopped_before_opening=not (out / "test_opened.json").exists())
    rep["passed"] = bool(all(same.values()) and not bad and rep["evaluate_refused"] and 0 < before < n and rep["stopped_before_opening"])
    save(D / "leak_restart.json", rep)
    print(json.dumps(clean(rep), indent=1))
