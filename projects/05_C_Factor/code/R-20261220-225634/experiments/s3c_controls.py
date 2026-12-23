"""Auxiliary controls (protocol section 2: comparison only, never part of a decision). Development months and cells only.

    python -I s3c_controls.py
1. NDVI alone (I1, I2) as a linear predictor of V310 total cover, same sample and same selection months as the main model.
2. S-NPP VNP43IA4: the NOAA-20 model applied to it without retraining, against NOAA-20 and against V310.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from s6_full import tile_job, SINU
from s3_viirs import *
from concurrent.futures import ProcessPoolExecutor
from rasterio.warp import transform as project


def score(p, g, w):
    ok = np.isfinite(p) & np.isfinite(g) & (w > 0)
    d, k = (p[ok] - g[ok]).astype("float64"), w[ok]
    return np.array([k.sum(), (k * d).sum(), (k * d * d).sum(), ok.sum()])


def ndvi(x):
    r, n = np.clip(x[0], 1e-4, 1), np.clip(x[1], 1e-4, 1)
    return (n - r) / (n + r)


def main():
    t = time.monotonic()
    cells = Cells()
    ref, tgt = np.load(CUBE, mmap_mode="r"), target(cells)
    kind, model = pickle.load(open(MODEL / f"main_{read(CHOICE)['choice']}.pkl", "rb"))
    w = np.where(cells.sel, cells.w, 0)
    X, y, _, _ = fit_sample(cells, np.asarray(ref[:48, :3]), tgt, "2021-12", SEEDS[0])
    b, a = np.polyfit(ndvi(X.T), y, 1)
    recs = [r for p in sorted((DATA / "viirs_qc").glob("VNP43IA4_*.csv")) for r in rows(p)]
    sx, sy = (np.asarray(q) for q in project(cells.crs, SINU, cells.lon, cells.lat))
    xy, jobs = dict(), dict()
    for r in recs:
        if r["tile"] not in xy:
            col = np.floor((sx - float(r["x"])) / float(r["step"])).astype(int)
            row = np.floor((float(r["y"]) - sy) / float(r["step"])).astype(int)
            n = int(r["n"])
            k = np.flatnonzero((col >= 0) & (row >= 0) & (col < n) & (row < n) & cells.sel)
            xy[r["tile"]] = dict(idx=k, r=row[k], c=col[k])
        if r["date"][:7] in VM[48:]:
            jobs.setdefault((r["date"][:7], r["tile"]), []).append(r)
    todo = [("VNP43IA4", m, tl, r, {tl: xy[tl]}) for (m, tl), r in sorted(jobs.items()) if xy[tl]["idx"].size]
    npp = np.full((24, 3, cells.n), -32768, "int16")
    with ProcessPoolExecutor(24) as ex:
        for m, idx, q in ex.map(tile_job, todo):
            npp[VM.index(m) - 48][:, idx] = q[:3]
    names = ["model NOAA-20 vs V310", "NDVI only vs V310", "model S-NPP vs V310", "model S-NPP vs model NOAA-20"]
    S = np.zeros((4, 4))
    for i in range(24):
        g = tgt[48 + i].astype("float32")
        g[g == 255] = np.nan
        r = np.asarray(ref[48 + i, :3])
        ok = (r > -32768).all(axis=0)
        x = np.full(cells.n, np.nan, "float32")
        x[ok] = np.clip(a + b * ndvi(r[:2, ok] * 1e-4), 0, 100)
        p20, pnpp = predict(model, kind, r), predict(model, kind, npp[i])
        S += np.stack([score(p20, g, w), score(x, g, w), score(pnpp, g, w), score(pnpp, p20, w)])
    out = [dict(comparison=k, period="2022-01 to 2023-12", geography="non-held-out basins", bias=s[1] / s[0], rmsd=np.sqrt(s[2] / s[0]), n_cell_months=int(s[3]),
                valid_share=s[3] / (24 * cells.sel.sum()), use="auxiliary comparison only") for k, s in zip(names, S)]
    table("s3_controls", out)
    for r in out:
        log(r)
    log("NDVI relation: cover =", a, "+", b, "x NDVI", round(time.monotonic() - t))


if __name__ == "__main__":
    main()
