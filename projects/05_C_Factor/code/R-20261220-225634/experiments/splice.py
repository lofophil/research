"""Protocol 4.5: direct, linear (geometric mean regression) and quantile-mapping splices, and the switch tests.

The same functions serve the development choice (S1-S3 to 2023-12, non-held-out basins) and the final run.
Corrections are fitted by land use x season on the fit geography, with months before the switch and inside the fit period.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import *
from concurrent.futures import ThreadPoolExecutor
METHODS = ["direct", "linear", "quantile"]
CANDS = ["DEA", "fusion", "VIIRS"]
FIT_END = {"S1": "2020-02", "S2": "2021-08", "S3": "2021-12", "S4": "2021-12"}
START = {"DEA": "2016-01", "fusion": "2016-01", "VIIRS": "2018-01"}


def fit_correction(x, y, ms, end, cells, keep):
    """x, y: months x cells float32 percent for months ms. Returns {(lu, season): params}."""
    idx = {s: [i for i, m in enumerate(ms) if m <= end and season(m) == s] for s in range(4)}

    def one(g):
        l, s = g
        k = np.flatnonzero(keep & (cells.lu == l))
        a, b = x[idx[s]][:, k].ravel(), y[idx[s]][:, k].ravel()
        ok = np.isfinite(a) & np.isfinite(b)
        a, b = a[ok].astype("float64"), b[ok].astype("float64")
        r = np.corrcoef(a, b)[0, 1]
        slope = (1 if r >= 0 else -1) * b.std() / a.std()
        q = np.linspace(0, 1, 101)
        return g, dict(n=int(a.size), months=len(idx[s]), r=float(r), slope=float(slope), intercept=float(b.mean() - slope * a.mean()), qx=np.quantile(a, q), qy=np.quantile(b, q))
    with ThreadPoolExecutor(12) as ex:
        return dict(ex.map(one, [(l, s) for l in range(1, 7) for s in range(4)]))


def apply(x, m, par, method, cells):
    """Correct one month of cover (percent, NaN missing)."""
    if method == "direct":
        return x
    out = np.full_like(x, np.nan)
    for l in range(1, 7):
        k = cells.lu == l
        p = par[l, season(m)]
        v = x[k].astype("float64")
        if method == "linear":
            z = p["intercept"] + p["slope"] * v
        else:
            # flat segments (repeated quantiles) are averaged so that the mapping is a function
            ux, inv = np.unique(p["qx"], return_inverse=True)
            uy = np.bincount(inv, p["qy"]) / np.bincount(inv)
            z = np.interp(v, ux, uy)
            z = np.where(v < ux[0], v + uy[0] - ux[0], np.where(v > ux[-1], v + uy[-1] - ux[-1], z))
        out[k] = np.where(np.isfinite(v), np.clip(z, 0, 100), np.nan)
    return out


class Units:
    """Basin x land-use units with at least 100 cells inside `keep`."""
    def __init__(s, cells, keep):
        code = np.where(keep & (cells.unit >= 0), cells.ucode, -1)
        cnt = np.bincount(code[code >= 0], minlength=len(cells.units))
        good = np.flatnonzero((cnt >= 100) & (cells.units >= 0))
        lut = np.full(len(cells.units) + 1, -1)
        lut[good] = np.arange(good.size)
        s.code = lut[code].astype("int64")
        s.id, s.n = cells.units[good], good.size
        s.cells = cnt[good]
        s.area = np.bincount(s.code[s.code >= 0], cells.w[s.code >= 0], s.n)
        s.lu, s.basin = s.id % 10, s.id // 10
        s.held = np.array([cells.basin_name[b].replace(" RIVER", "") in ("MANNING", "SHOALHAVEN", "GWYDIR", "LACHLAN", "PAROO") for b in s.basin])
        s.names = [cells.basin_name[b] for b in s.basin]

    def mean(s, v, w, mincells=0):
        """Unit means by month. A month counts when half the unit area is valid and, if mincells is given, at least that many cells are
        valid in that month (protocol 4.1; the first version checked the cell number only once, before missing data)."""
        a, b = usum(v, w, s.code, s.n)
        ok = b >= .5 * s.area
        if mincells:
            ok &= usum(v, np.ones_like(w), s.code, s.n)[1] >= mincells
        return np.where(ok, a / np.where(b > 0, b, 1), np.nan)


def recovery(ref, new, clim, ms):
    """ref, new: months x units from 2001-01. Returns amplitude and time (months after the switch) for both series."""
    ix = {m: i for i, m in enumerate(ms)}
    mon = np.array([int(m[5:]) - 1 for m in ms])
    out = {}
    a = {k: v - clim[mon] for k, v in (("ref", ref), ("new", new))}
    dry = [ix[m] for m in months("2019-09", "2020-02")]
    y21 = [ix[m] for m in months("2021-01", "2021-12")]
    post = [ix[m] for m in months("2020-03", "2021-12")]
    base = np.nanmean(a["ref"][dry], axis=0)
    amp_ref = np.nanmean(a["ref"][y21], axis=0) - base
    for k, v in a.items():
        out[f"amp_{k}"] = np.nanmean(v[y21], axis=0) - np.nanmean(v[dry], axis=0)
        p = v[post]
        mm = (p[:-2] + p[1:-1] + p[2:]) / 3            # window ending at month index j + 2
        hit = mm >= base + .5 * amp_ref
        run3 = hit[:-2] & hit[1:-1] & hit[2:]
        out[f"time_{k}"] = np.where(run3.any(axis=0), run3.argmax(axis=0) + 2., np.nan)
    out["assessable"] = (amp_ref > 0) & np.isfinite(out["time_ref"])
    return out


def evaluate(ref_u, new_u, pair_u, u, sw, end, T, lim, clim, ref_tr=None):
    """ref_u: reference unit series 2001-01..end. new_u: spliced candidate unit means for months switch..end.
    pair_u: reference on the same cells for the same months. Reference and spliced series share the pre-switch part."""
    ms = months("2001-01", end)
    k = ms.index(SWITCH[sw])
    r, s = np.concatenate([ref_u[:k], pair_u]), np.concatenate([ref_u[:k], new_u])
    d = new_u - pair_u
    tr, ts = trends(r), trends(s)
    sp, rev = spurious(tr, ts)
    out = dict(jump=np.nanmean(d[:12], axis=0), mean_diff=np.nanmean(d, axis=0), slope_ref=tr[3], slope_new=ts[3], slope_diff=ts[3] - tr[3], p_ref=tr[1], p_new=ts[1], spurious=sp, reversal=rev)
    ok = (np.abs(out["jump"]) <= T) & ~sp
    if sw == "S1":
        q = recovery(r, s, clim, ms)
        out.update(q)
        amp = np.abs(q["amp_new"] - q["amp_ref"]) <= T
        tim = ~q["assessable"] | (np.abs(q["time_new"] - q["time_ref"]) <= 2)
        out["amp_ok"], out["time_ok"] = amp, tim
        ok &= amp & tim
    out["slope_ok"] = np.abs(out["slope_diff"]) <= lim
    out["pass"] = ok
    return out, r, s


def summary(o, u, sel=None):
    a = u.area if sel is None else u.area * sel
    sh = lambda q: float((a * q).sum() / a.sum())
    r = dict(area_km2=float(a.sum()), units=int((a > 0).sum()), pass_area=sh(o["pass"]), jump_ok_area=sh(np.abs(o["jump"]) <= T_()), mean_jump=float(np.nansum(a * o["jump"]) / a.sum()), mean_abs_jump=float(np.nansum(a * np.abs(o["jump"])) / a.sum()),
             spurious_area=sh(o["spurious"]), reversal_area=sh(o["reversal"]), slope_ok_area=sh(o["slope_ok"]), mean_abs_slope_diff=float(np.nansum(a * np.abs(o["slope_diff"])) / a.sum()), mean_slope_diff=float(np.nansum(a * o["slope_diff"]) / a.sum()))
    if "amp_ref" in o:
        k = o["assessable"]
        r.update(amp_ok_area=sh(o["amp_ok"]), time_ok_area=sh(o["time_ok"]), assessable_area=sh(k), amp_ref=float((a * o["amp_ref"]).sum() / a.sum()), amp_new=float((a * o["amp_new"]).sum() / a.sum()),
                 time_ref=float(np.nansum(a * k * o["time_ref"]) / (a * k).sum()), time_diff=float(np.nansum(a * k * (o["time_new"] - o["time_ref"])) / (a * k * np.isfinite(o["time_new"])).sum()), not_recovered_area=sh(k & ~np.isfinite(o["time_new"])))
    return r


MINCELLS = 100          # valid 500 m cells a unit needs in every month that is used (protocol 4.1)
MINSHARE = .8           # share of the months of a window that must reach MINCELLS, same level as the lowest-month completeness limit


def pair(r, s):
    """Same valid months in both series."""
    ok = np.isfinite(r) & np.isfinite(s)
    return np.where(ok, r, np.nan), np.where(ok, s, np.nan)


def evaluate_paired(ref_u, new_u, pair_u, u, sw, end, T, lim, clim):
    """evaluate() with monthly valid-cell gate, paired months, both trend tests and three outcomes: met, not met, not assessable (amendments A19, A20).
    Keys ending in _dep belong to the test that keeps serial dependence. A part that cannot be assessed never counts as met."""
    ms = months("2001-01", end)
    k = ms.index(SWITCH[sw])
    r, s = pair(np.concatenate([ref_u[:k], pair_u]), np.concatenate([ref_u[:k], new_u]))
    d = (s - r)[k:]
    tr, ts = trends(r), trends(s)
    pr, ps = p_dependent(tr[0], r), p_dependent(ts[0], s)
    enough = np.isfinite(d).mean(axis=0) >= MINSHARE
    for p in (tr[1], ts[1], pr, ps):
        p[~enough] = np.nan
    out = dict(jump=np.nanmean(d[:12], axis=0), mean_diff=np.nanmean(d, axis=0), slope_ref=tr[3], slope_new=ts[3], slope_diff=ts[3] - tr[3], p_ref=tr[1], p_new=ts[1], p_ref_dep=pr, p_new_dep=ps,
               lag1_ref=dependence(r)[1], valid_months=np.isfinite(d).mean(axis=0))
    out["testable"], out["spurious"], out["reversal"], out["lost"] = compare_significance(tr, ts, tr[1], ts[1])
    out["testable_dep"], out["spurious_dep"], out["reversal_dep"], out["lost_dep"] = compare_significance(tr, ts, pr, ps)
    jump_known = np.isfinite(d[:12]).sum(axis=0) >= MINSHARE * 12
    out["jump_known"], out["jump_ok"] = jump_known, jump_known & (np.abs(out["jump"]) <= T)
    known, good = [jump_known], [out["jump_ok"]]
    if sw == "S1":
        q = recovery(r, s, clim, ms)
        amp_known = np.isfinite(q["amp_new"] - q["amp_ref"]) & enough
        out.update(q, amp_known=amp_known, amp_ok=amp_known & (np.abs(q["amp_new"] - q["amp_ref"]) <= T))
        # a reference that recovers beside a spliced series that never does is a failure, not a gap
        out["time_known"] = q["assessable"] & enough
        out["time_ok"] = out["time_known"] & (np.abs(q["time_new"] - q["time_ref"]) <= 2)
        known += [amp_known, out["time_known"]]
        good += [out["amp_ok"], out["time_ok"]]
    out["slope_known"] = np.isfinite(out["slope_diff"]) & enough
    out["slope_ok"] = out["slope_known"] & (np.abs(out["slope_diff"]) <= lim)
    for t in ("", "_dep"):
        kn, gd = known + [out["testable" + t]], good + [out["testable" + t] & ~out["spurious" + t]]
        fails = np.any([a & ~b for a, b in zip(kn, gd)], axis=0)
        out["pass" + t], out["assessed" + t] = np.all(gd, axis=0), fails | np.all(kn, axis=0)
    return out, r, s


def summary_paired(o, u, sel=None):
    """Area shares. pass_area counts units that cannot be assessed as not met; trend shares refer to testable area."""
    a = u.area if sel is None else u.area * sel

    def sh(q, base=True):
        den = float((a * base).sum())
        return float((a * q).sum() / den) if den > 0 else float("nan")

    def av(x, k=True):
        den = (a * k * np.isfinite(x)).sum()
        return float(np.nansum(a * k * x) / den) if den > 0 else float("nan")
    r = dict(area_km2=float(a.sum()), units=int((a > 0).sum()), jump_ok_area=sh(o["jump_ok"]), jump_assessed_area=sh(o["jump_known"]), mean_jump=av(o["jump"], o["jump_known"]), mean_abs_jump=av(np.abs(o["jump"]), o["jump_known"]),
             slope_ok_area=sh(o["slope_ok"]), mean_abs_slope_diff=av(np.abs(o["slope_diff"]), o["slope_known"]), mean_slope_diff=av(o["slope_diff"], o["slope_known"]))
    for t in ("", "_dep"):
        k = o["testable" + t]
        r.update({f"pass_area{t}": sh(o["pass" + t]), f"assessed_area{t}": sh(o["assessed" + t]), f"pass_of_assessed{t}": sh(o["pass" + t], o["assessed" + t]), f"testable_area{t}": sh(k), f"spurious_area{t}": sh(o["spurious" + t], k),
                  f"reversal_area{t}": sh(o["reversal" + t], k), f"lost_area{t}": sh(o["lost" + t], k), f"significant_ref_area{t}": sh(k & (o["p_ref" + t] < .05), k), f"significant_new_area{t}": sh(k & (o["p_new" + t] < .05), k)})
    if "amp_ref" in o:
        k = o["time_known"]
        r.update(amp_ok_area=sh(o["amp_ok"]), amp_assessed_area=sh(o["amp_known"]), time_ok_area=sh(o["time_ok"]), time_assessed_area=sh(k), time_ok_of_assessed=sh(o["time_ok"], k), amp_ref=av(o["amp_ref"], o["amp_known"]), amp_new=av(o["amp_new"], o["amp_known"]),
                 time_ref=av(o["time_ref"], k), time_diff=av(o["time_new"] - o["time_ref"], k), not_recovered_area=sh(k & ~np.isfinite(o["time_new"])))
    return r


def T_():
    return read(THRESH)["values"]["T"]


def reference(c6, c61, end):
    """Main reference cube, float32: C6 to 2021-12, C6.1 from 2022-01."""
    k = C6M.index("2021-12") + 1
    n = months("2022-01", end)
    a = np.concatenate([c6[:k], c61[:len(n)]]).astype("float32")
    a[a == 255] = np.nan
    return a
