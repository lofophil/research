"""Cover and C agreement with V310: source, resolution and total effects, H1, skill, completeness, sensitivities.

    python -I s7_agreement.py acc final DEA|fusion|VIIRS     monthly sums by basin x land use x cover class
    python -I s7_agreement.py sens final DEA|fusion|VIIRS    variants of the candidate (test months)
    python -I s7_agreement.py report final                   tables, bootstrap intervals, H1
Source = C(aggregated candidate cover) - C(V310); resolution = mean of 30 m C - C(aggregated cover); VIIRS has no resolution term.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
FN = list(FORMULAS)
MET = ["w", "ref", "d", "d2", "w_clim", "d2_clim", "c2_clim", "n"] + [f"{k}_{f}" for f in FN for k in ("Cref", "src", "res", "res_corr")]
M = {k: i for i, k in enumerate(MET)}
GEO = ["held", "other", "all"]
SENS = {"DEA": ["base", "valid50", "valid90", "n3", "noL7"], "fusion": ["base", "valid50", "valid90", "clip110"], "VIIRS": ["base", "qa0", "seed1", "seed2", "seed3", "seed4"]}
REPS = 2000


@njit(nogil=True)
def accumulate(x, g, w, out):
    """x: k x cells float32, g: group (or -1), w: weights. NaN never reaches here."""
    for i in range(g.size):
        if g[i] >= 0:
            o = out[g[i]]
            for k in range(x.shape[0]):
                o[k] += w[i] * x[k, i]


def acc(ctx, name):
    t = time.monotonic()
    c = ctx.cells
    bas, bi = np.unique(c.basin, return_inverse=True)
    lu = c.lu.astype("int64") - 1
    ms = [m for m in ctx.post if m >= START[name]]
    out = np.zeros((len(ms), 2, bas.size, 6, 5, len(MET)))
    clim = ctx.clim()
    close, clipped = np.zeros(len(ms)), np.zeros((len(ms), 2))
    mean = np.zeros((4, c.n))
    has30 = name != "VIIRS"

    def one(i):
        m = ms[i]
        r, x = ctx.ref(m), ctx.cover(name, m).astype("float32")
        cl = clim[int(m[5:]) - 1]
        ok = np.isfinite(r) & np.isfinite(x) & ctx.keep
        z = np.zeros((len(MET), c.n), "float32")
        d, dc = x - r, r - cl
        hc = np.isfinite(cl)
        z[0], z[1], z[2], z[3], z[4] = 1, r, d, d * d, hc
        z[5], z[6] = np.where(hc, d * d, 0), np.where(hc, dc * dc, 0)
        thirty = has30 and (ctx.final or m >= "2022-01")
        if thirty:
            a = ctx.raw30(name, m)
            sh = ctx.noise_share(name, m, x, np.asarray(a[3]))
        for q, f in enumerate(FN):
            cr, cx = FORMULAS[f](r.astype("float64")), FORMULAS[f](x.astype("float64"))
            z[8 + 4 * q], z[9 + 4 * q] = cr, cx - cr
            if thirty:
                c30 = np.asarray(a[4 + q]).astype("float64")
                z[10 + 4 * q], z[11 + 4 * q] = c30 - cx, (c30 - cx) * (1 - sh)
                close[i] = max(close[i], np.abs((cx - cr) + (c30 - cx) - (c30 - cr))[ok].max())
        if thirty:
            clipped[i] = (sh[ok] >= 1).mean(), np.mean(sh[ok])
        z[:, ~ok] = 0
        for v, base in enumerate(((r + x) / 2, cl)):
            b = np.digitize(np.nan_to_num(base, nan=0), BINS)
            g = np.where(ok & np.isfinite(base), (bi * 6 + lu) * 5 + b, -1)
            o = np.zeros((bas.size * 30, len(MET)))
            accumulate(z, g, c.w, o)
            k = np.bincount(g[g >= 0], minlength=bas.size * 30)
            o[:, 7] = k
            out[i, v] = o.reshape(bas.size, 6, 5, -1)
        if m in ctx.test:
            with lock:
                mean[0] += np.where(ok, d, 0)
                mean[1] += ok
                mean[2] += z[8]
                mean[3] += z[9]
    from threading import Lock
    lock = Lock()
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(one, range(len(ms))))
    np.savez(ctx.out / f"acc_{name}.npz", sums=out, months=ms, basins=bas, closure=close, noise=clipped)
    with np.errstate(invalid="ignore", divide="ignore"):
        np.savez_compressed(ctx.out / f"map_{name}.npz", bias=(mean[0] / mean[1]).astype("float32"), months=mean[1].astype("int16"), rel_C_Yang=(mean[3] / mean[2]).astype("float32"))
    log("acc", name, len(ms), "closure", close.max(), "noise share mean", clipped[clipped[:, 1] > 0, 1].mean() if has30 else None, round(time.monotonic() - t))


def sens(ctx, name):
    t = time.monotonic()
    c, recs = ctx.cells, []
    masks = {"held": ctx.held, "other": ctx.keep & ~ctx.held, "all": ctx.keep}

    def one(job):
        v, m = job
        r, x = ctx.ref(m), ctx.cover(name, m, None if v == "base" else v)
        ok = np.isfinite(r) & np.isfinite(x)
        d = np.where(ok, x - r, 0).astype("float64")
        return v, {g: np.array([(c.w * d * q).sum(), (c.w * d * d * q).sum(), (c.w * ok * q).sum(), (ok & q).sum(), q.sum()]) for g, q in masks.items()}
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, [(v, m) for v in SENS[name] for m in ctx.test]))
    for v in SENS[name]:
        for g in masks:
            s = sum(r[1][g] for r in res if r[0] == v)
            recs.append(dict(candidate=name, variant=v, geography=g, bias=s[0] / s[2], rmsd=np.sqrt(s[1] / s[2]), valid_share=s[3] / s[4]))
    ctx.table(f"parts/s7_sens_{name}", recs)
    log("sens", name, round(time.monotonic() - t))


class Boot:
    """Crossed bootstrap: basins x season-aligned 3-month blocks, multinomial weights."""
    def __init__(s, S, seasons, seed=SEEDS[0], reps=REPS):
        """S: basins x blocks x K."""
        rng = np.random.default_rng(seed)
        wb, wt = boot_weights(S.shape[0], seasons, reps, rng)
        a = (wb @ S.reshape(S.shape[0], -1)).reshape(reps, S.shape[1], -1)
        s.reps = np.einsum("rt,rtk->rk", wt, a)
        s.point = S.sum(axis=(0, 1))


def rate(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b > 0, a / b, np.nan)


def h1_stats(x, lus, bins):
    """x: ... x season x land use x cover class x (w, d). lus, bins: classes present in the full sample.
    Season and land-use ranges and the low-cover contrast; NaN when a needed class is missing from a replicate."""
    w, d = x[..., 0], x[..., 1]
    s = rate(d.sum(axis=(-2, -1)), w.sum(axis=(-2, -1)))
    l = rate(d[..., :5, :].sum(axis=(-3, -1)), w[..., :5, :].sum(axis=(-3, -1)))
    c = rate(d.sum(axis=(-3, -2)), w.sum(axis=(-3, -2)))
    low = rate(d[..., :2].sum(axis=(-3, -2, -1)), w[..., :2].sum(axis=(-3, -2, -1)))
    lq, hi = l[..., lus], c[..., [b for b in bins if b >= 2]]
    return dict(season_range=s.max(axis=-1) - s.min(axis=-1), landuse_range=lq.max(axis=-1) - lq.min(axis=-1), low_cover_bias=low,
                low_minus_max_other=np.abs(low) - np.abs(hi).max(axis=-1)), dict(season=s, landuse=l, bin=c)


def report(ctx):
    t = time.monotonic()
    V, c = ctx.V, ctx.cells
    periods = {"test": ctx.test}
    if ctx.final:
        periods.update(fit=[m for m in ctx.post if m < "2022"], selection=months("2022-01", "2023-12"))
    overall, groups, dec, units, h1, drift, closure, bybasin = [], [], [], [], [], [], [], []
    for name in CANDS:
        z = np.load(ctx.out / f"acc_{name}.npz")
        S, ms, bas = z["sums"], list(z["months"]), z["basins"]
        held = np.isin(bas, ctx.held_ids)
        closure.append(dict(candidate=name, max_abs_closure_error=float(z["closure"].max()), mean_noise_share=float(np.mean(z["noise"][z["noise"][:, 1] > 0, 1])) if name != "VIIRS" else float("nan"),
                            cells_fully_explained_by_noise=float(np.mean(z["noise"][z["noise"][:, 1] > 0, 0])) if name != "VIIRS" else float("nan")))
        for pn, pm in periods.items():
            idx = [i for i, m in enumerate(ms) if m in pm]
            if not idx:
                continue
            bl, bs = blocks_of([ms[i] for i in idx])
            P = np.zeros((2, bas.size, len(bs), 6, 5, len(MET)))
            for j, i in enumerate(idx):
                P[:, :, bl[j]] += S[i]
            seas = bs
            for geo in GEO:
                gk = held if geo == "held" else ~held if geo == "other" else np.ones(bas.size, bool)
                Q = P[0][gk]
                has = Q[..., 0].sum(axis=(1, 2, 3)) > 0
                Q, Qc = Q[has], P[1][gk][has]
                tot = Q.sum(axis=(2, 3))
                B_ = Boot(tot, seas)
                p, r = B_.point, B_.reps
                o = dict(candidate=name, period=pn, geography=geo, months=len(idx), n_cell_months=int(p[M["n"]]), basins=int(has.sum()), blocks=len(bs), bias=p[M["d"]] / p[0], rmsd=np.sqrt(p[M["d2"]] / p[0]), skill=1 - p[M["d2_clim"]] / p[M["c2_clim"]])
                o["bias_lo"], o["bias_hi"] = ci(rate(r[:, M["d"]], r[:, 0]))
                o["skill_lo"], o["skill_hi"] = ci(1 - rate(r[:, M["d2_clim"]], r[:, M["c2_clim"]]))
                o["bias_ok"], o["rmsd_ok"], o["skill_ok"] = abs(o["bias"]) <= V["T"], o["rmsd"] <= V["pixel_rmsd"], o["skill_lo"] > 0
                overall.append(o)
                for f in FN:
                    cr = r[:, M[f"Cref_{f}"]]
                    e = dict(candidate=name, period=pn, geography=geo, formula=f, n_cell_months=int(p[M["n"]]), C_ref=p[M[f"Cref_{f}"]] / p[0])
                    terms = {"source": ["src"]} if name == "VIIRS" else {"source": ["src"], "resolution": ["res"], "resolution_noise_corrected": ["res_corr"], "total": ["src", "res"], "total_noise_corrected": ["src", "res_corr"]}
                    if name != "VIIRS" and p[M[f"res_{f}"]] == 0:
                        terms = {"source": ["src"]}
                    for k, parts in terms.items():
                        a, b = sum(p[M[f"{q}_{f}"]] for q in parts), sum(r[:, M[f"{q}_{f}"]] for q in parts)
                        e[f"{k}_abs"], e[f"{k}_rel"] = a / p[0], a / p[M[f"Cref_{f}"]]
                        e[f"{k}_rel_lo"], e[f"{k}_rel_hi"] = ci(rate(b, cr))
                    e["limit_rel"], e["limit_abs"] = V["C"][f]["by_landuse"]["all"]["rel"], V["C"][f]["by_landuse"]["all"]["abs"]
                    e["source_ok"] = abs(e["source_rel"]) <= e["limit_rel"]
                    dec.append(e)
                # groups and H1: season comes from the block
                X = np.zeros((Q.shape[0], len(bs), 4, 6, 5, 2))
                Xc = X.copy()
                for b in range(len(bs)):
                    X[:, b, bs[b]] = Q[:, b][..., [0, 2]]
                    Xc[:, b, bs[b]] = Qc[:, b][..., [0, 2]]
                for tag, X_ in (("mean_of_both", X), ("v310_climatology", Xc)):
                    bt = Boot(X_.reshape(X_.shape[0], len(bs), -1), seas)
                    pt = bt.point.reshape(4, 6, 5, 2)
                    lus, bins = np.flatnonzero(pt[:, :5, :, 0].sum(axis=(0, 2)) > 0), np.flatnonzero(pt[..., 0].sum(axis=(0, 1)) > 0)
                    st, cl = h1_stats(pt, lus, bins)
                    sr, cr_ = h1_stats(bt.reps.reshape(-1, 4, 6, 5, 2), lus, bins)
                    rec = dict(candidate=name, period=pn, geography=geo, cover_classes_by=tag)
                    for k in st:
                        rec[k] = float(st[k])
                        rec[f"{k}_lo"], rec[f"{k}_hi"] = ci(sr[k])
                        rec[f"{k}_dropped"] = int(np.isnan(sr[k]).sum())
                        rec[f"{k}_valid_replicates"] = int(np.isfinite(sr[k]).sum())
                    rec["blocks"] = f"{X_.shape[0]} basins x {len(bs)} season-aligned 3-month blocks"
                    vv = V["H1_version"]
                    rec.update(version_season_range=vv["season_range"], version_landuse_range=vv["landuse_range"])
                    sup = rec["season_range_lo"] > vv["season_range"] and rec["landuse_range_lo"] > vv["landuse_range"] and rec["low_minus_max_other_lo"] > 0
                    rej = (rec["season_range_hi"] <= vv["season_range"] and rec["landuse_range_hi"] <= vv["landuse_range"]) or rec["low_minus_max_other_hi"] < 0
                    rec["verdict"] = "descriptive" if name == "VIIRS" else "supported" if sup else "rejected" if rej else "insufficient"
                    h1.append(rec)
                    if tag == "mean_of_both":
                        for dim, nm in (("season", SEASON_NAMES), ("landuse", list(LU.values())[:5]), ("bin", BIN_NAMES)):
                            for j, q in enumerate(nm):
                                lo, hi = ci(cr_[dim][:, j])
                                groups.append(dict(candidate=name, period=pn, geography=geo, group=dim, level=q, bias=float(cl[dim][j]), lo=lo, hi=hi))
                # C bias by the same groups (absolute and relative), main formula
                for dim, ax in (("landuse", (0, 1, 3)), ("bin", (0, 1, 2))):
                    y = Q.sum(axis=ax)
                    for j in range(5):
                        for f in FN:
                            if y[j, 0] > 0:
                                groups.append(dict(candidate=name, period=pn, geography=geo, group=f"C_{f}_{dim}", level=(list(LU.values())[:5] if dim == "landuse" else BIN_NAMES)[j], bias=float(y[j, M[f"src_{f}"]] / y[j, 0]), rel=float(y[j, M[f"src_{f}"]] / y[j, M[f"Cref_{f}"]])))
                for s in range(4):
                    y = Q[:, bs == s].sum(axis=(0, 1, 2, 3))
                    for f in FN:
                        groups.append(dict(candidate=name, period=pn, geography=geo, group=f"C_{f}_season", level=SEASON_NAMES[s], bias=float(y[M[f"src_{f}"]] / y[0]), rel=float(y[M[f"src_{f}"]] / y[M[f"Cref_{f}"]])))
            if pn == "test":
                y = P[0].sum(axis=(1, 3))          # basin x lu x metric
                T_ = S[idx, 0].sum(axis=3)         # month x basin x lu x metric, for the monthly valid-cell gate (amendment A20)
                u = Units(c, ctx.keep)
                for j in range(u.n):
                    mm = T_[:, list(bas).index(u.basin[j]), u.lu[j] - 1]
                    gate = (mm[:, M["n"]] >= MINCELLS) & (mm[:, 0] >= .5 * u.area[j])
                    q = mm[gate].sum(axis=0) if gate.any() else np.zeros(len(MET))
                    known = gate.mean() >= MINSHARE
                    if not known:
                        q = np.zeros(len(MET))
                    lu = LU[int(u.lu[j])]
                    r = dict(candidate=name, basin=u.names[j], landuse=lu, held=bool(u.basin[j] in ctx.held_ids), km2=u.area[j], cells=int(u.cells[j]), months=len(gate), months_with_100_cells=int((mm[:, M["n"]] >= MINCELLS).sum()), months_used=int(gate.sum()), fewest_joint_cells=int(mm[:, M["n"]].min()), assessed=bool(known), n_cell_months=int(q[M["n"]]), bias=q[M["d"]] / q[0] if q[0] > 0 else float("nan"), rmsd=np.sqrt(q[M["d2"]] / q[0]) if q[0] > 0 else float("nan"),
                             bias_limit=V["T"], signal_flag=bool(abs(q[M["d"]] / q[0]) > V["signal_flag"]) if q[0] > 0 else None)
                    with np.errstate(invalid="ignore"):
                        q = np.where(q[0] > 0, q, np.nan)
                    r["bias_ok"] = abs(r["bias"]) <= V["T"]
                    for f in FN:
                        lim = V["C"][f]["by_landuse"][lu]["rel"]
                        r[f"C_rel_source_{f}"] = q[M[f"src_{f}"]] / q[M[f"Cref_{f}"]]
                        if name != "VIIRS":
                            r[f"C_rel_resolution_{f}"], r[f"C_rel_total_{f}"] = q[M[f"res_{f}"]] / q[M[f"Cref_{f}"]], (q[M[f"src_{f}"]] + q[M[f"res_{f}"]]) / q[M[f"Cref_{f}"]]
                        r[f"C_rel_limit_{f}"], r[f"C_ok_{f}"] = lim, bool(abs(r[f"C_rel_source_{f}"]) <= lim)
                    units.append(r)
                for j, b in enumerate(bas):
                    q = y[j].sum(axis=0)
                    if q[0] > 0:
                        bybasin.append(dict(candidate=name, basin=c.basin_name.get(int(b), "none"), held=bool(b in ctx.held_ids), bias=q[M["d"]] / q[0], rmsd=np.sqrt(q[M["d2"]] / q[0]), C_rel_source_Yang=q[M["src_Yang"]] / q[M["Cref_Yang"]]))
        for yv in sorted({m[:4] for m in ms}):
            k = [i for i, m in enumerate(ms) if m[:4] == yv]
            for geo, gk in (("held", held), ("other", ~held), ("all", np.ones(bas.size, bool))):
                q = S[k, 0][:, gk].sum(axis=(0, 1, 2, 3))
                if q[0] > 0:
                    drift.append(dict(candidate=name, year=int(yv), geography=geo, bias=q[M["d"]] / q[0], rmsd=np.sqrt(q[M["d2"]] / q[0]), mean_v310=q[M["ref"]] / q[0]))
    for n, r in (("s7_overall", overall), ("s7_groups", groups), ("s7_decomposition", dec), ("s7_units_test", units), ("s7_H1", h1), ("s7_bias_by_year", drift), ("s7_closure", closure), ("s7_basins_test", bybasin)):
        ctx.table(n, r)
    ctx.table("s7_sensitivity", [r for n in CANDS for r in rows(ctx.tables() / (f"parts/s7_sens_{n}.csv" if ctx.final else f"s7_sens_{n}.csv"))])
    for o in overall:
        if o["period"] == "test":
            log({k: (round(v, 3) if isinstance(v, float) else v) for k, v in clean(o).items()})
    for o in h1:
        if o["period"] == "test" and o["geography"] == "held":
            log({k: (round(v, 3) if isinstance(v, float) else v) for k, v in clean(o).items()})
    log("report", round(time.monotonic() - t))


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    {"acc": lambda: acc(ctx, sys.argv[3]), "sens": lambda: sens(ctx, sys.argv[3]), "report": lambda: report(ctx)}[sys.argv[1]]()
