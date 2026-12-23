"""Protocol 5.1: thresholds from V310 version differences and field-plot error only, then frozen with a SHA-256.

Uses non-held-out basins (split band 6), V310 and SLATS. No candidate product is read.
Interpretations that the protocol left open are listed in the output under "definitions".
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from erosion import *
import pandas as pd


def pctl(x, w=None, q=95):
    x = np.asarray(x, "float64")
    return float(np.nanpercentile(x, q))


def field(cells, c6):
    """V310 (C6) minus SLATS total cover. Field cover seen from above: 1-(1-over)(1-mid)(1-ground)."""
    s = pd.read_csv(DATA / "slats_development.csv")
    raw = pd.read_csv(RAW / "SLATS/star_transects.csv", usecols=["obs_key", "over_g", "over_d", "over_b", "mid_g", "mid_d", "mid_b", "crypto"])
    s = s.merge(raw, on="obs_key", validate="one_to_one")
    g = (s.green + s.dead + s.litter).clip(0, 100) / 100
    o, m = (s[[f"{k}_{j}" for j in "gdb"]].fillna(0).sum(axis=1).clip(0, 100) / 100 for k in ("over", "mid"))
    s["ground"], s["total"] = 100 * g, 100 * (1 - (1 - o) * (1 - m) * (1 - g))
    s["month"], s["cell"] = s.date.str[:7], cells.index[s.row, s.col]
    s["v310"] = [float(c6[C6M.index(k), i]) if k in C6M else np.nan for k, i in zip(s.month, s.cell)]
    s.loc[s.v310 == 255, "v310"] = np.nan
    s = s[s.v310.notna()]
    out = {}
    rng = np.random.default_rng(SEEDS[0])
    for name in ("total", "ground"):
        d = (s.v310 - s[name]).groupby(s.site).agg(["sum", "count"]).to_numpy()
        k = rng.integers(0, len(d), (10000, len(d)))
        b = d[k, 0].sum(axis=1) / d[k, 1].sum(axis=1)
        lo, hi = np.percentile(b, [2.5, 97.5])
        e = (s.v310 - s[name]).to_numpy()
        out[name] = dict(n=len(s), sites=len(d), bias=float(e.mean()), rmse=float(np.sqrt((e ** 2).mean())), ci95=[float(lo), float(hi)], half_width=float((hi - lo) / 2))
    return out, s


def seasonal_adjust(cells, c6, c61):
    """C6 shifted to C6.1 with each cell's own seasonal mean difference over the 13 overlap months."""
    k = C6M.index("2022-01")
    a, b = c6[k:k + 13].astype("float32"), c61[:13].astype("float32")
    a[a == 255], b[b == 255] = np.nan, np.nan
    d = b - a
    seas = np.array([season(m) for m in C6M[k:k + 13]])
    out = np.zeros((4, cells.n), "float32")
    for s in range(4):
        q = d[seas == s]
        n = np.isfinite(q).sum(axis=0)
        out[s] = np.where(n > 0, np.nansum(q, axis=0) / np.maximum(n, 1), 0)
    return out


def main():
    t0 = time.monotonic()
    if THRESH.exists():
        raise SystemExit("thresholds.json is frozen")
    cells = Cells()
    c6, c61 = (np.asarray(x) for x in dev_v310(cells))
    w = np.where(cells.sel, cells.w, 0)
    code, nu = cells.ucode.copy(), len(cells.units)
    code[(cells.unit < 0) | ~cells.sel] = -1
    ulu, ubasin = cells.units % 10, cells.units // 10
    T = {}

    # V: version difference by unit and month (at least 100 cells valid in both versions)
    k = C6M.index("2022-01")
    a, b = c6[k:k + 13].astype("float32"), c61[:13].astype("float32")
    a[a == 255], b[b == 255] = np.nan, np.nan
    d = b - a
    s, n = usum(d, w, code, nu)
    _, cnt = usum(d, np.ones(cells.n), code, nu)
    ok = cnt >= 100
    diff = np.where(ok, s / np.where(n > 0, n, 1), np.nan)
    V = pctl(np.abs(diff))
    rmsd = float(np.sqrt(wmean(d * d, w[None].repeat(13, 0))))
    pts, plots = field(cells, c6)
    S = pts["total"]["half_width"]
    T["V"], T["S"], T["T"] = V, S, max(V, S)
    T["pixel_rmsd"] = max(pts["total"]["rmse"], rmsd)
    log("V", V, "S", S, "field", pts, "version rmsd", rmsd)
    table("s2_version_difference_units", [dict(month=C6M[k + i], basin=int(ubasin[j]), landuse=LU[int(ulu[j])], cells=int(cnt[i, j]), diff_points=float(diff[i, j]))
                                          for i in range(13) for j in range(nu) if ok[i, j]])
    seas = np.array([season(m) for m in C6M[k:k + 13]])
    ws = [float(wmean(d[seas == q], np.broadcast_to(w, d[seas == q].shape))) for q in range(4)]
    wl = [float(wmean(d, np.where(cells.lu == l, w, 0)[None].repeat(13, 0))) for l in range(1, 6)]
    mid = (a + b) / 2
    bins = np.where(np.isfinite(mid), np.digitize(mid, BINS), -1)
    wb = [float(np.nansum(np.where(bins == q, d, 0) * w) / np.sum((bins == q) * w)) for q in range(5)]
    low, other = float(np.nansum(np.where((bins == 0) | (bins == 1), d, 0) * w) / np.sum(((bins == 0) | (bins == 1)) * w)), wb[2:]
    T["H1_version"] = dict(season_mean=dict(zip(SEASON_NAMES, ws)), season_range=max(ws) - min(ws), landuse_mean=dict(zip(list(LU.values())[:5], wl)), landuse_range=max(wl) - min(wl),
                           cover_bin_mean=dict(zip(BIN_NAMES, wb)), low_cover_mean=low, low_minus_max_other=abs(low) - max(map(abs, other)))

    # C thresholds per formula: version (95th percentile over unit-months) and +-T (pooled by land use, 2022, C6.1)
    TT = T["T"]
    C = {}
    a12, b12 = a[:12], b[:12]
    for name, f in FORMULAS.items():
        ca, cb = f(a12), f(b12)
        both = np.isfinite(ca) & np.isfinite(cb)
        sa, na = usum(np.where(both, ca, np.nan), w, code, nu)
        sb, _ = usum(np.where(both, cb, np.nan), w, code, nu)
        good = ok[:12]
        ab, rel = np.where(good, (sb - sa) / np.where(na > 0, na, 1), np.nan), np.where(good, sb / np.where(sa > 0, sa, 1) - 1, np.nan)
        r = dict(version_abs_p95=pctl(np.abs(ab)), version_rel_p95=pctl(np.abs(rel)), by_landuse={})
        up, dn = f(np.clip(b12 - TT, 0, 100)), f(np.clip(b12 + TT, 0, 100))
        for l in [0, 1, 2, 3, 4, 5]:
            wt = np.broadcast_to(w if l == 0 else np.where(cells.lu == l, w, 0), cb.shape)
            m0, m1, m2 = float(wmean(cb, wt)), float(wmean(up, wt)), float(wmean(dn, wt))
            pa, pr = max(abs(m1 - m0), abs(m2 - m0)), max(abs(m1 / m0 - 1), abs(m2 / m0 - 1))
            r["by_landuse"]["all" if l == 0 else LU[l]] = dict(mean_C=m0, shift_abs=pa, shift_rel=pr, abs=max(pa, r["version_abs_p95"]), rel=max(pr, r["version_rel_p95"]))
        C[name] = r
    T["C"] = C
    log("C thresholds", {k: v["by_landuse"]["all"] for k, v in C.items()}, round(time.monotonic() - t0))

    # Erosion thresholds, 2022, non-held-out basins
    fine = Fine(cells)
    ga, gb = a.copy(), b.copy()
    fill_gaps(ga, 2), fill_gaps(gb, 2)
    ga, gb = ga[:12], gb[:12]
    use = np.isfinite(ga).all(axis=0) & np.isfinite(gb).all(axis=0) & cells.sel
    ero = {}
    for name, f in FORMULAS.items():
        base = fine.run(f(gb), use, months("2022-01", "2022-12"))
        hb = [fine.top(base, .05), fine.top(base, .10)]
        e = {}
        for key, g in (("version_C6", ga), ("minus_T", np.clip(gb - TT, 0, 100)), ("plus_T", np.clip(gb + TT, 0, 100))):
            x = fine.run(f(g), use, months("2022-01", "2022-12"))
            hx = [fine.top(x, .05), fine.top(x, .10)]
            G = fine.pair(base, x, hb, hx)
            e[key] = dict(all=summarise(G.sum(axis=0)), **{LU[l]: summarise(G[fine.glu == l].sum(axis=0)) for l in range(1, 6)})
            um = np.array([summarise(q)["cross_pct_0.5"] if q[0] > 20 else np.nan for q in G[fine.glu <= 5]])
            ue = np.array([summarise(q)["erosion_change_pct"] if q[0] > 20 else np.nan for q in G[fine.glu <= 5]])
            e[key]["unit_p95"] = dict(cross_pct=pctl(um), erosion_change_pct=pctl(np.abs(ue)))
        lim = {}
        for z in ["all"] + [LU[l] for l in range(1, 6)]:
            v, p, m = (e[q][z] for q in ("version_C6", "plus_T", "minus_T"))
            lim[z] = {q: max(abs(v[q]), abs(p[q]), abs(m[q])) for q in ("erosion_change", "erosion_change_pct", "exceed_change_pts_0.5", "exceed_change_pts_0.2", "cross_pct_0.5", "cross_pct_0.2", "up_pct_0.5", "down_pct_0.5")}
            lim[z].update({q: min(v[q], p[q], m[q]) for q in ("dice_hot5", "dice_hot10")})
        ero[name] = dict(limits=lim, runs=e, H3_version=dict(exceed_change_abs_pts=abs(e["version_C6"]["all"]["exceed_change_pts_0.5"]), hotspot_shift=1 - e["version_C6"]["all"]["dice_hot5"]))
        log("erosion", name, {q: round(lim["all"][q], 3) for q in lim["all"]}, round(time.monotonic() - t0))
    T["erosion"] = ero

    # Trends: version background and the effect of a +-T step, units, to 2023-12 and (climatology-padded) to 2026-11
    adj = seasonal_adjust(cells, c6, c61)
    main = np.concatenate([c6[:C6M.index("2021-12") + 1], c61]).astype("float32")
    main[main == 255] = np.nan
    ms = months("2001-01", "2023-12")
    other = main.copy()
    for i, m in enumerate(ms):
        if m <= "2021-12":
            other[i] = np.clip(other[i] + adj[season(m)], 0, 100)
    area = np.bincount(np.where(code >= 0, code, nu), w, nu + 1)[:nu]
    ncell = np.bincount(np.where(code >= 0, code, nu), minlength=nu + 1)[:nu]
    big = (ncell >= 100) & (cells.units > 0)
    series = []
    for v in (main, other):
        s, n = usum(v, w, code, nu)
        series.append(np.where(n >= .5 * area, s / np.where(n > 0, n, 1), np.nan)[:, big])
    tr = [trends(x) for x in series]
    sp, rev = spurious(*tr)
    au = area[big]
    back = float(au[sp].sum() / au.sum())
    px = [trends(v, False) for v in (main[:, cells.sel], other[:, cells.sel])]
    sg = [fdr(p[1]) for p in px]
    pair_px = (~sg[0] & sg[1]) | (sg[0] & sg[1] & (np.sign(px[0][2]) != np.sign(px[1][2])))
    ws_ = cells.w[cells.sel]
    back_px = float(ws_[pair_px].sum() / ws_.sum())
    clim = np.stack([np.nanmean(series[0][m:180:12], axis=0) for m in range(12)])
    full = months("2001-01", "2026-11")
    ext = np.concatenate([series[0], np.stack([clim[int(m[5:]) - 1] for m in full[len(ms):]])])
    slopes, vs = {}, pctl(np.abs(tr[1][3] - tr[0][3]))
    for end, x in (("2023-12", series[0]), ("2026-11", ext)):
        base = trends(x)[3]
        for k_, m in SWITCH.items():
            if m > end:
                continue
            step = np.arange(len(x)) >= full.index(m)
            eff = max(float(np.nansum(np.abs(trends(x + sgn * TT * step[:, None])[3] - base) * au) / au.sum()) for sgn in (1, -1))
            slopes[f"{k_}_{end}"] = dict(version_p95=vs, step_T=eff, limit=max(vs, eff))
    T["trend"] = dict(slope_points_per_year=slopes, spurious_area_version_unit=back, reversal_area_version_unit=float(au[rev].sum() / au.sum()), spurious_area_version_pixel_fdr=back_px,
                      spurious_area_limit=max(.05, back), units=int(big.sum()), unit_area_km2=float(au.sum()))
    log("trend", T["trend"], round(time.monotonic() - t0))
    T["jump"], T["recovery"] = TT, dict(amplitude=TT, months=2)
    T["reproduction"] = dict(mean_rel=.05, share=.90, pixel_rel=.10, spearman=.95)
    T["completeness"], T["signal_flag"] = dict(median=.95, minimum=.80), 2.0
    T["field_plots"] = pts
    T["version_rmsd"] = rmsd
    out = dict(run=RUN, frozen_utc=now(), units="percentage points of total cover unless stated", geography="non-held-out basins only (split band 6)", candidates_read=False,
               test_period_read=False, code_sha256={p: sha(CODE / p) for p in ("common.py", "stats.py", "erosion.py", "s2_thresholds.py")},
               definitions=[
                   "V: 95th percentile of |C6.1 - C6| over unit-months with at least 100 cells valid in both versions, 2022-01 to 2023-01.",
                   "S: half width of the site-bootstrap 95 % interval of mean (V310 C6 - SLATS total cover); field cover = 1-(1-over)(1-mid)(1-ground). Plot independence is unknown, so S is an error scale, not an accuracy claim.",
                   "Relative and absolute C, erosion and crossing-area limits are pooled by land use over non-held-out basins, because held-out units may not contribute to thresholds. A unit is judged with the limit of its land-use class.",
                   "Version part of unit limits for C: 95th percentile over unit-months. Version part for erosion: pooled 2022 value.",
                   "Slope limit: larger of the 95th percentile over units of the version slope difference and the area-weighted mean slope change caused by a +-T step at the switch. To 2026-11 the reference is padded with the 2001-2015 monthly mean, because V310 after 2023 was still closed.",
                   "Spurious-trend background: main reference (C6 to 2021-12, then C6.1) against the series with C6 shifted by each cell's seasonal overlap difference, to 2023-12.",
                   "Hotspot Dice limit: lowest of version, +T and -T."],
               values=T)
    save(THRESH, out)
    (RES / "thresholds.sha256").write_text(f"{sha(THRESH)}  thresholds.json  {now()}\n", encoding="utf-8")
    plots[["site", "date", "landuse" if "landuse" in plots else "row", "ground", "total", "v310"]].to_csv(WORK / "slats_v310.csv", index=False)
    log("frozen", sha(THRESH), round(time.monotonic() - t0))


if __name__ == "__main__":
    main()
