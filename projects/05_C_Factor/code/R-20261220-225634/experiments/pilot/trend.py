"""Seasonal Mann-Kendall with the Hirsch-Slack (1984) covariance correction, Theil-Sen slope, FDR, false trends.

Input: values[years x 12] or values[T x series] starting in January. Missing months are NaN.
"""
import numpy as np
from numba import njit, prange
from scipy.special import ndtr


@njit(cache=False)
def _smk(y, do_slope):
    """y: years x seasons. Returns S, variance with between-season covariance, Sen slope per year."""
    n, g = y.shape
    s = np.zeros(g)
    k = np.zeros((g, g))
    r = np.zeros((n, g))
    cnt = np.zeros(g)
    ties = np.zeros(g)
    sg = np.zeros(g)
    slopes = np.empty(n * (n - 1) // 2 * g if do_slope else 1)
    m = 0
    for a in range(g):
        for i in range(n):
            if not np.isnan(y[i, a]):
                cnt[a] += 1
    for j in range(n):
        for i in range(j):
            for a in range(g):
                d = y[j, a] - y[i, a]
                if np.isnan(d):
                    sg[a] = 0
                    continue
                sg[a] = 1. if d > 0 else (-1. if d < 0 else 0.)
                s[a] += sg[a]
                r[j, a] += sg[a]
                r[i, a] -= sg[a]
                if do_slope:
                    slopes[m] = d / (j - i)
                    m += 1
            for a in range(g):
                if sg[a] != 0:
                    for b in range(a, g):
                        k[a, b] += sg[a] * sg[b]
    # Midranks: R = (n_g + 1 + sum of signs) / 2; a missing value gets the mean rank (n_g + 1) / 2 (Dietz and Killeen 1981).
    for a in range(g):
        for i in range(n):
            r[i, a] = (cnt[a] + 1 + r[i, a]) / 2
    var = 0.
    for a in range(g):
        for b in range(a, g):
            q = 0.
            for i in range(n):
                q += r[i, a] * r[i, b]
            c = (k[a, b] + 4 * q - n * (cnt[a] + 1) * (cnt[b] + 1)) / 3
            var += c if a == b else 2 * c
    return s.sum(), var, (np.median(slopes[:m]) if do_slope and m else np.nan)


@njit(parallel=True, cache=False)
def _many(v, do_slope):
    ny, u = v.shape[0], v.shape[2]
    out = np.empty((3, u))
    for i in prange(u):
        out[0, i], out[1, i], out[2, i] = _smk(v[:, :, i].copy(), do_slope)
    return out


def smk(x, slope=True):
    """x: T x series, first row January. Returns S, z, p (two-sided) and slope per year."""
    x = np.asarray(x, "float64")
    x = x[:, None] if x.ndim == 1 else x
    ny = -(-x.shape[0] // 12)
    v = np.full((ny * 12, x.shape[1]), np.nan)
    v[:x.shape[0]] = x
    s, var, b = _many(v.reshape(ny, 12, -1), slope)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = np.where(var > 0, (s - np.sign(s)) / np.sqrt(np.maximum(var, 1e-12)), 0.)
    return s, z, 2 * ndtr(-np.abs(z)), b


def bh(p, q=.10):
    """Benjamini-Hochberg: True where the hypothesis is rejected at false discovery rate q."""
    p = np.asarray(p, "float64")
    ok = np.isfinite(p)
    o = np.sort(p[ok])
    hit = np.nonzero(o <= q * np.arange(1, o.size + 1) / max(o.size, 1))[0]
    return ok & (p <= o[hit[-1]]) if hit.size else np.zeros(p.shape, bool)


def false_trend(ref, new, alpha=.05, fdr=None, slope=True):
    """Protocol 4.5: reference not significant but new significant, or both significant with opposite sign."""
    s0, _, p0, b0 = smk(ref, slope)
    s1, _, p1, b1 = smk(new, slope)
    sig0, sig1 = (bh(p0, fdr), bh(p1, fdr)) if fdr else (p0 < alpha, p1 < alpha)
    flip = sig0 & sig1 & (np.sign(s0) != np.sign(s1))
    return dict(false=(~sig0 & sig1) | flip, flip=flip, sig_ref=sig0, sig_new=sig1, slope_ref=b0, slope_new=b1, p_ref=p0, p_new=p1)
