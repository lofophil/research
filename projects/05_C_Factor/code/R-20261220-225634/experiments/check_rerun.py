"""Compare a rerun in another folder with the main results, number by number.

    python -I check_rerun.py FOLDER dev|all
dev: formula, thresholds, noise model, VIIRS choice, splice choice and development tables. all: also every final table and results.json key.
Writes checks/development_rerun.json or checks/full_rerun.json in the main results folder.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
SKIP = {"utc", "frozen_utc", "code_sha256", "model_sha256", "thresholds_sha256", "seconds", "script", "table", "generated_utc", "timeline", "hashes", "amendments", "code_changed_after_freeze"}


def flat(x, k=""):
    if isinstance(x, dict):
        for a, b in x.items():
            if a not in SKIP:
                yield from flat(b, f"{k}.{a}")
    elif isinstance(x, list):
        for i, b in enumerate(x):
            yield from flat(b, f"{k}.{i}")
    else:
        yield k, x


def number(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def compare(a, b):
    """a, b: lists of (key, value). Returns count, text differences and the largest differences between numbers."""
    a, b = dict(a), dict(b)
    text, worst, at = [k for k in a.keys() ^ b.keys()], 0., ""
    for k in a.keys() & b.keys():
        x, y = number(a[k]), number(b[k])
        if x is None or y is None:
            if a[k] != b[k]:
                text.append(k)
        elif not (np.isnan(x) and np.isnan(y)):
            d = abs(x - y) / max(abs(x), abs(y), 1e-6)
            if not d <= worst:
                worst, at = d, k
    return dict(values=len(a), non_numeric_differences=len(text), examples=text[:3], max_relative_difference=worst, at=at)


def main(folder, what):
    other, out = Path(folder), []
    for n in ["formula_freeze", "thresholds", "noise_model", "viirs_model_choice", "splice_choice"] + (["results"] if what == "all" else []):
        out.append(dict(file=f"{n}.json", **compare(flat(read(RES / f"{n}.json")), flat(read(other / f"{n}.json")))))
    for p in sorted((other / "tables").rglob("*.csv")):
        q = TAB / p.relative_to(other / "tables")
        if what == "dev" and not p.name.startswith(("s1", "s2", "s3", "s4")):
            continue
        if not q.exists():
            out.append(dict(file=f"tables/{p.name}", note="new table, not in the main results yet"))
            continue
        out.append(dict(file=f"tables/{p.relative_to(other / 'tables').as_posix()}", **compare(*[[(f"{i}.{k}", v) for i, r in enumerate(rows(f)) for k, v in r.items()] for f in (q, p)])))
    save(RES / f"checks/{'development' if what == 'dev' else 'full'}_rerun.json", dict(utc=now(), folder=other.as_posix(), scope=what, files=out))
    for r in out:
        if r.get("note") or r["max_relative_difference"] > 1e-6 or r["non_numeric_differences"]:
            print(r)
    print(len(out), "files; largest relative difference", max(r.get("max_relative_difference", 0) for r in out))


if __name__ == "__main__":
    main(*sys.argv[1:3])
