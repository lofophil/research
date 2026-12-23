"""POST HOC diagnosis (amendment A25): what does the DEA total-cover definition do to cover, C and threshold decisions?

    python -I s14_dea_definition.py month final 2020-01|2020-04|2020-07|2020-10
    python -I s14_dea_definition.py report final
The study uses 100 - BS. PV and NPV were only downloaded for four months of 2020, where the data step stored both definitions for the same
selected observation of every 30 m pixel (DEA_components: WO = 0, medoid chosen on PV + NPV, fit geography). So water mask, date, composite
and spatial mask are identical and only the definition differs. A third column is the product used in the study (WO 0 or 16, medoid on 100 - BS).
The four months say nothing about the size of the difference in 2024-2026 and nothing about which definition is closer to the ground.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from erosion import *
from thirty import g30, g30_locate, LUT, B
from rasterio.windows import Window
MS = ["2020-01", "2020-04", "2020-07", "2020-10"]
DEFS = ["PV+NPV", "100-BS"]


@njit(nogil=True)
def tally(a, nr, nc, idx, r0, c0, lut, out):
    """out: pixels, valid, sum PV+NPV, sum 100-BS, then C at 30 m for three formulas and two definitions, selected-definition counts."""
    h, w = a.shape[1:]
    for y in range(h):
        for x in range(w):
            r, c = g30_locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= idx.shape[0] or c >= idx.shape[1] or idx[r, c] < 0:
                continue
            g = out[r - r0, c - c0]
            g[0] += 1
            p, q = a[0, y, x], a[1, y, x]
            if p > 100 or q > 100:
                continue
            g[1] += 1
            g[2] += p
            g[3] += q
            for f in range(3):
                g[4 + f] += lut[p, f]
                g[7 + f] += lut[q, f]


def month(ctx, m):
    t = time.monotonic()
    c = ctx.cells
    idx = c.index.copy()
    idx[c.r[~c.fit], c.c[~c.fit]] = -1
    layout = g30.blocks((idx >= 0).astype("uint8"))[0]
    path = DATA / f"DEA_components/{m}.tif"
    with rio.open(path) as d:
        assert d.crs.to_epsg() == 3577 and d.descriptions[:2] == ("PV+NPV percent", "100-BS same date percent")
        fc, fr, fw, fh = round(d.transform.c / 30), round(-d.transform.f / 30), d.width, d.height
    agg = np.zeros((c.n, 10))

    def run(b):
        nr, nc, (a0, a1, b0, b1) = layout[b]
        a = np.full((2, B, B), 255, "uint8")
        x0, y0 = b[0] - fc, b[1] - fr
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(fw, x0 + B), min(fh, y0 + B)
        if xa < xb and ya < yb:
            with rio.open(path) as d:
                a[:, ya - y0:yb - y0, xa - x0:xb - x0] = d.read([1, 2], window=Window(xa, ya, xb - xa, yb - ya))
        part = np.zeros((a1 - a0, b1 - b0, 10))
        tally(a, nr, nc, idx, a0, b0, LUT, part)
        return b, part
    with ThreadPoolExecutor(10) as ex:
        for b, p in ex.map(run, sorted(layout)):
            a0, a1, b0, b1 = layout[b][2]
            k = idx[a0:a1, b0:b1]
            agg[k[k >= 0]] += p[k >= 0]
    np.save(ctx.out / f"dea_definition_{m}.npy", agg.astype("float32"))
    q = agg.sum(axis=0)
    stored = next(r for r in rows(DATA / "dea_pilot.csv") if r["month"] == m)
    log(m, "pixels", q[1], "proxy minus components", (q[3] - q[2]) / q[1], "data step", stored["proxy_signed_pp"], round(time.monotonic() - t))


def report(ctx):
    c, V = ctx.cells, ctx.V
    out, X = [], {}
    for m in MS:
        a = np.load(ctx.out / f"dea_definition_{m}.npy")
        with np.errstate(invalid="ignore", divide="ignore"):
            good = (a[:, 0] > 0) & (a[:, 1] >= .7 * a[:, 0])
            p, q = np.where(good, a[:, 2] / a[:, 1], np.nan), np.where(good, a[:, 3] / a[:, 1], np.nan)
        r, study = ctx.ref(m), ctx.cover("DEA", m)
        ok = c.fit & np.isfinite(p) & np.isfinite(q) & np.isfinite(r) & np.isfinite(study)
        X[m] = {k: np.where(ok, v, np.nan) for k, v in (("PV+NPV", p), ("100-BS", q), ("study product", study), ("V310", r))}
        for f in range(3):
            X[m][f"c30_{f}"] = np.where(ok, (a[:, 7 + f] - a[:, 4 + f]) / np.maximum(a[:, 1], 1), np.nan)
            X[m][f"c30ref_{f}"] = np.where(ok, a[:, 4 + f] / np.maximum(a[:, 1], 1), np.nan)
    pool = lambda k: np.concatenate([X[m][k] for m in MS])
    W, L = np.tile(c.w, 4), np.tile(c.lu, 4)
    mo = np.repeat(MS, c.n)
    cov = {k: pool(k).astype("float64") for k in ("PV+NPV", "100-BS", "study product", "V310")}
    base = np.isfinite(cov["V310"])
    cls = np.digitize(np.nan_to_num(cov["PV+NPV"]), BINS)

    def line(group, level, k):
        k = k & base
        if not k.any():
            return
        w = W[k]
        g = {n: np.average(v[k], weights=w) for n, v in cov.items()}
        e = dict(group=group, level=level, cell_months=int(k.sum()), **{f"cover_{n}": v for n, v in g.items()}, definition_difference=g["100-BS"] - g["PV+NPV"], study_minus_100BS_same_rule=g["study product"] - g["100-BS"],
                 **{f"bias_against_V310_{n}": g[n] - g["V310"] for n in ("PV+NPV", "100-BS", "study product")})
        for i, (f, fn) in enumerate(FORMULAS.items()):
            C = {n: np.average(fn(v[k]), weights=w) for n, v in cov.items()}
            e[f"C_change_from_definition_{f}"] = C["100-BS"] / C["PV+NPV"] - 1
            e[f"C_change_from_definition_30m_{f}"] = np.average(pool(f"c30_{i}")[k], weights=w) / np.average(pool(f"c30ref_{i}")[k], weights=w)
            for n in ("PV+NPV", "100-BS", "study product"):
                e[f"C_source_effect_{f}_{n}"] = C[n] / C["V310"] - 1
        out.append(e)
    line("all", "all", base)
    for m in MS:
        line("month", m, mo == m)
    for l in range(1, 6):
        line("landuse", LU[l], L == l)
    for i, n in enumerate(BIN_NAMES):
        line("cover class (PV+NPV)", n, cls == i)
    ctx.table("s14_dea_definition", out)

    # units: how many change side of T, and of the C limit, when the definition changes (mean of the four months)
    u = Units(c, c.fit)
    mean = {}
    for k in ("PV+NPV", "100-BS", "study product"):
        d = np.stack([X[m][k] - X[m]["V310"] for m in MS]).astype("float32")
        mean[k] = np.nanmean(u.mean(d, c.w, MINCELLS), axis=0)
    ok = np.all([np.isfinite(v) for v in mean.values()], axis=0)
    within = {k: np.abs(v) <= V["T"] for k, v in mean.items()}
    A = u.area * ok
    units = dict(units=int(ok.sum()), km2=float(A.sum()), T=V["T"], **{f"area_within_T_{k}": float((A * v).sum() / A.sum()) for k, v in within.items()}, area_changing_side_of_T=float((A * (within["PV+NPV"] != within["100-BS"])).sum() / A.sum()))

    # erosion: each month stands for its season (January for summer and so on), mean R; an illustration of threshold sensitivity, not an annual result
    fine, ero = Fine(c), []
    ms = months("2020-01", "2020-12")
    stand = {0: 0, 1: 1, 2: 2, 3: 3}
    use = np.all([np.isfinite(X[m]["V310"]) for m in MS], axis=0)
    for f, fn in FORMULAS.items():
        run = {k: fine.run(np.stack([fn(X[MS[stand[season(m)]]][k]) for m in ms]), use, ms) for k in ("V310", "PV+NPV", "100-BS")}
        h = {k: [fine.top(v, .05), fine.top(v, .10)] for k, v in run.items()}
        for a, b in (("PV+NPV", "100-BS"), ("V310", "PV+NPV"), ("V310", "100-BS")):
            s = summarise(fine.pair(run[a], run[b], h[a], h[b]).sum(axis=0))
            ero.append(dict(formula=f, reference=a, new=b, km2=s["km2"], erosion_change_pct=s["erosion_change_pct"], up_pct=s["up_pct_0.5"], down_pct=s["down_pct_0.5"], net_pts=s["exceed_change_pts_0.5"], cross_pct=s["cross_pct_0.5"], cross_limit_pct=V["erosion"][f]["limits"]["all"]["cross_pct_0.5"], dice_hot5=s["dice_hot5"],
                            basis="four months of 2020 standing for their seasons, mean R, fit geography"))
    ctx.table("s14_dea_definition_erosion", ero)
    ctx.table("s14_dea_definition_units", [units])
    for r in out[:5] + [units] + ero:
        log({k: (round(v, 4) if isinstance(v, float) else v) for k, v in clean(r).items()})


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    month(ctx, sys.argv[3]) if sys.argv[1] == "month" else report(ctx)
