"""Splicing (protocol 4.5): direct, linear (geometric mean regression) and quantile mapping of 500 m total cover.

Corrections are fitted per land use x season on fit cells only and applied to every basin, so they carry over to
held-out basins. Class 6 (mixed) is a group of its own. Groups with too few pairs use the pooled fit of the season.
"""
import numpy as np
from core import season_of, wmean

METHODS = ["direct", "linear", "quantile"]
Q = np.linspace(0, 100, 101)


def fit_one(x, y):
    """x candidate, y V310. GMR keeps the variance of y; QM stores 101 quantile pairs."""
    sx, sy = x.std(), y.std()
    r = np.corrcoef(x, y)[0, 1] if sx > 0 and sy > 0 else 1.
    b = (sy / sx) * (np.sign(r) or 1) if sx > 0 else 1.
    return dict(n=x.size, r=r, slope=b, intercept=y.mean() - b * x.mean(), qx=np.percentile(x, Q), qy=np.percentile(y, Q))


def fit(cand, ref, ms, lu, use, min_n=500):
    """cand, ref: months x cells already restricted to the fit months. use: fit cells."""
    s = season_of(ms)
    out = {}
    for k in range(4):
        a, b = cand[s == k][:, use], ref[s == k][:, use]
        ok = np.isfinite(a) & np.isfinite(b)
        g = np.broadcast_to(lu[use], a.shape)
        if ok.sum() < min_n:
            raise ValueError(f"season {k}: only {ok.sum()} pairs before the switch")
        out[0, k] = fit_one(a[ok], b[ok])
        for c in range(1, 7):
            j = ok & (g == c)
            out[c, k] = fit_one(a[j], b[j]) if j.sum() >= min_n else out[0, k]
    return out


def qmap(x, qx, qy):
    """Quantile mapping. Outside the fitted range the offset of the end point is kept."""
    ux, i = np.unique(qx, return_index=True)
    uy = qy[i] if ux.size == qx.size else np.array([qy[qx == u].mean() for u in ux])
    y = np.interp(x, ux, uy)
    y = np.where(x < ux[0], x + uy[0] - ux[0], y)
    return np.where(x > ux[-1], x + uy[-1] - ux[-1], y)


def apply(cand, ms, lu, par, method):
    if method == "direct":
        return cand
    s = season_of(ms)
    out = np.full(cand.shape, np.nan, "float32")
    for (c, k), p in par.items():
        t, j = np.nonzero(s == k)[0], np.nonzero(lu == c)[0]
        if c == 0 or not t.size or not j.size:
            continue
        x = cand[np.ix_(t, j)]
        y = p["intercept"] + p["slope"] * x if method == "linear" else qmap(x, p["qx"], p["qy"])
        out[np.ix_(t, j)] = np.where(np.isfinite(x), np.clip(y, 0, 100), np.nan)
    return out


def join(ref, cand, ms, switch, ms_cand):
    """Reference before the switch month, candidate from the switch month on."""
    out = ref.copy()
    pos = {m: i for i, m in enumerate(ms_cand)}
    for i, m in enumerate(ms):
        if m >= switch:
            out[i] = cand[pos[m]] if m in pos else np.nan
    return out


def jump(ref, new, ms, switch):
    """Mean difference over the first 12 months after the switch, per series."""
    i = next(k for k, m in enumerate(ms) if m >= switch)
    with np.errstate(invalid="ignore"):
        d = (new - ref)[i:i + 12]
        return np.where(np.isfinite(d).any(0), np.nansum(d, 0) / np.maximum(np.isfinite(d).sum(0), 1), np.nan)


def anomaly(x, ms, clim):
    """clim: 12 x series, mean of 2001-2015 by calendar month."""
    return x - clim[np.array([int(m[5:]) - 1 for m in ms])]


def recovery(ref_a, new_a, ms, switch="2020-03", dry=("2019-09", "2020-02"), wet=("2021-01", "2021-12"), last="2023-12"):
    """Recovery amplitude and time (months after the switch, NaN if never) of reference and spliced anomalies.

    Time: first month that starts three consecutive months in which the trailing 3-month mean anomaly has risen by at
    least half the reference amplitude above the drought mean.
    """
    m = np.array(ms)
    w = lambda a, p: np.nanmean(a[(m >= p[0]) & (m <= p[1])], 0)
    amp0, amp1 = w(ref_a, wet) - w(ref_a, dry), w(new_a, wet) - w(new_a, dry)
    i0, i1 = np.searchsorted(m, switch), np.searchsorted(m, last) + 1

    def when(a):
        r = np.stack([a[i - 2:i + 1].mean(0) for i in range(i0, i1)])
        hit = r - w(ref_a, dry) >= amp0 / 2
        run = hit[:-2] & hit[1:-1] & hit[2:]
        return np.where(run.any(0), run.argmax(0), np.nan)
    t0, t1 = when(ref_a), when(new_a)
    bad = ~(amp0 > 0)
    t0[bad] = t1[bad] = np.nan
    return amp0, amp1, t0, t1
