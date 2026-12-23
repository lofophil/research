"""Independent check of the erosion kernels with plain numpy on random C values (no data product is read except R, K, LS).

    python -I check_erosion.py kernel      sums, hotspot limits and annual totals
    python -I check_erosion.py pulse       C = 1 in a single month: 12 months of a calendar year and 12 months from December to November
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from erosion import *
from erosion import _annual


def main(part):
    c = Cells()
    f = Fine(c)
    rng = np.random.default_rng(7)
    if part == "pulse":
        return pulses(c, f, rng)
    C = np.exp(rng.normal(-5, 1, (12, c.n))).astype("float32")
    use = rng.random(c.n) > .05
    ms = months("2025-01", "2025-12")
    A, B = f.run(C, use, ms), f.run(C * np.exp(rng.normal(0, .3, (12, c.n))).astype("float32"), use, ms)
    k = np.sort(rng.choice(f.n, 400000, replace=False))
    # straight from the rasters, not from the cached arrays
    src = rio.open(DATA / "KLS_on_R_grid.tif")
    kls = src.read()
    R = np.stack([rio.open(DATA / f"R_2001_2020/R_{m:02d}.tif").read(1) for m in range(1, 13)])
    ok = (kls > -1).all(axis=0) & (R >= 0).all(axis=0)
    t = src.transform
    row, col = np.nonzero(ok)
    lon, lat = t.c + (col + .5) * t.a, t.f + (row + .5) * t.e
    r5, c5 = np.floor((lat - c.tr.f) / c.tr.e).astype(int), np.floor((lon - c.tr.c) / c.tr.a).astype(int)
    keep = (r5 >= 0) & (c5 >= 0) & (r5 < c.shape[0]) & (c5 < c.shape[1])
    keep[keep] = c.index[r5[keep], c5[keep]] >= 0
    row, col, ci_ = row[keep], col[keep], c.index[r5[keep], c5[keep]]
    direct = np.where(use[ci_[k]], (R[:, row[k], col[k]].astype("float64") * C[:, ci_[k]]).sum(axis=0) * kls[0, row[k], col[k]] * kls[1, row[k], col[k]], np.nan)
    both = np.isfinite(direct)
    rel = float(np.nanmax(np.abs(A[k][both] / direct[both] - 1)))
    same_nan = bool((np.isfinite(A[k]) == both).all())
    ha, hb = [f.top(A, .05), f.top(A, .10)], [f.top(B, .05), f.top(B, .10)]
    G = f.pair(A, B, ha, hb).sum(axis=0)
    z = np.isfinite(A) & np.isfinite(B)
    # float64 on both sides: numpy would otherwise round the 0.2 limit and the hotspot limits to float32 before comparing
    a, b, w = A[z].astype("float64"), B[z].astype("float64"), f.area[z].astype("float64")
    ref = [w.sum(), (w * a).sum(), (w * b).sum()]
    for l in LEVELS:
        ref += [w[a > l].sum(), w[b > l].sum(), w[(b > l) & (a <= l)].sum(), w[(a > l) & (b <= l)].sum()]
    for h1, h2 in zip(ha, hb):
        ref += [w[a >= h1].sum(), w[b >= h2].sum(), w[(a >= h1) & (b >= h2)].sum()]
    out = dict(fine_cells=int(f.n), sampled=int(k.size), max_rel_difference_annual=rel, same_missing=same_nan, max_rel_difference_sums=float(np.max(np.abs(G / np.array(ref) - 1))), top5_share=float(ref[-6] / ref[0]), top10_share=float(ref[-3] / ref[0]))
    print(out)
    save(RES / "checks/erosion_kernel.json", out)
    assert f.n == row.size and rel < 1e-5 and same_nan and out["max_rel_difference_sums"] < 1e-6 and abs(out["top5_share"] - .05) < 1e-4


def pulses(c, f, rng):
    """C = 1 in one month and 0 in the others, for a calendar year and for the 12 months December to November, on 20000 random fine cells."""
    pulse, S = [], np.sort(rng.choice(f.n, 20000, replace=False))
    _, shape, pos = positions(f)
    row, col = np.divmod(pos[S], shape[1])
    kls = rio.open(DATA / "KLS_on_R_grid.tif").read()
    R = np.stack([rio.open(DATA / f"R_2001_2020/R_{m:02d}.tif").read(1) for m in range(1, 13)])
    f.cell, f.kls, f.R = f.cell[S], f.kls[S], f.R[S]
    spot = {m: float(R[m - 1, 4000, 5000]) for m in range(1, 13)}
    one = np.ones(1, "float32")
    for tag, ms in (("calendar year", months("2025-01", "2025-12")), ("December to November", months("2025-12", "2026-11"))):
        for j, m in enumerate(ms):
            P = np.zeros((12, c.n), "float32")
            P[j] = 1
            got = f.run(P, np.ones(c.n, bool), ms)
            q = int(m[5:])
            want = R[q - 1, row, col] * kls[0, row, col] * kls[1, row, col]
            single = float(_annual(np.zeros(1, "int32"), one, np.array([[spot[z] for z in range(1, 13)]], "float32"), P[:, :1].T.copy(), r_columns(ms))[0])
            pulse.append(dict(window=tag, pulse_month=m, R_month_expected=q, max_abs_difference=float(np.abs(got - want).max()), raster_row_4000_col_5000=single, raster_value=spot[q], ok=bool(np.allclose(got, want, rtol=2e-6, atol=1e-7) and abs(single - spot[q]) < 1e-3)))
    for r in pulse:
        print(r)
    save(RES / "checks/erosion_month_pulses.json", pulse)
    assert len(pulse) == 24 and all(r["ok"] for r in pulse)


if __name__ == "__main__":
    main(sys.argv[1])
