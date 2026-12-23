"""Hillslope erosion on 100 m cells, exceedance, crossing area and hotspots (protocol 4.6).

A = sum over months of R x K x LS x C x P, with P = 1. C is not weighted by R again. The C of a V310 cell is given to
every K-LS cell whose centre lies inside it.
"""
import numpy as np
from core import rio, project


class Factors:
    """K x LS of the 100 m cells inside the analysis cells, with their area and parent cell."""
    def __init__(s, cfg, cells):
        q = cfg["inputs"]["KLS"]
        with rio.open(q["path"]) as d:
            k, ls = d.read(q["band_K"]).astype("float64"), d.read(q["band_LS"]).astype("float64")
            nd = d.nodata
            bad = ~np.isfinite(k) | ~np.isfinite(ls) | (k < 0) | (ls < 0)
            if nd is not None:
                bad |= (k == nd) | (ls == nd)
            r, c = np.nonzero(~bad)
            x, y = d.transform.c + (c + .5) * d.transform.a, d.transform.f + (r + .5) * d.transform.e
            X, Y = (x, y) if d.crs == cells.crs else map(np.asarray, project(d.crs, cells.crs, x, y))
        cr, cc = np.floor((Y - cells.tr.f) / cells.tr.e).astype(int), np.floor((X - cells.tr.c) / cells.tr.a).astype(int)
        ok = (cr >= 0) & (cc >= 0) & (cr < cells.shape[0]) & (cc < cells.shape[1])
        p = np.full(r.size, -1)
        p[ok] = cells.index[cr[ok], cc[ok]]
        ok = p >= 0
        s.cell, s.kls = p[ok], (k[r[ok], c[ok]] * ls[r[ok], c[ok]]).astype("float32")
        n = np.bincount(s.cell, minlength=cells.n)
        s.area = cells.area[s.cell] / n[s.cell]                     # km2, shares the eligible area of the parent cell
        s.n = cells.n
        s.kls_mean = np.bincount(s.cell, s.kls, cells.n) / np.maximum(n, 1)

    def annual(s, c_months, r_months):
        """12 x cells of C and R -> t/ha/yr on the 100 m cells. NaN if any month is missing."""
        return s.kls * (c_months.astype("float64") * r_months).sum(0)[s.cell]


def fill_gaps(x, longest=2):
    """Linear interpolation in time over gaps of at most `longest` months that are bounded on both sides."""
    x = np.array(x, "float32")
    T = x.shape[0]
    for gap in range(1, longest + 1):
        for t in range(1, T - gap):
            j = np.isnan(x[t:t + gap]).all(0) & np.isfinite(x[t - 1]) & np.isfinite(x[t + gap])
            if j.any():
                for k in range(gap):
                    x[t + k, j] = x[t - 1, j] + (x[t + gap, j] - x[t - 1, j]) * (k + 1) / (gap + 1)
    return x


def top_area(a, area, share):
    """Largest values that together cover `share` of the valid area.

    On large grids a sample brackets the threshold and only the values inside the bracket are sorted; the result is the
    same as sorting everything. If the bracket misses the threshold, everything is sorted.
    """
    ok = np.isfinite(a)
    limit = share * area[ok].sum() * (1 + 1e-9)
    out = np.zeros(a.size, bool)
    lo, hi = -np.inf, np.inf
    if a.size > 2_000_000:
        s = a[:: a.size // 1_000_000]
        s = s[np.isfinite(s)]
        if s.size > 1000:
            lo, hi = np.quantile(s, [max(0, 1 - share - .01), min(1, 1 - share + .01)])
    for lo, hi in ((lo, hi), (-np.inf, np.inf)):
        top = ok & (a > hi)
        base = area[top].sum()
        mid = np.nonzero(ok & (a >= lo) & (a <= hi))[0]
        mid = mid[np.argsort(-a[mid], kind="stable")]
        cum = base + np.cumsum(area[mid])
        if base <= limit and (lo == -np.inf or (cum.size and cum[-1] > limit)):
            break
    out[top] = True
    out[mid[cum <= limit]] = True
    return out


def dice(a, b, area):
    s = area[a].sum() + area[b].sum()
    return 2 * area[a & b].sum() / s if s else np.nan


def compare(ref, new, area, limit=.5, share=.05, group=None, ng=1):
    """Erosion change from ref to new on common valid 100 m cells; area terms as percent of the valid area.

    With `group` (100 m cell -> group, -1 none) every sum is returned per group for units and bootstrap blocks.
    """
    ok = np.isfinite(ref) & np.isfinite(new)
    g = np.zeros(ref.size, int) if group is None else group
    k = ok & (g >= 0)
    s = lambda v: np.bincount(g[k], (v * area)[k], ng)
    r, n = np.where(ok, ref, 0), np.where(ok, new, 0)
    up, down = (r <= limit) & (n > limit), (r > limit) & (n <= limit)
    out = dict(area=s(np.ones(ref.size)), sum_ref=s(r), sum_new=s(n), over_ref=s(r > limit), over_new=s(n > limit), up=s(up), down=s(down))
    ra, na = np.where(ok, ref, np.nan), np.where(ok, new, np.nan)
    hr, hn = top_area(ra, area, share), top_area(na, area, share)
    out.update(hot_ref=s(hr), hot_new=s(hn), hot_both=s(hr & hn))
    return out


def summarise(d, w=None):
    """Sums -> metrics. d values have shape (..., groups); w (optional) holds bootstrap counts reps x groups."""
    t = {k: (v.sum(-1) if w is None else w @ v) for k, v in d.items()}
    with np.errstate(invalid="ignore", divide="ignore"):
        return dict(erosion_ref=t["sum_ref"] / t["area"], erosion_new=t["sum_new"] / t["area"], erosion_change_pct=100 * (t["sum_new"] / t["sum_ref"] - 1),
                    exceed_ref_pct=100 * t["over_ref"] / t["area"], exceed_change_pct=100 * (t["over_new"] - t["over_ref"]) / t["area"],
                    cross_up_pct=100 * t["up"] / t["area"], cross_down_pct=100 * t["down"] / t["area"], cross_pct=100 * (t["up"] + t["down"]) / t["area"],
                    dice=2 * t["hot_both"] / (t["hot_ref"] + t["hot_new"]))
