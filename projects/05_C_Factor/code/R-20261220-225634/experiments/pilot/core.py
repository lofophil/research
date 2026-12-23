"""Configuration, output folder, test-period guard, raster readers, cell index and C formulas.

Everything that differs between the simulated pilot and the full run sits in one JSON file (config_pilot.json,
config_full.json). Cover is percent (0-100, NaN missing) on V310 cells; all cubes are months x cells.
"""
import os, sys, re, json, csv, hashlib, math
from pathlib import Path
from datetime import datetime, timezone
os.environ.update(GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", PROJ_NETWORK="OFF")
for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "4")
import numpy as np
import rasterio as rio
from rasterio.warp import transform as project
from affine import Affine

HERE = Path(__file__).resolve().parent
RUN = "R-20261220-225634"
LU_NAMES = {1: "protected_forest", 2: "native_grazing", 3: "modified_grazing", 4: "dry_cropping", 5: "irrigated_horticulture", 6: "mixed_total_only"}
SEASONS = ["DJF", "MAM", "JJA", "SON"]
BINS = np.array([30., 50., 70., 90.])


# ------------------------------------------------------------------ small helpers
def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(*a):
    print(now()[11:19], *a, flush=True)


def clean(x):
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, np.ndarray)):
        return [clean(v) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(f"{float(x):.8g}") if np.isfinite(x) else None
    return x


def save(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(clean(obj), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def table(p, recs):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    recs = [clean(r) for r in recs]
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in recs for k in r)))
        w.writeheader()
        w.writerows(recs)


def rows(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def savez(p, **a):
    """Write a checkpoint atomically, so an interrupted run never leaves half a file."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp.npz")
    np.savez(tmp, **a)
    try:
        os.replace(tmp, p)
    except PermissionError:        # Windows: another stage finished the same checkpoint first and has it open
        if not p.exists():
            raise
        tmp.unlink()


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def months(a, b):
    i, j = (int(s[:4]) * 12 + int(s[5:]) - 1 for s in (a, b))
    return [f"{k // 12}-{k % 12 + 1:02d}" for k in range(i, j + 1)]


def month_of(ms):
    return np.array([int(m[5:]) for m in ms])


def season_of(ms):
    return month_of(ms) % 12 // 3


def out_dir():
    """AIP_OUT when set, otherwise the experiment folder named in the task. Refuses a folder that holds results of other code."""
    d = Path(os.environ.get("AIP_OUT") or Path("08_Results") / RUN / "experiments")
    own, foreign = d / "written_by_pilot_code.txt", ["thresholds.json", "formula_freeze.json", "splice_choice.json", "code_freeze.json", "results.json"]
    if not own.exists():
        found = [f for f in foreign if (d / f).exists()]
        if found:
            raise FileExistsError(f"{d} holds results of other code ({found}); set AIP_OUT to another folder")
    d.mkdir(parents=True, exist_ok=True)
    own.touch()
    return d


# ------------------------------------------------------------------ C formulas (cover in percent)
def yang(g):
    g = np.asarray(g) / 100.
    return np.exp(-.799 - 7.74 * g + .0449 * g * g)


def rosewell(g):
    g = np.asarray(g)
    return np.exp(-.799 - .0474 * g + .000449 * g ** 2 - .0000052 * g ** 3)


FORMULAS = {"Yang": yang, "Rosewell": rosewell}


# ------------------------------------------------------------------ guard
class Guard:
    """The test period and the held-out basins stay closed until thresholds, code and configuration are frozen.

    freeze() hashes the threshold file, every script of this folder and the configuration. open() works once and
    refuses if any hash changed. Loaders ask allowed() before they touch a file.
    """
    def __init__(s, cfg, cfg_path, out):
        s.cfg, s.cfg_path, s.out = cfg, Path(cfg_path), out
        s.fr, s.op, s.th = out / "freeze.json", out / "test_opened.json", out / "thresholds.json"
        s.test = cfg["periods"]["test"][0]

    def hashes(s, extra=()):
        return {p.name: sha(p) for p in [*sorted(HERE.glob("*.py")), s.cfg_path, s.th, *map(Path, extra)]}

    def freeze(s, extra=()):
        if s.op.exists():
            raise PermissionError("test period already open")
        save(s.fr, dict(utc=now(), extra=[str(p) for p in extra], sha256=s.hashes(extra)))

    def intact(s):
        if not (s.fr.exists() and s.th.exists()):
            return False
        f = read(s.fr)
        return f["sha256"] == s.hashes(f["extra"])

    def open(s):
        if s.op.exists():
            raise PermissionError("the test period can be opened only once")
        if not s.intact():
            raise PermissionError("not frozen, or code / thresholds changed after the freeze")
        save(s.op, dict(utc=now(), freeze_sha256=sha(s.fr)))

    def is_open(s):
        return s.op.exists() and s.fr.exists() and s.th.exists() and read(s.op)["freeze_sha256"] == sha(s.fr) and read(s.fr)["sha256"][s.th.name] == sha(s.th)

    def allowed(s, month):
        return month < s.test or s.is_open()


# ------------------------------------------------------------------ rasters
def path_of(spec, month=None, key="path"):
    p = spec[key]
    return Path(p.format(y=month[:4], m=month[5:]) if month else p)


def percent(a, spec):
    """Stored values to percent. Codes above valid_max are missing unless clip_max maps them to 100."""
    a = a.astype("float32")
    a[a == spec.get("nodata", 255)] = np.nan
    a *= spec.get("scale", 1)
    hi, clip = spec.get("valid_max", 100), spec.get("clip_max", 100)
    a[(a > hi) & (a <= clip)] = hi
    a[(a > hi) | (a < 0)] = np.nan
    return a


class Cells:
    """V310 cells inside NSW with a land-use class, in row-major order."""
    def __init__(s, cfg):
        q = cfg["inputs"]["grid"]
        b = q["split_bands"]
        with rio.open(q["split"]) as d:
            s.tr, s.crs, s.shape = d.transform, d.crs, d.shape
            nsw, held, fit, sel = (d.read(b[k]) > 0 for k in ("nsw", "held_out", "fit", "select"))
        one = lambda k: rio.open(q[k]).read(1)
        lu = one("landuse")
        s.row, s.col = np.nonzero(nsw & (lu > 0))
        g = s.row, s.col
        s.n = s.row.size
        s.lu, s.basin, s.area = lu[g].astype(int), one("basin_id")[g].astype(int), one("area_m2")[g] / 1e6
        s.held, s.fit, s.sel = held[g], fit[g], sel[g]
        s.index = np.full(s.shape, -1, "int32")
        s.index[g] = np.arange(s.n)
        s.names = {int(r["id"]): r["BNAME"] for r in rows(q["basins_csv"])}
        short = lambda x: re.sub(r" RIVERS?$", "", x.upper())          # the GA table writes "GWYDIR RIVER"
        got = sorted(short(s.names[i]) for i in np.unique(s.basin[s.held]))
        if got != sorted(map(short, cfg["held_out"])):
            raise ValueError(f"held-out basins in the grid {got} differ from the protocol {cfg['held_out']}")
        s.unit = np.where((s.lu <= 5) & (s.basin > 0), s.basin * 10 + s.lu, -1)

    def xy(s):
        return s.tr.c + (s.col + .5) * s.tr.a, s.tr.f + (s.row + .5) * s.tr.e

    def grid(s, v):
        a = np.full(s.shape, np.nan, "float32")
        a[s.row, s.col] = v
        return a


def cube(cfg, guard, cells, name, bands=None, fill_test=True):
    """Months x cells (x bands). Closed months are not opened; held-out cells are NaN while the test is closed."""
    spec = cfg["inputs"][name]
    ms = months(*spec["months"])
    bands = bands or [spec.get("band", 1)]
    a = np.full((len(ms), cells.n, len(bands)), np.nan, "float32")
    for i, m in enumerate(ms):
        if guard.allowed(m):
            p = path_of(spec, m)
            if not p.exists():
                log("missing file", p)
                continue
            with rio.open(p) as d:
                if d.transform != cells.tr or d.shape != cells.shape:
                    if not d.transform.almost_equals(cells.tr, 1e-7) or d.shape != cells.shape:
                        raise ValueError(f"{p}: not on the V310 grid")
                v = d.read(bands)[:, cells.row, cells.col].T
            if spec.get("kind") == "reflectance":
                v = np.where(v == spec["nodata"], np.nan, v * spec["scale"])
            else:
                v = percent(v, spec)
            a[i] = v
    if not guard.is_open():
        a[:, cells.held] = np.nan
    return ms, (a[..., 0] if len(bands) == 1 else a)


def sample_at(p, x, y, crs, bands=None):
    """Value of the raster cell that contains each point (used for SEED grids, which are offset from V310)."""
    with rio.open(p) as d:
        X, Y = (x, y) if d.crs == crs else map(np.asarray, project(crs, d.crs, x, y))
        c, r = np.floor((X - d.transform.c) / d.transform.a).astype(int), np.floor((Y - d.transform.f) / d.transform.e).astype(int)
        ok = (c >= 0) & (r >= 0) & (c < d.width) & (r < d.height)
        a = d.read(bands or [1]).astype("float32")
        if d.nodata is not None:
            a[a == np.float32(d.nodata)] = np.nan
        v = np.full((a.shape[0], x.size), np.nan, "float32")
        v[:, ok] = a[:, r[ok], c[ok]]
    return v if bands else v[0]


# ------------------------------------------------------------------ statistics shared by all stages
def wmean(x, w, axis=None):
    ok = np.isfinite(x)
    s = np.sum(np.where(ok, w, 0), axis=axis)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.sum(np.where(ok, x, 0) * w, axis=axis) / s


def unit_index(cells, valid, min_cells=100):
    """Protocol 4.1: basin x land use with at least min_cells usable cells. Returns ids and cell -> position (-1 none)."""
    u, n = np.unique(cells.unit[valid & (cells.unit > 0)], return_counts=True)
    u = u[n >= min_cells]
    pos = np.full(cells.n, -1)
    k = np.searchsorted(u, cells.unit).clip(0, max(len(u) - 1, 0))
    if len(u):
        pos = np.where(u[k] == cells.unit, k, -1)
    return u, pos


def by_unit(x, w, pos, n, share=.5):
    """Area-weighted unit means of a months x cells cube. NaN where less than `share` of the unit area has data that month."""
    x = np.atleast_2d(x)
    full = np.bincount(pos[pos >= 0], w[pos >= 0], n)
    out = np.full((x.shape[0], n), np.nan)
    k = pos >= 0
    for t in range(x.shape[0]):
        ok = k & np.isfinite(x[t])
        s = np.bincount(pos[ok], w[ok], n)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[t] = np.where((s > 0) & (s >= share * full), np.bincount(pos[ok], w[ok] * x[t, ok], n) / s, np.nan)
    return out


def load_config(p):
    cfg = read(p)
    base = os.environ.get("AIP_SIM", "")
    txt = json.dumps(cfg).replace("{SIM}", base.replace("\\", "/"))
    return json.loads(txt)
