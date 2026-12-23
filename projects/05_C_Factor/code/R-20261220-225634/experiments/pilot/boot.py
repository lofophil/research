"""Block bootstrap (protocol 7): basins are the spatial blocks, three consecutive months the time blocks.

Statistics are ratios of sums, so the data are first reduced to sums per basin x time block x group. A replicate
then only needs the resampling counts of basins and blocks. Pixels are never counted as independent samples.
"""
import numpy as np


def blocks3(ms):
    """Season-aligned three-month block of each month (Dec-Feb, Mar-May, ...)."""
    i = np.array([(int(m[:4]) * 12 + int(m[5:])) // 3 for m in ms])
    return np.unique(i, return_inverse=True)[1]


def sums(x, w, basin, block, group, ng):
    """x: months x cells (NaN missing), group: months x cells integers (-1 none). Returns num, den [basin, block, group]."""
    ub, b = np.unique(basin, return_inverse=True)
    nb, nt = ub.size, block.max() + 1
    num, den = np.zeros((nb * nt * ng)), np.zeros((nb * nt * ng))
    for t in range(x.shape[0]):
        ok = np.isfinite(x[t]) & (group[t] >= 0)
        k = (b[ok] * nt + block[t]) * ng + group[t][ok]
        den += np.bincount(k, w[ok], den.size)
        num += np.bincount(k, w[ok] * x[t, ok], num.size)
    return num.reshape(nb, nt, ng), den.reshape(nb, nt, ng)


def counts(n, reps, rng):
    return np.stack([np.bincount(rng.integers(0, n, n), minlength=n) for _ in range(reps)]).astype("float64")


def replicate(num, den, reps, seed, space=True, time=True):
    """Group means for the original data and for each replicate: (groups,), (reps, groups)."""
    rng = np.random.default_rng(seed)
    cb = counts(num.shape[0], reps, rng) if space else np.ones((reps, num.shape[0]))
    ct = counts(num.shape[1], reps, rng) if time else np.ones((reps, num.shape[1]))
    with np.errstate(invalid="ignore", divide="ignore"):
        a = np.einsum("rb,rt,btg->rg", cb, ct, num, optimize=True) / np.einsum("rb,rt,btg->rg", cb, ct, den, optimize=True)
        return num.sum((0, 1)) / den.sum((0, 1)), a


def interval(r, level):
    """Percentile interval of replicates along axis 0. Replicates without data are dropped; their share is returned."""
    r = np.asarray(r, "float64")
    ok = np.isfinite(r)
    q = np.nanpercentile(r, [50 * (1 - level), 50 * (1 + level)], axis=0) if ok.any() else np.full((2,) + r.shape[1:], np.nan)
    return q[0], q[1], 1 - ok.mean(axis=0)
