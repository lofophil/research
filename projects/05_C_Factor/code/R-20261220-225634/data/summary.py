"""Collect the numbers quoted in the data card into summary.json. Reads this step's tables only."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
import numba, netCDF4, shapely, pandas


def spread(v, months):
    return dict(median=round(float(np.median(v)), 4), minimum=round(float(min(v)), 4), minimum_month=months[int(np.argmin(v))])


def dea():
    meta = [read(p) for p in sorted((OUT / "DEA_500m").glob("*.json"))]
    assert len(meta) == 96 and {m["rule"] for m in meta} == {"water & ~16 == 0"}
    res = dict(months=len(meta), scenes=sum(m["scenes"] for m in meta), overpasses=sum(m["overpasses"] for m in meta))
    for name, a, b in (("all", "2016", "2024"), ("fit 2016-2021", "2016", "2022"), ("selection 2022-2023", "2022", "2024")):
        s = [m for m in meta if a <= m["month"] < b]
        mm = [m["month"] for m in s]
        res[name] = dict(cells_ge70=spread([m["cells_ge70"] / m["eligible_cells"] for m in s], mm), cells_ge50=spread([m["cells_ge50"] / m["eligible_cells"] for m in s], mm),
                         cells_ge90=spread([m["cells_ge90"] / m["eligible_cells"] for m in s], mm), valid_pixels=round(sum(m["valid"] for m in s) / sum(m["pixels"] for m in s), 4),
                         pixels_with_3plus=round(sum(m["valid_n3"] for m in s) / sum(m["pixels"] for m in s), 4), mean_overpasses=round(sum(m["sum_n"] for m in s) / sum(m["pixels"] for m in s), 3),
                         months_below_95pct=sum(m["cells_ge70"] / m["eligible_cells"] < 0.95 for m in s), months_below_80pct=[m["month"] for m in s if m["cells_ge70"] / m["eligible_cells"] < 0.8],
                         valid_pixels_without_L7=round(sum(m["valid_noL7"] for m in s) / sum(m["pixels"] for m in s), 4))
    return res


def main():
    inv = rows(OUT / "inventory.csv")
    log = {r["path"]: r for r in read(BASE / "download_log.json")["files"]}
    assert len(inv) == len(log) == 58799 and all(r["check"] == "ok" and r["observed_sha256"] == log[r["path"]]["sha256"] and int(r["size"]) == log[r["path"]]["bytes"] for r in inv)
    changed = [r["path"] for r in inv if Path(r["path"]).stat().st_mtime_ns != int(r["mtime_ns"]) or Path(r["path"]).stat().st_size != int(r["size"])]
    v = rows(OUT / "V310_development.csv")
    share = [int(r["valid"]) / int(r["eligible"]) for r in v]
    f = rows(OUT / "fusion_months.csv")
    vi, m4, vg = rows(OUT / "VJ143IA4_development.csv"), rows(OUT / "VJ143MA4_development.csv"), rows(OUT / "VJ143IA4_V310grid.csv")
    st = rows(OUT / "slats_index.csv")
    staged = [r for r in st if r["staged"] == "True"]
    u = rows(OUT / "spatial/potential_units.csv")
    fs = [int(r["cells_ge70"]) / int(r["eligible_cells"]) for r in f]
    vs = [int(r["valid01"]) / int(r["eligible"]) for r in vg]
    res = dict(raw=dict(files=len(inv), changed_since_hash=len(changed)), dea=dea(),
               v310=dict(files=len(v), valid_share=spread(share, [r["month"] + " " + r["version"] for r in v]), clipped_101_110=sum(int(r["clipped_101_110"]) for r in v),
                         dropped_111_254=sum(int(r["dropped_111_254"]) for r in v), eligible=sum(int(r["eligible"]) for r in v), tot_not_b2_plus_b3=sum(int(r["tot_not_b2_plus_b3"]) for r in v)),
               fusion=dict(months=len(f), cells_ge70=spread(fs, [r["month"] for r in f]), months_below_95pct=sum(x < 0.95 for x in fs),
                           outside_share=round(sum(int(r["outside_0_100"]) for r in f) / sum(int(r["pixels"]) for r in f), 5), eligible_cells=int(f[0]["eligible_cells"]), cells_inside_file=int(f[0]["cells_inside_file"])),
               viirs=dict(IA4_tile_months=sum(bool(r["path"]) for r in vi), MA4_tile_months=sum(bool(r["path"]) for r in m4), on_v310_grid=spread(vs, [r["month"] for r in vg])),
               slats=dict(nsw=len(st), staged=len(staged), staged_sites=len({r["site"] for r in staged}), staged_first=min(r["date"] for r in staged), staged_last=max(r["date"] for r in staged),
                          nsw_last=max(r["date"] for r in st), staged_first_visits=sum(r["first_at_site"] == "True" for r in staged), staged_from_2016=sum(r["date"] >= "2016" for r in staged)),
               units=dict(all=len(u), at_least_100_centres=sum(int(r["centres"]) >= 100 for r in u), held_at_least_100=sum(int(r["held"]) >= 100 for r in u), fit_at_least_100=sum(int(r["fit_geo"]) >= 100 for r in u)),
               checks={p.stem: {k: v for k, v in read(p).items() if k != "by_month"} for p in sorted((OUT / "checks").glob("*.json"))},
               environment=dict(python=sys.version.split()[0], numpy=np.__version__, rasterio=rio.__version__, GDAL=rio.__gdal_version__, numba=numba.__version__, netCDF4=netCDF4.__version__,
                                shapely=shapely.__version__, pandas=pandas.__version__))
    dev=rows(OUT/"development.csv")
    res["development"]={}
    for source,key in (("V310","v310_valid"),("DEA","dea_ge70"),("CSIRO fusion","fusion_ge70"),("VJ143IA4","viirs_qa01")):
        for period in ("fit","selection","all"):
            rr=[r for r in dev if r[key] and (period=="all" or r["stage"]==period)]
            res["development"].setdefault(source,{})[period]=dict(
                months=len(rr),first=rr[0]["month"],last=rr[-1]["month"],
                **spread([int(r[key])/int(r["eligible"]) for r in rr],[r["month"] for r in rr]))
    rights,done=read(OUT/"fusion_rights.json"),sorted((OUT/"fusion_500m").glob("*.json"))
    meta=[read(p) for p in done if p.stem!="authorisation"]
    assert len(meta)==read(OUT/"checks/fusion_hold.json")["prepared"]==96
    # The counts above this line in res["fusion"] cover all 131 months of missing-data QC (fusion_valid, all NSW).
    res["fusion"].update(use="internal analysis only, no distribution, licence to be confirmed before submission",licence=rights["status"],
                         release_allowed=rights["release_allowed"],prepared=len(meta),first=meta[0]["month"],last=meta[-1]["month"],
                         development={name:dict(valid_pixels=round(sum(m["valid"] for m in s)/sum(m["pixels"] for m in s),4),
                                                **{f"cells_ge{q}":spread([m[f"cells_ge{q}"]/m["eligible_cells"] for m in s],[m["month"] for m in s]) for q in (50,70,90)},
                                                months_below_95pct=sum(m["cells_ge70"]/m["eligible_cells"]<0.95 for m in s))
                                      for name,s in (("fit 2016-2021",[m for m in meta if m["month"]<"2022"]),("selection 2022-2023",[m for m in meta if m["month"]>="2022"]))})
    save(OUT / "summary.json", res)
    print(json.dumps(res["development"],ensure_ascii=False,indent=1))


if __name__ == "__main__":
    main()
