"""Protocol 4.4: VIIRS total-cover model, trained on V310. Development months and non-held-out basins only.

    python -I s3_viirs.py cube       reflectance cube on cells (2018-2023, masked by the data step)
    python -I s3_viirs.py select     ridge3 / ridgeX / gbt on 2022-2023, five seeds, choice by the 1.02 rule
    python -I s3_viirs.py switch     models and out-of-year predictions for S1-S4
    python -I s3_viirs.py parts      green and non-green models (diagnostic only)
Month and coordinates are never inputs.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import pickle
import lightgbm as lgb
CUBE = WORK / "cubes/dev_VJ1.npy"
MODEL = WORK / "models"
CHOICE = RES / "viirs_model_choice.json"
VM = months("2018-01", "2023-12")
ALPHAS = [1e-3, 1e-1, 10., 1000.]
GRID = [dict(num_leaves=l, n_estimators=n) for l in (7, 15, 31) for n in (50, 100, 200, 400)]   # extended downwards after the first grid (31/127 x 200/600) chose its smallest values; only fit-period cross-validation was used
ORDER = ["ridge3", "ridgeX", "gbt"]
PER_MONTH = 5000


def features(x, kind):
    """x: k x 3 reflectance (0-1)."""
    x = np.clip(x.astype("float32"), 1e-4, 1)
    if kind == "ridge3":
        return x
    a, b, c = x[:, 0], x[:, 1], x[:, 2]
    nd = [(b - a) / (b + a), (c - a) / (c + a), (c - b) / (c + b)]
    if kind == "gbt":
        return np.column_stack([x] + nd)
    l = np.log(x)
    z = [x[:, i] * x[:, j] for i in range(3) for j in range(i, 3)] + [l[:, i] * l[:, j] for i in range(3) for j in range(i, 3)]
    return np.column_stack([x] + nd + [l] + z)


class Gbt:
    def __init__(s, par, seed):
        s.p = dict(objective="l2", learning_rate=.05, min_child_samples=50, bagging_fraction=.8, bagging_freq=1, seed=seed, num_threads=24, verbose=-1, deterministic=True, force_row_wise=True, num_leaves=par["num_leaves"])
        s.n = par["n_estimators"]

    def fit(s, X, y):
        s.b = lgb.train(s.p, lgb.Dataset(X, y), s.n)
        return s

    def predict(s, X):
        return s.b.predict(X, num_threads=32)


class Ridge:
    def __init__(s, alpha):
        s.alpha = alpha

    def fit(s, X, y):
        X = X.astype("float64")
        s.m, s.sd, s.b0 = X.mean(axis=0), X.std(axis=0), y.mean()
        Z = (X - s.m) / s.sd
        s.w = np.linalg.solve(Z.T @ Z + s.alpha * np.eye(Z.shape[1]), Z.T @ (y - s.b0))
        return s

    def predict(s, X):
        return ((X - s.m.astype("float32")) / s.sd.astype("float32")) @ s.w.astype("float32") + np.float32(s.b0)


def make(kind, par, seed):
    if kind != "gbt":
        return Ridge(par)
    return Gbt(par, seed)


def predict(m, kind, ref):
    """ref: 3 x k int16. Returns float32 percent, NaN where reflectance is missing."""
    ok = (ref > -32768).all(axis=0)
    out = np.full(ref.shape[1], np.nan, "float32")
    if ok.any():
        X = features(ref[:, ok].T * 1e-4, kind)
        out[ok] = np.clip(m.predict(X), 0, 100)
    return out


def allocate(sizes, total):
    """Equal shares per stratum; what small strata cannot use goes to the larger ones."""
    q, left = np.zeros(len(sizes), int), total
    for rank, i in enumerate(np.argsort(sizes)):
        q[i] = min(sizes[i], left // (len(sizes) - rank))
        left -= q[i]
    return q


def sample(cells, ref, tgt, ms, seed, keep):
    """5000 cells per month, stratified by basin x V310 cover class. Returns X (k x 3), y, month index."""
    X, y, k = [], [], []
    for i, m in enumerate(ms):
        rng = np.random.default_rng([seed, ALL.index(m)])
        ok = np.flatnonzero(keep & (tgt[i] <= 100) & (ref[i] > -32768).all(axis=0))
        st = cells.basin[ok].astype(int) * 5 + np.digitize(tgt[i][ok], BINS)
        o = np.argsort(st, kind="stable")
        u, start, size = np.unique(st[o], return_index=True, return_counts=True)
        pick = np.concatenate([ok[o[a:a + n]][rng.permutation(n)[:q]] for a, n, q in zip(start, size, allocate(size, PER_MONTH))])
        X.append(ref[i][:, pick].T * 1e-4)
        y.append(tgt[i][pick].astype("float64"))
        k.append(np.full(pick.size, i))
    return np.concatenate(X), np.concatenate(y), np.concatenate(k)


def tune(X, y, year, seed):
    """Hyper-parameters and out-of-year RMSE for each structure inside the training data."""
    res = {}
    for kind in ORDER:
        F_, best = features(X, kind), None
        for par in (ALPHAS if kind != "gbt" else GRID):
            e = np.empty(y.size)
            for q in np.unique(year):
                e[year == q] = np.clip(make(kind, par, seed).fit(F_[year != q], y[year != q]).predict(F_[year == q]), 0, 100) - y[year == q]
            r = float(np.sqrt((e ** 2).mean()))
            if best is None or r < best[1]:
                best = (par, r)
        res[kind] = dict(par=best[0], cv_rmse=best[1])
    return res


def simplest(score):
    lim = 1.02 * min(score.values())
    return next(k for k in ORDER if score[k] <= lim)


def target(cells):
    c6, c61 = dev_v310(cells)
    a = np.concatenate([c6[C6M.index("2018-01"):C6M.index("2021-12") + 1], c61])
    return a


def cube(cells):
    from concurrent.futures import ThreadPoolExecutor
    out = np.lib.format.open_memmap(str(CUBE) + ".tmp.npy", "w+", "int16", (len(VM), 6, cells.n))

    def one(i):
        with rio.open(DATA / f"VJ143IA4_V310grid/{VM[i]}.tif") as d:
            a = d.read([1, 2, 3, 6, 7, 8])
        out[i] = a[:, cells.r, cells.c]
    with ThreadPoolExecutor(24) as ex:
        list(ex.map(one, range(len(VM))))
    assert not (out[:, :, cells.held][::9] > -32768).any()
    out.flush()
    del out
    os.replace(str(CUBE) + ".tmp.npy", CUBE)


def fit_sample(cells, ref, tgt, end, seed):
    ms = [m for m in VM if m <= end]
    X, y, k = sample(cells, ref, tgt, ms, seed, cells.fit)
    return X, y, np.array([int(m[:4]) for m in ms])[k], ms


def select(seed_id):
    t = time.monotonic()
    cells, seed = Cells(), SEEDS[seed_id]
    ref, tgt = np.load(CUBE, mmap_mode="r"), target(cells)
    r48 = np.asarray(ref[:48, :3])
    X, y, yr, _ = fit_sample(cells, r48, tgt, "2021-12", seed)
    tuned = tune(X, y, yr, seed)
    w = np.where(cells.sel, cells.w, 0)
    out = dict(seed=seed, samples=int(y.size), structures={})
    for kind in ORDER:
        m = make(kind, tuned[kind]["par"], seed).fit(features(X, kind), y)
        se = sw = sb = 0.
        mm = []
        for i in range(48, 72):
            p, g = predict(m, kind, np.asarray(ref[i, :3])), tgt[i].astype("float32")
            g[g == 255] = np.nan
            d = p - g
            ok = np.isfinite(d) & (w > 0)
            a, b, c = float((w[ok] * d[ok] ** 2).sum()), float(w[ok].sum()), float((w[ok] * d[ok]).sum())
            se, sw, sb = se + a, sw + b, sb + c
            mm.append(dict(seed=seed, structure=kind, month=VM[i], rmse=np.sqrt(a / b), bias=c / b))
        out["structures"][kind] = dict(**tuned[kind], selection_rmse=float(np.sqrt(se / sw)), selection_bias=sb / sw)
        table(f"parts/s3_viirs_months_{seed_id}_{kind}", mm)
        if seed_id == 0:
            MODEL.mkdir(exist_ok=True)
            pickle.dump((kind, m), open(MODEL / f"main_{kind}.pkl", "wb"))
        else:
            pickle.dump((kind, m), open(MODEL / f"seed{seed_id}_{kind}.pkl", "wb"))
    out["choice"] = simplest({k: v["selection_rmse"] for k, v in out["structures"].items()})
    save(WORK / f"viirs_select_{seed_id}.json", out)
    log(out, round(time.monotonic() - t))


def choose():
    r = [read(WORK / f"viirs_select_{i}.json") for i in range(5)]
    table("s3_viirs_structures", [dict(seed=q["seed"], structure=k, **{a: (json.dumps(b) if isinstance(b, dict) else b) for a, b in v.items()}, chosen=q["choice"] == k) for q in r for k, v in q["structures"].items()])
    save(CHOICE, dict(run=RUN, utc=now(), rule="simplest structure with 2022-2023 RMSE <= 1.02 x best, seed 20261222; order ridge3, ridgeX, gbt", choice=r[0]["choice"], other_seeds=[q["choice"] for q in r[1:]], main_seed=r[0],
                      rmse_range={k: [min(q["structures"][k]["selection_rmse"] for q in r), max(q["structures"][k]["selection_rmse"] for q in r)] for k in ORDER}, model_sha256=sha(MODEL / f"main_{r[0]['choice']}.pkl")))
    log(read(CHOICE)["choice"], read(CHOICE)["rmse_range"], read(CHOICE)["other_seeds"])


def switch(s):
    """Out-of-year predictions before the switch (used only to fit the splice) and model predictions after it."""
    t = time.monotonic()
    cells, seed = Cells(), SEEDS[0]
    ref, tgt = np.load(CUBE, mmap_mode="r"), target(cells)
    end = {"S1": "2020-02", "S2": "2021-08", "S3": "2021-12", "S4": "2021-12"}[s]
    n = VM.index(end) + 1
    X, y, yr, ms = fit_sample(cells, np.asarray(ref[:n, :3]), tgt, end, seed)
    if s == "S4":
        c = read(CHOICE)
        kind, par, tuned = c["choice"], c["main_seed"]["structures"][c["choice"]]["par"], None
        final = pickle.load(open(MODEL / f"main_{kind}.pkl", "rb"))[1]
    else:
        tuned = tune(X, y, yr, seed)
        kind = simplest({k: v["cv_rmse"] for k, v in tuned.items()})
        par = tuned[kind]["par"]
        final = make(kind, par, seed).fit(features(X, kind), y)
    F_ = features(X, kind)
    out = np.full((len(VM), cells.n), np.nan, "float32")
    for q in np.unique(yr):
        m = make(kind, par, seed).fit(F_[yr != q], y[yr != q])
        for i in range(n):
            if int(VM[i][:4]) == q:
                out[i] = predict(m, kind, np.asarray(ref[i, :3]))
    for i in range(VM.index(SWITCH[s]) if SWITCH[s] in VM else len(VM), len(VM)):
        out[i] = predict(final, kind, np.asarray(ref[i, :3]))
    if s == "S4":
        for i in range(48, 72):
            out[i] = predict(final, kind, np.asarray(ref[i, :3]))
    np.save(WORK / f"cubes/dev_VJ1_pred_{s}.npy", out)
    pickle.dump((kind, final), open(MODEL / f"{s}.pkl", "wb"))
    save(WORK / f"viirs_{s}.json", dict(switch=s, fit_months=n, first=ms[0], last=ms[-1], structure=kind, par=par, cv=tuned, samples=int(y.size), model_sha256=sha(MODEL / f"{s}.pkl"), seconds=round(time.monotonic() - t)))
    log(read(WORK / f"viirs_{s}.json"))


def parts():
    """Green and non-green models with the chosen structure. V310 component files: band 2 green, band 3 non-green."""
    from concurrent.futures import ThreadPoolExecutor
    t = time.monotonic()
    cells, seed, c = Cells(), SEEDS[0], read(CHOICE)
    kind, par = c["choice"], c["main_seed"]["structures"][c["choice"]]["par"]
    ref = np.load(CUBE, mmap_mode="r")
    with ThreadPoolExecutor(24) as ex:
        comp = np.stack(list(ex.map(lambda m: v310_month(m, "C6" if m <= "2021-12" else "C61", cells, comp=True)[1:], VM)))
    w, out = np.where(cells.sel, cells.w, 0), []
    for j, name in enumerate(("green", "non_green")):
        X, y, k = sample(cells, np.asarray(ref[:48, :3]), comp[:48, j], VM[:48], seed, cells.fit)
        m = make(kind, par, seed).fit(features(X, kind), y)
        se = sw = sb = 0.
        for i in range(48, 72):
            g = comp[i, j].astype("float32")
            g[g == 255] = np.nan
            d = predict(m, kind, np.asarray(ref[i, :3])) - g
            ok = np.isfinite(d) & (w > 0)
            se, sw, sb = se + (w[ok] * d[ok] ** 2).sum(), sw + w[ok].sum(), sb + (w[ok] * d[ok]).sum()
        out.append(dict(component=name, structure=kind, selection_rmse=np.sqrt(se / sw), selection_bias=sb / sw, use="diagnostic only"))
    table("s3_viirs_components", out)
    log(out, round(time.monotonic() - t))


if __name__ == "__main__":
    (TAB / "parts").mkdir(parents=True, exist_ok=True)
    MODEL.mkdir(parents=True, exist_ok=True)
    import s3_viirs as me      # run the imported module so that pickled models carry an importable class path
    {"cube": lambda: me.cube(Cells()), "select": lambda: me.select(int(sys.argv[2])), "choose": me.choose, "switch": lambda: me.switch(sys.argv[2]), "parts": me.parts}[sys.argv[1]]()
