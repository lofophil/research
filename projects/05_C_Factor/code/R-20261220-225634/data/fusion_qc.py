"""CSIRO fusion product: encoding and missing-data QC only, all 131 months.

The national files carry no licence statement, so no cover value is summarised or exported here.
Writes per-month counts and the valid-pixel share of each V310 cell.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
from rasterio.windows import Window
from concurrent.futures import ProcessPoolExecutor
DEST = OUT / "fusion_valid"


@njit(nogil=True)
def count(a, nr, nc, elig, r0, c0, agg):
    over = 0
    for y in range(a.shape[0]):
        for x in range(a.shape[1]):
            r, c = locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= elig.shape[0] or c >= elig.shape[1] or elig[r, c] == 0:
                continue
            agg[r - r0, c - c0, 0] += 1
            if a[y, x] <= 100:
                agg[r - r0, c - c0, 1] += 1
            elif a[y, x] != 255:
                over += 1
    return over


def job(p):
    low_priority()
    p = Path(p)
    month = p.name[9:16].replace("_", "-")
    dest, meta = DEST / f"{month}.tif", DEST / f"{month}.json"
    if dest.exists() and meta.exists():
        return read(meta)
    elig = eligible(1)
    total = np.zeros((V_H, V_W, 2), "int64")
    with rio.open(p) as d:
        assert d.crs.to_epsg() == 3577 and d.res == (30, 30) and d.nodata == 255 and d.dtypes == ("uint8",) and d.scales == (1.0,)
        c0, r0 = d.transform.c / 30, -d.transform.f / 30
        assert c0 == int(c0) and r0 == int(r0)
        c0, r0, shape = int(c0), int(r0), d.shape
        compression = str(d.compression)

    def block(b):
        x, y = b
        nr, nc = nodes(c0 + x, r0 + y)
        s = span(nr, nc)
        if s[0] >= s[1] or s[2] >= s[3] or not elig[s[0]:s[1], s[2]:s[3]].any():
            return None
        with rio.open(p) as d:
            a = d.read(1, window=Window(x, y, min(B, shape[1] - x), min(B, shape[0] - y)))
        agg = np.zeros((s[1] - s[0], s[3] - s[2], 2), "int64")
        return s, agg, count(a, nr, nc, elig, s[0], s[2], agg)
    over = 0
    with ThreadPoolExecutor(4) as pool:
        for r in pool.map(block, [(x, y) for y in range(0, shape[0], B) for x in range(0, shape[1], B)]):
            if r:
                s, agg, k = r
                total[s[0]:s[1], s[2]:s[3]] += agg
                over += k
    n = total[..., 0]
    pct = np.full((V_H, V_W), 255, "uint8")
    share = np.divide(total[..., 1], n, where=n > 0, out=np.zeros(n.shape))
    pct[n > 0] = np.floor(100 * share[n > 0] + 1e-9)
    tmp = dest.with_suffix(".tmp")
    with rio.open(tmp, "w", driver="GTiff", width=V_W, height=V_H, count=1, dtype="uint8", nodata=255, crs=V_CRS, transform=V_TR,
                  compress="deflate", tiled=True) as d:
        d.write(pct, 1)
        d.set_band_description(1, "valid 30 m pixels per V310 cell, percent, rounded down")
    os.replace(tmp, dest)
    f = share[n > 0]
    res = dict(month=month, eligible_cells=int(elig.sum()), cells_inside_file=int((n > 0).sum()), pixels=int(n.sum()), valid=int(total[..., 1].sum()),
               outside_0_100=over, cells_ge50=int((f >= 0.5).sum()), cells_ge70=int((f >= 0.7).sum()), cells_ge90=int((f >= 0.9).sum()), compression=compression)
    save(meta, res)
    return res


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    t = time.monotonic()
    files = sorted(r["path"] for r in rows(OUT / "sizes.csv") if r["source"] == "CSIRO_TC")
    assert len(files) == 131
    result = []
    with ProcessPoolExecutor(max_workers=10) as ex:
        for r in ex.map(job, files):
            result.append(r)
            if len(result) % 20 == 0:
                print(r["month"], round(time.monotonic() - t), "s", flush=True)
    table(OUT / "fusion_months.csv", result)
    s = [r["cells_ge70"] / r["eligible_cells"] for r in result]
    print("months", len(result), "share of cells >=70% valid: median", round(float(np.median(s)), 4), "min", round(min(s), 4),
          result[int(np.argmin(s))]["month"], "outside codes", sum(r["outside_0_100"] for r in result), "seconds", round(time.monotonic() - t))
