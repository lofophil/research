"""Compare what the pipeline recovered from the simulated data with what the simulator put in, and draw the pilot figure.

    python -I check_truth.py <sim folder> <pipeline output> <report folder>
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import *
import simulate as sim
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

S, O, D = map(Path, sys.argv[1:4])
t = read(S / "truth.json")
z = np.load(S / "truth.npz")
g, ms = z["cover"], list(z["months"])
_, basin, lu, names, _ = sim.world()
held = np.isin(basin, [i + 1 for i, n in enumerate(names) if n in sim.HELD])
test = months("2024-01", "2026-11")
k = [ms.index(m) for m in test]
G = g[k]
ver = t["version_bias"] + t["version_bias_crop"] * (lu == 4)
se = season_of(test)
R = []


def check(name, got, want, tol, note=""):
    R.append(dict(check=name, recovered=got, truth=want, tolerance=tol, passed=bool(abs(got - want) <= tol), note=note))


f = read(O / "formula.json")
check("Formula and annual algorithm found (1 = yes)", float(f["chosen"] == [t["seed_formula"], t["seed_algorithm"]]), 1, 0)
q = read(O / "agreement.json")["candidates"]
rows_g = rows(O / "tables/groups_test.csv")
exp = {}
for n in ("DEA", "fusion"):
    b = np.stack([sim.bias(n, G[i], lu, int(m[5:])) for i, m in enumerate(test)]) - ver
    b = np.clip(G + b, 0, 100) - G
    exp[n] = b
    check(f"{n}: mean cover bias, primary test (points)", q[n]["primary"]["bias"], float(b[:, held].mean()), .3)
    for c in range(1, 6):
        r = [x for x in rows_g if (x["candidate"], x["grouping"], x["group"]) == (n, "landuse", str(c - 1))]
        if r:
            check(f"{n}: bias in {LU_NAMES[c]} (points)", float(r[0]["bias"]), float(b[:, held & (lu == c)].mean()), .4)
    for s in range(4):
        r = [x for x in rows_g if (x["candidate"], x["grouping"], x["group"]) == (n, "season", str(s))]
        check(f"{n}: bias in {SEASONS[s]} (points)", float(r[0]["bias"]), float(b[se == s][:, held].mean()), .4)
i = [list(z["fine_months"]).index(m) for m in test]
c30, c500 = z["C30"][i].mean(), yang(z["cover30"][i]).mean()
true_rel = 100 * (c30 - c500) / c500
bars = {}
for n in ("DEA", "fusion"):
    d = q[n]["decomposition"]
    rel = lambda v: 100 * v / d["jia"]
    bars[n] = dict(raw=rel(d["resolution"]), **{a: rel(b) for a, b in d["resolution_noise_removed"].items()})
    check(f"{n}: closure of the decomposition", d["closure_max"], 0, 1e-6)
check("DEA: resolution effect after noise removal, share method with medoid factor (% of C)", bars["DEA"]["share"], true_rel, 5)
th = read(O / "thresholds.json")
check("V310 version difference, area mean within T (1 = yes)", float(th["V"] < 2.5 and th["V"] > .6), 1, 0, "truth 0.6, cropping 1.6 points")
table(D / "truth_check.csv", R)

plt.rcParams.update({"font.size": 8, "font.family": "Arial", "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(2, 2, figsize=(7.2, 5.6), layout="constrained")
col = {"DEA": "#0072B2", "fusion": "#D55E00", "VIIRS": "#009E73"}
a = ax[0, 0]
for n in ("DEA", "fusion"):
    p = [r for r in R if r["check"].startswith(n + ": ") and "bias" in r["check"]]
    a.scatter([r["truth"] for r in p], [r["recovered"] for r in p], s=16, color=col[n], label=n)
a.axline((0, 0), slope=1, color="0.6", lw=.8, zorder=0)
a.set(xlabel="Bias put in (percentage points)", ylabel="Bias recovered (percentage points)", title="(a) Group mean bias, held-out basins")
a.legend(frameon=False)
a = ax[0, 1]
lab = ["raw", "share", "lognormal", "share_single_date", "lognormal_single_date"]
for j, n in enumerate(("DEA", "fusion")):
    a.bar(np.arange(5) + (j - .5) * .38, [bars[n][x] for x in lab], .38, color=col[n], label=n)
a.axhline(true_rel, color="k", lw=1, ls="--", label="Truth")
a.set_xticks(range(5), ["None", "Share,\nmedoid\nfactor", "Lognormal,\nmedoid\nfactor", "Share,\nsingle\ndate", "Lognormal,\nsingle\ndate"])
a.set(ylabel="Resolution effect (% of C)", title="(b) Noise removal method")
a.legend(frameon=False)
a = ax[1, 0]
for n in ("DEA", "fusion"):
    l = q[n]["decomposition"]["ladder"]
    a.plot([30, 90, 240, 500], [1000 * l[x] for x in ("30", "90", "240", "500")], "o-", ms=4, color=col[n], label=n)
a.set(xlabel="Scale at which C is computed (m)", ylabel="Mean C (×10$^{-3}$)", title="(c) Mean C by scale", xticks=[30, 90, 240, 500], ylim=(0, None))
a.legend(frameon=False)
a = ax[1, 1]
s = np.load(O / "checkpoints/open/series.npz")
mm = list(s["months"])
u = int(np.nonzero(s["units"] % 10 == 4)[0][0])
x = np.array([int(m[:4]) + (int(m[5:]) - .5) / 12 for m in mm])
sm = lambda v: np.convolve(v, np.ones(12) / 12, "valid")
xs = x[11:] - 5.5 / 12
a.plot(xs, sm(s["DEA|S1|direct"][:, u]), color=col["DEA"], lw=1.2, label="DEA, direct")
a.plot(xs, sm(s["DEA|S1|linear"][:, u]), color="#CC79A7", lw=1.2, label="DEA, linear")
a.plot(xs, sm(s["ref"][:, u]), color="k", lw=.9, label="V310")
a.axvline(2020 + 2 / 12, color="0.6", lw=.8, ls=":")
a.set(xlim=(2014, 2027), xlabel="Year", ylabel="Total cover (%), centred 12-month mean", title="(d) Splice at 2020-03, one cropping unit")
a.legend(frameon=False)
fig.suptitle("Simulated data, not observations", fontsize=9, color="#A00000")
fig.savefig(D / "pilot_simulated.png", dpi=300)
save(D / "truth_summary.json", dict(true_resolution_effect_pct=true_rel, resolution_effect_pct=bars, checks=len(R), failed=[r["check"] for r in R if not r["passed"]]))
for r in R:
    print("ok  " if r["passed"] else "FAIL", r["check"], clean(r["recovered"]), "truth", clean(r["truth"]))
print("resolution effect %", clean(true_rel), clean(bars))
