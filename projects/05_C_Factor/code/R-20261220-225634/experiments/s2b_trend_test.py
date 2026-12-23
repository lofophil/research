"""POST HOC (amendment A19, written after the test period was opened): a trend test that keeps serial dependence between years.

    python -I s2b_trend_test.py diagnose        correlation between years of detrended V310, development data only
    python -I s2b_trend_test.py simulate 23|26  size and power of candidate tests on trend-free and trending synthetic series
    python -I s2b_trend_test.py choose          choice by rule, and the version background recomputed with the chosen test
The registered test (Hirsch-Slack covariance between months of one year, years taken as independent) and the frozen background stay as they
are. Everything here uses V310 of non-held-out basins to 2023-12 or random numbers; no candidate product is read.
Rule: among the candidates whose false-positive rate is at most 7.5 % in every case of CASES (Bradley's liberal limit for a nominal
5 %), take the one with the highest mean power. The Student t versions were added after a first look at the simulated rates.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from splice import *
from s2_thresholds import seasonal_adjust
from scipy.special import stdtr
CASES = ["year 0", "year 0.2", "year 0.4", "year 0.6", "month 0.93", "month 0.95"]
STRESS = ["year 0.8"]
CANDIDATES = {"registered": "Hirsch-Slack, normal", "raw": "inflation at raw correlation, normal", "corrected": "inflation at bias-corrected correlation, normal",
              "corrected_t_n": "same, Student t with n - 2", "corrected_t_eff": "same, Student t with n / inflation", "corrected_t_eff2": "same, Student t with n / inflation - 2",
              "block3": "bootstrap of detrended years, blocks of 3", "sieve": "AR(1) bootstrap of detrended yearly means"}
IMPLEMENTED = "corrected_t_eff"         # stats.p_dependent
K, B = 20000, 299


@njit(parallel=True)
def boot(series, S, block, B, seed):
    """Null distribution of S from detrended years: whole years in circular blocks, or (block = 0) AR(1) yearly means plus resampled within-year parts."""
    n, k = series.shape
    ny = n // 12
    p = np.empty(k)
    for i in prange(k):
        np.random.seed(seed + i)
        E = np.empty((ny, 12))
        for g in range(12):
            for y in range(ny):
                E[y, g] = series[12 * y + g, i]
            E[:, g] -= E[:, g].mean()
        a = np.array([E[y].mean() for y in range(ny)])
        t = np.arange(ny) - (ny - 1) / 2.
        b = (a * t).sum() / (t * t).sum()
        for y in range(ny):
            E[y] -= b * t[y]
        a = a - b * t
        r = (a[1:] * a[:-1]).sum() / (a * a).sum()
        r = min(.95, max(0., (ny * r + 2) / (ny - 4)))
        e = a[1:] - r * a[:-1]
        e -= e.mean()
        sd = np.sqrt((e * e).mean() / (1 - r * r))
        Y, hit = np.empty((ny, 12)), 0
        for _ in range(B):
            if block:
                y = 0
                while y < ny:
                    q = np.random.randint(ny)
                    for l in range(block):
                        if y < ny:
                            Y[y] = E[(q + l) % ny]
                            y += 1
            else:
                v = np.random.normal() * sd
                for y in range(ny):
                    v = r * v + e[np.random.randint(ny - 1)]
                    q = np.random.randint(ny)
                    for g in range(12):
                        Y[y, g] = v + E[q, g] - a[q]
            s = 0
            for y in range(ny - 1):
                for z in range(y + 1, ny):
                    for g in range(12):
                        s += (Y[z, g] > Y[y, g]) - (Y[z, g] < Y[y, g])
            hit += abs(s) >= abs(S[i])
        p[i] = (hit + 1) / (B + 1)
    return p


def make(case, ny, rng):
    """year r: AR(1) yearly effect plus independent monthly noise of equal variance. month r: monthly AR(1) carrying 93 % of the variance."""
    kind, r = case.split()
    r, n = float(r), 12 * ny
    if kind == "year":
        y = np.empty((ny, K))
        y[0] = rng.normal(size=K)
        for t in range(1, ny):
            y[t] = r * y[t - 1] + np.sqrt(1 - r * r) * rng.normal(size=K)
        return np.repeat(y, 12, axis=0) + rng.normal(size=(n, K))
    y = np.empty((n, K))
    y[0] = rng.normal(size=K)
    for t in range(1, n):
        y[t] = r * y[t - 1] + np.sqrt(1 - r * r) * rng.normal(size=K)
    return np.sqrt(.93) * y + np.sqrt(.07) * rng.normal(size=(n, K))


def simulate(ny):
    nb.set_num_threads(24)
    rng = np.random.default_rng(SEEDS[0] + ny)
    out = []
    for case in CASES + STRESS:
        x0 = make(case, ny, rng)
        rec = {c: dict(case=case, years=ny, candidate=c, series=K) for c in CANDIDATES}
        for tag, step in (("false_positive_rate", 0.), ("power", .12 if case[0] == "y" else .084)):       # 0.08-0.085 standard deviations per year
            x = x0 + step * np.arange(12 * ny)[:, None] / 12
            t = trends(x, False)
            r, c, v = dependence(x)
            z, m = np.abs(t[0]) / np.sqrt(v), 4000                 # 4000 series are enough for the slower bootstraps
            p = dict(registered=t[1], raw=2 * stdtr(1e9, -np.abs(t[0]) / np.sqrt(dependence(x, False)[2])), corrected=2 * stdtr(1e9, -z), corrected_t_n=2 * stdtr(ny - 2, -z), corrected_t_eff=p_dependent(t[0], x),
                     corrected_t_eff2=2 * stdtr(np.maximum(3, ny / v - 2), -z), block3=boot(x[:, :m], t[2][:m], 3, B, 1), sieve=boot(x[:, :m], t[2][:m], 0, B, 1))
            for q, u in p.items():
                rec[q][tag] = float((u < .05).mean())
                rec[q]["series"] = u.size
            if step == 0:
                for q in rec:
                    rec[q]["median_raw_lag1"] = float(np.median(r))
        out += list(rec.values())
    table(f"parts/s2b_simulation_{ny}", out)
    for r in out:
        log(r)


def development():
    """Unit series of the main reference and of the version-adjusted one, at least 100 valid cells per month, 2001-01 to 2023-12."""
    c = Cells()
    c6, c61 = (np.asarray(a) for a in dev_v310(c))
    main = reference(c6, c61, "2023-12")
    adj, other = seasonal_adjust(c, c6, c61), main.copy()
    for i, m in enumerate(months("2001-01", "2021-12")):
        other[i] = np.clip(other[i] + adj[season(m)], 0, 100)
    u = Units(c, c.sel)
    return c, u, main, other


def diagnose():
    c, u, main, _ = development()
    x = u.mean(main, c.w, 100)
    r, cor, v = dependence(x)
    ok = np.isfinite(r)
    table("s2b_serial_correlation_units", [dict(basin=u.names[j], landuse=LU[int(u.lu[j])], km2=u.area[j], missing_months=int(np.isnan(x[:, j]).sum()), lag1_raw=r[j], lag1_corrected=cor[j], variance_inflation=v[j]) for j in range(u.n)])
    q = np.quantile(r[ok], [.05, .25, .5, .75, .95])
    # spread of monthly values around the monthly means and a straight line, to turn the simulated trend into cover points per year
    mon, t = np.arange(x.shape[0]) % 12, np.arange(x.shape[0]) / 12
    e = x - np.stack([np.nanmean(x[mon == g], axis=0) for g in range(12)])[mon]
    tc = np.where(np.isfinite(e), t[:, None], np.nan)
    tc -= np.nanmean(tc, axis=0)
    e = e - np.nanmean(e, axis=0) - np.nansum(tc * e, axis=0) / np.nansum(tc ** 2, axis=0) * tc
    sd = np.nanstd(e, axis=0)
    out = dict(period="2001-01 to 2023-12", geography="non-held-out basins", units=int(ok.sum()), quantity="lag-1 correlation of yearly means after removing monthly means and a straight line",
               raw_quantiles_5_25_50_75_95=q, raw_area_mean=float((u.area * r)[ok].sum() / u.area[ok].sum()), corrected_median=float(np.median(cor[ok])), corrected_area_mean=float((u.area * cor)[ok].sum() / u.area[ok].sum()), inflation_median=float(np.median(v[ok])),
               monthly_sd_points_quantiles_25_50_75=np.quantile(sd[ok], [.25, .5, .75]), simulated_trend_sd_per_year=[.12 / np.sqrt(2), .084], simulated_trend_points_per_year_at_median_sd=[.12 / np.sqrt(2) * float(np.median(sd[ok])), .084 * float(np.median(sd[ok]))])
    save(WORK / "s2b_diagnosis.json", out)
    log(out)


def choose():
    nb.set_num_threads(48)
    rec = [r for n in (23, 26) for r in rows(TAB / f"parts/s2b_simulation_{n}.csv")]
    table("s2b_trend_simulation", rec)
    per = {}
    for q in CANDIDATES:
        z = [r for r in rec if r["candidate"] == q and r["case"] in CASES]
        per[q] = dict(definition=CANDIDATES[q], largest_false_positive_rate=max(float(r["false_positive_rate"]) for r in z), mean_power=float(np.mean([float(r["power"]) for r in z])),
                      false_positive_rate_at_0_8=max(float(r["false_positive_rate"]) for r in rec if r["candidate"] == q and r["case"] in STRESS))
    # power where the simulated correlation is like that of the NSW units: median sample correlation between the quartiles of the units (amendment A29)
    lo, hi = read(WORK / "s2b_diagnosis.json")["raw_quantiles_5_25_50_75_95"][1:4:2]
    like = [dict(case=r["case"], years=int(r["years"]), sample_correlation=float(r["median_raw_lag1"]), power=float(r["power"]), power_registered=next(float(z["power"]) for z in rec if (z["case"], z["years"], z["candidate"]) == (r["case"], r["years"], "registered")), false_positive_rate=float(r["false_positive_rate"]))
            for r in rec if r["candidate"] == IMPLEMENTED and lo <= float(r["median_raw_lag1"]) <= hi]
    near = dict(unit_quartiles=[lo, hi], lowest=min(r["power"] for r in like), highest=max(r["power"] for r in like), cases=like,
                note="power for a trend of about 0.08 standard deviations of the monthly values per year; mean_power below also averages cases with correlation 0 and 0.2, which NSW units do not show, and serves only the choice rule")
    good = [q for q in per if per[q]["largest_false_positive_rate"] <= .075]
    pick = max(good, key=lambda q: per[q]["mean_power"])
    assert pick == IMPLEMENTED, per
    c, u, main, other = development()
    a, b = u.mean(main, c.w, 100), u.mean(other, c.w, 100)
    ta, tb = trends(a, False), trends(b, False)
    back = {}
    for tag, pa, pb in (("registered", ta[1], tb[1]), ("dependent", p_dependent(ta[0], a), p_dependent(tb[0], b))):
        ok, ch, rev, lost = compare_significance(ta, tb, pa, pb)
        back[f"unit_{tag}"] = dict(new_or_reversed_area=float(u.area[ch].sum() / u.area[ok].sum()), reversed_area=float(u.area[rev].sum() / u.area[ok].sum()), lost_area=float(u.area[lost].sum() / u.area[ok].sum()),
                                   not_testable_area=float(u.area[~ok].sum() / u.area.sum()), significant_reference_area=float(u.area[ok & (pa < .05)].sum() / u.area[ok].sum()), units=u.n)
    w = c.w[c.sel]
    pa, pb = main[:, c.sel], other[:, c.sel]
    qa, qb = trends(pa, False), trends(pb, False)
    for tag, x, y in (("registered", qa[1], qb[1]), ("dependent", p_dependent(qa[0], pa), p_dependent(qb[0], pb))):
        back[f"pixel_{tag}"] = pixel_change(qa, qb, x, y, w)
    save(RES / "trend_test.json", dict(run=RUN, utc=now(), status="post hoc (amendment A19): chosen after the test period was opened, from development data and simulation only; the registered test is reported beside it",
                                       diagnosis=read(WORK / "s2b_diagnosis.json"), rule="largest false-positive rate <= 7.5 % over the listed cases, then highest mean power", cases=CASES, stress=STRESS, power_at_nsw_correlation=near, candidates=per, chosen=pick,
                                       definition="Z of the registered seasonal Mann-Kendall test divided by the root of v; v = Var(S) of an AR(1) series at the bias-corrected lag-1 correlation of detrended yearly means, relative to independence; Student t with max(3, n / v) degrees of freedom",
                                       references=["Hamed and Rao 1998, doi:10.1016/S0022-1694(97)00125-X (variance of S under autocorrelation)", "Hirsch and Slack 1984, doi:10.1029/WR020i006p00727 (registered covariance)"],
                                       version_background_to_2023_12=back))
    log(pick, per)
    log(near)
    log(back)


if __name__ == "__main__":
    (TAB / "parts").mkdir(parents=True, exist_ok=True)
    {"diagnose": diagnose, "simulate": lambda: simulate(int(sys.argv[2])), "choose": choose}[sys.argv[1]]()
