"""Acceptance criterion AC5: trends by season, land use and cover class, and units whose cover difference exceeds the 2-point signal line.

    python -I s15_strata.py run final DEA|fusion|VIIRS
    python -I s15_strata.py report final
For each stratum the area-weighted mean cover of NSW is followed from 2001-01 for V310 and for the direct splice, on the same cells and months.
Strata: season (three months of the calendar year), dominant land use, and the 2001-2015 mean V310 cover of the cell, which does not change with time.
Added after the test period was opened (amendment A24): the protocol asked for it, the first version left it out. Descriptive, no verdict rests on it.
A season is tested by repeating its three months four times inside the seasonal kernel, which leaves Z unchanged up to the continuity correction.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
ENDS = ["2025-12", "2026-11"]


def run(ctx, name):
    t = time.monotonic()
    nb.set_num_threads(16)
    c, allm = ctx.cells, ctx.allm
    with ThreadPoolExecutor(12) as ex:
        ref = np.stack(list(ex.map(ctx.ref, allm)))
    base = np.nanmean(ctx.clim(), axis=0)
    cls = np.where(np.isfinite(base), np.digitize(np.nan_to_num(base), BINS), -1)
    # one code array per grouping; every cell belongs to one group of each
    codes = {"all": (np.zeros(c.n, "int64"), ["all NSW"]), "landuse": (np.where(c.lu <= 5, c.lu.astype("int64") - 1, -1), list(LU.values())[:5]), "cover": (cls.astype("int64"), BIN_NAMES)}
    out = []
    pre = {g: usum(ref, c.w, k, len(n)) for g, (k, n) in codes.items()}
    X = None
    for sw in SWITCH:
        k = allm.index(SWITCH[sw])
        if X is None or name == "VIIRS":            # DEA and fusion cover does not depend on the switch, VIIRS has one model per switch
            with ThreadPoolExecutor(12) as ex:
                X = np.stack(list(ex.map(lambda m: ctx.cover(name, m, sw if name == "VIIRS" else None).astype("float32"), allm[k:])))
            y0 = k
        x = X[k - y0:]
        y = np.where(np.isfinite(x), ref[k:], np.nan)
        x = np.where(np.isfinite(y), x, np.nan)
        for g, (code, names) in codes.items():
            (a0, w0), (a1, w1), (b1, _) = pre[g], usum(y, c.w, code, len(names)), usum(x, c.w, code, len(names))
            with np.errstate(invalid="ignore", divide="ignore"):
                r, s = np.concatenate([(a0 / w0)[:k], a1 / w1]), np.concatenate([(a0 / w0)[:k], b1 / w1])
            series = [(g, n, r[:, j], s[:, j]) for j, n in enumerate(names)]
            if g == "all":
                mon = np.array([int(m[5:]) - 1 for m in allm])
                for q in range(4):
                    mine = [m for m in range(12) if SEASON[m + 1] == q]
                    pick = np.array([(m // 12) * 12 + mine[(m % 12) % 3] for m in range(len(allm))])
                    ok = pick < len(allm)
                    fold = lambda v: np.where(ok, v[np.minimum(pick, len(allm) - 1)], np.nan)
                    series.append(("season", SEASON_NAMES[q], fold(r[:, 0]), fold(s[:, 0])))
            R, S = np.stack([v[2] for v in series], axis=1), np.stack([v[3] for v in series], axis=1)
            for end in ENDS:
                n = allm.index(end) + 1
                tr, ts = trends(R[:n]), trends(S[:n])
                pr, ps = p_dependent(tr[0], R[:n]), p_dependent(ts[0], S[:n])
                post = np.nanmean(S[k:n] - R[k:n], axis=0)
                for j, v in enumerate(series):
                    out.append(dict(candidate=name, switch=sw, end=end, group=v[0], level=v[1], mean_difference_after_switch=post[j], slope_V310=tr[3, j], slope_spliced=ts[3, j], slope_difference=ts[3, j] - tr[3, j], p_V310=tr[1, j], p_spliced=ts[1, j], p_V310_dependent=pr[j], p_spliced_dependent=ps[j],
                                    newly_significant=bool((tr[1, j] >= .05) & (ts[1, j] < .05)), reversed=bool((tr[1, j] < .05) & (ts[1, j] < .05) & (tr[2, j] * ts[2, j] < 0)), lost_significance=bool((tr[1, j] < .05) & (ts[1, j] >= .05)),
                                    newly_significant_dependent=bool((pr[j] >= .05) & (ps[j] < .05)), lost_significance_dependent=bool((pr[j] < .05) & (ps[j] >= .05)), unsuitable_for_trend=bool(abs(post[j]) > ctx.V["signal_flag"])))
        log(name, sw, round(time.monotonic() - t))
    ctx.table(f"parts/s15_{name}", out)


def report(ctx):
    ctx.table("s15_strata_trends", [r for n in CANDS for r in rows(ctx.tables() / f"parts/s15_{n}.csv")])
    # units beyond the 2-point signal line in the test period, from the gated unit table
    rec, flag = [], []
    for r in rows(ctx.tables() / "s7_units_test.csv"):
        known = r["assessed"] == "True"
        over = known and abs(float(r["bias"])) > ctx.V["signal_flag"]
        rec.append(dict(candidate=r["candidate"], basin=r["basin"], landuse=r["landuse"], held=r["held"], km2=float(r["km2"]), assessed=known, bias=float(r["bias"]) if known else np.nan, beyond_2_points=over))
    ctx.table("s15_signal_units", [r for r in rec if r["beyond_2_points"]])
    for n in CANDS:
        for geo in ("all", "held"):
            for l in ["all"] + list(LU.values())[:5]:
                q = [r for r in rec if r["candidate"] == n and (geo == "all" or r["held"] == "True") and l in ("all", r["landuse"])]
                A, K, O = (sum(r["km2"] for r in q if f(r)) for f in (lambda r: True, lambda r: r["assessed"], lambda r: r["beyond_2_points"]))
                if A:
                    flag.append(dict(candidate=n, geography=geo, landuse=l, units=len(q), km2=A, assessed_share=K / A, beyond_2_points_share_of_assessed=O / K if K else np.nan, units_beyond=sum(r["beyond_2_points"] for r in q)))
    ctx.table("s15_signal_area", flag)
    for r in flag:
        if r["landuse"] == "all":
            log({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    run(ctx, sys.argv[3]) if sys.argv[1] == "run" else report(ctx)
