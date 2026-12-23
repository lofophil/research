"""Known-answer tests. Groups are independent and can run at the same time: python -I tests.py <group|all> [report folder]"""
import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("NUMBA_NUM_THREADS", "12")
from core import *
import boot, composite, erosion, fine, splice, trend, viirs
from scipy import stats

R = []


def check(name, got, want=None, tol=0., ok=None):
    good = bool(ok) if ok is not None else bool(np.all(np.abs(np.asarray(got, float) - np.asarray(want, float)) <= tol))
    R.append(dict(test=name, value=str(clean(got))[:160], expected=str(clean(want))[:120], passed=good))
    print("ok  " if good else "FAIL", name, clean(got), "" if want is None else f"(expected {clean(want)})")


def raises(kind, fn):
    try:
        fn()
    except kind:
        return True
    return False


def t_formula():
    # Hand values: exp(-0.799-3.87+0.011225) and exp(-0.799-2.37+1.1225-0.65)
    check("Yang C at 50 %", yang(50.), math.exp(-4.657775), 1e-12)
    check("Rosewell C at 50 %", rosewell(50.), math.exp(-2.6965), 1e-12)
    check("Formulas differ about 7 times at 50 % (protocol 8.1)", rosewell(50.) / yang(50.), 7.1, .1)
    check("2 points less cover raises C by about 17 % (protocol 5.1)", 100 * (yang(48.) / yang(50.) - 1), 16.7, .3)
    check("Noise of 14.6 points raises mean C by about 89 % (protocol 4.3)", 100 * (math.exp(.5 * 7.74 ** 2 * .146 ** 2) - 1), 89, 1)
    check("Seasons", season_of(["2020-12", "2020-01", "2020-03", "2020-08", "2020-11"]), [0, 0, 1, 2, 3])
    check("Encoding 0-100, 101-110 clipped, others missing", np.nan_to_num(percent(np.array([0, 100, 105, 111, 255], "uint8"), dict(clip_max=110)), nan=-1), [0, 100, 100, -1, -1])
    check("Encoding without clipping drops 101-110", np.nan_to_num(percent(np.array([100, 105], "uint8"), {}), nan=-1), [100, -1])


def t_trend():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(26 * 12, 200))
    s, z, p, b = trend.smk(x)
    ref = [sum(np.sign(x[j * 12 + m, 0] - x[i * 12 + m, 0]) for m in range(12) for j in range(26) for i in range(j)) for _ in [0]]
    check("Mann-Kendall S equals brute force", s[0], ref[0])
    # one season: variance n(n-1)(2n+5)/18, compare z with scipy's asymptotic Kendall test without continuity correction
    y = np.full((26 * 12, 1), np.nan)
    y[::12, 0] = x[:26, 5]
    s1, z1, *_ = trend.smk(y)
    v = 26 * 25 * 57 / 18
    check("One-season variance", abs(z1[0]), (abs(s1[0]) - 1) / math.sqrt(v), 1e-9)
    t = stats.kendalltau(np.arange(26), x[:26, 5]).statistic
    check("S agrees with scipy Kendall tau", s1[0] / (26 * 25 / 2), t, 1e-12)
    line = np.arange(312) / 12 * .3 + np.tile(np.arange(12), 26)
    check("Theil-Sen slope of a line plus seasonal cycle", trend.smk(line)[3][0], .3, 1e-9)
    y = np.array([sorted(((x[j * 12 + m, 3] - x[i * 12 + m, 3]) / (j - i)) for m in range(12) for j in range(26) for i in range(j))])
    check("Theil-Sen equals brute force", b[3], np.median(y), 1e-12)
    n = 6000
    w = rng.normal(size=(312, n))
    check("False alarm rate, independent noise (nominal 0.05)", (trend.smk(w, False)[2] < .05).mean(), .05, .012)
    # monthly AR(1) with rho 0.6: the covariance term should hold the rate near nominal, the plain variance does not
    a = np.zeros((312, n))
    e = rng.normal(size=(312, n))
    for t in range(1, 312):
        a[t] = .6 * a[t - 1] + e[t]
    s, z, p, _ = trend.smk(a, False)
    plain = 2 * stats.norm.sf((np.abs(s) - 1) / math.sqrt(12 * 26 * 25 * 57 / 18))
    check("False alarm rate, AR(1) rho 0.6, corrected", (p < .05).mean(), ok=(p < .05).mean() < .08)
    check("Same data without the correction (shows why it is needed)", (plain < .05).mean(), ok=(plain < .05).mean() > .2)
    g = a.copy()
    g[rng.random(g.shape) < .1] = np.nan
    check("False alarm rate with 10 % missing months", (trend.smk(g, False)[2] < .05).mean(), ok=(trend.smk(g, False)[2] < .05).mean() < .08)
    check("Benjamini-Hochberg textbook case", trend.bh([.01, .02, .03, .5, .9], .05).astype(int), [1, 1, 1, 0, 0])
    up = np.arange(312)[:, None] / 100 + rng.normal(0, .05, (312, 1))
    f = trend.false_trend(np.hstack([x[:, :1], up, up]), np.hstack([up, up, -up]))
    check("False trend: new trend, same trend, reversed trend", [f["false"].astype(int).tolist(), f["flip"].astype(int).tolist()], [[1, 0, 1], [0, 0, 1]])


def t_splice():
    rng = np.random.default_rng(2)
    x = rng.normal(60, 10, 20000)
    y = 5 + 1.3 * x + rng.normal(0, 4, x.size)
    p = splice.fit_one(x, y)
    z = p["intercept"] + p["slope"] * x
    check("Geometric mean regression keeps mean and SD", [z.mean(), z.std()], [y.mean(), y.std()], 1e-6)
    q = splice.qmap(x, p["qx"], p["qy"])
    check("Quantile mapping matches the quantiles", np.percentile(q, [5, 50, 95]), np.percentile(y, [5, 50, 95]), .05)
    check("Quantile mapping keeps the end offset outside the range", splice.qmap(np.array([-10., 200.]), np.array([0., 1.]), np.array([3., 5.])), [-7, 204])
    ms = months("2018-01", "2023-12")
    ref = np.arange(72, dtype=float)[:, None]
    cand = ref + 3
    j = splice.join(ref, cand, ms, "2022-06", ms)
    check("Splice starts in the switch month", [j[52, 0], j[53, 0]], [52, 56])
    check("Jump over 12 months", splice.jump(ref, j, ms, "2022-06"), 3, 1e-12)
    # recovery: step from -10 to 0 in 2020-06, candidate two months later
    a = np.where(np.array(ms) >= "2020-06", 0., -10.)[:, None]
    b = np.where(np.array(ms) >= "2020-08", 0., -10.)[:, None]
    a0, a1, t0, t1 = splice.recovery(a, b, ms)
    check("Recovery amplitude and delay of two months", [a0[0], a1[0], t1[0] - t0[0]], [10, 10, 2])
    lu, use = np.array([1, 2, 6, 1]), np.array([True, True, True, False])
    c = rng.normal(50, 8, (72, 4))
    v = 2 + c + np.array([1, 5, 3, 99])
    par = splice.fit(c, v, ms, lu, use, 5)
    d = splice.apply(c, ms, lu, par, "linear")
    check("Correction is fitted by land use and never sees excluded cells", [np.nanmean(d[:, 0] - c[:, 0]), np.nanmean(d[:, 1] - c[:, 1]), np.nanmean(d[:, 3] - c[:, 3])], [3, 7, 3], .6)


def t_erosion():
    a = np.full((8, 1), 1.)
    a[:, 0] = [1, np.nan, 3, np.nan, np.nan, 6, 7, np.nan]
    check("Gaps of up to 2 months filled, end gap left", np.nan_to_num(erosion.fill_gaps(a)[:, 0], nan=-1), [1, 2, 3, 4, 5, 6, 7, -1])
    a[:, 0] = [1, np.nan, np.nan, np.nan, 5, 6, 7, 8]
    check("Gap of 3 months left open", np.nan_to_num(erosion.fill_gaps(a)[:, 0], nan=-1), [1, -1, -1, -1, 5, 6, 7, 8])
    F = object.__new__(erosion.Factors)
    F.cell, F.kls, F.area = np.array([0, 0, 1]), np.array([1., 2., 3.]), np.array([1., 1., 2.])
    c, r = np.full((12, 2), [.01, .02]), np.full((12, 2), [100., 50.])
    check("A = sum of R K LS C", F.annual(c, r), [12, 24, 36], 1e-9)
    q = erosion.summarise(erosion.compare(np.array([.4, .6, .5, .7]), np.array([.6, .4, .5, .7]), np.array([1., 2., 3., 4.]), .5, .5))
    check("Exceedance is strictly above 0.5; crossing by direction", [q["exceed_ref_pct"], q["cross_up_pct"], q["cross_down_pct"], q["exceed_change_pct"]], [60, 10, 20, -10], 1e-9)
    h = erosion.top_area(np.array([5., 1., 4., np.nan]), np.array([1., 8., 1., 5.]), .2)
    check("Hotspots cover the stated share of valid area", h.astype(int), [1, 0, 1, 0])
    rng = np.random.default_rng(9)
    v, ar = rng.lognormal(0, 1, 2_500_000).round(3), rng.uniform(.5, 1.5, 2_500_000)
    v[rng.random(v.size) < .05] = np.nan
    ok = np.nonzero(np.isfinite(v))[0]
    o = ok[np.argsort(-v[ok], kind="stable")]
    full = np.zeros(v.size, bool)
    full[o[np.cumsum(ar[o]) <= .05 * ar[ok].sum() * (1 + 1e-9)]] = True
    check("Hotspots by bracket equal a full sort (cells different)", int((erosion.top_area(v, ar, .05) != full).sum()), 0)
    check("Dice", erosion.dice(np.array([1, 1, 0], bool), np.array([0, 1, 1], bool), np.ones(3)), .5)


def t_composite():
    s = np.array([[10, 10, np.nan], [12, 50, 80], [90, np.nan, np.nan], [13, np.nan, np.nan]])
    v, n = composite.dea_month(s, [2, 14, 20, 29], 16)
    check("DEA medoid (>=3) and closest to mid-month (1-2)", v, [12, 50, 80])
    check("DEA usable dates", n, [4, 2, 1])
    r = np.array([[[.1, .1]], [[.12, .1]], [[.5, .5]], [[.0, .0]]])
    v, n = composite.viirs_month(r, np.array([[0], [1], [0], [3]]))
    check("VIIRS medoid ignores quality above 1", [*v[0], n[0]], [.12, .1, 3], 1e-12)


def t_boot():
    rng = np.random.default_rng(3)
    ms = months("2024-01", "2026-11")
    b = boot.blocks3(ms)
    check("Season-aligned blocks: Jan-Feb, then three months each", np.bincount(b), [2] + [3] * 11)
    basin = np.repeat(np.arange(12), 20)
    hit, wide, width = 0, 0, []
    reps = 300
    for k in range(reps):       # basin effect SD 1, block effect SD 1: the interval must cover the true mean 0
        x = rng.normal(0, 1, 12)[basin] + rng.normal(0, 1, b.max() + 1)[b][:, None] + rng.normal(0, 3, (35, 240))
        m, r = boot.replicate(*boot.sums(x, np.ones(240), basin, b, np.zeros(x.shape, int), 1), 400, k)
        lo, hi, _ = boot.interval(r[:, 0], .95)
        hit += lo <= 0 <= hi
        width.append(hi - lo)
        se = x.std() / math.sqrt(x.size) * 1.96
        wide += abs(x.mean()) <= se
    check("Coverage of the 95 % block interval, 12 basins x 12 blocks", hit / reps, ok=.88 <= hit / reps <= .99)
    check("Coverage if pixels were counted (shows why blocks are needed)", wide / reps, ok=wide / reps < .3)
    hit5 = 0
    for k in range(reps):       # only the five held-out basins
        x = (rng.normal(0, 1, 5)[np.repeat(np.arange(5), 20)] + rng.normal(0, 1, b.max() + 1)[b][:, None] + rng.normal(0, 3, (35, 100)))
        m, r = boot.replicate(*boot.sums(x, np.ones(100), np.repeat(np.arange(5), 20), b, np.zeros(x.shape, int), 1), 400, k)
        lo, hi, _ = boot.interval(r[:, 0], .983)
        hit5 += lo <= 0 <= hi
    check("Coverage of the nominal 98.3 % interval with five held-out basins (information)", hit5 / reps, ok=True)


def t_fine():
    from simulate import Grid, lattice, H, W
    tr, h, w = lattice()
    nr, nc = fine.nodes(tr, "EPSG:3577", Grid, 0, 0, h, w)
    idx = np.empty((h, w), "int32")
    fine.assign(nr, nc, h, w, np.arange(H * W, dtype="int32").reshape(H, W), idx)
    rng = np.random.default_rng(4)
    y, x = rng.integers(0, h, 40000), rng.integers(0, w, 40000)
    lon, lat = map(np.asarray, project("EPSG:3577", "EPSG:4326", tr.c + (x + .5) * 30, tr.f - (y + .5) * 30))
    c, r = np.floor((lon - Grid.tr.c) / Grid.tr.a).astype(int), np.floor((lat - Grid.tr.f) / Grid.tr.e).astype(int)
    want = np.where((c >= 0) & (r >= 0) & (c < W) & (r < H), r * W + c, -1)
    check("Pixel to cell assignment against exact projection (share equal)", (idx[y, x] == want).mean(), ok=(idx[y, x] == want).mean() > .9999)
    v = rng.uniform(0, 100, (h, w))
    v[rng.random((h, w)) < .1] = np.nan
    tabs = np.stack([f(np.linspace(0, 100, fine.TAB)) for f in FORMULAS.values()])
    acc = np.zeros((H * W, 11))
    none = np.empty((0, 0))
    fine.reduce(v.copy(), idx, tabs, acc, none)
    k = (idx >= 0) & np.isfinite(v)
    cnt = np.bincount(idx[k], minlength=H * W)
    check("Cell mean equals a direct average", np.abs(acc[:, 2] / acc[:, 1] - np.bincount(idx[k], v[k], H * W) / cnt).max(), 0, 1e-9)
    check("Aggregated 30 m C equals a direct average (relative)", np.abs(acc[:, 4] / np.bincount(idx[k], yang(v[k]), H * W) - 1).max(), 0, 1e-6)
    # 90 m: direct calculation with whole 3 x 3 blocks
    hh, ww = h // 3 * 3, w // 3 * 3
    vv = np.where(idx >= 0, v, np.nan)
    pad = np.full((-(-h // 3) * 3, -(-w // 3) * 3), np.nan)
    pad[:h, :w] = vv
    with np.errstate(invalid="ignore"):
        m = np.nansum(pad.reshape(pad.shape[0] // 3, 3, -1, 3), (1, 3)) / np.isfinite(pad.reshape(pad.shape[0] // 3, 3, -1, 3)).sum((1, 3))
    cc = yang(m.repeat(3, 0).repeat(3, 1)[:h, :w])
    check("Aggregated 90 m C equals a direct calculation (relative)", np.abs(acc[:, 5] / np.bincount(idx[k], cc[k], H * W) - 1).max(), 0, 1e-6)
    from rasterio.warp import reproject, Resampling
    smooth = np.add.outer(np.linspace(0, 40, h), np.linspace(0, 40, w)).astype("float32")
    a2 = np.zeros((H * W, 11))
    fine.reduce(smooth.astype("float64"), idx, tabs, a2, none)
    g = np.full((H, W), np.nan, "float32")
    reproject(smooth, g, src_transform=tr, src_crs="EPSG:3577", dst_transform=Grid.tr, dst_crs="EPSG:4326", resampling=Resampling.average, dst_nodata=np.nan)
    inner = np.s_[2:-2, 2:-2]
    check("Pixel-centre mean against GDAL area average (largest difference, points)", np.abs((a2[:, 2] / a2[:, 1]).reshape(H, W) - g)[inner].max(), 0, .1)
    a = rng.normal(60, 8, 200000)
    b = np.clip(60 + rng.normal(0, 5, a.size), 0, 100)
    n = fine.pair_noise(60 + rng.normal(0, 5, a.size), b, np.array([0.]))
    check("Noise variance from pairs", n[1], 25, .5)
    check("Medoid of 3 equals the median (variance factor 0.449)", fine.medoid_factor()[[1, 2, 3]], [1, 1, .4487], .01)


def t_viirs():
    rng = np.random.default_rng(5)
    x = rng.uniform(.05, .5, (4000, 3))
    y = 80 - 100 * x[:, 0] + 30 * x[:, 1]
    m = viirs.Model("ridge3", dict(alpha=1e-10), 0).fit(x, y)
    check("Three-band ridge recovers a linear law", viirs.rmse(m(x), y), 0, 1e-4)
    q = x.copy()[None]
    q[0, 5, 1] = np.nan
    check("Missing band gives missing cover", np.isnan(m(q)).sum(), 1)
    check("Extended feature count (3 bands, 3 ratios, 3 logs, 6 band products, 6 ratio products)", viirs.features(x, True).shape[1], 21)
    check("1.02 rule takes the simplest model within 2 %", [viirs.simplest(dict(ridge3=5.09, ridgeX=5.05, gbt=5.0)), viirs.simplest(dict(ridge3=5.2, ridgeX=5.05, gbt=5.0))], ok=[viirs.simplest(dict(ridge3=5.09, ridgeX=5.05, gbt=5.0)), viirs.simplest(dict(ridge3=5.2, ridgeX=5.05, gbt=5.0))] == ["ridge3", "ridgeX"])
    T = rng.uniform(5, 99, (6, 3000))
    X = np.repeat(T[..., None] / 200, 3, -1)
    use = np.arange(3000) >= 1000
    t, i = viirs.sample(X, T, np.arange(3000) % 7, use, 500, 1)
    check("Sample size per month and no cell outside the fit area", [np.bincount(t).tolist(), int(i.min() >= 1000)], [[500] * 6, 1], ok=np.bincount(t).tolist() == [500] * 6 and i.min() >= 1000)
    t2, i2 = viirs.sample(X, T, np.arange(3000) % 7, use, 500, 1)
    check("Same seed gives the same sample", (i == i2).all(), ok=(i == i2).all())
    yr = np.repeat([2018, 2019, 2020], 400)
    x1 = rng.uniform(.05, .5, (1200, 3))
    y1 = (yr - 2017) * 20. + x1[:, 0]           # 20, 40, 60: a model that saw 2020 would predict more than the mean of the other two
    _, e, p = viirs.tune("ridge3", x1, y1, yr, 0)
    check("Leave-one-year-out never uses the predicted year", p[yr == 2020].mean(), y1[yr != 2020].mean(), 1)


def t_guard():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        cfgp = d / "c.json"
        save(cfgp, dict(periods=dict(test=["2024-01", "2026-11"])))
        g = Guard(read(cfgp), cfgp, d)
        o = d / "other"
        o.mkdir()
        (o / "thresholds.json").write_text("{}")
        before = os.environ.get("AIP_OUT")
        os.environ["AIP_OUT"] = str(o)
        check("A folder with thresholds of other code is refused and left as it was", 1, ok=raises(FileExistsError, out_dir) and [x.name for x in o.iterdir()] == ["thresholds.json"])
        os.environ["AIP_OUT"] = str(d / "new")
        check("A new folder is accepted, also the second time", 1, ok=out_dir() == out_dir())
        os.environ.pop("AIP_OUT") if before is None else os.environ.update(AIP_OUT=before)
        check("Test month closed at the start", int(g.allowed("2024-01")), 0)
        check("Development month allowed", int(g.allowed("2023-12")), 1)
        check("Opening without a freeze is refused", 1, ok=raises(PermissionError, g.open))
        save(g.th, dict(T=1))
        g.freeze()
        save(g.th, dict(T=2))
        check("Opening after a changed threshold is refused", 1, ok=raises(PermissionError, g.open))
        save(g.th, dict(T=1))
        g.open()
        check("Opened after a valid freeze", int(g.allowed("2026-11")), 1)
        check("Second opening is refused", 1, ok=raises(PermissionError, g.open))
        save(g.th, dict(T=3))
        check("Later change of the thresholds closes the test again", int(g.allowed("2026-11")), 0)


GROUPS = {k[2:]: v for k, v in list(globals().items()) if k.startswith("t_")}
if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    for k, f in GROUPS.items():
        if which in ("all", k):
            f()
    if len(sys.argv) > 2:
        save(Path(sys.argv[2]) / f"tests_{which}.json", R)
    bad = [r["test"] for r in R if not r["passed"]]
    print(len(R), "tests,", len(bad), "failed", bad)
    sys.exit(bool(bad))
