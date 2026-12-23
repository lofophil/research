"""VIIRS cover models (protocol 4.4): three-band ridge, extended ridge, gradient boosting; target V310 total cover.

No month or coordinate enters the model. Hyper-parameters are chosen by leave-one-year-out error inside the fit data.
"""
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits
from core import BINS

ORDER = ["ridge3", "ridgeX", "gbt"]        # simplest first


def features(r, extended):
    """r: n x bands reflectance (0-1)."""
    r = np.asarray(r, "float64")
    if not extended:
        return r
    n = r.shape[1]
    eps = 1e-3
    nd = [(r[:, i] - r[:, j]) / np.maximum(r[:, i] + r[:, j], eps) for i in range(n) for j in range(i + 1, n)]
    lg = [np.log(np.maximum(r[:, i], eps)) for i in range(n)]
    base = [r[:, i] for i in range(n)] + nd + lg
    cross = [base[i] * base[j] for i in range(n) for j in range(i, n)] + [nd[i] * nd[j] for i in range(len(nd)) for j in range(i, len(nd))]
    return np.column_stack(base + cross)


class Ridge:
    def __init__(s, alpha):
        s.alpha = alpha

    def fit(s, x, y):
        s.m, s.sd = x.mean(0), np.maximum(x.std(0), 1e-9)
        z = (x - s.m) / s.sd
        s.y0 = y.mean()
        s.b = np.linalg.solve(z.T @ z + s.alpha * len(y) * np.eye(z.shape[1]), z.T @ (y - s.y0))
        return s

    def predict(s, x):
        return s.y0 + (x - s.m) / s.sd @ s.b


GRID = {"ridge3": [dict(alpha=a) for a in (1e-6, 1e-4, 1e-2)], "ridgeX": [dict(alpha=a) for a in (1e-6, 1e-4, 1e-2)],
        "gbt": [dict(max_leaf_nodes=l, max_iter=n) for l in (15, 31) for n in (100, 200)]}


def make(kind, par, seed):
    return HistGradientBoostingRegressor(learning_rate=.1, min_samples_leaf=50, early_stopping=False, random_state=seed, **par) if kind == "gbt" else Ridge(**par)


class Model:
    def __init__(s, kind, par, seed):
        s.kind, s.par, s.seed = kind, par, seed

    def fit(s, r, y):
        s.m = make(s.kind, s.par, s.seed).fit(features(r, s.kind != "ridge3"), y)
        return s

    def __call__(s, r):
        """Any leading shape x bands; NaN where a band is missing. Output limited to 0-100 percent."""
        q = r.reshape(-1, r.shape[-1])
        ok = np.isfinite(q).all(1)
        out = np.full(len(q), np.nan, "float32")
        if ok.any():
            with threadpool_limits(24 if len(q) > 2_000_000 else None):      # whole months are predicted one at a time in the main process
                out[ok] = np.clip(s.m.predict(features(q[ok], s.kind != "ridge3")), 0, 100)
        return out.reshape(r.shape[:-1])


def sample(refl, target, basin, use, per_month, seed):
    """Stratified by basin x cover bin, equal quota per stratum, at most per_month cells each month. Returns month, cell."""
    rng = np.random.default_rng(seed)
    T, I = [], []
    for t in range(target.shape[0]):
        ok = np.nonzero(use & np.isfinite(target[t]) & np.isfinite(refl[t]).all(-1))[0]
        if not ok.size:
            continue
        g = basin[ok] * 10 + np.digitize(target[t, ok], BINS)
        u, inv = np.unique(g, return_inverse=True)
        quota = -(-per_month // u.size)
        order = rng.permutation(ok.size)
        rank = np.empty(ok.size, int)
        s = order[np.argsort(inv[order], kind="stable")]
        start = np.r_[0, np.cumsum(np.bincount(inv))[:-1]]
        rank[s] = np.arange(ok.size) - start[inv[s]]
        pick = ok[rank < quota]
        pick = pick[rng.permutation(pick.size)[:per_month]]
        T.append(np.full(pick.size, t))
        I.append(pick)
    return np.concatenate(T), np.concatenate(I)


def rmse(a, b):
    return float(np.sqrt(np.mean((a - b) ** 2)))


def tune(kind, x, y, year, seed):
    """Leave-one-year-out RMSE for each setting; returns the best setting, its error and the out-of-year predictions."""
    best = None
    for par in GRID[kind]:
        p = np.empty(len(y))
        for k in np.unique(year):
            j = year == k
            p[j] = Model(kind, par, seed).fit(x[~j], y[~j])(x[j])
        e = rmse(p, y)
        if best is None or e < best[1]:
            best = par, e, p
    return best


def simplest(err, tol=1.02):
    """First model in ORDER whose RMSE is within tol of the best."""
    b = min(err.values())
    return next(k for k in ORDER if k in err and err[k] <= tol * b)


def draw(refl, target, ms, basin, use, per_month, seed):
    """Training sample as plain arrays: reflectance, cover, year, seed. Small enough to send to a worker process."""
    t, i = sample(refl, target, basin, use, per_month, seed)
    return refl[t, i], target[t, i].astype("float64"), np.array([int(m[:4]) for m in ms])[t], seed


def fit_all(a, kinds=ORDER):
    """Tune and refit every structure on one sample from draw(). Returns models, leave-one-year-out errors and the settings."""
    x, y, year, seed = a
    if np.unique(year).size < 2:
        raise ValueError("leave-one-year-out needs at least two years")
    par, err, mod = {}, {}, {}
    for k in kinds:
        par[k], err[k], _ = tune(k, x, y, year, seed)
        mod[k] = Model(k, par[k], seed).fit(x, y)
    return mod, err, par


def out_of_year(refl, target, ms, basin, use, per_month, seed, kind, par):
    """Predictions for every cell in the fit months, each year predicted by a model that did not see it (used to fit splices)."""
    t, i = sample(refl, target, basin, use, per_month, seed)
    yr = np.array([int(m[:4]) for m in ms])
    out = np.full(target.shape, np.nan, "float32")
    for k in np.unique(yr):
        j = yr[t] != k
        out[yr == k] = Model(kind, par, seed).fit(refl[t[j], i[j]], target[t[j], i[j]].astype("float64"))(refl[yr == k])
    return out
