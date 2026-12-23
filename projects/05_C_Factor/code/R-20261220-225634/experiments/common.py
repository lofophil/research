"""Shared paths, cell index, loaders, C formulas and guards for the experiment step.

Cells: every V310 500 m cell inside NSW with a non-zero land-use group (split band 1 and landuse.tif), in row-major
order. All cubes are months x cells. Weights are eligible_area_m2 (water, urban and mining sub-cells already removed).
Test months (2024-01 onwards) and held-out basins stay closed until test_open() finds a valid freeze record.
"""
import sys, os, json, csv, hashlib, time
from pathlib import Path
from datetime import datetime, timezone
RUN = "R-20261220-225634"


def _root():
    """Project root: the first folder at or above the working folder or this file that holds the protocol and the data."""
    for d in [Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents]:
        if (d / "00_Requirements" / RUN).is_dir() and (d / "02_Processed_Data" / RUN).is_dir():
            return d
    raise SystemExit("project root not found")


if os.environ.get("AIP_OUT"):
    os.environ["AIP_OUT"] = str(Path(os.environ["AIP_OUT"]).resolve())
os.chdir(_root())
CODE = Path("04_Code") / RUN / "experiments"
DATACODE = Path("04_Code") / RUN / "data"
DATA = Path("02_Processed_Data") / RUN
RAW = Path("01_Raw_Data")
REQ = Path("00_Requirements") / RUN
# AIP_OUT: a new, empty folder that receives everything a re-run writes (tables, figures and working files).
AIP_OUT = os.environ.get("AIP_OUT")
RES = Path(AIP_OUT) if AIP_OUT else Path("08_Results") / RUN / "experiments"
TAB = RES / "tables"
WORK = RES / "_work" if AIP_OUT else Path("12_Logs") / RUN / "scratch/experiment"
FIG = RES / "figures" if AIP_OUT else Path("05_Images") / RUN / "figures"
THRESH = RES / "thresholds.json"
FORMULA = RES / "formula_freeze.json"
FREEZE = RES / "code_freeze.json"
OPENED = RES / "test_opened.json"
assert REQ.is_dir(), "run from the project root"
os.environ.update(GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", PROJ_NETWORK="OFF",
                  OPENBLAS_NUM_THREADS=os.environ.get("OPENBLAS_NUM_THREADS", "16"), GDAL_CACHEMAX="1024")
import numpy as np
import rasterio as rio

SEEDS = [20261222, 20261223, 20261224, 20261225, 20261226]
LU = {1: "protected_forest", 2: "native_grazing", 3: "modified_grazing", 4: "dry_cropping", 5: "irrigated_horticulture", 6: "mixed_total_only"}
SEASON = {12: 0, 1: 0, 2: 0, 3: 1, 4: 1, 5: 1, 6: 2, 7: 2, 8: 2, 9: 3, 10: 3, 11: 3}
SEASON_NAMES = ["DJF", "MAM", "JJA", "SON"]
BINS = [30, 50, 70, 90]
BIN_NAMES = ["<30", "30-50", "50-70", "70-90", ">=90"]
SWITCH = {"S1": "2020-03", "S2": "2021-09", "S3": "2022-06", "S4": "2024-01"}
CLIP = 110


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def clean(x):
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else float(f"{float(x):.8g}")
    return x


def save(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(clean(obj), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def rows(p):
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def table(name, recs):
    """Write a CSV below tables/. Floats are kept to 8 significant digits."""
    TAB.mkdir(parents=True, exist_ok=True)
    p = TAB / f"{name}.csv"
    recs = [clean(r) for r in recs]
    fields = list(dict.fromkeys(k for r in recs for k in r))
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(recs)
    os.replace(tmp, p)
    return p.as_posix()


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def months(a, b):
    y, m = int(a[:4]), int(a[5:])
    out = []
    while f"{y}-{m:02d}" <= b:
        out.append(f"{y}-{m:02d}")
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def season(m):
    return SEASON[int(m[5:])]


ALL = months("2001-01", "2026-11")


# ---------------------------------------------------------------- guards
def code_hashes():
    return {p.name: sha(p) for p in sorted(CODE.glob("*.py"))}


def test_open():
    """True only when thresholds, code and configuration were frozen and the opening was recorded."""
    if not (FREEZE.exists() and OPENED.exists() and THRESH.exists()):
        return False
    f = read(FREEZE)
    return f["thresholds_sha256"] == sha(THRESH) and f["formula_sha256"] == sha(FORMULA)


def need_open():
    if not test_open():
        raise PermissionError("Test period and held-out basins are still closed")


# ---------------------------------------------------------------- cells
class Cells:
    def __init__(s):
        with rio.open(DATA / "spatial/split.tif") as d:
            sp, s.tr, s.crs, s.shape = d.read(), d.transform, d.crs, d.shape
        lu = rio.open(DATA / "spatial/landuse.tif").read(1)
        s.mask = (sp[0] > 0) & (lu > 0)
        s.r, s.c = np.nonzero(s.mask)
        s.n = s.r.size
        g = (s.r, s.c)
        s.lu = lu[g]
        s.basin = rio.open(DATA / "spatial/basin_id.tif").read(1)[g].astype("int16")
        s.w = rio.open(DATA / "spatial/eligible_area_m2.tif").read(1)[g] / 1e6  # km2
        s.held = sp[1][g] > 0
        s.fit = sp[4][g] > 0
        s.sel = sp[5][g] > 0
        s.lon = s.tr.c + (s.c + .5) * s.tr.a
        s.lat = s.tr.f + (s.r + .5) * s.tr.e
        s.index = np.full(s.shape, -1, "int32")
        s.index[g] = np.arange(s.n)
        b = {int(r["id"]): r["BNAME"] for r in rows(DATA / "spatial/basins.csv")}
        s.basin_name = b
        # analysis units: basin x land-use class 1-5
        s.unit = np.where((s.lu <= 5) & (s.basin > 0), s.basin.astype("int32") * 10 + s.lu, -1)
        s.units, s.ucode = np.unique(s.unit, return_inverse=True)

    def take(s, a):
        return a[s.r, s.c]

    def grid(s, v, fill=np.nan):
        a = np.full(s.shape, fill, "float32" if np.isnan(fill) else v.dtype)
        a[s.r, s.c] = v
        return a


def v310_month(month, version, cells, comp=False):
    """Total cover uint8 percent on cells, 255 missing. Same coding rule as the data step (101-110 -> 100, 111-254 missing)."""
    tag = {"C6": ("C6", "006"), "C61": ("C61", "061")}[version]
    p = RAW / f"V310/{tag[0]}/FC.v310.MCD43A4.A{month[:4]}.{month[5:]}.aust.{tag[1]}.Tot.tif"
    if month >= "2024":
        need_open()
    if comp:
        with rio.open(p.with_name(p.name.replace(".Tot.tif", ".tif"))) as d:
            a = d.read()[:, cells.r, cells.c].astype("int16")
        a[a == 255] = -1
        a = np.where((a > 100) & (a <= CLIP), 100, a)
        a[a > 100] = -1
        out = np.where(a < 0, 255, a).astype("uint8")
        if not test_open():
            out[:, ~cells.sel] = 255
        return out
    a = cells.take(rio.open(p).read(1))
    a = np.where((a > 100) & (a <= CLIP), 100, a)
    a[a > 100] = 255
    if not test_open():
        a[~cells.sel] = 255
    return a.astype("uint8")


def v310_cube(cells, version, ms, tag):
    """Cube months x cells, cached. tag separates development (masked) from full cubes."""
    p = WORK / f"cubes/{tag}_V310_{version}.npy"
    if tag != "dev":
        need_open()
    if p.exists():
        return np.load(p, mmap_mode="r")
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(24) as ex:
        a = np.stack(list(ex.map(lambda m: v310_month(m, version, cells), ms)))
    p.parent.mkdir(parents=True, exist_ok=True)
    np.save(p, a)
    return np.load(p, mmap_mode="r")


C6M, C61M = months("2001-01", "2023-01"), months("2022-01", "2026-11")


def dev_v310(cells):
    """C6 2001-01..2023-01 and C6.1 2022-01..2023-12 with held-out basins masked."""
    return v310_cube(cells, "C6", C6M, "dev"), v310_cube(cells, "C61", months("2022-01", "2023-12"), "dev")


# ---------------------------------------------------------------- C formulas (GC in percent)
def f_yang(g):
    g = g / 100.
    return np.exp(-.799 - 7.74 * g + .0449 * g * g)


def f_rosewell(g):
    return np.exp(-.799 - .0474 * g + .000449 * g * g - .0000052 * g ** 3)


def f_seedlike(g):
    """Back-inferred relation, for explaining the gap and as an extra sensitivity only (never a benchmark)."""
    g = g / 100.
    return np.exp(-.799 - 4.74 * g + .0449 * g * g - .0052 * g ** 3)


FORMULAS = {"Yang": f_yang, "Rosewell": f_rosewell, "SEEDlike": f_seedlike}


def wmean(x, w, axis=None):
    ok = np.isfinite(x)
    return np.nansum(np.where(ok, x, 0) * w, axis=axis) / np.sum(np.where(ok, w, 0), axis=axis)


def log(*a):
    print(now()[11:], *a, flush=True)
