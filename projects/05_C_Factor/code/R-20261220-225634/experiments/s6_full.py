"""Build the inputs of the final run (or its rehearsal).

    python -I s6_full.py v310 final                      full V310 cubes and climatology
    python -I s6_full.py viirs final VJ143IA4|VJ243IA4   monthly medoid reflectance for all NSW from the raw HDF5 files
    python -I s6_full.py predict final main|S1|S2|qa0|seed1..4|vj2
    python -I s6_full.py check final                     equality with the data step on development cells
30 m products are built by thirty.py.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from context import *
from s3_viirs import predict, CUBE, MODEL, CHOICE
from concurrent.futures import ProcessPoolExecutor
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"
FIELDS = "HDFEOS/GRIDS/VIIRS_Grid_BRDF/Data Fields"


def medoid(ref, good):
    """ref: dates x 3 x k int16. Same rule as the data step: least summed Euclidean distance, earliest date wins ties."""
    n = ref.shape[0]
    score = np.zeros(good.shape)
    for i in range(n):
        for j in range(i + 1, n):
            d = np.sqrt(((ref[i].astype("float64") - ref[j]) ** 2).sum(axis=0))
            np.add(score[i], d, where=good[j], out=score[i])
            np.add(score[j], d, where=good[i], out=score[j])
    score[~good] = np.inf
    b, some = score.argmin(axis=0), good.any(axis=0)
    out = np.take_along_axis(ref, b[None, None], axis=0)[0]
    return np.where(some, out, np.int16(-32768)).astype("int16")


def tile_job(a):
    product, month, tile, recs, xy = a
    import netCDF4
    p = xy[tile]
    idx, r, c = p["idx"], p["r"], p["c"]
    r0, r1, c0, c1 = r.min(), r.max() + 1, c.min(), c.max() + 1
    ref, qa = [], []
    for q in sorted(recs, key=lambda q: q["date"]):
        with netCDF4.Dataset(q["path"]) as f:
            f.set_auto_maskandscale(False)
            g = f[FIELDS]
            v = np.stack([g[f"Nadir_Reflectance_{b}"][r0:r1, c0:c1][r - r0, c - c0] for b in ("I1", "I2", "I3")])
            k = np.max([g[f"BRDF_Albedo_Band_Mandatory_Quality_{b}"][r0:r1, c0:c1][r - r0, c - c0] for b in ("I1", "I2", "I3")], axis=0)
        k = np.where((v.min(axis=0) < 0) | (v.max(axis=0) > 10000), 255, k)
        ref.append(v)
        qa.append(k)
    ref, qa = np.stack(ref), np.stack(qa)
    return month, idx, np.concatenate([medoid(ref, qa <= 1), medoid(ref, qa <= 0)])


def viirs(ctx, product):
    from rasterio.warp import transform as project
    need_open()
    t = time.monotonic()
    c = ctx.cells
    recs = [r for p in sorted((DATA / "viirs_qc").glob(product + "_*.csv")) for r in rows(p)]
    sx, sy = (np.asarray(v) for v in project(c.crs, SINU, c.lon, c.lat))
    xy = {}
    for r in recs:
        if r["tile"] not in xy:
            step, n = float(r["step"]), int(r["n"])
            col, row = np.floor((sx - float(r["x"])) / step).astype(int), np.floor((float(r["y"]) - sy) / step).astype(int)
            k = np.flatnonzero((col >= 0) & (row >= 0) & (col < n) & (row < n))
            xy[r["tile"]] = dict(idx=k, r=row[k], c=col[k])
    ms = months("2018-01" if product == "VJ143IA4" else "2024-01", "2026-11")
    jobs = {}
    for r in recs:
        if r["date"][:7] in ms:
            jobs.setdefault((r["date"][:7], r["tile"]), []).append(r)
    dest = WORK / f"cubes/full_{product}.npy"
    out = np.lib.format.open_memmap(str(dest) + ".tmp.npy", "w+", "int16", (len(ms), 6, c.n))
    out[:] = -32768
    with ProcessPoolExecutor(16) as ex:
        for m, idx, v in ex.map(tile_job, [(product, m, tl, r, {tl: xy[tl]}) for (m, tl), r in sorted(jobs.items()) if xy[tl]["idx"].size]):
            out[ms.index(m)][:, idx] = v
    out.flush()
    del out
    os.replace(str(dest) + ".tmp.npy", dest)
    log(product, len(jobs), "tile-months", round(time.monotonic() - t))


def predictions(ctx, which):
    t = time.monotonic()
    kind = read(CHOICE)["choice"]
    if which in ("S1", "S2"):
        kind, m = pickle.load(open(MODEL / f"{which}.pkl", "rb"))
    elif which.startswith("seed"):
        m = pickle.load(open(MODEL / f"{which}_{kind}.pkl", "rb"))[1]
    else:
        m = pickle.load(open(MODEL / f"main_{kind}.pkl", "rb"))[1]
    band = slice(3, 6) if which in ("qa0", "vj2") and (which == "qa0" or not ctx.final) else slice(0, 3)
    src = np.load(CUBE if not ctx.final else WORK / f"cubes/full_{'VJ243IA4' if which == 'vj2' else 'VJ143IA4'}.npy", mmap_mode="r")
    have = months("2024-01" if ctx.final and which == "vj2" else "2018-01", ctx.end)
    ms = months("2018-01", ctx.end) if which in ("main", "S1", "S2") else ctx.test
    out = np.lib.format.open_memmap(ctx.out / f"viirs_{which}.npy", "w+", "float32", (len(ms), ctx.cells.n))
    out[:] = np.nan
    for i, q in enumerate(ms):
        if which in ("S1", "S2") and q < SWITCH[which]:
            continue
        out[i] = predict(m, kind, np.asarray(src[have.index(q)][band]))
    out.flush()
    log("predict", which, len(ms), round(time.monotonic() - t))


def check(ctx):
    """Development cells of the full cubes must equal the data-step files."""
    from thirty import check as c30
    res = []
    a, b = np.load(WORK / "cubes/full_VJ143IA4.npy", mmap_mode="r"), np.load(CUBE, mmap_mode="r")
    diff = both = 0
    for i in range(0, 72, 5):
        x, y = np.asarray(a[i]), np.asarray(b[i])
        ok = (y > -32768)
        both += int(ok.sum())
        diff += int((x[ok] != y[ok]).sum())
    res.append(dict(product="VJ143IA4", values=both, different=diff))
    d6, d61 = dev_v310(ctx.cells)
    k = ctx.cells.sel
    res.append(dict(product="V310", values=int(k.sum()) * 60, different=int(sum((ctx.c6[i][k] != d6[i][k]).sum() for i in range(0, 265, 6)) + sum((ctx.c61[i][k] != d61[i][k]).sum() for i in range(0, 24, 2)))))
    with ThreadPoolExecutor(8) as ex:
        res += list(ex.map(lambda q: c30(*q), [(p, m) for p in ("dea", "fusion") for m in ("2016-09", "2018-03", "2019-11", "2021-12", "2022-10", "2023-06")]))
    save(RES / "checks/full_equals_data_step.json", res)
    for r in res:
        log(r)
    exact = [r for r in res if r["product"] != "fusion"]
    near = [r for r in res if r["product"] == "fusion"]
    assert all(r.get("different", 0) == 0 and r.get("max_abs_difference", 0) < 1e-3 for r in exact)
    assert all(r["max_pixel_count_difference"] <= 3 and r["cells_different_share"] < .01 and r["mean_abs_difference"] < 1e-3 and r["max_abs_difference_usable_cells"] < 1 for r in near)


if __name__ == "__main__":
    ctx = Ctx(sys.argv[2])
    {"v310": lambda: log("V310", ctx.c6.shape, ctx.c61.shape, "clim", ctx.clim().shape), "viirs": lambda: viirs(ctx, sys.argv[3]),
     "predict": lambda: predictions(ctx, sys.argv[3]), "check": lambda: check(ctx)}[sys.argv[1]]()
