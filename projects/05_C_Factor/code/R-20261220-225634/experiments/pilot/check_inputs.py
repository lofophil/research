"""List every input of a configuration: files present per month, and the header of one development-period file. No pixel is read.

    python -I check_inputs.py <config.json> <report folder> [--sim <folder>] [--only <path prefix>]
"""
import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
a = sys.argv[1:]
opt = {a[i]: a[i + 1] for i in range(2, len(a) - 1) if a[i].startswith("--")}
if "--sim" in opt:
    os.environ["AIP_SIM"] = opt["--sim"]
from core import *

cfg, R = load_config(a[0]), {}
only = opt.get("--only", "")
for name, q in cfg["inputs"].items():
    key = "path30" if "path30" in q else "path"
    for k in ([key] if key in q else [x for x in q if x != "split_bands"]):
        label = name if k == key else f"{name}.{k}"
        if not q[k].startswith(only):
            R[label] = dict(path=q[k], result="not looked at (outside the allowed folder)")
            continue
        if "years" in q:
            files = {str(y): Path(q[k].format(y=y)) for y in range(q["years"][0], q["years"][1] + 1)}
        elif "{m}" in q[k]:
            ms = q.get("month_list") or months(*q.get("months", ["2001-01", "2001-12"]))
            files = {m: path_of(q, m, k) for m in ms}
        else:
            files = {"static": Path(q[k])}
        miss = [m for m, p in files.items() if not p.exists()]
        e = R[label] = dict(path=q[k], files=len(files), missing=len(miss), missing_list=miss[:12], result="complete" if not miss else "files missing")
        one = [p for m, p in files.items() if p.exists() and p.suffix == ".tif" and (m == "static" or m < cfg["periods"]["test"][0])]
        if one:
            with rio.open(one[-1]) as d:
                e.update(crs=str(d.crs), shape=list(d.shape), pixel=[d.transform.a, d.transform.e], origin=[d.transform.c, d.transform.f], bands=d.count, dtype=d.dtypes[0], nodata=d.nodata)
                top = max([1, *q.get("bands", []), *(v for x, v in q.items() if x.startswith("band") and isinstance(v, int))])
                if d.count < top:
                    e["result"] = f"band {top} does not exist"
save(Path(a[1]) / ("inputs_" + Path(a[0]).stem + ".json"), R)
for k, e in R.items():
    print(k, "|", e["result"], "|", e.get("missing_list", ""), e.get("shape", ""), e.get("bands", ""), e.get("dtype", ""), e.get("nodata", ""))
