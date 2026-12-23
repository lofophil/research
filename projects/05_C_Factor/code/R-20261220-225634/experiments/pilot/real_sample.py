"""Read a small real window (fit period, no held-out basin) through the same functions, to test formats and speed.

2019-07, about 74 x 74 km near Narromine / Gilgandra. Checks encodings, registration (correlation must peak at zero shift) and timing.
The differences between products in this one window are not a result of the study.
    python -I real_sample.py <report folder>
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import *
import re, struct, time, zipfile
from concurrent.futures import ThreadPoolExecutor
import shapely, netCDF4
from rasterio.warp import reproject, Resampling
from rasterio.windows import Window
import composite, fine

RAW = Path("01_Raw_Data")
MONTH, LON, LAT, SIZE = "2019-07", 148.30, -31.95, 2448
HELD = ["MANNING", "SHOALHAVEN", "GWYDIR", "LACHLAN", "PAROO"]
OUT = Path(sys.argv[1])
rep = dict(note="format and speed test only", month=MONTH)
assert MONTH < "2022", "fit period only"


def basins():
    """Polygons and attributes of the GA basin shapefile, read without GDAL vector drivers."""
    z = zipfile.ZipFile(RAW / "GA/42343_shp.zip")
    n = [x for x in z.namelist() if x.lower().endswith(".shp")]
    for name in n:
        shp, dbf = z.read(name), z.read(re.sub("shp$", "dbf", name, flags=re.I))
        nrec, hl, rl = struct.unpack("<IHH", dbf[4:12])
        fields, p, off = [], 32, 1
        while dbf[p] != 13:
            nm = dbf[p:p + 11].split(b"\0")[0].decode()
            fields.append((nm, off, dbf[p + 16]))
            off += dbf[p + 16]
            p += 32
        pos, i = 100, 0
        while pos < len(shp):
            ln = struct.unpack(">2i", shp[pos:pos + 8])[1] * 2
            b = shp[pos + 8:pos + 8 + ln]
            if struct.unpack("<i", b[:4])[0] in (5, 15):
                np_, nt = struct.unpack("<2i", b[36:44])
                parts = list(struct.unpack(f"<{np_}i", b[44:44 + 4 * np_])) + [nt]
                xy = np.frombuffer(b, "<f8", 2 * nt, 44 + 4 * np_).reshape(-1, 2)
                g = None
                for k in range(np_):       # even-odd rule handles holes
                    r = shapely.make_valid(shapely.Polygon(xy[parts[k]:parts[k + 1]]))
                    g = r if g is None else shapely.symmetric_difference(g, r)
                rec = dbf[hl + i * rl:hl + (i + 1) * rl]
                yield {f: rec[o:o + w].decode("latin1").strip() for f, o, w in fields}, g
            i += 1
            pos += 8 + ln


v = RAW / f"V310/C6/FC.v310.MCD43A4.A{MONTH.replace('-', '.')}.aust.006.Tot.tif"
fu = RAW / f"CSIRO_TC/LS_S2_FC_{MONTH.replace('-', '_')}_AUST_TC.tif"
with rio.open(fu) as d:
    X, Y = (q[0] for q in project("EPSG:4326", d.crs, [LON], [LAT]))
    c0, r0 = (int((X - d.transform.c) / 30) - SIZE // 2) // 24 * 24, (int((d.transform.f - Y) / 30) - SIZE // 2) // 24 * 24
    tr, crs = d.transform * Affine.translation(c0, r0), d.crs
    t = time.perf_counter()
    raw = d.read(1, window=Window(c0, r0, SIZE, SIZE))
    rep["fusion_read_s"] = time.perf_counter() - t
k = np.array([0, SIZE, SIZE, 0]) * 30.
lon, lat = map(np.asarray, project(crs, "EPSG:4326", tr.c + k, tr.f - np.array([0, 0, SIZE, SIZE]) * 30.))
box = shapely.Polygon(np.c_[lon, lat]).buffer(.06)      # about 5.5 km
hit, near = [], []
for a, g in basins():
    if g.intersects(box):
        nm = " ".join(str(x) for x in a.values()).upper()
        hit.append(next((x for k_, x in a.items() if k_.upper() == "BNAME"), nm[:60]))
        near += [h for h in HELD if h in nm]
rep.update(window_lonlat=[lon.min(), lat.min(), lon.max(), lat.max()], basins_touched=sorted(set(hit)), held_out_touched=near)
assert hit and not near, "the window must lie in known, non-held-out basins"

with rio.open(v) as d:
    class G:
        tr, crs, shape = d.transform, d.crs, d.shape
    rv = d.read(1)
V = percent(rv, dict(clip_max=110))
idx = np.empty((SIZE, SIZE), "int32")
full = np.arange(rv.size, dtype="int32").reshape(rv.shape)
fine.assign(*fine.nodes(tr, crs, G, 0, 0, SIZE, SIZE), SIZE, SIZE, full, idx)
inside = np.bincount(idx.ravel(), minlength=rv.size)
keep = inside > .98 * np.median(inside[inside > 0])          # whole V310 cells only
rep["pixels_per_cell"] = [int(inside[keep].min()), int(np.median(inside[keep])), int(inside[keep].max())]
tabs = np.stack([f(np.linspace(0, 100, fine.TAB)) for f in FORMULAS.values()])


def agg(x):
    a = np.zeros((rv.size, 11))
    t = time.perf_counter()
    fine.reduce(x.astype("float64").copy(), idx, tabs, a, np.empty((0, 0)))
    dt = time.perf_counter() - t
    with np.errstate(invalid="ignore", divide="ignore"):
        g = np.where(keep & (a[:, 1] >= .7 * a[:, 0]), a[:, 2] / a[:, 1], np.nan).reshape(rv.shape)
        c = np.where(np.isfinite(g).ravel(), a[:, 4] / a[:, 1], np.nan).reshape(rv.shape)
    return g, c, dt


def regis(g):
    """Correlation with V310 for shifts of -2..2 cells; the peak must be at (0, 0)."""
    o = {}
    for i in range(-2, 3):
        for j in range(-2, 3):
            w = np.roll(V, (i, j), (0, 1))
            ok = np.isfinite(w) & np.isfinite(g)
            o[i, j] = np.corrcoef(w[ok], g[ok])[0, 1]
    b = max(o, key=o.get)
    return dict(cells=int((np.isfinite(V) & np.isfinite(g)).sum()), r_zero_shift=o[0, 0], best_shift=list(b), r_best=o[b], passed=b == (0, 0))


F = percent(raw, {})
rep["fusion_codes"] = {"0-100": float((raw <= 100).mean()), "101-110": float(((raw > 100) & (raw <= 110)).mean()), "111-254": float(((raw > 110) & (raw < 255)).mean()), "255": float((raw == 255).mean())}
agg(F)                                                          # compile first
gf, cf, dt = agg(F)
rep["reduce_s"] = dt
rep["fusion"] = regis(gf)

# DEA: every scene of the month over the window, warped to the 30 m lattice, then the monthly composite
t = time.perf_counter()
bs = sorted((RAW / f"DEA/{MONTH}").glob("*/ga_ls_fc_3_*_final_bs.tif"))


def scene(p):
    w = Path(str(p).replace("_fc_", "_wo_").replace("_bs.tif", "_water.tif"))
    with rio.open(p) as a:
        x, y = project("EPSG:4326", a.crs, lon.tolist(), lat.tolist())
        if min(x) > a.bounds.right or max(x) < a.bounds.left or min(y) > a.bounds.top or max(y) < a.bounds.bottom or not w.exists():
            return None
        with rio.open(w) as b:
            assert a.transform == b.transform and a.shape == b.shape
            m = a.read(1)
            ok = ((b.read(1) & ~np.uint8(16)) == 0) & (m <= 100)
        out = np.full((SIZE, SIZE), 255, "uint8")
        reproject(np.where(ok, 100 - m, 255).astype("uint8"), out, src_transform=a.transform, src_crs=a.crs, dst_transform=tr, dst_crs=crs, src_nodata=255, dst_nodata=255, resampling=Resampling.nearest)
    return re.search(r"\d{4}-\d\d-(\d\d)_final", p.name)[1], p.parent.name, out


with ThreadPoolExecutor(8) as ex:
    sc = [s for s in ex.map(scene, bs) if s and (s[2] != 255).any()]
days = {}
for dd, sat, a in sc:                                        # adjacent rows of one overpass overlap: count them once
    q = days.setdefault((dd, sat), np.full((SIZE, SIZE), 255, "uint8"))
    np.copyto(q, a, where=q == 255)
key = sorted(days)
st = np.stack([percent(days[q], {}) for q in key])
dea, n = np.empty((SIZE, SIZE)), np.empty((SIZE, SIZE), int)
for r in range(0, SIZE, 153):
    dea[r:r + 153], n[r:r + 153] = composite.dea_month(st[:, r:r + 153], [int(q[0]) for q in key], 16)
rep["DEA"] = dict(scenes=len(sc), overpasses=[f"{b} {a}" for a, b in key], seconds=time.perf_counter() - t, usable_dates_share={str(i): float((n == i).mean()) for i in range(n.max() + 1)})
gd, cd, _ = agg(dea)
rep["DEA"].update(regis(gd))
pairs = [(i, j) for i in range(len(key)) for j in range(i) if key[i][0] != key[j][0]]
nv = [fine.pair_noise(st[i], st[j]) for i, j in pairs]
rep["DEA"]["single_date_sd_by_cover_bin"] = np.sqrt(np.nanmean(nv, 0)) if nv else None
rep["DEA"]["mean_medoid_factor"] = float(fine.medoid_factor()[n[n > 0]].mean())

# VIIRS: one tile and month
t = time.perf_counter()
fs = sorted(RAW.glob("VIIRS/VJ143IA4/2019/**/*h30v12*"))
jul = [p for p in fs if 182 <= int(re.search(r"\.A2019(\d{3})\.", p.name)[1]) <= 212]
R_, Q_ = [], []
for p in jul:
    with netCDF4.Dataset(p) as f:
        f.set_auto_maskandscale(False)
        g = f["HDFEOS/GRIDS/VIIRS_Grid_BRDF/Data Fields"]
        R_.append(np.stack([g[f"Nadir_Reflectance_I{b}"][:600, :600] for b in (1, 2, 3)], -1))
        Q_.append(np.max([g[f"BRDF_Albedo_Band_Mandatory_Quality_I{b}"][:600, :600] for b in (1, 2, 3)], 0))
R_, Q_ = np.stack(R_).astype("float64"), np.stack(Q_)
R_[(R_ < 0) | (R_ > 10000)] = np.nan
m, nn = composite.viirs_month(R_.reshape(len(jul), -1, 3), Q_.reshape(len(jul), -1))
rep["VIIRS"] = dict(files=[p.name for p in jul], seconds=time.perf_counter() - t, valid_share_of_block=float((nn > 0).mean()), reflectance_p1_p99=[np.nanpercentile(m[:, b] / 1e4, [1, 99]) for b in range(3)])
rep["passed"] = bool(rep["fusion"]["passed"] and rep["DEA"]["passed"] and rep["VIIRS"]["valid_share_of_block"] > 0)
save(OUT / "real_sample.json", rep)
print(json.dumps(clean(rep), indent=1))
