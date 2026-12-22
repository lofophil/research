"""Evidence for three encoding findings (development months, no held-out cells for V310). Writes checks/encoding.json.

DEA:  distribution of 100-(BS+PV+NPV). Truncating three fractions that sum to 100 gives a gap of 1 or 2, mean 1.5.
WO:   share of pixels excluded only by the high-slope flag, and the scenes most affected.
V310: which two component bands sum to Tot, and mean band values by land use (green cover is highest in forest).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *


def dea():
    todo = [r for r in rows(OUT / "dea_development.csv") if r["status"] == "components"]
    todo = todo[::len(todo) // 48]

    def one(r):
        a = []
        for k in ("bs", "pv", "npv", "water"):
            with rio.open(r[k]) as d:
                a.append(d.read(1))
        g = (a[3] == 0) & (a[0] <= 100) & (a[1] <= 100) & (a[2] <= 100)
        cover = a[1][g].astype("int16") + a[2][g]
        gap = 100 - cover - a[0][g]
        b = np.clip(cover // 10, 0, 9)
        return np.bincount(np.clip(gap + 10, 0, 40), minlength=41), np.bincount(b, weights=gap, minlength=10), np.bincount(b, minlength=10)
    with ThreadPoolExecutor(16) as ex:
        h, s, n = (sum(x) for x in zip(*ex.map(one, todo)))
    return dict(scenes=len(todo), pixels=int(h.sum()), mean_gap=float(s.sum() / n.sum()), share_by_gap={i - 10: round(float(h[i] / h.sum()), 5) for i in range(8, 17)},
                mean_gap_by_cover_decile=[round(float(v), 3) for v in s / n])


def water_flags():
    """Which WO flags exclude pixels that have a valid cover value (about 200 development scenes)."""
    todo = rows(OUT / "dea_development.csv")
    todo = todo[::len(todo) // 200]

    def one(r):
        with rio.open(r["bs"]) as a, rio.open(r["water"]) as b:
            return r["pathrow"], np.bincount(b.read(1)[a.read(1) <= 100], minlength=256)
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, todo))
    h, by = sum(v for _, v in res), {}
    for k, v in res:
        by[k] = by.get(k, 0) + v
    worst = sorted(((round(float(v[16] / max(1, v[0] + v[16])), 3), k) for k, v in by.items()), reverse=True)[:6]
    return dict(scenes=len(res), pixels=int(h.sum()), share_dry_clear=round(float(h[0] / h.sum()), 5), share_only_high_slope=round(float(h[16] / h.sum()), 5),
                high_slope_relative_to_dry_clear=round(float(h[16] / h[0]), 5), share_terrain_shadow_any=round(float(h[(np.arange(256) & 8) > 0].sum() / h.sum()), 5),
                most_affected_pathrows=worst)


def v310():
    with rio.open(SP / "landuse.tif") as d:
        land = d.read(1)
    ok = eligible(6) > 0
    jobs = [r["C6"] for r in rows(OUT / "months.csv") if r["C6"] and r["month"][5:] in ("01", "07")]

    def one(p):
        with rio.open(p) as d:
            t = d.read(1).astype("int16")
        with rio.open(p.replace(".Tot.tif", ".tif")) as d:
            c = d.read().astype("int16")
        g = ok & (t <= 100) & (c != 255).all(axis=0)
        over = ok & (t > 100) & (t != 255)
        return [int(g.sum())] + [int((t[g] == c[i][g] + c[j][g]).sum()) for i, j in ((0, 1), (0, 2), (1, 2))] + [int(over.sum()), int((over & (t <= 110)).sum()), int((over & (c[0] <= 1)).sum())], \
            [[float(c[b][g & (land == k)].mean()) for b in range(3)] for k in (1, 2, 4)]
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(one, jobs))
    s, m = np.sum([r[0] for r in res], axis=0), np.mean([r[1] for r in res], axis=0).round(1)
    return dict(months=len(jobs), pixels=int(s[0]), share_tot_equals={"band1+band2": round(s[1] / s[0], 6), "band1+band3": round(s[2] / s[0], 6), "band2+band3": round(s[3] / s[0], 6)},
                codes_above_100=int(s[4]), of_which_101_110=round(s[5] / s[4], 5), of_which_band1_0_or_1=round(s[6] / s[4], 5),
                mean_bands=dict(zip(("protected_and_forest", "native_grazing", "dry_cropping"), m.tolist())))


if __name__ == "__main__":
    t = time.monotonic()
    with ThreadPoolExecutor(3) as ex:
        a, b, c = ex.submit(dea), ex.submit(v310), ex.submit(water_flags)
        res = dict(dea=a.result(), v310=b.result(), water_flags=c.result())
    res["seconds"] = round(time.monotonic() - t, 1)
    save(OUT / "checks/encoding.json", res)
    print(json.dumps(res))
