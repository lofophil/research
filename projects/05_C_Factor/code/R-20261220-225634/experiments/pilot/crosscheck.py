"""Compare the kernels of this folder with the separately written scripts one level up, on random data only.

Both were written from the same protocol. Agreement shows that neither has a private error in these kernels. No project
result is read and nothing in the parent folder is written.
    python -I -B crosscheck.py <report folder>
"""
import sys, os, subprocess, json
from pathlib import Path
HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1])
A, B = OUT / "x_mine.npz", OUT / "x_other.npz"


def data():
    import numpy as np
    r = np.random.default_rng(11)
    x = np.cumsum(r.normal(0, .2, (311, 60)), 0) + r.normal(0, 3, (311, 60)) + 60
    x[r.random(x.shape) < .04] = np.nan
    a, b = r.normal(60, 12, (24, 900)).clip(0, 100), None
    b = (5 + .9 * a + r.normal(0, 4, a.shape)).clip(0, 100)
    c = r.uniform(0, .05, (12, 40))
    return x, a, b, c, r.integers(0, 40, 5000), r.lognormal(-3, 1, 5000), r.uniform(20, 200, (12,)), r.uniform(.5, 1.5, 5000), r.lognormal(-1, 1, 5000)


if len(sys.argv) > 2 and sys.argv[2] == "mine":
    sys.path.insert(0, str(HERE))
    from core import *
    import trend, splice, erosion
    x, a, b, c, cell, kls, R, area, e2 = data()
    s, z, p, sl = trend.smk(x)
    ms = months("2018-01", "2019-12")
    lu = np.arange(900) % 6 + 1
    par = splice.fit(a, b, ms, lu, np.ones(900, bool), 10)
    F = object.__new__(erosion.Factors)
    F.cell, F.kls = cell, kls
    ero = F.annual(c, np.repeat(R[:, None], 40, 1))
    q = erosion.summarise(erosion.compare(ero, ero * e2, area, .5, .05))
    np.savez(A, S=s, z=z, p=p, slope=sl, bh=trend.bh(p, .1), linear=splice.apply(a, ms, lu, par, "linear"), quantile=splice.apply(a, ms, lu, par, "quantile"), gaps=erosion.fill_gaps(x), erosion=ero,
             summary=[q[k] for k in ("erosion_ref", "erosion_change_pct", "exceed_ref_pct", "cross_up_pct", "cross_down_pct", "dice")], yang=yang(np.arange(101.)), rosewell=rosewell(np.arange(101.)))
elif len(sys.argv) > 2:
    # The parent scripts are imported read-only; their module-level code only defines paths and functions.
    x, a, b, c, cell, kls, R, area, e2 = data()
    sys.path.insert(0, str(HERE.parent))
    import splice as o
    import erosion as oe
    import numpy as np
    z, p, s, sl = o.trends(x)
    ms = o.months("2018-01", "2019-12")

    class C:
        lu = np.arange(900) % 6 + 1
    par = o.fit_correction(a.astype("float32"), b.astype("float32"), ms, "2019-12", C, np.ones(900, bool))
    f = lambda m: np.stack([o.apply(a[i].astype("float32"), ms[i], par, m, C) for i in range(24)])
    g = x.astype("float32").copy()
    o.fill_gaps(g, 2)
    ero = oe._annual(cell.astype("int32"), kls.astype("float32"), np.repeat(R[None], 5000, 0).astype("float32"), np.ascontiguousarray(c.T.astype("float32")))
    new = (ero * e2).astype("float32")
    h = [[oe._top(v, area.astype("float32"), q) for q in (.05, .1)] for v in (ero, new)]
    t = oe._pair(cell.astype("int32"), np.zeros(40, "int32"), area.astype("float32"), ero, new, np.array(oe.LEVELS), np.array(h[0]), np.array(h[1]), 1)
    q = oe.summarise(t[0])
    np.savez(B, S=s, z=z, p=p, slope=sl, bh=o.fdr(p, .1), linear=f("linear"), quantile=f("quantile"), gaps=g, erosion=ero,
             summary=[q[k] for k in ("erosion_ref", "erosion_change_pct", "exceed_ref_pct_0.5", "up_pct_0.5", "down_pct_0.5", "dice_hot5")], yang=o.FORMULAS["Yang"](np.arange(101.)), rosewell=o.FORMULAS["Rosewell"](np.arange(101.)))
else:
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, NUMBA_NUM_THREADS="12")
    ps = [subprocess.Popen([sys.executable, "-I", "-B", __file__, str(OUT), k], env=env) for k in ("mine", "other")]
    assert all([p.wait() == 0 for p in ps]), "a side failed"
    import numpy as np
    a, b = np.load(A), np.load(B)
    tol = dict(S=0, z=1e-9, p=1e-9, slope=1e-9, bh=0, linear=2e-4, quantile=2e-4, gaps=1e-4, erosion=1e-6, summary=2e-2, yang=1e-12, rosewell=1e-12)
    rep = {}
    for k in a.files:
        u, v = a[k].astype(float), b[k].astype(float)
        same_nan = bool((np.isnan(u) == np.isnan(v)).all())
        if k == "erosion":                      # the other script works in single precision: compare relative values
            u, v = u / v, np.ones_like(v)
        rep[k] = dict(max_difference=float(np.nanmax(np.abs(u - v))), tolerance=tol[k], same_missing=same_nan)
        rep[k]["passed"] = same_nan and rep[k]["max_difference"] <= tol[k]
        print("ok  " if rep[k]["passed"] else "DIFF", k, rep[k])
    (OUT / "crosscheck.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
