"""EXPLORATORY (amendment A15, written after the test period was opened): is the V310 reference itself stable near the end of MODIS?

    python -I s12_baseline.py final
1. Isolated low-cover cells: V310 below 30 % where its own 2001-2015 same-month mean is at least 70 %, for every month since 2001.
   "Contradicted" = DEA and VIIRS both show at least 60 % in the same cell and month (2018 onwards).
2. Annual erosion comparison with and without the cells that hold a contradicted value in that year, on cells where V310 and all three
   candidates have every month (no gap filling), so the numbers differ slightly from s9_erosion.py.
3. Change of candidate-minus-V310 bias from 2022-2023 to 2026, same calendar months and one V310 version, basin bootstrap.
Nothing here replaces a registered metric or verdict.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from erosion import *
from s7_agreement import REPS, M
LOW, NORMAL, OTHER = 30, 70, 60


def main(ctx):
    t = time.monotonic()
    c, clim = ctx.cells, ctx.clim()
    fine = Fine(c)
    W = np.stack([np.bincount(fine.cell, fine.R[:, m] * fine.kls * fine.area, c.n) for m in range(12)])      # erosion per unit C, by month
    kls = np.bincount(fine.cell, fine.kls * fine.area, c.n) / np.maximum(np.bincount(fine.cell, fine.area, c.n), 1e-9)
    path = {r["month"]: r["monthly_C_locked"] for r in rows(DATA / "months.csv") if r["monthly_C_locked"]}
    from s1_formula import seed_sample
    flags = {}

    def one(m):
        r, q = ctx.ref(m), int(m[5:]) - 1
        low = np.isfinite(r) & (r < LOW) & (clim[q] >= NORMAL)
        x = np.where(np.isfinite(r), W[q] * f_yang(np.nan_to_num(r).astype("float64")), 0)
        o = dict(month=m, valid_cells=int(np.isfinite(r).sum()), low_cells=int(low.sum()), low_share_of_month_erosion=float(x[low].sum() / x.sum()))
        if m >= "2018-01":
            a, b = ctx.cover("DEA", m), ctx.cover("VIIRS", m)
            both = low & np.isfinite(a) & np.isfinite(b)
            con = both & (a >= OTHER) & (b >= OTHER)
            flags[m] = con
            some = con.any()
            o.update(low_cells_seen_by_both=int(both.sum()), contradicted_cells=int(con.sum()), contradicted_share_of_month_erosion=float(x[con].sum() / x.sum()),
                     V310_cover=float(r[con].mean()) if some else np.nan, DEA_cover=float(a[con].mean()) if some else np.nan, VIIRS_cover=float(b[con].mean()) if some else np.nan, V310_climatology=float(clim[q][con].mean()) if some else np.nan,
                     forest_share=float((c.lu[con] == 1).mean()) if some else np.nan, KLS_ratio_to_state=float(kls[con].mean() / kls.mean()) if some else np.nan)
            if some and path.get(m):
                s = seed_sample(path[m], c)
                ok = con & np.isfinite(s)
                o.update(SEED_C_median_in_cells=float(np.median(s[ok])), SEED_C_expected_from_DEA_cover=float(np.median(f_seedlike(a[ok].astype("float64")))), SEED_C_from_V310_cover=float(np.median(f_seedlike(r[ok].astype("float64")))))
        return o
    with ThreadPoolExecutor(16) as ex:
        ev = list(ex.map(one, ctx.allm))
    ctx.table("s12_low_cover_events", ev)
    log("events", round(time.monotonic() - t))

    out = []
    for y, ms in ctx.years.items():
        with ThreadPoolExecutor(12) as ex:
            C = {n: f_yang(np.stack(list(ex.map((ctx.ref if n == "V310" else (lambda m, n=n: ctx.cover(n, m))), ms))).astype("float64")).astype("float32") for n in ["V310"] + CANDS}
        full = np.all([np.isfinite(v).all(axis=0) for v in C.values()], axis=0)
        bad = np.any([flags[m] for m in ms], axis=0)
        for tag, use in (("all cells", full), ("without contradicted cells", full & ~bad)):
            A = {n: fine.run(v, use, ms) for n, v in C.items()}
            h = {n: [fine.top(a, .05), fine.top(a, .10)] for n, a in A.items()}
            for n in CANDS:
                s = summarise(fine.pair(A["V310"], A[n], h["V310"], h[n]).sum(axis=0))
                out.append(dict(year=y, cells=tag, candidate=n, km2=s["km2"], excluded_share=float(c.w[full & bad].sum() / c.w[full].sum()) if "without" in tag else 0., erosion_V310=s["erosion_ref"], erosion_change_pct=s["erosion_change_pct"], exceed_change_pts=s["exceed_change_pts_0.5"], cross_pct=s["cross_pct_0.5"], dice_hot5=s["dice_hot5"]))
    ctx.table("s12_erosion_without_events", out)
    log("erosion", round(time.monotonic() - t))

    # bias change inside the C6.1 version, January-November only; every basin keeps its own area weight
    rng = np.random.default_rng(SEEDS[0])
    acc = {n: np.load(ctx.out / f"acc_{n}.npz") for n in CANDS}
    nbas = acc["DEA"]["basins"].size
    w = rng.multinomial(nbas, np.full(nbas, 1 / nbas), REPS).astype("float64")
    one_ = np.ones((1, nbas))

    def bias(n, years, g):
        ms = list(acc[n]["months"])
        i = [k for k, m in enumerate(ms) if m[:4] in years and m[5:] != "12"]
        q = sums[n][i].sum(axis=0)
        return (g @ q[:, 1]) / (g @ q[:, 0])
    sums = {n: acc[n]["sums"][:, 0].sum(axis=(2, 3))[:, :, [0, M["d"]]] for n in CANDS}
    drift = []
    for a, b in ((("2022", "2023"), ("2024",)), (("2022", "2023"), ("2025",)), (("2022", "2023"), ("2026",))):
        d = {n: (float((bias(n, b, one_) - bias(n, a, one_))[0]), bias(n, b, w) - bias(n, a, w)) for n in CANDS}
        for n in CANDS:
            lo, hi = ci(d[n][1], .95)
            drift.append(dict(quantity=f"{n} minus V310", base="+".join(a), year=b[0], change=d[n][0], lo95=lo, hi95=hi))
        for p, q in (("DEA", "VIIRS"), ("fusion", "VIIRS"), ("DEA", "fusion")):
            lo, hi = ci(d[p][1] - d[q][1], .95)
            drift.append(dict(quantity=f"{p} minus {q}", base="+".join(a), year=b[0], change=d[p][0] - d[q][0], lo95=lo, hi95=hi))
    ctx.table("s12_bias_change", drift)
    last = np.any([flags[m] for m in ("2026-06", "2026-07", "2026-08")], axis=0)
    np.savez_compressed(ctx.out / "map_contradicted_2026.npz", winter=last, test_period=np.any([flags[m] for m in ctx.test], axis=0))
    for r in ev[-18:]:
        log({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
    for r in out + drift:
        log({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
    log("done", round(time.monotonic() - t))


if __name__ == "__main__":
    main(Ctx(sys.argv[1]))
