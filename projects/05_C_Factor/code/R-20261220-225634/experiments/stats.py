"""Numerical kernels: unit means, seasonal Mann-Kendall with Hirsch-Slack covariance, seasonal Sen slope, gap filling, bootstrap."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import math
import numba as nb
from numba import njit, prange
nb.set_num_threads(min(48, nb.config.NUMBA_NUM_THREADS))
NY = 26


@njit(parallel=True, cache=False)
def usum(v, w, code, n):
    """v: months x cells float32 (NaN missing). Returns weighted sums and weights, months x n. code < 0 is skipped."""
    s, k = np.zeros((v.shape[0], n)), np.zeros((v.shape[0], n))
    for m in prange(v.shape[0]):
        for i in range(v.shape[1]):
            x = v[m, i]
            if code[i] >= 0 and x == x:
                s[m, code[i]] += w[i] * x
                k[m, code[i]] += w[i]
    return s, k


@njit
def _smk(x, slope):
    """x: years x 12 (NaN missing). Returns Z, p, S, slope per year (NaN if slope is False or too few data)."""
    ny = x.shape[0]
    npair = ny * (ny - 1) // 2
    sg = np.zeros((12, npair), np.int8)
    rank = np.zeros((12, ny))
    cnt = np.zeros(12)
    S = 0.
    sl = np.empty(12 * npair)
    ns = 0
    for g in range(12):
        c = 0
        for i in range(ny):
            if x[i, g] == x[i, g]:
                c += 1
        cnt[g] = c
        p = 0
        for i in range(ny - 1):
            a = x[i, g]
            for j in range(i + 1, ny):
                b = x[j, g]
                if a == a and b == b:
                    s = 1 if b > a else -1 if b < a else 0
                    sg[g, p] = s
                    S += s
                    rank[g, j] += s
                    rank[g, i] -= s
                    if slope:
                        sl[ns] = (b - a) / (j - i)
                        ns += 1
                p += 1
        for j in range(ny):
            rank[g, j] = (c + 1 + rank[g, j]) / 2
    var = 0.
    for g in range(12):
        for h in range(g, 12):
            k = 0
            for p in range(npair):
                k += sg[g, p] * sg[h, p]
            r = 0.
            for j in range(ny):
                r += rank[g, j] * rank[h, j]
            v = (k + 4 * r - ny * (cnt[g] + 1) * (cnt[h] + 1)) / 3.
            var += v if g == h else 2 * v
    if var <= 0 or cnt.min() < 10:
        return np.nan, np.nan, S, np.nan
    z = (S - np.sign(S)) / np.sqrt(var)
    from_z = math.erfc(abs(z) / np.sqrt(2.))
    return z, from_z, S, (np.median(sl[:ns]) if slope and ns else np.nan)


@njit
def shape_years(s):
    """1-D monthly series starting in January -> years x 12."""
    ny = (s.size + 11) // 12
    x = np.full((ny, 12), np.nan)
    for i in range(s.size):
        x[i // 12, i % 12] = s[i]
    return x


@njit(parallel=True)
def trends(series, slope=True):
    """series: months x k. Returns Z, p, S, slope, each of length k. Works on contiguous copies of 256 series at a time."""
    n, k = series.shape
    out = np.full((4, k), np.nan)
    for b0 in prange((k + 255) // 256):
        lo, hi = b0 * 256, min(k, (b0 + 1) * 256)
        x = np.empty((hi - lo, n))
        for m in range(n):
            for i in range(lo, hi):
                x[i - lo, m] = series[m, i]
        for i in range(lo, hi):
            z, p, s, b = _smk(shape_years(x[i - lo]), slope)
            out[0, i], out[1, i], out[2, i], out[3, i] = z, p, s, b
    return out


# ---------------------------------------------------------------- trend test that keeps serial dependence across years (amendment A19)
@njit
def _lag1(s):
    """s: 1-D monthly series from January (NaN missing). Yearly means of the anomalies from the monthly means (years with at least six months),
    straight line removed. Returns their lag-1 correlation, or NaN with fewer than 10 usable years."""
    n = s.size
    ny = (n + 11) // 12
    mu, k = np.zeros(12), np.zeros(12)
    for m in range(n):
        if s[m] == s[m]:
            mu[m % 12] += s[m]
            k[m % 12] += 1
    a = np.full(ny, np.nan)
    c = st = sa = stt = sta = 0.
    for y in range(ny):
        v = q = 0.
        for m in range(12 * y, min(n, 12 * y + 12)):
            if s[m] == s[m]:
                v += s[m] - mu[m % 12] / k[m % 12]
                q += 1
        if q >= 6:
            a[y] = v / q
            c += 1
            st += y
            sa += a[y]
            stt += y * y
            sta += y * a[y]
    if c < 10:
        return np.nan
    b = (c * sta - st * sa) / (c * stt - st * st)
    a0 = (sa - b * st) / c
    top = bot = 0.
    for y in range(ny):
        if a[y] == a[y]:
            e = a[y] - a0 - b * y
            bot += e * e
            if y and a[y - 1] == a[y - 1]:
                top += e * (a[y - 1] - a0 - b * (y - 1))
    return top / bot if bot > 0 else 0.


def mk_inflation(n, rho):
    """Var(S) of the Mann-Kendall statistic for a Gaussian AR(1) series of length n with lag-1 correlation rho, relative to rho = 0.
    E[sgn(xj-xi) sgn(xl-xk)] = 2/pi asin(corr(xj-xi, xl-xk)) (the relation used by Hamed and Rao 1998)."""
    i, j = np.triu_indices(n, 1)

    def var(r):
        q = np.eye(n) if r <= 0 else r ** np.abs(np.subtract.outer(np.arange(n), np.arange(n)))
        s = np.sqrt(2 - 2 * q[i, j])
        c = (q[np.ix_(j, j)] - q[np.ix_(j, i)] - q[np.ix_(i, j)] + q[np.ix_(i, i)]) / np.outer(s, s)
        return (2 / np.pi * np.arcsin(np.clip(c, -1, 1))).sum()
    return var(rho) / var(0.)


RHO_GRID = np.linspace(0, .95, 39)
_INFL = {}


@njit(parallel=True)
def _lag1_all(series):
    n, k = series.shape
    r = np.empty(k)
    for b0 in prange((k + 255) // 256):
        lo, hi = b0 * 256, min(k, (b0 + 1) * 256)
        x = np.empty((hi - lo, n))
        for m in range(n):
            for i in range(lo, hi):
                x[i - lo, m] = series[m, i]
        for i in range(lo, hi):
            r[i] = _lag1(x[i - lo])
    return r


def dependence(series, corrected=True):
    """Lag-1 correlation between years: raw, corrected for the bias of a detrended sample ((n r + 2) / (n - 4), limited to 0-0.95), and variance inflation."""
    n = (series.shape[0] + 11) // 12
    if n not in _INFL:
        _INFL[n] = np.array([mk_inflation(n, r) for r in RHO_GRID])
    r = _lag1_all(series)
    c = np.clip((n * r + 2) / (n - 4) if corrected else r, 0, .95)
    return r, c, np.interp(c, RHO_GRID, _INFL[n])


def p_dependent(z, series):
    """p values that keep serial dependence: registered Z divided by the root of the inflation v, Student t with n / v (at least 3) degrees of freedom."""
    from scipy.special import stdtr
    v = dependence(series)[2]
    return 2 * stdtr(np.maximum(3., ((series.shape[0] + 11) // 12) / v), -np.abs(z) / np.sqrt(v))


def compare_significance(ref, new, p_ref, p_new, alpha=.05):
    """Significance against the reference. Series without a p value in either member are not testable and never counted.
    Returns testable, new_or_reversed (significant in the new series only, or in both with opposite sign: the "spurious trend" of protocol 4.5),
    reversed, lost (significant in the reference only). "lost" is not part of the protocol definition and has to be reported beside it."""
    ok = np.isfinite(p_ref) & np.isfinite(p_new)
    a, b = ok & (p_ref < alpha), ok & (p_new < alpha)
    rev = a & b & (np.sign(ref[2]) != np.sign(new[2]))
    return ok, (ok & ~a & b) | rev, rev, a & ~b


def spurious(ref, new, alpha=.05):
    """Protocol 4.5: (reference not significant and spliced significant) or both significant with opposite sign."""
    ok, changed, rev, _ = compare_significance(ref, new, ref[1], new[1], alpha)      # a missing p value is never counted (amendment A19)
    return changed, rev


def fdr(p, q=.10):
    """Benjamini-Hochberg significance mask."""
    ok = np.isfinite(p)
    s = np.sort(p[ok])
    k = np.flatnonzero(s <= q * np.arange(1, s.size + 1) / s.size)
    return ok & (p <= (s[k[-1]] if k.size else -1))


def pixel_change(ref, new, p_ref, p_new, w, q=.10):
    """Cell-level comparison of significance (new or reversed, reversed, lost) with the false-discovery rate controlled in both series over the same testable cells."""
    ok = np.isfinite(p_ref) & np.isfinite(p_new)
    a, b = fdr(np.where(ok, p_ref, np.nan), q), fdr(np.where(ok, p_new, np.nan), q)
    rev = a & b & (np.sign(ref[2]) != np.sign(new[2]))
    sh = lambda k: float(w[k].sum() / w[ok].sum())
    return dict(new_or_reversed_area=sh((ok & ~a & b) | rev), reversed_area=sh(rev), lost_area=sh(a & ~b), significant_reference_area=sh(a), not_testable_area=float(w[~ok].sum() / w.sum()))


@njit(parallel=True)
def fill_gaps(v, maxgap):
    """Linear interpolation in time for runs of at most maxgap missing months; edges stay missing. In place, months x cells."""
    nm = v.shape[0]
    for i in prange(v.shape[1]):
        m = 0
        while m < nm:
            if v[m, i] == v[m, i]:
                m += 1
                continue
            a = m
            while m < nm and v[m, i] != v[m, i]:
                m += 1
            if a > 0 and m < nm and m - a <= maxgap:
                lo, hi = v[a - 1, i], v[m, i]
                for k in range(a, m):
                    v[k, i] = lo + (hi - lo) * (k - a + 1) / (m - a + 1)


def boot_weights(nb_basin, blocks_season, reps, rng):
    """Multiplicities for basins (reps x nb) and 3-month blocks (reps x nt)."""
    nt = len(blocks_season)
    return (rng.multinomial(nb_basin, np.full(nb_basin, 1 / nb_basin), reps).astype("float64"),
            rng.multinomial(nt, np.full(nt, 1 / nt), reps).astype("float64"))


def ci(x, level=.983):
    x = np.asarray(x, "float64")
    x = x[np.isfinite(x)]
    return [float("nan")] * 2 if x.size < 50 else np.quantile(x, [(1 - level) / 2, (1 + level) / 2]).tolist()


def self_test():
    """The Mann-Kendall kernel against a direct reference implementation, and size/power on synthetic series."""
    rng = np.random.default_rng(1)
    worst = 0
    for t in range(20):
        x = np.round(rng.normal(size=(24, 12)) * 3) + np.arange(24)[:, None] * .05 * (t % 3)
        if t % 2:
            x[rng.random(x.shape) < .05] = np.nan
        z, p, S, b = _smk(x, True)
        S0, R, sl = 0, np.zeros((24, 12)), []
        n = np.isfinite(x).sum(axis=0)
        for g in range(12):
            d = np.sign(x[None, :, g] - x[:, None, g])
            d[~np.isfinite(d)] = 0
            S0 += np.triu(d).sum()
            R[:, g] = (n[g] + 1 + d.sum(axis=0)) / 2
            i, j = np.triu_indices(24, 1)
            q = (x[j, g] - x[i, g]) / (j - i)
            sl += list(q[np.isfinite(q)])
        var = 0
        for g in range(12):
            for h in range(12):
                i, j = np.triu_indices(24, 1)
                K = np.nansum(np.sign((x[j, g] - x[i, g]) * (x[j, h] - x[i, h])))
                var += (K + 4 * (R[:, g] * R[:, h]).sum() - 24 * (n[g] + 1) * (n[h] + 1)) / 3
        z0 = (S0 - np.sign(S0)) / np.sqrt(var)
        worst = max(worst, abs(z - z0), abs(S - S0), abs(b - np.median(sl)))
    e = rng.normal(size=(312, 4000))
    year = np.repeat(rng.normal(size=(26, 4000)), 12, axis=0)
    size_iid, size_ar = (trends(e)[1] < .05).mean(), (trends(e + year)[1] < .05).mean()
    v = np.array([[1, np.nan, np.nan, 4, np.nan, np.nan, np.nan, 8]], "float32").T.copy()
    fill_gaps(v, 2)
    assert np.allclose(v[:4, 0], [1, 2, 3, 4]) and np.isnan(v[4:7, 0]).all()
    return dict(max_abs_difference_from_direct_formula=float(worst), false_positive_rate_iid=float(size_iid), false_positive_rate_with_common_year_effect=float(size_ar))


if __name__ == "__main__":
    r = self_test()
    print(r)
    save(RES / "checks/stats_self_test.json", r)
    assert r["max_abs_difference_from_direct_formula"] < 1e-9
