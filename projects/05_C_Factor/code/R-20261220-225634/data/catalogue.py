"""Materialise the archive, availability, and split controls. No test comparisons."""
from inventory import *
import sys
os.environ.update(GDAL_PAM_ENABLED="NO",PROJ_NETWORK="OFF",GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"))
from collections import Counter,defaultdict
import rasterio as rio
import numpy as np
import pandas as pd
import h5py,pyproj,shapely,numba
def audit():
    items=rows(OUT/"inventory.csv")
    assert len(items)==len({r["path"] for r in items})==len(inputs())
    facts=defaultdict(lambda:dict(n=0,bytes=0))
    for r in items:
        p=Path(r["path"])
        assert r["check"]=="ok" and r["observed_sha256"]==r["sha256"]
        assert int(r["mtime_ns"])==p.stat().st_mtime_ns and int(r["size"])==int(r["bytes"])==p.stat().st_size
        k=r["source"]
        facts[k]["n"]+=1
        facts[k]["bytes"]+=int(r["bytes"])
    frames=rows(OUT/"rasters.csv")
    assert not any((r["raw_min"] or r["raw_max"]) for r in frames if r["mode"]!="native_qc")
    assert all(not r["missing"] for r in frames if r["mode"]=="header_only")
    v310=[r for r in frames if r["group"].startswith("C6")]
    assert len({(r["transform"],r["nx"],r["ny"],r["crs"]) for r in v310})==1
    by_group=[]
    for g in sorted(set(r["group"] for r in frames)):
        raw=[r for r in frames if r["group"]==g]
        for tr in sorted(set(r["transform"] for r in raw)):
            s=[r for r in raw if r["transform"]==tr]
            by_group.append(dict(group=g,crs=s[0]["crs"],transform=tr,nx=s[0]["nx"],ny=s[0]["ny"],
                    bands=s[0]["bands"],dtype=s[0]["dtype"],nodata=s[0]["nodata"],files=len(set(v["path"] for v in s)),
                    missing=sum(int(v["missing"]) for v in s) if s[0]["missing"] else "",
                    outside=sum(int(v["outside_expected"]) for v in s) if s[0]["outside_expected"] else ""))
    table(OUT/"grids.csv",by_group)
    return facts

def dea():
    records=[r for p in sorted((OUT/"dea_qc").glob("*.csv")) for r in rows(p)]
    q=Counter()
    product={}
    dev=[]
    conflicts={v["file"] for v in read(OUT/"dea_conflicts.json")}
    for r in records:
        key=r["date"][:7]
        stats=product.setdefault(key,Counter())
        stats["scenes"]+=1
        stats[r["satellite"]]+=1
        stats["pair_wrong"]+=int(r["grid_match"]!="True")
        stats["dry_native"]+=int(r["dry_valid"] or 0)
        q["files"]+=sum(bool(r[b]) for b in ("bs","pv","npv","water"))
        q[json.loads(r["grids"])["bs"][0]]+=1
        q["bs_invalid"]+=int(r["bs_invalid"])
        q["bs_missing"]+=int(r["bs_missing"])
        q["water_missing"]+=int(r["water_missing"])
        if r["grid_match"]!="True":
            assert r["bs"] in conflicts and r["water"] in conflicts
            q["conflicts"]+=1
            continue
        if r["period"]=="locked_qc":
            q["locked"]+=1
            continue
        both=bool(r["pv"] and r["npv"])
        stats["both_components"]+=int(both)
        for k in ["component_n","component_neq","component_abs_sum"]:stats[k]+=int(r[k] or 0)
        dev.append({**{k:r[k] for k in ("date","satellite","pathrow","overpass","period","bs","pv","npv","water")},
                    "status":"components" if both else "proxy_only_unconfirmed"})
    assert q["files"]==sum(1 for r in rows(OUT/"inventory.csv") if r["source"]=="DEA")
    assert len(records)==len(rows(OUT/"scene_pairs.csv"))
    q["scenes"]=len(records)
    q["staged"]=len(dev)
    q["overpasses_all_listed"]=len(set(r["overpass"] for r in records))
    q["overpasses_development"]=len(set(r["overpass"] for r in dev))
    q["paired_components"]=sum(r["status"]=="components" for r in dev)
    keys=["scenes","L7","L8","L9","pair_wrong","dry_native","both_components","component_n","component_neq","component_abs_sum"]
    table(OUT/"dea_months.csv",[dict(month=m,**{k:s[k] for k in keys}) for m,s in sorted(product.items())])
    table(OUT/"dea_development.csv",dev)
    return q

def viirs():
    sched=rows(OUT/"viirs_schedule.csv")
    native=[r for p in sorted((OUT/"viirs_qc").glob("*.csv")) for r in rows(p)]
    assert sorted(r["path"] for r in sched if r["path"])==sorted(r["path"] for r in native)
    summary=[]
    for prod in sorted(set(r["product"] for r in native)):
        subset=[r for r in native if r["product"]==prod]
        vals=[v for r in subset for v in json.loads(r["band_qc"]).values()]
        totals=np.sum(np.array(vals,dtype=np.int64),axis=0)
        summary.append(dict(product=prod,files=len(subset),dates=len(set(r["date"] for r in subset)),tiles=len(set(r["tile"] for r in subset)),
                    start=min(r["date"] for r in subset),end=max(r["date"] for r in subset),n=subset[0]["n"],
                    step=subset[0]["step"],fill_ref=int(totals[0]),fill_qa=int(totals[1]),
                    invalid_ref=int(totals[2]),invalid_qa=int(totals[3]),
                    zero_joint_01=sum(int(r["joint01"])==0 for r in subset),zero_joint_0=sum(int(r["joint0"])==0 for r in subset)))
    table(OUT/"viirs_summary.csv",summary)
    return [r for r in sched if not r["path"]]

def spatial():
    d=OUT/"spatial"
    with rio.open(d/"split.tif") as f,rio.open(d/"landuse.tif") as l,rio.open(d/"landuse_pct.tif") as pct,rio.open(d/"cell_area_m2.tif") as a:
        m=f.read().astype(bool)
        land=l.read(1)
        fractions=pct.read()
        assert np.all(fractions.sum(axis=0)==100)
        assert not (m[4]&m[3]).any() and not (m[5]&m[2]).any() and not (m[4]&~m[5]).any()
        assert not (m[1]&~m[2]).any()
        assert np.all(land[~m[0]]==0)
        weight=a.read(1)*fractions[1:7].sum(axis=0)/100
        weight[land==0]=0
        profile=a.profile.copy()
        profile.update(dtype="float64")
        with rio.open(d/"eligible_area_m2.tif","w",**profile) as dst:
            dst.write(weight,1)
            dst.set_band_description(1,"NSW centre, weighted by eligible ALUM subcells (m2)")
        summary={"eligible_km2":float(weight.sum()/1e6),"held_km2":float(weight[m[1]].sum()/1e6)}
    for r in rows(OUT/"V310_development.csv"):
        assert r["month"]<"2024-01"
        with rio.open(r["path"]) as src:
            a=src.read(1)
            assert np.all(a[~m[5]]==255) and not np.any((a>100)&(a!=255))
            assert np.count_nonzero(a<=100)==int(r["valid"])
    return summary

def main():
    facts=audit()
    dates=rows(OUT/"months.csv")
    assert sum(int(r["overlap"]) for r in dates)==13
    missing=[r["month"] for r in dates if not r["R"]]
    archives=rows(OUT/"archives.csv")
    assert all(digest(Path(r["path"]))==r["sha256"] for r in archives)
    cv=rows(OUT/"VJ143IA4_development.csv")
    assert all(r["month"]<"2024" and Path(r["path"]).is_file() for r in cv)
    assert len(cv)==len({(r["date"][:7],r["tile"]) for r in rows(OUT/"viirs_schedule.csv") if r["product"]=="VJ143IA4" and r["date"]<"2024"})
    r_summary=[]
    for month in range(1,13):
        folder=OUT/"R_2001_2020"
        with rio.open(folder/f"R_{month:02d}.tif") as f,rio.open(folder/f"N_{month:02d}.tif") as n:
            count=n.read(1)
            assert np.array_equal(f.read(1)!=f.nodata,count==20) and count.max()<=20
            r_summary.append(int((count==20).sum()))
    summary=dict(raw=facts,total_bytes=sum(r["bytes"] for r in facts.values()),n=sum(r["n"] for r in facts.values()),
                 zip_members=len(archives),zip_bytes=sum(int(r["bytes"]) for r in archives),
                 zip_count=len(set(r["archive"] for r in archives)),missing_R=missing,complete_R_cells=r_summary,
                 VIIRS_gaps=viirs(),DEA=dea(),spatial=spatial(),
                 V310_dev=len(rows(OUT/"V310_development.csv")),VIIRS_dev=len(cv),
                 versions=dict(python=sys.version,rasterio=rio.__version__,GDAL=rio.__gdal_version__,pyproj=pyproj.__version__,
                               numpy=np.__version__,pandas=pd.__version__,h5py=h5py.__version__,shapely=shapely.__version__,numba=numba.__version__))
    save(OUT/"qc.json",summary)
    print(json.dumps(summary,ensure_ascii=False))
if __name__=="__main__":main()
