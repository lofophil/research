"""CSIRO fusion product: what are the codes 101-254? Development months only, 2016-01 to 2023-12.

Uses the fusion product alone, inside the geography that fusion_prepare.py aggregates (split band 5 before 2022,
band 6 in 2022-2023, land-use mask). No V310 or DEA value is read. Writes checks/fusion_codes.json.

Decision rule, fixed here before any count was seen. Clip 101-110 to 100 only if BOTH hold, pooled and separately in
spring, summer, the wet years and the dry years. Otherwise every code above 100 is missing.
  concentrated  at least 95 % of the pixels coded 101-254 are coded 101-110
  near full     more than half of the 101-110 pixels that have a valid 3 x 3 neighbour have a neighbour median >= 90 %
90 % is the lower bound of the top cover group in protocol section 4.1. Codes 111-254 are missing in either case.
Wet and dry years are the three highest and three lowest of 2016-2023 by NSW mean annual R (SEED monthly R).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
import re

CONCENTRATED, NEAR, MAJORITY = 0.95, 90, 0.5
MONTHS = [f"{y}-{m:02d}" for y in range(2016, 2024) for m in range(1, 13)]
SEASON = {12: "summer", 1: "summer", 2: "summer", 3: "autumn", 4: "autumn", 5: "autumn", 6: "winter", 7: "winter", 8: "winter", 9: "spring", 10: "spring", 11: "spring"}
NONE = 101


@njit(nogil=True)
def mark(out, nr, nc, elig):
    for y in range(out.shape[0]):
        for x in range(out.shape[1]):
            r, c = locate(nr, nc, y, x)
            if r >= 0 and c >= 0 and r < elig.shape[0] and c < elig.shape[1] and elig[r, c] != 0:
                out[y, x] = 1


@njit(nogil=True)
def scan(a, ok, y0, y1, hist, med, over, near):
    """hist: all in-scope values. med: neighbour median by group (0 = 101-110, 1 = 111-254), 101 = no valid neighbour.
    over: number of neighbours that are themselves above 100. near: per code, [with a neighbour, median >= 90, >= 95]."""
    v = np.zeros(8, "int64")
    h, w = a.shape
    for y in range(y0, y1):
        for x in range(w):
            if ok[y, x] == 0:
                continue
            k = a[y, x]
            hist[k] += 1
            if k <= 100 or k == 255:
                continue
            n = o = 0
            for j in range(max(0, y - 1), min(h, y + 2)):
                for i in range(max(0, x - 1), min(w, x + 2)):
                    if (j == y and i == x) or ok[j, i] == 0:
                        continue
                    if a[j, i] <= 100:
                        v[n] = a[j, i]
                        n += 1
                    elif a[j, i] != 255:
                        o += 1
            g = 0 if k <= 110 else 1
            over[g, o] += 1
            if n == 0:
                med[g, NONE] += 1
                continue
            s = np.sort(v[:n])
            m = (s[(n - 1) // 2] + s[n // 2]) / 2
            med[g, int(np.floor(m))] += 1
            near[k, 0] += 1
            near[k, 1] += m >= 90
            near[k, 2] += m >= 95


def geography(band, c0, r0, shape):
    """Pixel mask from the same block nodes as fusion_prepare.aggregate, so the counts are directly comparable."""
    elig, ok = eligible(band), np.zeros(shape, "uint8")

    def one(b):
        x, y = b
        nr, nc = nodes(c0 + x, r0 + y)
        s = span(nr, nc)
        if s[0] < s[1] and s[2] < s[3] and elig[s[0]:s[1], s[2]:s[3]].any():
            mark(ok[y:y + B, x:x + B], nr, nc, elig)
    with ThreadPoolExecutor(48) as pool:
        list(pool.map(one, [(x, y) for y in range(0, shape[0], B) for x in range(0, shape[1], B)]))
    return ok


def annual_r():
    paths = {r["month"]: r["R"] for r in rows(OUT / "months.csv") if r["month"] in MONTHS}
    with rio.open(paths[MONTHS[0]]) as d:
        lat = d.transform.f + (np.arange(d.height) + 0.5) * d.transform.e
    weight = np.cos(np.radians(lat))

    def one(m):
        with rio.open(paths[m]) as d:
            a = d.read(1).astype("float64")
            a[(a == d.nodata) | ~np.isfinite(a) | (a < 0)] = np.nan
        good = np.isfinite(a)
        return float((np.nansum(a, axis=1) * weight).sum() / (good.sum(axis=1) * weight).sum())
    with ThreadPoolExecutor(24) as pool:
        v = dict(zip(MONTHS, pool.map(one, MONTHS)))
    return {y: round(sum(v[m] for m in MONTHS if m[:4] == y), 1) for y in sorted({m[:4] for m in MONTHS})}


def describe(parts):
    hist, med, over, near = (sum(p[i] for p in parts) for i in range(4))
    codes, low = int(hist[101:255].sum()), int(hist[101:111].sum())
    with_n, n90, n95 = (int(near[101:111, i].sum()) for i in range(3))
    valid = int(hist[:101].sum())
    res = dict(months=len(parts), pixels=int(hist.sum()), valid_0_100=valid, codes_101_254=codes, codes_101_110=low, codes_111_254=codes - low,
               missing_255=int(hist[255]), codes_share_of_pixels=round(codes / int(hist.sum()), 6), share_101_110=round(low / codes, 6),
               with_valid_neighbour=with_n, no_valid_neighbour=int(med[0, NONE]), median_ge90=round(n90 / with_n, 6), median_ge95=round(n95 / with_n, 6),
               median_lt50=round(int(med[0, :50].sum()) / with_n, 6), all_valid_pixels_ge90=round(int(hist[90:101].sum()) / valid, 6),
               mean_neighbours_above_100=round(float((over[0] * np.arange(9)).sum() / low), 3))
    res["concentrated"] = res["share_101_110"] >= CONCENTRATED
    res["near_full"] = res["median_ge90"] > MAJORITY
    return res


def main():
    t = time.monotonic()
    low_priority()
    files = {}
    for r in inputs():
        k = re.fullmatch(r"LS_S2_FC_(\d{4})_(\d\d)_AUST_TC\.tif", Path(r["path"]).name)
        if r["source"] == "CSIRO_TC" and k and "-".join(k.groups()) in MONTHS:
            files["-".join(k.groups())] = r["path"]
    assert sorted(files) == MONTHS and max(files) < "2024-01"
    with rio.open(files[MONTHS[0]]) as d:
        grid, c0, r0, shape = (d.transform, d.shape), int(d.transform.c / 30), int(-d.transform.f / 30), d.shape
    masks = {b: geography(b, c0, r0, shape) for b in (5, 6)}
    print("masks", round(time.monotonic() - t), "s", flush=True)

    def month(m):
        with rio.open(files[m], NUM_THREADS="6") as d:
            assert (d.transform, d.shape) == grid and d.nodata == 255 and d.dtypes == ("uint8",)
            a = d.read(1)
        ok = masks[5 if m < "2022" else 6]

        def strip(y):
            p = np.zeros(256, "int64"), np.zeros((2, 102), "int64"), np.zeros((2, 9), "int64"), np.zeros((256, 3), "int64")
            scan(a, ok, y, min(y + 1728, shape[0]), *p)
            return p
        with ThreadPoolExecutor(6) as pool:
            return m, [sum(z) for z in zip(*pool.map(strip, range(0, shape[0], 1728)))]
    with ThreadPoolExecutor(16) as pool:
        got = dict(pool.map(month, MONTHS))
    r = annual_r()
    order = sorted(r, key=r.get)
    dry, wet = sorted(order[:3]), sorted(order[-3:])
    pick = lambda f: describe([got[m] for m in MONTHS if f(m)])
    groups = dict(all=pick(lambda m: True))
    for s in ("spring", "summer", "autumn", "winter"):
        groups[s] = pick(lambda m: SEASON[int(m[5:])] == s)
    groups["wet_years"], groups["dry_years"] = pick(lambda m: m[:4] in wet), pick(lambda m: m[:4] in dry)
    tests = ("all", "spring", "summer", "wet_years", "dry_years")
    clip = all(groups[g]["concentrated"] and groups[g]["near_full"] for g in tests)
    hist, med, over, near = (sum(got[m][i] for m in MONTHS) for i in range(4))
    res = dict(scope="fusion product only, 2016-01 to 2023-12, split band 5 before 2022 and band 6 after, land-use mask applied. No held-out cell, no month from 2024.",
               criteria=dict(concentrated=f">= {CONCENTRATED} of codes 101-254 in 101-110", near_full=f"> {MAJORITY} of 101-110 pixels with a valid neighbour have neighbour median >= {NEAR}",
                             required_in=list(tests), fixed_before_counting=True),
               rule="clip" if clip else "missing", clip_max=110 if clip else 100,
               years=dict(nsw_mean_annual_R=r, wet=wet, dry=dry), groups=groups,
               by_code={k: dict(pixels=int(hist[k]), with_valid_neighbour=int(near[k, 0]), median_ge90=round(float(near[k, 1] / near[k, 0]), 4) if near[k, 0] else None)
                        for k in range(101, 255) if hist[k]},
               neighbour_median_hist_101_110={(i if i < NONE else "none"): int(n) for i, n in enumerate(med[0]) if n},
               neighbour_median_hist_111_254={(i if i < NONE else "none"): int(n) for i, n in enumerate(med[1]) if n},
               neighbours_above_100_hist_101_110=over[0].tolist(),
               by_month={m: dict(pixels=int(got[m][0].sum()), valid_0_100=int(got[m][0][:101].sum()), codes_101_110=int(got[m][0][101:111].sum()), codes_111_254=int(got[m][0][111:255].sum()),
                                 median_ge90=round(float(got[m][3][101:111, 1].sum() / got[m][3][101:111, 0].sum()), 4),
                                 codes={k: int(got[m][0][k]) for k in range(101, 255) if got[m][0][k]}) for m in MONTHS},
               seconds=round(time.monotonic() - t, 1))
    save(OUT / "checks/fusion_codes.json", res)
    print(json.dumps({k: res[k] for k in ("rule", "years", "groups", "by_code", "seconds")}, indent=1))


if __name__ == "__main__":
    main()
