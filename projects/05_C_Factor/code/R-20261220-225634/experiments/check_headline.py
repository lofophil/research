"""Recompute headline numbers with plain numpy, straight from the source rasters and the 500 m candidate files.

Does not import the analysis scripts: own V310 reading, own masks, own C function, own sums, own Mann-Kendall, own month pairing of R.
    python -I check_headline.py        writes checks/headline_recompute.json
1. Test-period cover bias, RMSD, source and resolution effect (Yang), held-out basins and all NSW.
2. Unit trends for the DEA S1 and fusion S1 direct splices: share of testable unit area with a new or reversed significant trend, and share that loses
   significance, with the registered test and with the test that keeps serial dependence. Months count when both series have at least 100 valid cells and half the unit area.
4. Same state numbers for 2024-2025 only, and the held-out unit area whose cover bias and C bias (Yang) stay within the frozen limits in 2024-2025.
5. Mean number of clear DEA observations per cell against the 500 m files of the data step, development cells of four months.
3. State erosion change against V310 for 2024, 2025 and December 2025 to November 2026, Yang, cells complete in all four products.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, RAW, WORK, RES, TAB, read, save, need_open, months, np, rio, rows
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from math import erf, sqrt
HELD = ("MANNING RIVER", "SHOALHAVEN RIVER", "GWYDIR RIVER", "LACHLAN RIVER", "PAROO RIVER")


def layers():
    sp = rio.open(DATA / "spatial/split.tif").read()
    lu = rio.open(DATA / "spatial/landuse.tif").read(1)
    k = (sp[0] > 0) & (lu > 0)
    basin = rio.open(DATA / "spatial/basin_id.tif").read(1)[k].astype(int)
    names = {int(r["id"]): r["BNAME"] for r in rows(DATA / "spatial/basins.csv")}
    held = np.array([names.get(b, "") in HELD for b in range(basin.max() + 1)])[basin]
    return k, lu[k].astype(int), basin, held, rio.open(DATA / "spatial/eligible_area_m2.tif").read(1)[k].astype("float64")


def v310(month, k):
    v = "C6/FC.v310.MCD43A4.A{}.aust.006.Tot.tif" if month < "2022" else "C61/FC.v310.MCD43A4.A{}.aust.061.Tot.tif"
    a = rio.open(RAW / "V310" / v.format(month.replace("-", "."))).read(1)[k].astype("float64")
    a[(a > 100) & (a <= 110)] = 100
    a[a > 100] = np.nan
    return a


def candidate(name, month):
    a = np.load(WORK / f"m30/{name.lower()}_{month}.npy", mmap_mode="r")
    x = np.array(a[2], "float64")
    x[~(np.asarray(a[1]) >= .7 * np.asarray(a[0])) | (np.asarray(a[0]) == 0)] = np.nan
    return x, np.array(a[4], "float64")


def yang(g):
    return np.exp(-.799 - 7.74 * (g / 100) + .0449 * (g / 100) ** 2)


def mk(x):
    """Seasonal Mann-Kendall with Hirsch-Slack covariance, direct matrix form. x: years x 12 with NaN. Returns p and S."""
    ny = x.shape[0]
    D = np.nan_to_num(np.sign(x[None] - x[:, None]))                 # j - i
    up = np.triu(np.ones((ny, ny)), 1)[..., None]
    S = (D * up).sum()
    n = np.isfinite(x).sum(axis=0)
    R = (n + 1 + D.sum(axis=0)) / 2
    A = (D * up).reshape(-1, 12)
    var = (A.T @ A + 4 * R.T @ R - ny * np.outer(n + 1, n + 1)) / 3
    # diagonal and off-diagonal terms use the same expression
    z = (S - np.sign(S)) / sqrt(var.sum())
    return 1 - erf(abs(z) / sqrt(2)), S, z


def variance_of_s(n, r):
    """Sum over all pairs of pairs of E[sign x sign] for an AR(1) series, written out as in Hamed and Rao (1998)."""
    q = r ** np.abs(np.subtract.outer(np.arange(n), np.arange(n))).astype("float64") if r > 0 else np.eye(n)
    p = [(i, j) for i in range(n) for j in range(i + 1, n)]
    i, j = np.array(p).T
    d = np.sqrt((2 - 2 * q[i, j])[:, None] * (2 - 2 * q[i, j])[None])
    return (2 / np.pi * np.arcsin(np.clip((q[j][:, j] - q[j][:, i] - q[i][:, j] + q[i][:, i]) / d, -1, 1))).sum()


def p_keep(x, z, base):
    """x: years x 12. Lag-1 correlation of detrended yearly means, bias correction, inflation of var(S), Student t."""
    from scipy.stats import t as student
    a = x - np.nanmean(x, axis=0)
    y = np.where(np.isfinite(a).sum(axis=1) >= 6, np.nanmean(a, axis=1), np.nan)
    k = np.flatnonzero(np.isfinite(y))
    e = np.full(y.size, np.nan)
    e[k] = y[k] - np.polyval(np.polyfit(k, y[k], 1), k)
    r = np.nansum(e[1:] * e[:-1]) / np.nansum(e ** 2)
    n = y.size
    v = variance_of_s(n, min(.95, max(0., (n * r + 2) / (n - 4)))) / base
    return float(2 * student.sf(abs(z) / sqrt(v), max(3., n / v)))


def part1(name, last="2026-11"):
    k, lu, basin, held, w = layers()

    def one(m):
        r, (x, c30) = v310(m, k), candidate(name, m)
        ok = np.isfinite(r) & np.isfinite(x)
        cr, cx = yang(r), yang(x)
        return [[(w * q * np.where(ok, v, 0)).sum() for v in (np.ones_like(r), x - r, (x - r) ** 2, cr, cx - cr, c30 - cx)] for q in (held, np.ones_like(held))]
    with ThreadPoolExecutor(8) as ex:
        s = np.array(list(ex.map(one, months("2024-01", last)))).sum(axis=0)
    if last == "2025-12":
        return {f"{name}: {n} {g}_2024_2025": v for g, q in zip(("held_out", "all_nsw"), s) for n, v in (("cover_bias", q[1] / q[0]), ("C_source_rel_Yang", q[4] / q[3]))}
    return {f"{name}: {n} {g}": v for g, q in zip(("held_out", "all_nsw"), s) for n, v in (("cover_bias", q[1] / q[0]), ("cover_rmsd", sqrt(q[2] / q[0])), ("C_source_rel_Yang", q[4] / q[3]), ("C_resolution_rel_Yang", q[5] / q[3]))}


def part2(name):
    k, lu, basin, held, w = layers()
    code = np.where((lu <= 5) & (basin > 0), basin * 10 + lu, 0)
    u, c = np.unique(code, return_inverse=True)
    good = (np.bincount(c) >= 100) & (u > 0)
    ua = np.bincount(c, w)
    ms = months("2001-01", "2026-11")

    def mean(v):
        ok = np.isfinite(v)
        a = np.bincount(c[ok], (w * v)[ok], u.size)
        b = np.bincount(c[ok], w[ok], u.size)
        return np.where((b >= .5 * ua) & (np.bincount(c[ok], minlength=u.size) >= 100), a / np.where(b > 0, b, 1), np.nan)

    def one(m):
        r = v310(m, k)
        if m < "2020-03":
            q = mean(r)
            return q, q
        x = candidate(name, m)[0]
        both = np.isfinite(x) & np.isfinite(r)
        return mean(np.where(both, r, np.nan)), mean(np.where(both, x, np.nan))
    with ThreadPoolExecutor(8) as ex:
        s = np.array(list(ex.map(one, ms)))
    pad = np.full((12 * 26 - len(ms), u.size), np.nan)
    s[~np.isfinite(s).all(axis=1)[:, None].repeat(2, axis=1)] = np.nan
    good &= np.isfinite(s[ms.index("2020-03"):, 0]).mean(axis=0) >= .8
    sp, lost, base = np.zeros((2, u.size), bool), np.zeros((2, u.size), bool), variance_of_s(26, 0)
    for j in np.flatnonzero(good):
        X = [np.concatenate([s[:, i, j], pad[:, j]]).reshape(26, 12) for i in (0, 1)]
        (p0, s0, z0), (p1, s1, z1) = map(mk, X)
        for t, (a, b) in enumerate(((p0, p1), (p_keep(X[0], z0, base), p_keep(X[1], z1, base)))):
            sp[t, j] = (a >= .05 and b < .05) or (a < .05 and b < .05 and np.sign(s0) != np.sign(s1))
            lost[t, j] = a < .05 and b >= .05
    return {f"{name}: splice_S1_direct_{what}_trend_area{q}": float(ua[x[t] & good].sum() / ua[good].sum()) for what, x in (("new_or_reversed", sp), ("lost", lost)) for t, q in enumerate(("", "_dependent_test"))}


def part4(name):
    return part1(name, "2025-12")


def part5(name):
    """Held-out unit area with cover bias and relative C bias (Yang) inside the frozen limits, 2024-2025, months with at least 100 valid cells and half the area."""
    k, lu, basin, held, w = layers()
    code = np.where((lu <= 5) & (basin > 0) & held, basin * 10 + lu, 0)
    u, c = np.unique(code, return_inverse=True)
    ua, big, V = np.bincount(c, w), (np.bincount(c) >= 100) & (u > 0), read(RES / "thresholds.json")["values"]

    def one(m):
        r, x = v310(m, k), candidate(name, m)[0]
        ok = np.isfinite(r) & np.isfinite(x) & held
        q = np.array([np.bincount(c[ok], (w * v)[ok], u.size) for v in (np.ones_like(r), x - r, yang(r), yang(x) - yang(r))])
        return np.where((np.bincount(c[ok], minlength=u.size) >= 100) & (q[0] >= .5 * ua), q, np.nan)
    with ThreadPoolExecutor(8) as ex:
        s = np.array(list(ex.map(one, months("2024-01", "2025-12"))))
    good, q = big & (np.isfinite(s[:, 0]).mean(axis=0) >= .8), np.nansum(s, axis=0)
    names = {1: "protected_forest", 2: "native_grazing", 3: "modified_grazing", 4: "dry_cropping", 5: "irrigated_horticulture"}
    lim = np.array([V["C"]["Yang"]["by_landuse"][names[v % 10]]["rel"] if v > 0 else np.nan for v in u])
    with np.errstate(invalid="ignore", divide="ignore"):
        b, r = np.abs(q[1] / q[0]) <= V["T"], np.abs(q[3] / q[2]) <= lim
    return {f"{name}: {n}_held_out_2024_2025": float(ua[good & v].sum() / ua[big].sum()) for n, v in (("bias_ok_area", b), ("C_ok_area", r))}


def part6(name):
    """The count layer of thirty.py against band 7 of the files written by the data step."""
    with rio.open(DATA / "spatial/split.tif") as d:
        sp = d.read()
    k = layers()[0]
    worst = 0.
    for m in ("2018-06", "2020-11", "2022-07", "2023-11"):
        with rio.open(DATA / f"DEA_500m/{m}.tif") as d:
            old = d.read(7)[k]
        use = (sp[4 if m < "2022" else 5][k] > 0) & (old >= 0)
        new = np.asarray(np.load(WORK / f"m30/dea_{m}.npy", mmap_mode="r")[7])
        assert use.sum() > 1e6, m
        worst = max(worst, float(np.abs(new[use] - old[use]).max()))
    return {"DEA: observation_count_difference_from_data_step": worst}


def part3(window):
    """Change of the state mean from monthly sums of R x K x LS x area per 500 m cell, each month read from its own R file."""
    k, lu, basin, held, w = layers()
    first = {"2024": "2024-01", "2025": "2025-01", "to_2026_11": "2025-12"}[window]
    y, m = int(first[:4]), int(first[5:])
    ms = [f"{y + (m + i - 1) // 12}-{(m + i - 1) % 12 + 1:02d}" for i in range(12)]
    with rio.open(DATA / "spatial/split.tif") as d:
        g, shape = d.transform, d.shape
    with rio.open(DATA / "KLS_on_R_grid.tif") as d:
        t, K = d.transform, d.read().astype("float64")
    lat, lon = t.f + (np.arange(K.shape[1]) + .5) * t.e, t.c + (np.arange(K.shape[2]) + .5) * t.a
    r, c = np.floor((lat - g.f) / g.e).astype(int), np.floor((lon - g.c) / g.a).astype(int)
    ix = np.where(k, k.cumsum().reshape(shape) - 1, -1)
    to = np.where(((r >= 0) & (r < shape[0]))[:, None] & ((c >= 0) & (c < shape[1]))[None], ix[np.clip(r, 0, shape[0] - 1)[:, None], np.clip(c, 0, shape[1] - 1)[None]], -1)
    R = {q[5:]: rio.open(DATA / f"R_2001_2020/R_{q[5:]}.tif").read(1) for q in ms}
    ok = (to >= 0) & (K > -1).all(axis=0) & np.all([v >= 0 for v in R.values()], axis=0)
    share = (w / rio.open(DATA / "spatial/cell_area_m2.tif").read(1)[k])[to[ok]]          # eligible part of the 500 m cell
    a = (np.cos(np.radians(lat))[:, None] * np.ones(K.shape[2])[None])[ok] * share
    f, to = (K[0] * K[1])[ok] * a, to[ok]
    vi, all_ = np.load(WORK / "final/viirs_main.npy", mmap_mode="r"), months("2018-01", "2026-11")
    full, tot = np.ones(w.size, bool), {n: np.zeros(w.size) for n in ("V310", "DEA", "fusion", "VIIRS")}
    for q in ms:
        unit = np.bincount(to, f * R[q[5:]][ok], w.size)
        for n in tot:
            x = v310(q, k) if n == "V310" else np.asarray(vi[all_.index(q)], "float64") if n == "VIIRS" else candidate(n, q)[0]
            full &= np.isfinite(x)
            tot[n] += unit * yang(np.nan_to_num(x))
    s = {n: v[full].sum() for n, v in tot.items()}
    return {f"{n}: erosion_change_pct_complete_cells_{window}": 100 * (s[n] / s["V310"] - 1) for n in ("DEA", "fusion", "VIIRS")}


def job(a):
    return globals()[a[0]](a[1])


if __name__ == "__main__":
    need_open()
    with ProcessPoolExecutor(12) as ex:
        got = {k: v for d in ex.map(job, [("part1", "DEA"), ("part1", "fusion"), ("part2", "DEA"), ("part2", "fusion"), ("part4", "DEA"), ("part4", "fusion"), ("part5", "DEA"), ("part5", "fusion"), ("part6", "DEA"), ("part3", "2024"), ("part3", "2025"), ("part3", "to_2026_11")]) for k, v in d.items()}
    key = read(RES / "results.json")["key"]
    for r in rows(TAB / "s12_erosion_without_events.csv"):
        if r["cells"] == "all cells":
            key[r["candidate"]][f"erosion_change_pct_complete_cells_{r['year']}"] = float(r["erosion_change_pct"])
    for r in rows(TAB / "s16_decision_areas.csv"):
        if (r["window"], r["formula"], r["variant"], r["geography"]) == ("2024-2025", "Yang", "primary", "held"):
            key[r["candidate"]].update(bias_ok_area_held_out_2024_2025=float(r["bias_ok_area"]), C_ok_area_held_out_2024_2025=float(r["C_ok_area"]))
    key["DEA"]["observation_count_difference_from_data_step"] = 0.
    out = []
    for n, v in got.items():
        c, q = n.split(": ")
        q = q.replace(" ", "_")
        out.append(dict(metric=n, recomputed=v, reported=key[c][q], difference=abs(v - key[c][q])))
        print(out[-1])
    worst = max(r["difference"] for r in out if "erosion" not in r["metric"])
    worst_e = max(r["difference"] for r in out if "erosion" in r["metric"])
    save(RES / "checks/headline_recompute.json", dict(worst_absolute_difference=worst, worst_erosion_difference_pct_points=worst_e, rows=out))
    assert worst < 1e-4 and worst_e < .01
