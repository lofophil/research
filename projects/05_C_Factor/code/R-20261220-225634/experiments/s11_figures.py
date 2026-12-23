"""All figures, drawn only from the tables and maps written by the earlier scripts.

    python -I s11_figures.py final|rehearsal [name ...]
PNG, 300 dpi. region_*.png are the maps. Maps and curves of the CSIRO fusion product are for internal use until CSIRO confirms its licence.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates
from matplotlib.colors import ListedColormap, BoundaryNorm, LogNorm
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
plt.rcParams.update({"font.family": "Arial", "font.size": 8, "axes.titlesize": 8.5, "axes.labelsize": 8, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "legend.fontsize": 7.5,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": .7, "legend.frameon": False, "savefig.dpi": 300, "figure.dpi": 100})
COL = {"DEA": "#0072B2", "fusion": "#D55E00", "VIIRS": "#009E73", "V310": "#444444"}
NAME = {"DEA": "DEA Fractional Cover", "fusion": "CSIRO Landsat–Sentinel-2", "VIIRS": "VIIRS (NOAA-20)", "V310": "MODIS V310"}
SHORT = {"DEA": "DEA", "fusion": "CSIRO L–S2", "VIIRS": "VIIRS"}
LUN = {"protected_forest": "Protected areas\nand forest", "native_grazing": "Native\ngrazing", "modified_grazing": "Modified\ngrazing", "dry_cropping": "Dryland\ncropping", "irrigated_horticulture": "Irrigated and\nhorticulture"}
LUC = ["#1b7837", "#dfc27d", "#a6dba0", "#f1a340", "#5e3c99", "#d9d9d9"]
FNAME = {"Yang": "Yang", "Rosewell": "Rosewell", "SEEDlike": "SEED-inferred"}
METH = {"direct": "Direct", "linear": "Linear", "quantile": "Quantile", "linear_version_adjusted": "Linear, C6.1 target", "quantile_version_adjusted": "Quantile, C6.1 target"}


class Maps:
    """Cell vectors drawn on a longitude-latitude panel after averaging 3 x 3 cells."""
    def __init__(s, ctx):
        c = s.c = ctx.cells
        r0, r1, c0, c1 = c.r.min(), c.r.max() + 1, c.c.min(), c.c.max() + 1
        s.r1, s.c1 = r0 + (r1 - r0) // 3 * 3, c0 + (c1 - c0) // 3 * 3
        s.win = (slice(r0, s.r1), slice(c0, s.c1))
        s.ext = [c.tr.c + c0 * c.tr.a, c.tr.c + s.c1 * c.tr.a, c.tr.f + s.r1 * c.tr.e, c.tr.f + r0 * c.tr.e]
        s.basin = rio.open(DATA / "spatial/basin_id.tif").read(1)[s.win][1::3, 1::3]
        s.nsw = rio.open(DATA / "spatial/split.tif").read(1)[s.win][1::3, 1::3] > 0
        s.held = np.isin(s.basin, ctx.held_ids) & s.nsw
        s.lon = np.linspace(s.ext[0], s.ext[1], s.nsw.shape[1])
        s.lat = np.linspace(s.ext[3], s.ext[2], s.nsw.shape[0])

    def coarse(s, v):
        a = s.c.grid(np.asarray(v, "float32"))[s.win]
        a = a.reshape(a.shape[0] // 3, 3, a.shape[1] // 3, 3)
        with np.errstate(invalid="ignore"):
            n = np.isfinite(a).sum(axis=(1, 3))
            return np.where(n > 0, np.nansum(a, axis=(1, 3)) / np.maximum(n, 1), np.nan)

    def centre(s, v, fill):
        return s.c.grid(v, fill)[s.win][1::3, 1::3]

    def draw(s, ax, a, held=True, ticks=True, **k):
        im = ax.imshow(a, extent=s.ext, interpolation="nearest", aspect=1 / np.cos(np.radians(33)), **k)
        ax.contour(s.lon, s.lat, s.nsw, [.5], colors="k", linewidths=.5)
        if held:
            ax.contour(s.lon, s.lat, s.held, [.5], colors="k", linewidths=.9)
        for q in ("top", "right"):
            ax.spines[q].set_visible(True)
        ax.set_xticks([142, 146, 150], ["142°E", "146°E", "150°E"])
        ax.set_yticks([-36, -33, -30], ["36°S", "33°S", "30°S"])
        ax.tick_params(length=2.5, labelsize=7)
        if not ticks:
            ax.set_yticklabels([])
        return im


def letter(ax, i, t="", x=0.):
    ax.set_title(f"({chr(97 + i)}) {t}", loc="left", x=x)


def out(ctx, fig, name):
    d = FIG if ctx.final else ctx.out / "figures"
    d.mkdir(parents=True, exist_ok=True)
    fig.savefig(d / f"{name}.png", dpi=300, facecolor="white", bbox_inches="tight", pad_inches=.05)
    plt.close(fig)
    log(name, (d / f"{name}.png").stat().st_size)


def fig_study_area(ctx, rd, mp):
    fig, ax = plt.subplots(figsize=(6.6, 4.6))
    lu = mp.centre(ctx.cells.lu.astype("int16"), 0)
    mp.draw(ax, np.ma.masked_equal(lu, 0), cmap=ListedColormap(LUC), vmin=.5, vmax=6.5)
    for b in ctx.held_ids:
        y, x = np.nonzero((mp.basin == b) & mp.nsw)
        ax.annotate(ctx.cells.basin_name[int(b)].replace(" RIVER", "").title(), (np.median(mp.lon[x]), np.median(mp.lat[y])), ha="center", va="center", fontsize=8, fontweight="bold",
                    bbox=dict(boxstyle="round,pad=.15", fc="white", ec="none", alpha=.8))
    names = [LUN[LU[i]].replace("\n", " ") for i in range(1, 6)] + ["No dominant class (state totals only)"]
    h = [Patch(fc=q, label=n) for q, n in zip(LUC, names)] + [Patch(fc="white", ec="k", lw=.4, label="Water, urban or mining (excluded)"), Line2D([], [], color="k", lw=1.2, label="Held-out basins (NSW part)")]
    ax.legend(handles=h, loc="upper left", bbox_to_anchor=(1.01, 1))
    out(ctx, fig, "fig_study_area")


def region_cover_bias(ctx, rd, mp):
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.7), layout="constrained")
    T = ctx.V["T"]
    lev = [-20, -15, -10, -5, -T, T, 5, 10, 15, 20]
    cm = plt.get_cmap("RdBu_r", 256)
    cols = [cm(q) for q in (.03, .13, .24, .36)] + ["#f2f2f2"] + [cm(q) for q in (.64, .76, .87, .97)]
    for i, n in enumerate(CANDS):
        im = mp.draw(ax[i], mp.coarse(np.load(ctx.out / f"map_{n}.npz")["bias"]), ticks=i == 0, cmap=ListedColormap(cols), norm=BoundaryNorm(lev, 9))
        letter(ax[i], i, SHORT[n])
    cb = fig.colorbar(im, ax=ax, orientation="horizontal", shrink=.6, aspect=40, extend="both", ticks=lev)
    cb.ax.set_xticklabels([f"{v:.1f}" if abs(v) == T else f"{v:g}" for v in lev])
    cb.set_label("Mean total-cover difference from MODIS V310, January 2024 to November 2026 (percentage points)")
    out(ctx, fig, "region_cover_bias")


def region_erosion(ctx, rd, mp):
    z = np.load(ctx.out / "map_erosion_Yang.npz")
    fig, ax = plt.subplots(2, 2, figsize=(7.2, 5.6), layout="constrained")
    a = mp.draw(ax[0, 0], mp.coarse(z["V310"]), cmap="YlOrBr", norm=LogNorm(.001, 5))
    letter(ax[0, 0], 0, "MODIS V310")
    fig.colorbar(a, ax=ax[0, 0], shrink=.8, extend="both").set_label("Erosion, mean of 2024 and 2025 (t ha$^{-1}$ yr$^{-1}$)")
    ref = mp.coarse(z["V310"])
    lev = [-75, -50, -25, -10, 10, 25, 50, 100, 200]
    cm = plt.get_cmap("PuOr_r")
    cols = [cm(q) for q in (.05, .2, .34)] + ["#f2f2f2"] + [cm(q) for q in (.62, .74, .86, .98)]
    for i, n in enumerate(CANDS, 1):
        q = ax.flat[i]
        with np.errstate(invalid="ignore", divide="ignore"):
            b = mp.draw(q, 100 * (mp.coarse(z[n]) / ref - 1), cmap=ListedColormap(cols), norm=BoundaryNorm(lev, 8))
        letter(q, i, f"{SHORT[n]} relative to V310")
        fig.colorbar(b, ax=q, shrink=.8, extend="both", ticks=lev).set_label("Erosion change (%)")
    out(ctx, fig, "region_erosion")


def block(c, v, n=12):
    """Sums of cell values over n x n cells (12 cells are about 6 km)."""
    a = np.nan_to_num(c.grid(np.asarray(v, "float32")))
    r0, r1, c0, c1 = c.r.min(), c.r.max() + 1, c.c.min(), c.c.max() + 1
    a = a[r0:r1, c0:c1]
    a = np.pad(a, ((0, -a.shape[0] % n), (0, -a.shape[1] % n)))
    tr = c.tr
    return a.reshape(a.shape[0] // n, n, -1, n).sum(axis=(1, 3)), [tr.c + c0 * tr.a, tr.c + (c0 + a.shape[1]) * tr.a, tr.f + (r0 + a.shape[0]) * tr.e, tr.f + r0 * tr.e]


def region_threshold_crossing(ctx, rd, mp):
    """Where the 0.5 t/ha/yr class changes and where the erosion hotspots move (Yang relation)."""
    z, c = np.load(ctx.out / "map_crossing_Yang.npz"), ctx.cells
    km2, ext = block(c, z["km2"])
    fig, ax = plt.subplots(3, 3, figsize=(7.4, 6.6), layout="constrained")
    lev = [.5, 1, 2, 5, 10, 20, 40]
    for r, (k, cm, lab) in enumerate((("up", "Reds", "Newly above\n0.5 t ha$^{-1}$ yr$^{-1}$\n(% of area)"), ("down", "Blues", "No longer above\n0.5 t ha$^{-1}$ yr$^{-1}$\n(% of area)"))):
        cols = plt.get_cmap(cm)(np.linspace(.25, 1, 6))
        for j, n in enumerate(CANDS):
            with np.errstate(invalid="ignore", divide="ignore"):
                s = np.where(km2 > 0, 50 * (block(c, z[f"{k}_{n}_2024"])[0] + block(c, z[f"{k}_{n}_2025"])[0]) / km2, np.nan)
            im = mp.draw(ax[r, j], np.ma.masked_less(np.nan_to_num(s), lev[0]), held=False, ticks=j == 0, cmap=ListedColormap(cols), norm=BoundaryNorm(lev, 6))
            im.set_extent(ext)
            ax[r, j].set_xlim(mp.ext[:2])
            ax[r, j].set_ylim(mp.ext[2:])
            letter(ax[r, j], 3 * r + j, SHORT[n] if r == 0 else "")
        fig.colorbar(im, ax=ax[r], shrink=.85, extend="max", ticks=lev).set_label(lab)
    cols = ["#bdbdbd", "#2166ac", "#b2182b"]
    for j, n in enumerate(CANDS):
        a = np.stack([block(c, z[f"hot_{k}_{n}"], 6)[0] for k in ("kept", "lost", "gained")])
        ext = block(c, z["km2"], 6)[1]
        m = np.where(a.sum(axis=0) > 0, np.where(a[1:].sum(axis=0) >= a[0], np.where(a[1] > a[2], 1, 2), 0), -1)
        im = mp.draw(ax[2, j], np.ma.masked_equal(m, -1), held=False, ticks=j == 0, cmap=ListedColormap(cols), vmin=-.5, vmax=2.5)
        im.set_extent(ext)
        ax[2, j].set_xlim(mp.ext[:2])
        ax[2, j].set_ylim(mp.ext[2:])
        letter(ax[2, j], 6 + j)
    h = [Patch(fc=q, label=l) for q, l in zip(cols, ("In both", "Only with MODIS V310", "Only with the candidate"))]
    fig.legend(handles=h, loc="outside lower center", ncol=3, title="Panels g–i: hotspots, the 5 % of area with the highest erosion", title_fontsize=7.5)
    out(ctx, fig, "region_threshold_crossing")


def region_suitability(ctx, rd, mp):
    u, c = rd("s10_units_pass_fail"), ctx.cells
    fig, ax = plt.subplots(2, 3, figsize=(7.4, 5.2), layout="constrained")
    cols = ["#eeeeee", "#2c7bb6", "#abd9e9", "#fdae61", "#d7191c", "#000000"]
    code = {n: k for k, n in LU.items()}
    bid = {n: k for k, n in c.basin_name.items()}
    for i, n in enumerate(CANDS):
        q = u[u.candidate == n]
        key = [bid[b] * 10 + code[l] for b, l in zip(q.basin, q.landuse)]
        met = q.bias_ok.astype(int) + q.C_ok.astype(int) + q.cross_ok.astype(int)
        flag = np.where(~q.assessed, 5, np.where(q.unsuitable_for_trend, 4, 1))
        for r, v in enumerate((np.where(~q.assessed, 5, 4 - met), flag)):
            lut = dict(zip(key, v))
            g = np.array([lut.get(int(x), 0) for x in c.units])[c.ucode]
            mp.draw(ax[r, i], np.ma.masked_equal(mp.centre(np.where(c.unit < 0, 0, g).astype("int16"), -1), -1), ticks=i == 0, cmap=ListedColormap(cols), vmin=-.5, vmax=5.5)
            letter(ax[r, i], 3 * r + i, SHORT[n] if r == 0 else "")
    ax[0, 0].set_ylabel("Limits of the decision rule")
    ax[1, 0].set_ylabel("Use in long-term trends")
    h = [Patch(fc=cols[k], label=t) for k, t in ((1, "a–c: all three limits met\nd–f: difference within 2 points"), (2, "a–c: two met"), (3, "a–c: one met"), (4, "a–c: none met\nd–f: over 2 points, unsuitable"), (5, "Too few valid\ncells to assess"), (0, "Not a unit\n(state total only)"))]
    fig.legend(handles=h, loc="outside lower center", ncol=6, columnspacing=1, handlelength=1.2, fontsize=6.8)
    out(ctx, fig, "region_suitability")


def fig_benchmark(ctx, rd, mp):
    y = pd.read_csv(TAB / "s1_formula_by_year.csv")
    y = y[y.algorithm == "mean_monthly_C"]
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.5), layout="constrained")
    g = np.linspace(0, 100, 201)
    sty = {"Yang": ("#CC79A7", "-"), "Rosewell": ("#E69F00", "--"), "SEEDlike": ("#0072B2", "-.")}
    for f, (k, s) in sty.items():
        ax[0].semilogy(g, FORMULAS[f](g), color=k, ls=s, label=FNAME[f])
        q = y[y.formula == f]
        ax[1].plot(q.year, 100 * q.rel_diff_of_means, color=k, ls=s, marker="o", ms=2.5, label=FNAME[f])
        ax[2].plot(q.year, 100 * q.share_within_tol, color=k, ls=s, marker="o", ms=2.5)
    ax[0].set(xlabel="Total cover (%)", ylabel="C-factor (dimensionless)")
    ax[1].axhspan(-5, 5, color="0.88", lw=0)
    ax[1].axvline(2015.5, color="0.5", lw=.7, ls=":")
    ax[1].set(xlabel="Year", ylabel="Mean C, difference\nfrom SEED annual C (%)")
    ax[2].axhline(90, color="0.4", lw=.8, ls="--")
    ax[2].axvline(2015.5, color="0.5", lw=.7, ls=":")
    ax[2].set(xlabel="Year", ylabel="Cells within tolerance (%)", ylim=(-3, 103))
    ax[0].legend()
    for i, t in enumerate(("Cover–C relations", "Mean, non-held-out basins", "Cells, non-held-out basins")):
        letter(ax[i], i, t)
    out(ctx, fig, "fig_benchmark_reproduction")


def fig_monthly_benchmark(ctx, rd, mp):
    """AC2: C from V310 against the SEED monthly C grids of 2024-2026 (drawn in the final run only)."""
    if not ctx.final:
        return
    z, t = np.load(ctx.out / "map_seed_monthly_rel_diff.npz"), rd("s7_seed_monthly_check")
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.7), layout="constrained", gridspec_kw=dict(width_ratios=[1, 1, 1.05]))
    lev = [-90, -70, -50, -30, -10, 10, 30, 50, 70, 90]
    cm = plt.get_cmap("PuOr_r", 256)
    cols = [cm(q) for q in (.03, .13, .24, .36)] + ["#f2f2f2"] + [cm(q) for q in (.64, .76, .87, .97)]
    for i, f in enumerate(("Yang", "SEEDlike")):
        im = mp.draw(ax[i], 100 * mp.coarse(z[f]), ticks=i == 0, cmap=ListedColormap(cols), norm=BoundaryNorm(lev, 9))
        letter(ax[i], i, f"{FNAME[f]} relation")
    fig.colorbar(im, ax=ax[:2], orientation="horizontal", shrink=.8, aspect=35, extend="both", ticks=lev).set_label("Mean monthly C, difference from SEED (%)")
    t = t[(t.form == "plain") & (t.month != "2024 annual")]
    for f, (k, s) in {"Yang": ("#CC79A7", "o"), "Rosewell": ("#E69F00", "s"), "SEEDlike": ("#0072B2", "^")}.items():
        q = t[t.formula == f]
        ax[2].plot(pd.PeriodIndex(q.month, freq="M").to_timestamp(), 100 * q.rel_diff_of_means, s, color=k, ms=3, label=FNAME[f])
    ax[2].axhspan(-5, 5, color="0.88", lw=0, zorder=0)
    ax[2].set(xlabel="Year", ylabel="State mean C, difference\nfrom SEED (%)")
    ax[2].xaxis.set_major_locator(matplotlib.dates.YearLocator())
    ax[2].xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%Y"))
    ax[2].legend(loc="best")
    letter(ax[2], 2, "By month")
    out(ctx, fig, "fig_monthly_benchmark")


def fig_reference_stability(ctx, rd, mp):
    """Exploratory: is V310 itself stable at the end of MODIS? (final run only)"""
    if not ctx.final:
        return
    e, b, c = rd("s12_low_cover_events"), rd("s12_bias_change"), ctx.cells
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.8), layout="constrained", gridspec_kw=dict(width_ratios=[1.1, 1, 1]))
    d = pd.PeriodIndex(e.month, freq="M").to_timestamp()
    ax[0].plot(d, e.low_cells, color="0.55", lw=.8, label="All isolated low values")
    ax[0].plot(d, e.contradicted_cells, color="#D55E00", lw=1, label="DEA and VIIRS both ≥60 %\n(checked from 2018)")
    ax[0].set(xlabel="Year", ylabel="500 m cells per month", ylim=(0, 1.45 * e.low_cells.max()))
    ax[0].legend(loc="upper left")
    mp.draw(ax[1], np.full(mp.nsw.shape, np.nan), held=False)
    k = np.load(ctx.out / "map_contradicted_2026.npz")["winter"]
    ax[1].scatter(c.lon[k], c.lat[k], s=1.2, color="#D55E00", lw=0)
    ax[1].set_xlim(mp.ext[:2])
    ax[1].set_ylim(mp.ext[2:])
    q = b[b.quantity.str.endswith("minus V310")]
    for j, n in enumerate(CANDS):
        z = q[q.quantity == f"{n} minus V310"]
        ax[2].errorbar(np.arange(3) + (j - 1) * .15, z.change, [z.change - z.lo95, z.hi95 - z.change], fmt="o", color=COL[n], ms=4, elinewidth=.8, capsize=2, label=SHORT[n])
    ax[2].axhline(0, color="k", lw=.6)
    ax[2].set_xticks(range(3), ["2024", "2025", "2026"])
    ax[2].set(xlabel="Year (January to November)", ylabel="Change in cover difference from\nV310 since 2022–2023 (points)", xlim=(-.5, 2.5))
    ax[2].legend(loc="lower left")
    for i, t in enumerate(("Isolated low V310 cover", "June to August 2026", "Shift against V310")):
        letter(ax[i], i, t)
    out(ctx, fig, "fig_reference_stability")


def bars(ax, x, v, lo, hi, w, c, **k):
    ax.bar(x, v, w, color=c, **k)
    ax.errorbar(x, v, [np.maximum(0, np.subtract(v, lo)), np.maximum(0, np.subtract(hi, v))], fmt="none", ecolor="k", elinewidth=.7, capsize=1.8)


def fig_decomposition(ctx, rd, mp):
    d = rd("s7_decomposition")
    d = d[(d.period == "test") & (d.geography == "all")]
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.9), layout="constrained")
    terms = [("source", "Source"), ("resolution", "Resolution"), ("resolution_noise_corrected", "Resolution,\nnoise removed"), ("total", "Total")]
    for i, f in enumerate(FORMULAS):
        for j, n in enumerate(CANDS):
            r = d[(d.formula == f) & (d.candidate == n)].iloc[0]
            k = [t for t, _ in terms] if n != "VIIRS" else ["source"]
            x = np.arange(len(k)) + (j - 1) * .27
            bars(ax[i], x, [100 * r[f"{t}_rel"] for t in k], [100 * r[f"{t}_rel_lo"] for t in k], [100 * r[f"{t}_rel_hi"] for t in k], .25, COL[n], label=SHORT[n])
        L = 100 * d[d.formula == f].limit_rel.iloc[0]
        ax[i].axhspan(-L, L, color="0.88", lw=0, zorder=0)
        ax[i].axhline(0, color="k", lw=.6)
        ax[i].set_xticks(range(4), [t for _, t in terms], rotation=35, ha="right", rotation_mode="anchor")
        letter(ax[i], i, f"{FNAME[f]} relation")
    ax[0].set_ylabel("Change in state mean C\nrelative to MODIS V310 (%)")
    h = [Patch(fc=COL[n], label=SHORT[n]) for n in CANDS] + [Patch(fc="0.88", label="Within frozen limit")]
    fig.legend(handles=h, loc="outside lower center", ncol=4)
    out(ctx, fig, "fig_source_resolution")


def fig_groups(ctx, rd, mp):
    g = rd("s7_groups")
    g = g[g.period == "test"]
    fig, ax = plt.subplots(2, 3, figsize=(7.4, 4.5), layout="constrained", sharey="row", gridspec_kw=dict(width_ratios=[4, 5.6, 5]))
    lab = {"season": (SEASON_NAMES, SEASON_NAMES), "landuse": (list(LUN), [LUN[k].replace("Irrigated and\nhorticulture", "Irrigated,\nhorticult.").replace("Protected areas\nand forest", "Protected,\nforest") for k in LUN]), "bin": (BIN_NAMES, ["<30", "30–50", "50–70", "70–90", "≥90"])}
    for r, geo in enumerate(("held", "all")):
        for i, (dim, (keys, names)) in enumerate(lab.items()):
            q = ax[r, i]
            for j, n in enumerate(CANDS):
                z = g[(g.candidate == n) & (g.geography == geo) & (g.group == dim)].set_index("level").reindex(keys)
                bars(q, np.arange(len(keys)) + (j - 1) * .27, z.bias.to_numpy(), z.lo.to_numpy(), z.hi.to_numpy(), .25, COL[n])
            q.axhspan(-ctx.V["T"], ctx.V["T"], color="0.88", lw=0, zorder=0)
            q.axhline(0, color="k", lw=.6)
            q.set_xticks(range(len(keys)), names, fontsize=6.6 if dim == "landuse" else 7.5)
            letter(q, 3 * r + i, ("Held-out basins" if geo == "held" else "All NSW") + ("" if i else ", by season"), 0) if i == 0 else letter(q, 3 * r + i, {"landuse": "by land use", "bin": "by total cover (%)"}[dim])
        ax[r, 0].set_ylabel("Cover difference from V310\n(percentage points)")
    hi = g[(g.geography == "held") & g.group.isin(list(lab))].hi.max()
    if hi > 20:
        ax[0, 0].set_ylim(-20, 20)
        ax[0, 2].text(.98, .98, f"intervals cut at 20 points\n(upper ends reach {hi:.0f})", transform=ax[0, 2].transAxes, ha="right", va="top", fontsize=6.5, bbox=dict(fc="white", ec="none", pad=1))
    h = [Patch(fc=COL[n], label=SHORT[n]) for n in CANDS] + [Patch(fc="0.88", label=f"Within ±T ({ctx.V['T']:.2f} points)")]
    fig.legend(handles=h, loc="outside lower center", ncol=4)
    out(ctx, fig, "fig_group_bias")


def fig_splice(ctx, rd, mp):
    s = rd("s8_splice")
    s = s[s.geography == "all"]
    fig, ax = plt.subplots(6, 3, figsize=(7.4, 9.6), layout="constrained", sharex=True, sharey="row")
    mark = {"direct": ("o", "#444444"), "linear": ("s", "#0072B2"), "quantile": ("^", "#D55E00"), "linear_version_adjusted": ("s", "#0072B2"), "quantile_version_adjusted": ("^", "#D55E00")}
    rows = [("mean_jump", "", 1, "Mean jump in the first\n12 months (points)"), ("slope_ok_area", "", 100, "Area with trend-slope\ndifference in limit (%)"),
            ("spurious_area", "spurious", 100, "Newly significant or\nreversed (%),\nregistered test"), ("spurious_area_dep", "spurious", 100, "Newly significant or\nreversed (%), serial\ndependence kept"),
            ("lost_area", "lost", 100, "No longer\nsignificant (%),\nregistered test"), ("pass_area", "", 100, "Area passing all\nswitch tests (%)")]
    for j, n in enumerate(CANDS):
        for m, (k, c) in mark.items():
            z = s[(s.candidate == n) & (s.method == m)].sort_values("switch")
            x = np.array([int(q[1]) for q in z.switch]) + (list(mark).index(m) - 2) * .14
            fc = "white" if "version" in m else c
            for r, (v, ci, f, _) in enumerate(rows):
                y = f * z[v].to_numpy()
                if ci:
                    d = "_dep" if v.endswith("_dep") else ""
                    lo, hi = f * z[f"{ci}_lo{d}"].to_numpy(), f * z[f"{ci}_hi{d}"].to_numpy()
                    ax[r, j].errorbar(x, y, [np.maximum(0, y - lo), np.maximum(0, hi - y)], fmt=k, color=c, mfc=fc, ms=4, elinewidth=.7, capsize=1.5)
                else:
                    ax[r, j].plot(x, y, k, color=c, mfc=fc, ms=4)
        ax[0, j].axhspan(-ctx.V["T"], ctx.V["T"], color="0.88", lw=0)
        ax[0, j].axhline(0, color="k", lw=.6)
        ax[2, j].axhline(5, color="0.4", lw=.8, ls="--")
        ax[3, j].axhline(5, color="0.4", lw=.8, ls="--")
        ax[5, j].axhline(90, color="0.4", lw=.8, ls="--")
        ax[5, j].set_ylim(0, 100)
        ax[1, j].set_ylim(0, 103)
        ax[5, j].set_xticks([1, 2, 3, 4], [f"S{i}\n{SWITCH[f'S{i}']}" for i in (1, 2, 3, 4)])
        for r in range(6):
            letter(ax[r, j], 3 * r + j, SHORT[n] if r == 0 else "")
    for r in (2, 3, 4):
        ax[r, 0].set_ylim(bottom=-.04 * ax[r, 0].get_ylim()[1])
    for r, q in enumerate(rows):
        ax[r, 0].set_ylabel(q[3])
    h = [Line2D([], [], marker=k, color=c, mfc="white" if "version" in m else c, ls="", ms=4, label=METH[m]) for m, (k, c) in mark.items()] + [Line2D([], [], color="0.4", ls="--", lw=.8, label="Limit"), Patch(fc="0.88", label="Within ±T")]
    fig.legend(handles=h, loc="outside lower center", ncol=4)
    out(ctx, fig, "fig_splice_tests")


def fig_trend_test(ctx, rd, mp):
    """Why the registered trend test is not used as evidence: development-period correlation and simulated error rates."""
    u, s = pd.read_csv(TAB / "s2b_serial_correlation_units.csv"), pd.read_csv(TAB / "s2b_trend_simulation.csv")
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.9), layout="constrained")
    b = np.arange(-.2, 1.01, .1)
    ax[0].hist(u.lag1_raw, b, color="0.7", label="As estimated")
    ax[0].hist(u.lag1_corrected.clip(upper=.99), b, histtype="step", color="#D55E00", lw=1.3, label="Bias corrected")
    ax[0].set(xlabel="Correlation of yearly cover, one year apart", ylabel="Units, 2001–2023", ylim=(0, 62))
    ax[0].legend(loc="upper left")
    case = ["year 0", "year 0.2", "year 0.4", "year 0.6", "year 0.8", "month 0.93", "month 0.95"]
    sty = {"registered": ("#444444", "o", "Registered"), "corrected": ("#56B4E9", "s", "Corrected, normal"), "corrected_t_eff": ("#D55E00", "^", "Corrected, Student t (used)"), "block3": ("#CC79A7", "D", "3-year block bootstrap")}
    for k, (c, m, l) in sty.items():
        z = s[(s.candidate == k)].groupby("case").agg(f=("false_positive_rate", "max"), p=("power", "min")).loc[case]
        ax[1].plot(range(7), 100 * z.f, m, color=c, ms=4, label=l)
        ax[2].plot(range(7), 100 * z.p, m, color=c, ms=4)
    ax[1].axhspan(2.5, 7.5, color="0.88", lw=0, zorder=0)
    ax[1].set(ylabel="False positives (%)", ylim=(0, 50))
    ax[2].set(ylabel="Power (%)", ylim=(0, 103))
    ax[2].axvspan(2.5, 6.5, color="#fff2cc", lw=0, zorder=0)
    for q in ax[1:]:
        q.axvline(4.5, color="0.6", lw=.6, ls=":")
        q.set_xticks(range(7), ["0", "0.2", "0.4", "0.6", "0.8", "0.93", "0.95"])
        q.set_xlabel("Correlation between years | months")
    fig.legend(handles=[Line2D([], [], color=c, marker=m, ls="", ms=4, label=l) for c, m, l in sty.values()] + [Patch(fc="0.88", label="Accepted range, 2.5–7.5 %"), Patch(fc="#fff2cc", label="Correlation similar to NSW units (c)")], loc="outside lower center", ncol=3, columnspacing=1.1, fontsize=7)
    for i, x in enumerate(("Development data", "No trend", "With a trend")):
        letter(ax[i], i, x)
    out(ctx, fig, "fig_trend_test")


def fig_end_year(ctx, rd, mp):
    """Exploratory: the same splice read at four end dates, with both tests (final run only)."""
    if not ctx.final:
        return
    e = rd("s13_end_year")
    e = e[e["cells"] == "all cells"]
    fig, ax = plt.subplots(2, 3, figsize=(7.4, 4.6), layout="constrained", sharex=True, sharey="row")
    ends = ["2023-12", "2024-12", "2025-12", "2026-11"]
    col = {"S1": "#0072B2", "S2": "#009E73", "S3": "#E69F00", "S4": "#CC79A7"}
    for j, n in enumerate(CANDS):
        for s, c in col.items():
            z = e[(e.candidate == n) & (e.switch == s)].set_index("end").reindex(ends)
            for r, v in enumerate(("spurious_area", "lost_area")):
                ax[r, j].plot(range(4), 100 * z[v], "-o", color=c, ms=3, lw=1)
                ax[r, j].plot(range(4), 100 * z[f"{v}_dep"], "--o", color=c, mfc="white", ms=3, lw=1)
        ax[0, j].axhline(5, color="0.4", lw=.8, ls=":")
        ax[1, j].set_xticks(range(4), ["Dec\n2023", "Dec\n2024", "Dec\n2025", "Nov\n2026"])
        ax[1, j].set_xlabel("Last month of the series")
        letter(ax[0, j], j, SHORT[n])
        letter(ax[1, j], 3 + j)
    ax[0, 0].set_ylabel("Area with a newly significant\nor reversed trend (%)")
    ax[1, 0].set_ylabel("Area where a V310 trend is\nno longer significant (%)")
    h = [Line2D([], [], color=c, label=f"Switch {s}, {SWITCH[s]}") for s, c in col.items()] + [Line2D([], [], color="0.3", marker="o", ms=3, label="Registered test"), Line2D([], [], color="0.3", ls="--", marker="o", mfc="white", ms=3, label="Serial dependence kept"), Line2D([], [], color="0.4", ls=":", label="5 % limit (a–c)")]
    fig.legend(handles=h, loc="outside lower center", ncol=4)
    out(ctx, fig, "fig_end_year")


def fig_strata(ctx, rd, mp):
    """AC5: trend-slope difference by season, land use and cover class, series to December 2025."""
    d = rd("s15_strata_trends")
    d = d[d.end == "2025-12"]
    if d.empty:
        return
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 3.0), layout="constrained", sharey=True, gridspec_kw=dict(width_ratios=[4, 5.4, 5]))
    lab = {"season": (SEASON_NAMES, SEASON_NAMES), "landuse": (list(LUN), ["Protected,\nforest", "Native\ngrazing", "Modified\ngrazing", "Dryland\ncropping", "Irrigated,\nhorticult."]), "cover": (["<30", "30-50", "50-70", "70-90", ">=90"], ["<30", "30–50", "50–70", "70–90", "≥90"])}
    for i, (g, (keys, names)) in enumerate(lab.items()):
        for j, n in enumerate(CANDS):
            for s, x0, fc in (("S1", -.06, COL[n]), ("S4", .06, "white")):
                z = d[(d.candidate == n) & (d.switch == s) & (d.group == g)].set_index("level").reindex(keys)
                ax[i].plot(np.arange(len(keys)) + (j - 1) * .27 + x0, z.slope_difference, "o" if s == "S1" else "D", color=COL[n], mfc=fc, ms=4 if s == "S1" else 3.5)
        ax[i].axhline(0, color="k", lw=.6)
        ax[i].set_xticks(range(len(keys)), names, fontsize=6.6 if g == "landuse" else 7.5)
        letter(ax[i], i, {"season": "By season", "landuse": "By land use", "cover": "By V310 cover, 2001–2015 (%)"}[g])
    ax[0].set_ylabel("Trend slope, spliced minus V310\n(percentage points per year)")
    h = [Patch(fc=COL[n], label=SHORT[n]) for n in CANDS] + [Line2D([], [], color="0.3", marker="o", ls="", ms=4, label="Switch S1, March 2020"), Line2D([], [], color="0.3", marker="D", mfc="white", ls="", ms=3.5, label=f"Switch S4, {SWITCH['S4']}")]
    fig.legend(handles=h, loc="outside lower center", ncol=3)
    out(ctx, fig, "fig_strata_trends")


def fig_dea_definition(ctx, rd, mp):
    """Two total-cover definitions from the same DEA pixels, January, April, July and October 2020."""
    if not ctx.final:
        return
    d = rd("s14_dea_definition")
    a = d[d.group == "all"].iloc[0]
    lu, cv = d[d.group == "landuse"].set_index("level").loc[list(LUN)], d[d.group.str.startswith("cover class")]
    A, B = ("PV+NPV", "#56B4E9", "Green + non-green"), ("100-BS", "#0072B2", "100 − bare (used here)")
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.9), layout="constrained", gridspec_kw=dict(width_ratios=[5, 5, 3.2]))
    for i, (z, names) in enumerate(((lu, ["Protected,\nforest", "Native\ngrazing", "Modified\ngrazing", "Dryland\ncropping", "Irrigated,\nhorticult."]), (cv, ["<30", "30–50", "50–70", "70–90", "≥90"]))):
        for j, (k, c, _) in enumerate((A, B)):
            ax[i].bar(np.arange(5) + (j - .5) * .36, z[f"bias_against_V310_{k}"], .34, color=c)
        ax[i].axhspan(-ctx.V["T"], ctx.V["T"], color="0.88", lw=0, zorder=0)
        ax[i].axhline(0, color="k", lw=.6)
        ax[i].set_xticks(range(5), names, fontsize=6.6 if i == 0 else 7.5)
        ax[i].set_ylabel("Cover difference from V310\n(percentage points)")
    ax[1].set_xlabel("DEA green + non-green cover (%)")
    for j, (k, c, _) in enumerate((A, B)):
        ax[2].bar(np.arange(3) + (j - .5) * .36, [100 * a[f"C_source_effect_{f}_{k}"] for f in FORMULAS], .34, color=c)
    ax[2].axhline(0, color="k", lw=.6)
    ax[2].set_xticks(range(3), [FNAME[f].replace("-", "-\n") for f in FORMULAS])
    ax[2].set_ylabel("Change in mean C\nrelative to V310 (%)")
    for i, x in enumerate(("By land use", "By cover class", "C-factor")):
        letter(ax[i], i, x)
    fig.legend(handles=[Patch(fc=c, label=l) for _, c, l in (A, B)] + [Patch(fc="0.88", label=f"Within ±T ({ctx.V['T']:.2f} points)")], loc="outside lower center", ncol=3)
    out(ctx, fig, "fig_dea_definition")


def fig_crossing_years(ctx, rd, mp):
    """Yearly results behind the two-year mean, Yang relation, C at 500 m."""
    y = rd("s9_crossing_by_year")
    y = y[y.formula == "Yang"]
    k = [("2024", "2024"), ("2024_actual_R", "2024,\nactual R"), ("2025", "2025"), ("mean of 2024 and 2025 shares", "Mean of\nyears"), ("two-year mean erosion", "Two-year\nmean map"), ("to_2026_11", "Dec 2025–\nNov 2026")]
    fig, ax = plt.subplots(2, 1, figsize=(7.2, 4.8), layout="constrained", sharex=True)
    for j, n in enumerate(CANDS):
        z = y[y.new == n].set_index("basis").loc[[q for q, _ in k]]
        x = np.arange(6) + (j - 1) * .27
        ax[0].bar(x, z.up_pct, .25, color=COL[n])
        ax[0].bar(x, z.down_pct, .25, bottom=z.up_pct, color=COL[n], alpha=.5)
        ax[1].bar(x, z.erosion_change_pct, .25, color=COL[n])
    ax[0].axhline(z.cross_limit_pct.iloc[0], color="0.4", lw=.8, ls="--")
    L = z.erosion_limit_pct.iloc[0]
    ax[1].axhspan(-L, L, color="0.88", lw=0, zorder=0)
    ax[1].axhline(0, color="k", lw=.6)
    ax[1].set_xticks(range(6), [q for _, q in k])
    for q in ax:
        q.axvline(4.5, color="0.6", lw=.6, ls=":")
    ax[0].set_ylabel("Area crossing\n0.5 t ha$^{-1}$ yr$^{-1}$ (% of area)")
    ax[1].set_ylabel("Change in mean erosion\nrelative to V310 (%)")
    ax[0].text(.01, .97, "dark: newly above; pale: no longer above", transform=ax[0].transAxes, ha="left", va="top", fontsize=7)
    letter(ax[0], 0)
    letter(ax[1], 1)
    h = [Patch(fc=COL[n], label=SHORT[n]) for n in CANDS] + [Line2D([], [], color="0.4", ls="--", lw=.8, label="Frozen limit (a)"), Patch(fc="0.88", label="Within frozen limit (b)")]
    fig.legend(handles=h, loc="outside lower center", ncol=5)
    out(ctx, fig, "fig_crossing_by_year")


def fig_monthly_maps(ctx, rd, mp):
    """AC2: difference between C from V310 (Yang) and the SEED monthly C grid, every month of the test period with a SEED grid, all NSW."""
    if not ctx.final:
        return
    z, s = np.load(ctx.out / "map_seed_monthly_rel_diff.npz"), rd("s7_seed_monthly_check")
    s = s[(s.formula == "Yang") & (s.form == "plain")].set_index("month")
    ms = sorted(k[5:] for k in z.files if k.startswith("Yang_"))
    fig, ax = plt.subplots(4, 8, figsize=(7.4, 4.4), layout="constrained")
    lev = [-95, -90, -85, -80, -75, -70, -60, -50, -10, 10]
    cols = list(plt.get_cmap("viridis")(np.linspace(0, 1, 8))) + ["#f2f2f2"]
    for q in ax.flat:
        q.set_axis_off()
    for q, m in zip(ax.flat, ms):
        im = q.imshow(100 * mp.coarse(z[f"Yang_{m}"].astype("float32")), extent=mp.ext, interpolation="nearest", aspect=1 / np.cos(np.radians(33)), cmap=ListedColormap(cols), norm=BoundaryNorm(lev, 9))
        q.contour(mp.lon, mp.lat, mp.nsw, [.5], colors="k", linewidths=.3)
        q.set_title(f"{m}\n{100 * s.rel_diff_of_means[m]:+.0f} %", fontsize=6.8, pad=1.5)
    fig.colorbar(im, ax=ax, orientation="horizontal", shrink=.6, aspect=45, extend="both", ticks=lev).set_label("Monthly C from V310 (Yang) minus SEED C, relative to SEED (%); titles give the state mean")
    out(ctx, fig, "fig_monthly_benchmark_maps")


def fig_recovery(ctx, rd, mp):
    s = rd("s8_anomaly_series")
    s = s[(s.switch == "S1") & (s.landuse == "all_units")]
    fig, ax = plt.subplots(3, 1, figsize=(7.2, 5.4), layout="constrained", sharex=True, sharey=True)
    for i, n in enumerate(CANDS):
        z = s[s.candidate == n]
        d = pd.PeriodIndex(z[z.method == "direct"].month, freq="M").to_timestamp()
        ax[i].axvspan(pd.Timestamp("2019-09-01"), pd.Timestamp("2020-02-28"), color="0.9", lw=0)
        ax[i].plot(d, z[z.method == "direct"].reference_anomaly, color="k", lw=1.3)
        k = d >= pd.Timestamp("2020-03-01")
        for m, c in (("direct", "#CC79A7"), ("linear", "#0072B2"), ("quantile", "#D55E00")):
            ax[i].plot(d[k], z[z.method == m].spliced_anomaly[k], color=c, lw=1, ls="-" if m != "quantile" else "--")
        ax[i].axvline(pd.Timestamp("2020-03-01"), color="0.4", lw=.8, ls=":")
        ax[i].axhline(0, color="k", lw=.5)
        letter(ax[i], i, SHORT[n])
    ax[1].set_ylabel("Cover anomaly from the 2001–2015 same-month mean (percentage points)")
    ax[2].set_xlabel("Year")
    h = [Line2D([], [], color="k", lw=1.3, label="MODIS V310"), Line2D([], [], color="#CC79A7", label="Direct splice"), Line2D([], [], color="#0072B2", label="Linear"), Line2D([], [], color="#D55E00", ls="--", label="Quantile"),
         Line2D([], [], color="0.4", ls=":", label="Assumed switch, March 2020"), Patch(fc="0.9", label="Dry reference period")]
    fig.legend(handles=h, loc="outside lower center", ncol=3)
    out(ctx, fig, "fig_drought_recovery")


def fig_drift(ctx, rd, mp):
    d, m = rd("s7_bias_by_year"), rd("s7_completeness_months")
    fig, ax = plt.subplots(1, 2, figsize=(7.4, 2.6), layout="constrained")
    for n in CANDS:
        for geo, ls in (("all", "-"), ("held", ":")):
            z = d[(d.candidate == n) & (d.geography == geo)]
            ax[0].plot(z.year, z.bias, ls, color=COL[n], marker="o", ms=2.5, lw=1.1)
    ax[0].axhspan(-ctx.V["T"], ctx.V["T"], color="0.88", lw=0, zorder=0)
    ax[0].axhline(0, color="k", lw=.6)
    ax[0].axvline(2021.5, color="0.5", lw=.7, ls="--")
    ax[0].axvline(2023.5, color="0.5", lw=.7, ls="--")
    ax[0].set(xlabel="Year", ylabel="Cover difference from V310\n(percentage points)")
    ax[0].set_xticks(range(2016, 2027, 2))
    y0, y1 = ax[0].get_ylim()
    ax[0].set_ylim(y0, y1 + .15 * (y1 - y0))
    for x, t in ((2018.7, "fit"), (2022.5, "selection"), (2025, "test")):
        ax[0].text(x, y1 + .07 * (y1 - y0), t, ha="center", va="center", fontsize=7)
    for n in ["V310"] + CANDS:
        z = m[m["product"] == n]
        ax[1].plot(pd.PeriodIndex(z.month, freq="M").to_timestamp(), 100 * z.valid_share, color=COL[n], lw=.9)
    ax[1].axhline(80, color="0.4", lw=.8, ls="--")
    ax[1].set(xlabel="Year", ylabel="Cells with valid cover (%)", ylim=(75, 101))
    letter(ax[0], 0, "Annual mean difference")
    letter(ax[1], 1, "Monthly coverage of NSW")
    h = [Line2D([], [], color=COL[n], label=SHORT.get(n, NAME[n])) for n in ["V310"] + CANDS] + [Line2D([], [], color="0.3", label="All NSW"), Line2D([], [], color="0.3", ls=":", label="Held-out basins"), Line2D([], [], color="0.4", ls="--", label="Lowest-month limit (b), periods (a)")]
    fig.legend(handles=h, loc="outside lower center", ncol=4)
    out(ctx, fig, "fig_yearly_difference_and_coverage")


def fig_scale(ctx, rd, mp):
    s = rd("s7_scale_curve")
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.7), layout="constrained")
    x = [30, 90, 240, 500]
    for f, ls in (("Yang", "-"), ("Rosewell", "--"), ("SEEDlike", ":")):
        for n in ("DEA", "fusion"):
            r = s[(s.candidate == n) & (s.landuse == "all") & (s.formula == f)].iloc[0]
            ax[0].plot(x, [100 * (r[f"C_{q}m"] / r.C_500m - 1) for q in x], ls, color=COL[n], marker="o", ms=3)
    ax[0].set_xscale("log")
    ax[0].set_xticks(x, [str(q) for q in x])
    ax[0].minorticks_off()
    ax[0].set(xlabel="Scale at which C is computed (m)", ylabel="State mean C relative to\nC computed at 500 m (%)")
    for j, n in enumerate(("DEA", "fusion")):
        r = s[(s.candidate == n) & (s.formula == "Yang")].set_index("landuse").loc[list(LUN)]
        ax[1].bar(np.arange(5) + (j - .5) * .36, 100 * (r.ratio_30_to_500 - 1), .34, color=COL[n])
    ax[1].set_xticks(range(5), [LUN[k] for k in LUN], fontsize=6.6)
    ax[1].set_ylabel("C at 30 m relative to\nC at 500 m, Yang (%)")
    letter(ax[0], 0, "All land uses")
    letter(ax[1], 1, "By land use")
    h = [Patch(fc=COL[n], label=SHORT[n]) for n in ("DEA", "fusion")] + [Line2D([], [], color="0.3", ls=l, label=t) for l, t in (("-", "Yang"), ("--", "Rosewell"), (":", "SEED-inferred"))]
    fig.legend(handles=h, loc="outside lower center", ncol=5)
    out(ctx, fig, "fig_scale_curve")


def fig_erosion(ctx, rd, mp):
    e = rd("s9_erosion")
    e = e[(e.year.astype(str) == "mean") & (e.geography == "all") & (e.reference == "V310")]
    new = [("DEA", "DEA", ""), ("DEA_30m", "DEA", "//"), ("fusion", "fusion", ""), ("fusion_30m", "fusion", "//"), ("VIIRS", "VIIRS", "")]
    fig, ax = plt.subplots(2, 2, figsize=(7.2, 4.9), layout="constrained")
    F = list(FORMULAS)
    for i, (k, lim, t) in enumerate((("erosion_change_pct", "erosion_limit_pct", "Change in mean erosion (%)"), ("exceed_change_pts_0.5", "exceed_limit_pts", "Change in area above\n0.5 t ha$^{-1}$ yr$^{-1}$ (points)"), (None, "cross_limit_pct", "Area crossing\n0.5 t ha$^{-1}$ yr$^{-1}$ (% of area)"), ("dice_hot5", "dice_limit", "Hotspot overlap\n(Dice, top 5 % of area)"))):
        q = ax.flat[i]
        for g, f in enumerate(F):
            z = e[e.formula == f].set_index("new")
            L = z[lim].iloc[0]
            if i < 2:
                q.fill_between([g - .45, g + .45], -L, L, color="0.88", lw=0, zorder=0)
            elif i == 3:
                q.fill_between([g - .45, g + .45], L, 1, color="0.88", lw=0, zorder=0)
            else:
                q.fill_between([g - .45, g + .45], 0, L, color="0.88", lw=0, zorder=0)
            for j, (n, c, h) in enumerate(new):
                x = g + (j - 2) * .17
                if k is None:
                    q.bar(x, z.loc[n, "up_pct_0.5"], .16, color=COL[c], hatch=h, ec="white", lw=.3)
                    q.bar(x, z.loc[n, "down_pct_0.5"], .16, bottom=z.loc[n, "up_pct_0.5"], color=COL[c], hatch=h, ec="white", lw=.3, alpha=.6)
                elif i == 3:
                    q.plot(x, z.loc[n, k], "o", color=COL[c], mfc="white" if h else COL[c], ms=5)
                else:
                    q.bar(x, z.loc[n, k], .16, color=COL[c], hatch=h, ec="white", lw=.3)
        q.axhline(0, color="k", lw=.6)
        q.set_xticks(range(3), [FNAME[f] for f in F])
        q.set_ylabel(t)
        if i == 2:
            q.text(.98, .98, "dark: newly above; pale: no longer above", transform=q.transAxes, ha="right", va="top", fontsize=6.5)
            y0, y1 = q.get_ylim()
            q.set_ylim(y0, y1 + .12 * (y1 - y0))
        if i == 3:
            q.set_ylim(min(.7, e.dice_hot5.min() - .03), 1)
        letter(q, i)
    h = [Patch(fc=COL[n], label=f"{SHORT[n]}, C at 500 m") for n in CANDS] + [Patch(fc="0.6", hatch="//", ec="white", label="Same source, C at 30 m (open circles in d)"), Patch(fc="0.88", label="Within frozen limit")]
    fig.legend(handles=h, loc="outside lower center", ncol=3)
    out(ctx, fig, "fig_erosion_consequences")


def fig_decision(ctx, rd, mp):
    d = rd("s10_decision_areas")
    d = d[d.variant == "primary"]
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.8), layout="constrained", sharey=True)
    k = [("bias_ok_area", "Cover bias"), ("C_ok_area", "Relative\nC bias"), ("cross_ok_area", "Crossing\narea"), ("pass_area", "All three")]
    for i, geo in enumerate(("held", "all")):
        for j, n in enumerate(CANDS):
            r = d[(d.candidate == n) & (d.geography == geo) & (d.formula == "Yang")].iloc[0]
            ax[i].bar(np.arange(4) + (j - 1) * .27, [100 * r[q] for q, _ in k], .25, color=COL[n])
            for f, m in (("Rosewell", "_"), ("SEEDlike", "x")):
                r = d[(d.candidate == n) & (d.geography == geo) & (d.formula == f)].iloc[0]
                ax[i].plot(np.arange(4) + (j - 1) * .27, [100 * r[q] for q, _ in k], m, color="k", ms=5, mew=1)
        for y in (50, 90):
            ax[i].axhline(y, color="0.4", lw=.8, ls="--")
        ax[i].set_xticks(range(4), [t for _, t in k])
        ax[i].set_ylim(0, 100)
        letter(ax[i], i, ("Held-out basins (decision)" if geo == "held" else "All NSW"))
    ax[0].set_ylabel("Unit area within limits (%)")
    h = [Patch(fc=COL[n], label=f"{SHORT[n]}, Yang") for n in CANDS] + [Line2D([], [], color="k", marker="_", ls="", label="Rosewell"), Line2D([], [], color="k", marker="x", ls="", label="SEED-inferred"), Line2D([], [], color="0.4", ls="--", lw=.8, label="Decision levels, 50 % and 90 %")]
    fig.legend(handles=h, loc="outside lower center", ncol=3)
    out(ctx, fig, "fig_decision_areas")


ALLF = [fig_study_area, region_cover_bias, region_erosion, region_threshold_crossing, region_suitability, fig_benchmark, fig_monthly_benchmark, fig_monthly_maps, fig_trend_test, fig_end_year, fig_strata, fig_dea_definition, fig_crossing_years, fig_decomposition, fig_groups, fig_splice, fig_recovery, fig_drift, fig_scale, fig_erosion, fig_decision, fig_reference_stability]

if __name__ == "__main__":
    ctx = Ctx(sys.argv[1])
    mp = Maps(ctx)
    for f in ALLF:
        if len(sys.argv) < 3 or f.__name__ in sys.argv[2:]:
            f(ctx, lambda n: pd.read_csv(ctx.tables() / f"{n}.csv"), mp)
