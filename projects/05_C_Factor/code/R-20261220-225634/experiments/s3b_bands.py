"""Protocol 4.4 band sensitivity (descriptive): on the 1 km VIIRS grid, M5+M7+M10 against the same plus M11.

Target is V310 averaged to the 1 km cells. Same sample, structure and hyper-parameter rule for both band sets.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
from rasterio.warp import transform as project
from concurrent.futures import ThreadPoolExecutor
from s3_viirs import Ridge, Gbt, ALPHAS, allocate
SETS = {"M5_M7_M10": [0, 1, 2], "M5_M7_M10_M11": [0, 1, 2, 3]}


def feats(x, tree):
    x = np.clip(x, 1e-4, 1)
    k = x.shape[1]
    ij = [(i, j) for i in range(k) for j in range(i + 1, k)]
    nd = [(x[:, j] - x[:, i]) / (x[:, j] + x[:, i]) for i, j in ij]
    if tree:
        return np.column_stack([x] + nd)
    l = np.log(x)
    return np.column_stack([x] + nd + [l] + [x[:, i] * x[:, j] for i in range(k) for j in range(i, k)] + [l[:, i] * l[:, j] for i in range(k) for j in range(i, k)])


def main():
    t = time.monotonic()
    cells = Cells()
    recs = [r for r in rows(DATA / "VJ143MA4_development.csv") if r["path"]]
    with rio.open(recs[0]["path"]) as d:
        crs = d.crs
    sx, sy = (np.asarray(v) for v in project(cells.crs, crs, cells.lon, cells.lat))
    ms = sorted({r["month"] for r in recs})
    tiles = {}

    def load(m):
        v = "C6" if m <= "2021-12" else "C61"
        y3 = v310_month(m, v, cells, comp=True)
        tgt = np.stack([v310_month(m, v, cells), y3[1], y3[2]]).astype("float32")
        tgt[tgt == 255] = np.nan
        X, Y, B_ = [], [], []
        for r in (q for q in recs if q["month"] == m):
            with rio.open(r["path"]) as d:
                a, tr = d.read([1, 2, 3, 4]), d.transform
            c, w = np.floor((sx - tr.c) / tr.a).astype(int), np.floor((sy - tr.f) / tr.e).astype(int)
            k = (c >= 0) & (w >= 0) & (c < a.shape[2]) & (w < a.shape[1]) & np.isfinite(tgt[0])
            idx = w[k] * a.shape[2] + c[k]
            n = np.bincount(idx, minlength=a[0].size)
            means = [np.bincount(idx, tgt[q][k], a[0].size) / np.maximum(n, 1) for q in range(3)]
            bas = np.zeros(a[0].size, "int16")
            bas[idx] = cells.basin[k]
            ok = (n >= 3) & (a > -32768).all(axis=0).ravel()
            X.append(a.reshape(4, -1)[:, ok].T * 1e-4)
            Y.append(np.column_stack([q[ok] for q in means]))
            B_.append(bas[ok])
        return np.concatenate(X).astype("float32"), np.concatenate(Y).astype("float32"), np.concatenate(B_)
    with ThreadPoolExecutor(24) as ex:
        data = dict(zip(ms, ex.map(load, ms)))
    log("loaded", len(ms), "cells in first month", len(data[ms[0]][1]), round(time.monotonic() - t))
    fit, sel = [m for m in ms if m <= "2021-12"], [m for m in ms if m >= "2022-01"]
    XS, YS, yr = [], [], []
    for m in fit:
        x, y, b = data[m]
        st = b.astype(int) * 5 + np.digitize(y[:, 0], BINS)
        o = np.argsort(st, kind="stable")
        _, start, size = np.unique(st[o], return_index=True, return_counts=True)
        rng = np.random.default_rng([SEEDS[0], ALL.index(m)])
        p = np.concatenate([o[a:a + n][rng.permutation(n)[:q]] for a, n, q in zip(start, size, allocate(size, 5000))])
        XS.append(x[p]), YS.append(y[p]), yr.append(np.full(p.size, int(m[:4])))
    XS, YS, yr = np.concatenate(XS), np.concatenate(YS).astype("float64"), np.concatenate(yr)
    Xt, Yt = np.concatenate([data[m][0] for m in sel]), np.concatenate([data[m][1] for m in sel])

    def one(job):
        bands, tree, comp = job
        F_, y = feats(XS[:, SETS[bands]], tree), YS[:, comp]
        pars = [dict(num_leaves=31, n_estimators=200)] if tree else ALPHAS
        best = None
        for par in pars:
            mk = (lambda: Gbt(par, SEEDS[0])) if tree else (lambda: Ridge(par))
            e = np.empty(y.size)
            for q in np.unique(yr):
                e[yr == q] = mk().fit(F_[yr != q], y[yr != q]).predict(F_[yr == q]) - y[yr == q]
            r = float(np.sqrt((e ** 2).mean()))
            if best is None or r < best[0]:
                best = (r, par, mk())
        m = best[2].fit(F_, y)
        d = np.clip(m.predict(feats(Xt[:, SETS[bands]], tree)), 0, 100) - Yt[:, comp]
        return dict(bands=bands, structure="gbt" if tree else "ridgeX", target=["total", "green", "non_green"][comp], cv_rmse=best[0], selection_rmse=float(np.sqrt((d.astype("float64") ** 2).mean())), selection_bias=float(d.mean()), cell_months=int(d.size))
    jobs = [(b, tr, c) for b in SETS for tr in (True, False) for c in range(3)]
    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(one, jobs))
    for r in res:
        base = next(q for q in res if q["bands"] == "M5_M7_M10" and (q["structure"], q["target"]) == (r["structure"], r["target"]))
        r["rmse_change_from_adding_M11"] = r["selection_rmse"] - base["selection_rmse"] if r["bands"] != "M5_M7_M10" else 0.
        r["use"] = "descriptive only"
    table("s3_band_sensitivity", res)
    for r in res:
        log(r)
    log("done", round(time.monotonic() - t))


if __name__ == "__main__":
    main()
