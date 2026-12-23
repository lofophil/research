"""Run independent parts at the same time and log every command with its exit code and duration.

    python -I par.py [-j N] "s3_viirs.py select 0" "s3_viirs.py select 1" ...
At most N parts run together (default 6). Output of each part goes to scratch/experiment/logs; the tail is printed.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import subprocess, shlex
from concurrent.futures import ThreadPoolExecutor
LOGS = WORK / "logs"


def run(cmd):
    a = shlex.split(cmd)
    t, start = time.monotonic(), now()
    name = "_".join(a).replace(".py", "").replace("/", "-").replace("\\", "-")[:80]
    p = LOGS / f"{start.replace(':', '')[:17]}_{name}.log"
    with open(p, "w", encoding="utf-8") as f:
        r = subprocess.run([sys.executable, "-B", "-I", "-X", "utf8", str(CODE / a[0])] + a[1:], stdout=f, stderr=subprocess.STDOUT)
    rec = dict(cmd=f"python -B -I -X utf8 {(CODE / a[0]).as_posix()} {' '.join(a[1:])}".strip(), exit=r.returncode, start_utc=start, seconds=round(time.monotonic() - t, 1), log=p.as_posix())
    with open(WORK / "commands.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tail = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-(3 if r.returncode == 0 else 25):]
    print(f"[{rec['exit']}] {rec['seconds']}s {cmd}\n   " + "\n   ".join(x[:1500] for x in tail), flush=True)
    return r.returncode


if __name__ == "__main__":
    LOGS.mkdir(parents=True, exist_ok=True)
    a, n = sys.argv[1:], 6
    if a[0] == "-j":
        n, a = int(a[1]), a[2:]
    with ThreadPoolExecutor(n) as ex:
        codes = list(ex.map(run, a))
    raise SystemExit(max(map(abs, codes)))
