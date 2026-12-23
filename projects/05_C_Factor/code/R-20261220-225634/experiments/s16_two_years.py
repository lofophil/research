"""POST HOC (amendments A27 and A30, written after the test period was opened): how much do the agreement results rest on 2026?

    python -I s16_two_years.py final
1. State cover bias and C bias for each test year, for 2024-2025 and for the registered test period, same sums and same bootstrap as s7_agreement.py.
2. Units: cover bias, C bias and the three-part area share with 2024-2025 only. The crossing part always used 2024 and 2025 and does not change.
3. Year-to-year steps of the candidate-minus-V310 difference (January-November), to see when all three move the same way (protocol section 8, item 2).
4. Clear DEA observations by period (protocol section 8, item 5).
The registered window is computed again beside the short one and must equal s7_overall.csv and s7_units_test.csv. Nothing here replaces a registered
metric, limit or verdict.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from s7_agreement import Boot, MET, M, FN, rate
WINDOWS = {"2024": ("2024-01", "2024-12"), "2025": ("2025-01", "2025-12"), "2026 to November": ("2026-01", "2026-11"), "2024-2025": ("2024-01", "2025-12"), "registered": ("2024-01", "2026-11")}
OBS = {"fit 2016-2021": ("2016-01", "2021-12"), "selection 2022-2023": ("2022-01", "2023-12"), "test 2024-2026": ("2024-01", "2026-11")}


def state(ctx, name, S, ms, bas):
    """S: months x basins x metric."""
    held, out = np.isin(bas, ctx.held_ids), []
    for w, (a, b) in WINDOWS.items():
        idx = [i for i, m in enumerate(ms) if a <= m <= b]
        bl, bs = blocks_of([ms[i] for i in idx])
        P = np.zeros((bas.size, len(bs), len(MET)))
        for j, i in enumerate(idx):
            P[:, bl[j]] += S[i]
        for geo, k in (("held", held), ("other", ~held), ("all", np.ones(bas.size, bool))):
            Q = P[k & (P[..., 0].sum(axis=1) > 0)]
            B = Boot(Q, bs)
            p, r = B.point, B.reps
            o = dict(candidate=name, window=w, geography=geo, months=len(idx), n_cell_months=int(p[M["n"]]), basins=Q.shape[0], blocks=len(bs), bias=p[M["d"]] / p[0], rmsd=np.sqrt(p[M["d2"]] / p[0]), mean_v310=p[M["ref"]] / p[0])
            o["bias_lo"], o["bias_hi"] = ci(rate(r[:, M["d"]], r[:, 0]))
            o["limit"], o["bias_ok"] = ctx.V["T"], abs(o["bias"]) <= ctx.V["T"]
            for f in FN:
                for t, parts in (("source", ["src"]), ("total", ["src", "res"])):
                    if t == "total" and name == "VIIRS":
                        continue
                    x, y = sum(p[M[f"{q}_{f}"]] for q in parts), sum(r[:, M[f"{q}_{f}"]] for q in parts)
                    o[f"C_{t}_rel_{f}"] = x / p[M[f"Cref_{f}"]]
                    o[f"C_{t}_rel_{f}_lo"], o[f"C_{t}_rel_{f}_hi"] = ci(rate(y, r[:, M[f"Cref_{f}"]]))
                o[f"C_limit_rel_{f}"] = ctx.V["C"][f]["by_landuse"]["all"]["rel"]
            out.append(o)
    return out


def units(ctx, u, name, S, ms, bas):
    """S: months x basins x land use x metric. Same monthly gate as s7_agreement.py (amendment A20)."""
    V, out, at = ctx.V, [], {int(b): i for i, b in enumerate(bas)}
    for w in ("2024-2025", "registered"):
        a, b = WINDOWS[w]
        T_ = S[[i for i, m in enumerate(ms) if a <= m <= b]]
        for j in range(u.n):
            mm, lu = T_[:, at[int(u.basin[j])], u.lu[j] - 1], LU[int(u.lu[j])]
            gate = (mm[:, M["n"]] >= MINCELLS) & (mm[:, 0] >= .5 * u.area[j])
            known = gate.mean() >= MINSHARE
            q = mm[gate].sum(axis=0) if known else np.full(len(MET), np.nan)
            r = dict(candidate=name, window=w, basin=u.names[j], landuse=lu, held=bool(u.basin[j] in ctx.held_ids), km2=u.area[j], months=len(gate), months_used=int(gate.sum()), assessed=bool(known), bias=q[M["d"]] / q[0], bias_ok=bool(abs(q[M["d"]] / q[0]) <= V["T"]))
            for f in FN:
                L, ref = V["C"][f]["by_landuse"][lu]["rel"], q[M[f"Cref_{f}"]]
                r[f"C_rel_source_{f}"], r[f"C_rel_limit_{f}"] = q[M[f"src_{f}"]] / ref, L
                r[f"C_ok_{f}"] = bool(abs(r[f"C_rel_source_{f}"]) <= L)
                if name != "VIIRS":
                    r[f"C_rel_total_{f}"] = (q[M[f"src_{f}"]] + q[M[f"res_{f}"]]) / ref
                    r[f"C_total_ok_{f}"] = bool(abs(r[f"C_rel_total_{f}"]) <= L)
            out.append(r)
    return out


def areas(ctx, un):
    """Area shares of the decision rule for both windows. Crossing comes from s9_erosion_units.csv."""
    cross = {(r["formula"], r["new"], r["basin"], r["landuse"]): (r["cross_ok"] == "True", r["assessed"] == "True") for r in rows(ctx.tables() / "s9_erosion_units.csv")}
    out = []
    for w in ("2024-2025", "registered"):
        for n in CANDS:
            for f in FN:
                for var, new, col in (("primary", n, f"C_ok_{f}"), ("30m_C", f"{n}_30m", f"C_total_ok_{f}")):
                    if var == "30m_C" and n == "VIIRS":
                        continue
                    for geo in ("held", "other", "all"):
                        q = [r for r in un if r["window"] == w and r["candidate"] == n and (geo == "all" or r["held"] == (geo == "held"))]
                        x = [cross.get((f, new, r["basin"], r["landuse"]), (False, False)) for r in q]
                        a = np.array([r["km2"] for r in q])
                        bo, co, xo, kn = (np.array(v) for v in ([r["bias_ok"] for r in q], [r[col] for r in q], [v[0] for v in x], [r["assessed"] and v[1] for r, v in zip(q, x)]))
                        sh = lambda k: float((a * k).sum() / a.sum())
                        p = bo & co & xo
                        out.append(dict(window=w, candidate=n, formula=f, variant=var, geography=geo, units=len(q), km2=float(a.sum()), pass_area=sh(p), bias_ok_area=sh(bo), C_ok_area=sh(co), cross_ok_area=sh(xo), assessed_area=sh(kn), units_passing=int(p.sum())))
    return out


def steps(acc):
    """Change from one year to the next, January to November, all NSW."""
    out, years = [], range(2018, 2027)
    b = {}
    for n, (S, ms) in acc.items():
        for y in years:
            q = S[[i for i, m in enumerate(ms) if m[:4] == str(y) and m[5:] != "12"]].sum(axis=(0, 1))
            b[n, y] = q[M["d"]] / q[0]
    for y in list(years)[1:]:
        d = {n: b[n, y] - b[n, y - 1] for n in CANDS}
        out.append(dict(from_year=y - 1, to_year=y, **{f"change_{n}": v for n, v in d.items()}, all_three_down=all(v < 0 for v in d.values()), all_three_up=all(v > 0 for v in d.values()),
                        period="fit" if y <= 2021 else "selection" if y <= 2023 else "test"))
    return out


def observations(ctx):
    """Clear Landsat observations per eligible 30 m pixel and month, from the layers of thirty.py (mean_n counts pixels without any observation as 0)."""
    c = ctx.cells
    sat = {}
    for r in rows(DATA / "scene_pairs.csv"):
        k = r["date"][:7], r["satellite"]
        sat[k] = sat.get(k, 0) + 1

    def one(m):
        a = ctx.raw30("DEA", m)
        n, v, k, k3 = (np.asarray(a[i]) for i in (0, 1, 7, 10))
        ok = n > 0
        o = []
        for g, q in (("all", ok & ctx.keep), ("held", ok & ctx.held)):
            w = c.w[q]
            av = lambda x: float((w * np.nan_to_num(x[q])).sum() / w.sum())
            o.append(dict(month=m, geography=g, mean_observations=av(k), pixels_observed=av(v / np.maximum(n, 1)), pixels_with_3=av(k3), **{f"scenes_{s}": sat.get((m, s), 0) for s in ("L7", "L8", "L9")}))
        return o
    with ThreadPoolExecutor(16) as ex:
        mon = [r for o in ex.map(one, ctx.post) for r in o]
    out = []
    groups = {**OBS, **{str(y): (f"{y}-01", f"{y}-12") for y in range(2016, 2027)}}
    for g in ("all", "held"):
        for p, (a, b) in groups.items():
            q = [r for r in mon if r["geography"] == g and a <= r["month"] <= b]
            av = lambda k: float(np.mean([r[k] for r in q]))
            low = min(q, key=lambda r: r["mean_observations"])
            out.append(dict(period=p, geography=g, months=len(q), mean_observations=av("mean_observations"), observations_per_observed_pixel=float(sum(r["mean_observations"] for r in q) / sum(r["pixels_observed"] for r in q)), pixels_observed=av("pixels_observed"), pixels_with_3=av("pixels_with_3"),
                            pixels_with_1_or_2=av("pixels_observed") - av("pixels_with_3"), lowest_month=low["month"], lowest_month_observations=low["mean_observations"], **{f"scenes_per_month_{s}": av(f"scenes_{s}") for s in ("L7", "L8", "L9")}))
    return mon, out


def main(ctx):
    t = time.monotonic()
    u, st, un, acc = Units(ctx.cells, ctx.keep), [], [], {}
    for n in CANDS:
        z = np.load(ctx.out / f"acc_{n}.npz")
        S, ms, bas = z["sums"][:, 0].sum(axis=3), list(z["months"]), z["basins"]          # months x basins x land use x metric
        st += state(ctx, n, S.sum(axis=2), ms, bas)
        un += units(ctx, u, n, S, ms, bas)
        acc[n] = S.sum(axis=2), ms
    # the registered window must give the registered numbers
    reg = {(r["candidate"], r["geography"]): r for r in rows(ctx.tables() / "s7_overall.csv") if r["period"] == "test"}
    worst = max(abs(r[k] - float(reg[r["candidate"], r["geography"]][k])) for r in st if r["window"] == "registered" for k in ("bias", "rmsd", "bias_lo", "bias_hi"))
    old = {(r["candidate"], r["basin"], r["landuse"]): r for r in rows(ctx.tables() / "s7_units_test.csv")}
    for r in un:
        if r["window"] == "registered":
            o = old[r["candidate"], r["basin"], r["landuse"]]
            assert (o["assessed"] == "True") == r["assessed"] and (o["bias_ok"] == "True") == r["bias_ok"] and all((o[f"C_ok_{f}"] == "True") == r[f"C_ok_{f}"] for f in FN), r
            if r["assessed"]:
                worst = max(worst, abs(r["bias"] - float(o["bias"])))
    assert worst < 1e-5, worst
    ar = areas(ctx, un)
    mon, ob = observations(ctx)
    yr = steps(acc)
    for name, r in (("s16_window_bias", st), ("s16_units", un), ("s16_decision_areas", ar), ("s16_year_steps", yr), ("s16_dea_observations", ob), ("s16_dea_observations_months", mon)):
        ctx.table(name, r)
    log("largest difference from the registered tables", worst, "changed units", {n: sum(a["bias_ok"] != b["bias_ok"] for a, b in zip([r for r in un if r["candidate"] == n and r["window"] == "2024-2025"], [r for r in un if r["candidate"] == n and r["window"] == "registered"])) for n in CANDS})
    sho = lambda r, ks: log({k: (round(r[k], 4) if isinstance(r[k], float) else r[k]) for k in ks})
    for r in st:
        if r["geography"] != "other":
            sho(r, ["candidate", "window", "geography", "bias", "bias_lo", "bias_hi", "bias_ok", "C_source_rel_Yang", "C_source_rel_Yang_lo", "C_source_rel_Yang_hi"])
    for r in ar:
        if r["geography"] != "other":
            sho(r, ["window", "candidate", "formula", "variant", "geography", "pass_area", "bias_ok_area", "C_ok_area", "cross_ok_area"])
    for r in yr + ob:
        sho(r, list(r))
    log("done", round(time.monotonic() - t))


if __name__ == "__main__":
    main(Ctx(sys.argv[1]))
