"""Write a small simulated data set in the same raster layout as the real inputs. SIMULATED - not observations.

60 x 72 V310 cells (about 1000 km2), 12 basins, five land-use classes, 2001-01 to 2026-11, with a drought in 2018-2019 and
recovery in 2020-2021. The errors put in are written to truth.json, so the pilot can check what the pipeline recovers.
Usage: python -I simulate.py <folder>
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from concurrent.futures import ProcessPoolExecutor
from core import *
from fine import nodes, assign
from composite import dea_month

H, W = 60, 72
TR = Affine(.004697, 0, 147.0, 0, -.004697, -32.0)
CRS = "EPSG:4326"
HELD = ["Manning", "Shoalhaven", "Gwydir", "Lachlan", "Paroo"]
OPEN = ["Sim_A", "Sim_B", "Sim_C", "Sim_D", "Sim_E", "Sim_F", "Sim_G"]
ALL = months("2001-01", "2026-11")
TRUTH = dict(sd_date=8.0, sd_sub=12.0, version_bias=0.6, version_bias_crop=1.0, seed_formula="Yang", seed_algorithm="mean_monthly_C",
             DEA=dict(base=-3.0, crop=-3.0, summer=-2.0, low_cover=-4.0), fusion=dict(base=0.5, crop=0.3, summer=-0.3, low_cover=0.0))
SEED = 7


def write(p, a, tr=TR, crs=CRS, **kw):
    a = a if a.ndim == 3 else a[None]
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with rio.open(p, "w", driver="GTiff", height=a.shape[1], width=a.shape[2], count=a.shape[0], dtype=a.dtype, transform=tr, crs=crs, compress="deflate", zlevel=1, **kw) as d:
        d.write(a)


def world():
    """Cover truth (months x 60 x 72), basin, land use."""
    rng = np.random.default_rng(SEED)
    r, c = np.mgrid[:H, :W]
    basin = (r // 20) * 4 + c // 18 + 1
    names = [None] * 12
    for i, n in zip((0, 3, 5, 8, 10), HELD):
        names[i] = n
    rest = iter(OPEN)
    names = [n or next(rest) for n in names]
    lu = np.empty((H, W), int)
    for b in range(12):
        pick = [1 + (b + k) % 5 for k in range(3)]
        for k in range(3):
            lu[(basin == b + 1) & ((c % 18) // 6 == k)] = pick[k]
    lu[rng.random((H, W)) < .04] = 6
    base = np.array([0, 90, 68, 76, 60, 72, 70.])[lu]
    amp = np.array([0, 2, 7, 9, 16, 8, 8.])[lu]
    dry = np.array([0, 5, 22, 20, 24, 10, 18.])[lu]
    t = np.arange(len(ALL))
    mon = month_of(ALL)
    year = 2001 + t / 12
    d = np.interp(year, [2001, 2002, 2003, 2005, 2010, 2011, 2017, 2018, 2019.7, 2020.15, 2021, 2027], [.3, .9, .5, .5, 0, 0, .1, .6, 1, 1, 0, .15])
    g = base - dry * d[:, None, None] + amp * np.cos(2 * np.pi * (mon - 8) / 12)[:, None, None]
    e = np.zeros((len(ALL), 12))
    for k in range(1, len(ALL)):
        e[k] = .6 * e[k - 1] + rng.normal(0, 2.0, 12)
    g += e[:, basin - 1] + rng.normal(0, 4, (H, W)) + rng.normal(0, 1., (len(ALL), H, W))
    return np.clip(g, 3, 99).astype("float32"), basin, lu, names, dict(zip(ALL, d))


def bias(name, g, lu, mon):
    q = TRUTH[name]
    return q["base"] + q["crop"] * (lu == 4) + q["summer"] * (mon in (12, 1, 2)) + q["low_cover"] * np.clip((50 - g) / 30, 0, 1)


def lattice():
    x, y = map(np.asarray, project(CRS, "EPSG:3577", [TR.c, TR.c + W * TR.a] * 2, [TR.f, TR.f, TR.f + H * TR.e, TR.f + H * TR.e]))
    c0, c1, r0, r1 = math.floor(x.min() / 30) - 2, math.ceil(x.max() / 30) + 2, math.floor(-y.max() / 30) - 2, math.ceil(-y.min() / 30) + 2
    return Affine(30, 0, c0 * 30, 0, -30, -r0 * 30), r1 - r0, c1 - c0


class Grid:
    shape, tr, crs = (H, W), TR, CRS


def pixel_cells():
    tr, h, w = lattice()
    idx = np.empty((h, w), "int32")
    nr, nc = nodes(tr, "EPSG:3577", Grid, 0, 0, h, w)
    assign(nr, nc, h, w, np.arange(H * W, dtype="int32").reshape(H, W), idx)
    return tr, idx


def fine_month(a):
    """30 m rasters: mixed-cover pattern inside each cell plus independent error per date; DEA is a medoid of 1-5 dates."""
    root, m, g, lu = a
    k = ALL.index(m)
    rng = np.random.default_rng([SEED, k])
    tr, idx = pixel_cells()
    ok = idx >= 0
    pat = np.random.default_rng(SEED).normal(0, 1, idx.shape)
    # Mixed-size patches: 30 m detail plus 240 m patches, unit variance overall.
    big = np.random.default_rng(SEED + 1).normal(0, 1, (idx.shape[0] // 8 + 1, idx.shape[1] // 8 + 1)).repeat(8, 0).repeat(8, 1)[:idx.shape[0], :idx.shape[1]]
    pat = np.sqrt(.5) * pat + np.sqrt(.5) * big
    truth = np.where(ok, g.ravel()[idx], np.nan)
    sub = np.clip(truth + TRUTH["sd_sub"] * np.minimum(truth, 100 - truth) / 50 * pat, 0, 100)
    ref, mon = {}, int(m[5:])
    store = lambda v: np.where(np.isfinite(v), np.rint(np.clip(v, 0, 100)), 255).astype("uint8")
    for name, dates in (("DEA", 5), ("fusion", 1)):
        t = sub + np.where(ok, bias(name, g, lu, mon).ravel()[idx], 0)
        if name == "DEA":
            n = 1 + rng.integers(0, dates, (idx.shape[0] // 40 + 1, idx.shape[1] // 40 + 1)).repeat(40, 0).repeat(40, 1)[:idx.shape[0], :idx.shape[1]]
            s = np.stack([np.where(n > i, np.clip(t + rng.normal(0, TRUTH["sd_date"], t.shape), 0, 100), np.nan) for i in range(dates)])
            v = np.full(idx.shape, np.nan)
            v[ok] = dea_month(s[:, ok], np.arange(dates), 0)[0]
            if m in PAIRS:
                write(f"{root}/noise_pairs/{m}.tif", np.stack([store(s[0]), store(s[1])]), tr, "EPSG:3577", nodata=255)
        else:
            v = t + rng.normal(0, TRUTH["sd_date"] / 2, t.shape)
        cloud = rng.random((idx.shape[0] // 60 + 1, idx.shape[1] // 60 + 1)).repeat(60, 0).repeat(60, 1)[:idx.shape[0], :idx.shape[1]] < .02
        v = np.where(cloud | ~ok, np.nan, v)
        write(f"{root}/{name}_30m/{m}.tif", np.stack([store(v), n.astype("uint8")]) if name == "DEA" else store(v), tr, "EPSG:3577", nodata=255, tiled=True)
        ref[name] = 1
    # 30 m truth reduced to cells: aggregated C of error-free cover, to test the resolution effect
    s = np.bincount(idx[ok], yang(sub[ok]), H * W) / np.bincount(idx[ok], minlength=H * W)
    return m, s.astype("float32"), (np.bincount(idx[ok], sub[ok], H * W) / np.bincount(idx[ok], minlength=H * W)).astype("float32")


PAIRS = [f"{y}-{m:02d}" for y in (2017, 2020) for m in (1, 4, 7, 10)]


def viirs(g, rng, noise):
    """Red, NIR, 1.6 um (and 2.2 um) reflectance from cover with a curved response and cell noise."""
    f = g / 100
    green = np.clip(f - .25, 0, 1) * .8
    b = [.30 - .22 * f - .03 * green, .30 + .10 * green + .05 * f ** 2, .42 - .20 * f - .05 * green, .34 - .22 * f - .02 * green]
    return [x * (1 + rng.normal(0, noise, g.shape)) for x in b]


def main(root):
    root = Path(root)
    rng = np.random.default_rng(SEED + 5)
    g, basin, lu, names, _ = world()
    held = np.isin(basin, [i + 1 for i, n in enumerate(names) if n in HELD])
    near = np.zeros_like(held)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            near |= np.roll(held, (dr, dc), (0, 1))
    one = np.ones((H, W), bool)
    write(root / "spatial/split.tif", np.stack([one, held, ~held, one, ~near, ~held]).astype("uint8"))
    write(root / "spatial/landuse.tif", lu.astype("uint8"))
    write(root / "spatial/basin_id.tif", basin.astype("int16"))
    lat = TR.f + (np.arange(H) + .5) * TR.e
    write(root / "spatial/area_m2.tif", np.repeat(((111195 * .004697) ** 2 * np.cos(np.radians(lat)))[:, None], W, 1).astype("float32"))
    table(root / "spatial/basins.csv", [dict(id=i + 1, BNAME=n) for i, n in enumerate(names)])

    # V310: truth plus noise; C6.1 differs by a land-use dependent offset
    v6 = np.clip(g + rng.normal(0, 1.5, g.shape), 0, 100)
    ver = TRUTH["version_bias"] + TRUTH["version_bias_crop"] * (lu == 4)
    v61 = np.clip(v6 + ver + rng.normal(0, .8, g.shape), 0, 100)
    gap = lambda a, p: np.where(rng.random(a.shape) < p, 255, np.rint(a)).astype("uint8")
    for i, m in enumerate(ALL):
        if m <= "2023-01":
            write(root / f"V310/C6/{m}.tif", gap(v6[i], .01), nodata=255)
        if m >= "2022-01":
            write(root / f"V310/C61/{m}.tif", gap(v61[i], .01), nodata=255)
        for p, a, z, n in (("VJ1", "2018-01", "2026-11", .02), ("VJ2", "2023-02", "2026-11", .021), ("MA4", "2018-01", "2023-12", .02)):
            if a <= m <= z:
                r = viirs(g[i], rng, n)
                q = [np.rint(x * 1e4).astype("int16") for x in (r if p == "MA4" else r[:3])]
                miss = rng.random((H, W)) < .01
                q = np.stack(q + [np.full((H, W), 15, "int16"), np.full((H, W), 4, "int16")])
                q[:, miss] = -32768
                write(root / f"{p}/{m}.tif", q, nodata=-32768)
    # SEED annual C on a grid shifted by a third of a cell but built from the V310 cell values
    fill = np.where(np.isnan(v6), 50, np.rint(v6))
    for y in range(2001, 2024):
        k = [ALL.index(f"{y}-{m:02d}") for m in range(1, 13)]
        src = fill if y < 2022 else np.rint(v61)
        c = yang(src[k]).mean(0) * np.exp(rng.normal(0, .01, (H, W)))
        write(root / f"SEED_C/{y}.tif", c.astype("float32"), nodata=-9999.)
    for i, m in enumerate(ALL):          # monthly C, used once as a check after the opening
        if "2024-01" <= m <= "2026-10":
            write(root / f"SEED_C_month/{m}.tif", yang(np.rint(v61[i])).astype("float32"), nodata=-9999.)
    # R (MJ mm / ha h per month), K-LS on a 0.001 degree grid
    mon = np.arange(1, 13)
    rc = (60 + 50 * np.cos(2 * np.pi * (mon - 1) / 12))[:, None, None] * np.linspace(.6, 1.6, W)[None, None, :] * np.ones((12, H, W))
    write(root / "R_clim.tif", rc.astype("float32"), nodata=-9999.)
    for i, m in enumerate(ALL):
        write(root / f"R/{m}.tif", (rc[int(m[5:]) - 1] * rng.gamma(4, .25)).astype("float32"), nodata=-9999.)
    n, w = int(H * 4.697), int(W * 4.697)
    kls = np.stack([np.full((n, w), .035), np.exp(rng.normal(-.6, .9, (n, w)))]).astype("float32")
    write(root / "KLS.tif", kls, Affine(.001, 0, TR.c, 0, -.001, TR.f), nodata=-9999.)
    # Field plots: 60 sites outside held-out basins, 2 visits
    r, c = np.nonzero(~held)
    k = rng.choice(r.size, 60, replace=False)
    recs = []
    for s, j in enumerate(k):
        for v in rng.integers(0, ALL.index("2021-12"), 2):
            recs.append(dict(site=f"P{s:03d}", month=ALL[v], row=int(r[j]), col=int(c[j]), total_cover=float(np.clip(g[v, r[j], c[j]] + rng.normal(1., 9), 0, 100))))
    table(root / "plots.csv", recs)

    ms = months("2016-01", "2026-11")
    with ProcessPoolExecutor(44) as ex:
        res = list(ex.map(fine_month, [(str(root), m, g[ALL.index(m)], lu) for m in ms], chunksize=2))
    np.savez(root / "truth.npz", cover=g, months=np.array(ALL), C30=np.stack([r[1] for r in res]), cover30=np.stack([r[2] for r in res]), fine_months=np.array(ms))
    save(root / "truth.json", dict(note="SIMULATED DATA", **TRUTH, pairs=PAIRS, held_out=HELD))
    log("simulated data written to", root)


if __name__ == "__main__":
    main(sys.argv[1])
