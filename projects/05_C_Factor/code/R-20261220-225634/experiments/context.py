"""One interface for the final run and for its rehearsal.

final      all NSW, reference to 2026-11, test months 2024-01..2026-11, registered held-out basins (needs the opening record)
rehearsal  development data only: 2022-2023 plays the test period, five other basins play the held-out ones, S4 is 2022-01.
           Rehearsal numbers are written below scratch and are never reported as results.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from splice import *
import pickle
FMT = {"DEA": "dea", "fusion": "fusion"}
NOISE = RES / "noise_model.json"
PRETEND = ["HUNTER", "NAMOI", "CLARENCE", "MURRUMBIDGEE", "WARREGO"]


class Ctx:
    def __init__(s, mode):
        s.mode, s.final = mode, mode == "final"
        s.cells = c = Cells()
        s.V = read(THRESH)["values"]
        if s.final:
            need_open()
            s.end, s.test = "2026-11", months("2024-01", "2026-11")
            s.keep, s.held = np.ones(c.n, bool), c.held
            s.years = {"2024": months("2024-01", "2024-12"), "2025": months("2025-01", "2025-12"), "to_2026_11": months("2025-12", "2026-11")}
            s.out, s.m30 = WORK / "final", WORK / "m30"
            s.c6, s.c61 = v310_cube(c, "C6", C6M, "full"), v310_cube(c, "C61", C61M, "full")
        else:
            s.end, s.test = "2023-12", months("2022-01", "2023-12")
            ids = [b for b, n in c.basin_name.items() if n.replace(" RIVER", "") in PRETEND]
            s.keep, s.held = c.sel, np.isin(c.basin, ids) & c.sel
            s.years = {"2024": months("2022-01", "2022-12"), "2025": months("2023-01", "2023-12"), "to_2026_11": months("2022-12", "2023-11")}
            s.out, s.m30 = WORK / "rehearsal", WORK / "m30_dev"
            s.c6, s.c61 = dev_v310(c)
            SWITCH["S4"] = "2022-01"
        s.out.mkdir(parents=True, exist_ok=True)
        s.held_ids = np.unique(c.basin[s.held])
        s.allm = months("2001-01", s.end)
        s.post = months("2016-01", s.end)
        s._clim = None

    def table(s, name, recs):
        if s.final:
            return table(name, recs)
        import pandas as pd
        (s.out / "tables").mkdir(exist_ok=True)
        pd.DataFrame([clean(r) for r in recs]).to_csv(s.out / "tables" / f"{Path(name).name}.csv", index=False)

    def tables(s):
        return TAB if s.final else s.out / "tables"

    def ref(s, m):
        """Reference V310 for one month, float32 percent with NaN."""
        a = (s.c6[C6M.index(m)] if m <= "2021-12" else s.c61[C61M.index(m)]).astype("float32")
        a[a == 255] = np.nan
        return a

    def clim(s):
        """2001-2015 same-month mean per cell (C6), at least five years."""
        p = s.out / "clim.npy"
        if s._clim is None:
            if not p.exists():
                def one(q):
                    a = np.asarray(s.c6[q:180:12])
                    ok = a <= 100
                    n = ok.sum(axis=0)
                    return np.where(n >= 5, np.where(ok, a, 0).sum(axis=0) / np.maximum(n, 1), np.nan).astype("float32")
                with ThreadPoolExecutor(12) as ex:
                    np.save(p, np.stack(list(ex.map(one, range(12)))))
            s._clim = np.load(p)
        return s._clim

    def raw30(s, name, m):
        return np.load(s.m30 / f"{FMT[name]}_{m}.npy", mmap_mode="r")

    def cover(s, name, m, variant=None):
        """Candidate total cover for one month at 500 m. Variants: see SENS in s7."""
        if name == "VIIRS":
            return s.viirs(m, "main" if variant is None else variant)
        if not s.final and m < "2022-01":
            return s._dev(name, m)
        a = s.raw30(name, m)
        lim = {"valid50": .5, "valid90": .9}.get(variant, .7)
        if variant == "n3":
            return np.where(a[10] >= .7, a[9], np.nan)
        if variant == "noL7":
            return np.where(a[12] >= .7, a[11], np.nan)
        n, v = np.asarray(a[0]), np.asarray(a[1])
        if variant == "clip110":
            v2 = v + a[7]
            return np.where((n > 0) & (v2 >= .7 * n), (np.nan_to_num(a[2]) * v + 100 * a[7]) / np.maximum(v2, 1), np.nan).astype("float32")
        return np.where((n > 0) & (v >= lim * n), a[2], np.nan)

    def _dev(s, name, m):
        return np.load(WORK / f"cubes/dev_{name}.npy", mmap_mode="r")[months("2016-01", "2023-12").index(m)].copy()

    def viirs(s, m, which):
        """which: main, S1, S2, S3, S4, qa0, seed1..seed4, vj2"""
        i = months("2018-01", s.end).index(m)
        if not s.final:
            if which in ("main", "S4", "S1", "S2", "S3"):
                return np.load(WORK / f"cubes/dev_VJ1_pred_{'S4' if which == 'main' else which}.npy", mmap_mode="r")[i].copy()
            return np.load(s.out / f"viirs_{which}.npy", mmap_mode="r")[s.test.index(m)].copy()
        if which in ("main", "S3", "S4"):
            a = np.load(s.out / "viirs_main.npy", mmap_mode="r")[i].copy()
            if m <= "2021-12":                  # training years: out-of-year predictions wherever the model saw the cells
                b = np.load(WORK / "cubes/dev_VJ1_pred_S4.npy", mmap_mode="r")[i]
                a = np.where(np.isfinite(b), b, a)
            return a
        if which in ("S1", "S2"):
            return np.load(s.out / f"viirs_{which}.npy", mmap_mode="r")[i].copy()
        return np.load(s.out / f"viirs_{which}.npy", mmap_mode="r")[s.test.index(m)].copy()

    def noise_share(s, name, m, cov, var):
        """Share of the within-cell variance that retrieval noise explains, clipped to 0-1."""
        nm = read(NOISE)
        sig = np.array(nm["sigma2"])[season(m)][np.clip(np.nan_to_num(cov) // 10, 0, 9).astype(int)]
        dea = s.raw30("DEA", m)
        f = np.asarray(dea[8])
        if name == "fusion":
            f = np.full(s.cells.n, np.nanmean(f), "float32")
        f = np.where(np.isfinite(f), f, np.nanmean(f))
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.clip(np.where(var > 0, sig * f / var, 1), 0, 1)


def read_flags(ctx):
    """Cells with a contradicted low V310 value in any test month (written by s12_baseline.py)."""
    return np.load(ctx.out / "map_contradicted_2026.npz")["test_period"]


def blocks_of(ms):
    """Season-aligned 3-month blocks (December belongs to the next DJF). Returns block index per month and season per block."""
    key = [((int(m[:4]) + (m[5:] == "12")) * 4 + season(m)) for m in ms]
    u = sorted(set(key))
    return np.array([u.index(k) for k in key]), np.array([k % 4 for k in u])
