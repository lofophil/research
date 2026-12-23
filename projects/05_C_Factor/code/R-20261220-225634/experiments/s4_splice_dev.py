"""Choose the splicing method on S1-S3 with development data only (evaluation ends 2023-12, non-held-out basins).

    python -I s4_splice_dev.py run DEA|fusion|VIIRS
    python -I s4_splice_dev.py choose
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from splice import *
import pickle
SPLICE = RES / "splice_choice.json"
END = "2023-12"


def candidate(cells, name, sw):
    """months x cells float32 percent for START..2023-12. For VIIRS the pre-switch part holds out-of-year predictions."""
    ms = months(START[name], END)
    if name == "VIIRS":
        return ms, np.load(WORK / f"cubes/dev_VJ1_pred_{sw}.npy", mmap_mode="r")
    p = WORK / f"cubes/dev_{name}.npy"
    if not p.exists():
        def one(m):
            with rio.open(DATA / f"{'DEA' if name == 'DEA' else 'fusion'}_500m/{m}.tif") as d:
                a, f = d.read([1, 2])[:, cells.r, cells.c]
            return np.where(f >= .7, a, np.nan).astype("float32")
        with ThreadPoolExecutor(24) as ex:
            np.save(p, np.stack(list(ex.map(one, ms))))
    return ms, np.load(p, mmap_mode="r")


def run(name):
    t = time.monotonic()
    cells, V = Cells(), read(THRESH)["values"]
    c6, c61 = dev_v310(cells)
    ref = reference(np.asarray(c6), np.asarray(c61), END)
    u = Units(cells, cells.fit)      # fit geography throughout: candidate months before 2022 exist only there
    ref_u = u.mean(ref, cells.w)
    clim = np.stack([np.nanmean(ref_u[m:180:12], axis=0) for m in range(12)])
    allm = months("2001-01", END)
    recs, unit, pars = [], [], {}
    for sw in ("S1", "S2", "S3"):
        ms, x = candidate(cells, name, sw)
        x = np.asarray(x)
        off = allm.index(ms[0])
        par = fit_correction(x, ref[off:off + len(ms)], ms, FIT_END[sw], cells, cells.fit)
        pars[sw] = par
        k = ms.index(SWITCH[sw])
        for method in METHODS:
            with ThreadPoolExecutor(16) as ex:
                z = np.stack(list(ex.map(lambda i: apply(x[i], ms[i], par, method, cells), range(k, len(ms)))))
            y = np.where(np.isfinite(z), ref[off + k:off + len(ms)], np.nan)
            z = np.where(np.isfinite(y), z, np.nan)
            lim = V["trend"]["slope_points_per_year"][f"{sw}_{END}"]["limit"]
            o, _, _ = evaluate(ref_u, u.mean(z, cells.w), u.mean(y, cells.w), u, sw, END, V["T"], lim, clim)
            recs.append(dict(candidate=name, switch=sw, method=method, end=END, **summary(o, u)))
            for j in range(u.n):
                unit.append(dict(candidate=name, switch=sw, method=method, basin=u.names[j], landuse=LU[int(u.lu[j])], km2=u.area[j], **{q: (v[j] if v.dtype != bool else int(v[j])) for q, v in o.items()}))
            log(name, sw, method, {q: round(recs[-1][q], 3) for q in ("pass_area", "mean_jump", "mean_abs_jump", "spurious_area", "reversal_area")}, round(time.monotonic() - t))
    pickle.dump(pars, open(WORK / f"splice_par_{name}.pkl", "wb"))
    table(f"parts/s4_dev_{name}", recs)
    table(f"parts/s4_dev_units_{name}", unit)
    table(f"parts/s4_par_{name}", [dict(candidate=name, switch=s, landuse=LU[l], season=SEASON_NAMES[q], n=p["n"], months=p["months"], r=p["r"], slope=p["slope"], intercept=p["intercept"]) for s, d in pars.items() for (l, q), p in d.items()])


def choose():
    V = read(THRESH)["values"]
    recs = [r for n in CANDS for r in rows(TAB / f"parts/s4_dev_{n}.csv")]
    table("s4_splice_dev", recs)
    table("s4_splice_dev_units", [r for n in CANDS for r in rows(TAB / f"parts/s4_dev_units_{n}.csv")])
    table("s4_splice_parameters", [r for n in CANDS for r in rows(TAB / f"parts/s4_par_{n}.csv")])
    out = {}
    for n in CANDS:
        use = {}
        for m in METHODS:
            q = [r for r in recs if r["candidate"] == n and r["method"] == m]
            fine = [float(r["spurious_area"]) <= V["trend"]["spurious_area_limit"] and float(r["reversal_area"]) == 0 and float(r["pass_area"]) >= .9 for r in q]
            use[m] = dict(usable=all(fine), switches_met=sum(fine), min_pass_area=min(float(r["pass_area"]) for r in q), max_spurious_area=max(float(r["spurious_area"]) for r in q))
        good = [m for m in METHODS if use[m]["usable"]]
        out[n] = dict(methods=use, chosen=good[0] if good else None, least_bad=max(METHODS, key=lambda m: use[m]["min_pass_area"]))
    save(SPLICE, dict(run=RUN, utc=now(), rule="usable = in every one of S1-S3: spurious area <= limit, no reversal, and >= 90 % of unit area passes jump, spurious trend and (S1) recovery; simplest usable method wins",
                      thresholds_sha256=sha(THRESH), evaluation_end=END, held_out_basins_used=False, candidates=out,
                      if_none="no method is recommended; the least bad method is carried only to report what a correction can and cannot do"))
    for n in CANDS:
        log(n, out[n])


if __name__ == "__main__":
    (TAB / "parts").mkdir(parents=True, exist_ok=True)
    run(sys.argv[2]) if sys.argv[1] == "run" else choose()
