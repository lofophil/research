"""Stage pre-2024 V310 total cover (both versions) and the 2001-2015 monthly climatology.

Codes: 0-100 kept; 101-110 set to 100 (counted): the bare-soil band is ~0 there, so these are full-cover pixels
whose fractions sum to slightly more than 100; 111-254 set to missing (counted); 255 missing.
Component files: band 1 = bare soil, band 2 = green (PV), band 3 = non-green (NPV); Tot = band 2 + band 3.
Held-out basins, water, urban and mining cells are set to missing.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
DEST = OUT / "V310_development"
CLIP = 110


def write(path, data, names, nodata):
    tmp = path.with_suffix(".tmp")
    with rio.open(tmp, "w", driver="GTiff", width=V_W, height=V_H, count=len(names), dtype=data.dtype, nodata=nodata, crs=V_CRS,
                  transform=V_TR, compress="deflate", predictor=3 if data.dtype == "float32" else 2, tiled=True, blockxsize=512, blockysize=512) as d:
        d.write(data)
        d.descriptions = names
    os.replace(tmp, path)


def calendar_month(mm):
    ok, fit = eligible(6) > 0, eligible(5) > 0
    s, n, res = np.zeros(ok.shape, "uint32"), np.zeros(ok.shape, "uint8"), []
    for r in rows(OUT / "months.csv"):
        m = r["month"]
        if m[5:] != mm or m >= "2024":
            continue
        for v in ("C6", "C61"):
            if not r[v]:
                continue
            with rio.open(r[v]) as d:
                assert d.crs == V_CRS and d.transform == V_TR and d.shape == ok.shape and d.nodata == 255
                a = d.read(1)
            with rio.open(r[v].replace(".Tot.tif", ".tif")) as d:
                c = d.read().astype("int16")
            g = ok & (a != 255) & (c != 255).all(axis=0)
            mismatch = int((a[g] != c[1][g] + c[2][g]).sum())
            clip, drop = ok & (a > 100) & (a <= CLIP), ok & (a > CLIP) & (a != 255)
            a[clip] = 100
            a[drop | ~ok] = 255
            good = a <= 100
            write(DEST / f"{m}_{v}.tif", a[None], ["total cover percent; apply split band 5 before fitting"], 255)
            if m < "2016":
                s[good] += a[good]
                n[good] += 1
            res.append(dict(month=m, version=v, primary=int(v == r["primary"]), path=(DEST / f"{m}_{v}.tif").as_posix(), eligible=int(ok.sum()),
                            valid=int(good.sum()), fit_geography_valid=int((fit & good).sum()), clipped_101_110=int(clip.sum()),
                            dropped_111_254=int(drop.sum()), tot_not_b2_plus_b3=mismatch))
    mean = np.divide(s, n, where=n > 0, out=np.full(ok.shape, -9999, "float32"), casting="unsafe")
    write(DEST / f"history_{mm}.tif", np.stack([mean, n.astype("float32")]), ["2001-2015 mean cover percent", "years used (0-15)"], -9999)
    return res


if __name__ == "__main__":
    t = time.monotonic()
    with ThreadPoolExecutor(12) as ex:
        res = [r for b in ex.map(calendar_month, [f"{i:02d}" for i in range(1, 13)]) for r in b]
    res.sort(key=lambda r: (r["month"], r["version"]))
    assert len(res) == 289
    table(OUT / "V310_development.csv", res)
    tot = {k: sum(r[k] for r in res) for k in ("eligible", "valid", "clipped_101_110", "dropped_111_254", "tot_not_b2_plus_b3")}
    print(tot, "min monthly valid share", min((round(r["valid"] / r["eligible"], 4), r["month"], r["version"]) for r in res), "seconds", round(time.monotonic() - t, 1))
