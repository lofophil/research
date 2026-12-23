"""EXPLORATORY (amendments A17, A19, A24, written after the test period was opened): how do trend comparisons depend on the end of the series?

    python -I s13_end_year.py run final DEA|fusion|VIIRS S1|S2|S3|S4      independent parts
    python -I s13_end_year.py background final                            V310 version background for the same end dates
    python -I s13_end_year.py report final
The direct splice is evaluated with series that stop at 2023-12, 2024-12, 2025-12 and 2026-11, with the registered trend test and with the one
that keeps serial dependence. At 2026-11 the shares must equal s8_splice.csv (stored with 8 digits), which proves that series and units are the same.
Variant "without contradicted cells": every cell with an isolated low V310 value contradicted by DEA and VIIRS in any test month (s12_baseline.py)
is removed from all products and months. This tests directly whether those cells drive the comparison. Nothing here replaces a registered verdict.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from s8_splice import *
ENDS = ["2023-12", "2024-12", "2025-12", "2026-11"]


def load(ctx):
    with ThreadPoolExecutor(12) as ex:
        ref = np.stack(list(ex.map(ctx.ref, ctx.allm)))
    ref[:, ~ctx.keep] = np.nan
    return ref


def compare_to(r, s, n, k, u):
    """Both tests for series cut after n months; units need MINSHARE valid months after the switch."""
    tr, ts = trends(r[:n]), trends(s[:n])
    pr, ps = p_dependent(tr[0], r[:n]), p_dependent(ts[0], s[:n])
    few = np.isfinite(s[k:n]).mean(axis=0) < MINSHARE
    tr[1][few] = pr[few] = np.nan
    o = {}
    for t, a, b in (("", tr[1], ts[1]), ("_dep", pr, ps)):
        ok, ch, rev, lost = compare_significance(tr, ts, a, b)
        den = u.area[ok].sum()
        o.update({f"spurious_area{t}": float(u.area[ch].sum() / den), f"reversal_area{t}": float(u.area[rev].sum() / den), f"lost_area{t}": float(u.area[lost].sum() / den), f"testable_area{t}": float(den / u.area.sum()),
                  f"significant_ref_area{t}": float(u.area[ok & (a < .05)].sum() / den)})
    return o, tr, pr


def main(ctx, name, sw):
    t = time.monotonic()
    nb.set_num_threads(16)
    c, allm = ctx.cells, ctx.allm
    ref = load(ctx)
    k = allm.index(SWITCH[sw])
    with ThreadPoolExecutor(12) as ex:
        x = np.stack(list(ex.map(lambda m: ctx.cover(name, m, sw if name == "VIIRS" else None).astype("float32"), allm[k:])))
    x[:, ~ctx.keep] = np.nan
    y = np.where(np.isfinite(x), ref[k:], np.nan)
    x[~np.isfinite(y)] = np.nan
    want = next(r for r in rows(ctx.tables() / f"parts/s8_{name}_{sw}.csv") if r["method"] == "direct" and r["geography"] == "all")
    u, out = Units(c, ctx.keep), []
    for variant, drop in (("all cells", None), ("without contradicted cells", read_flags(ctx))):
        if drop is not None:
            ref[:, drop] = y[:, drop] = x[:, drop] = np.nan
        ref_u, pair_u, new_u = (u.mean(v, c.w, MINCELLS) for v in (ref, y, x))
        r, s = pair(np.concatenate([ref_u[:k], pair_u]), np.concatenate([ref_u[:k], new_u]))
        for end in ENDS:
            n = allm.index(end) + 1
            if n - k < 12:
                continue
            o, tr, pr = compare_to(r, s, n, k, u)
            rec = dict(candidate=name, switch=sw, cells=variant, end=end, months_after_switch=n - k, **o)
            if drop is None and end == "2025-12":           # 2026-11 has its interval in s8_splice.csv
                b = boot_spurious(r[:n], (new_u - pair_u)[:n - k], k, tr, pr, u, SEEDS[0])
                (rec["spurious_lo"], rec["spurious_hi"]), (rec["spurious_lo_dep"], rec["spurious_hi_dep"]), (rec["lost_lo"], rec["lost_hi"]), (rec["lost_lo_dep"], rec["lost_hi_dep"]) = map(ci, b)
            if drop is None and end == "2026-11":
                for q in ("spurious_area", "spurious_area_dep", "lost_area", "lost_area_dep"):
                    assert abs(o[q] - float(want[q])) < 1e-7, (name, sw, q, o[q], want[q])
                rec.update({q: float(want[q]) for q in ("spurious_lo", "spurious_hi", "spurious_lo_dep", "spurious_hi_dep", "lost_lo", "lost_hi", "lost_lo_dep", "lost_hi_dep")})
            if drop is not None:
                rec["removed_area_share"] = float(c.w[drop].sum() / c.w.sum())
            out.append(rec)
            log({a: (round(b, 4) if isinstance(b, float) else b) for a, b in rec.items()}, round(time.monotonic() - t))
    ctx.table(f"parts/s13_{name}_{sw}", out)


def background(ctx):
    """Reference against the reference with C6 shifted to C6.1, all NSW, same units, tests and end dates."""
    nb.set_num_threads(16)
    c, allm = ctx.cells, ctx.allm
    ref, adj = load(ctx), seasonal_adjust(ctx.cells, np.asarray(ctx.c6), np.asarray(ctx.c61))
    u = Units(c, ctx.keep)
    a = u.mean(ref, c.w, MINCELLS)
    for i, m in enumerate(allm):
        if m <= "2021-12":
            ref[i] = np.clip(ref[i] + adj[season(m)], 0, 100)
    b = u.mean(ref, c.w, MINCELLS)
    out = []
    for end in ENDS:
        n = allm.index(end) + 1
        out.append(dict(comparison="V310 version difference", geography="all NSW", end=end, **compare_to(a, b, n, 0, u)[0]))
        log(out[-1])
    ctx.table("s13_version_background", out)


def report(ctx):
    ctx.table("s13_end_year", [r for n in CANDS for s in SWITCH for r in rows(ctx.tables() / f"parts/s13_{n}_{s}.csv")])


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    {"run": lambda: main(ctx, *sys.argv[3:5]), "background": lambda: background(ctx), "report": lambda: report(ctx)}[sys.argv[1]]()
