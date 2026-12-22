"""DEA QC only, including the locked interval. Preserve each scene's native grid."""
from inventory import *
from concurrent.futures import ProcessPoolExecutor
import re, sys
os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",GDAL_PAM_ENABLED="NO",
                  GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",PROJ_NETWORK="OFF",
                  GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"))
import rasterio as rio
import numpy as np

def catalog():
    groups={}
    for r in rows(OUT/"sizes.csv"):
        if r["source"]!="DEA":continue
        path=r["path"]
        p=Path(path)
        m=re.fullmatch(r"ga_ls_(fc|wo)_3_(\d{6})_(\d{4}-\d\d-\d\d)_final_(bs|water|pv|npv)\.tif",p.name)
        typ,scene,date,band=m.groups()
        sat=p.parent.name
        assert (band=="water")== (typ=="wo") and date[:7]==p.parts[2]
        key=(date,sat,scene)
        g=groups.setdefault(key,dict(date=date,satellite=sat,pathrow=scene,overpass=date+"_"+sat+"_"+scene[:3],
                                     period=period(date),bs="",water="",pv="",npv=""))
        assert not g[band]
        g[band]=path
    for g in groups.values():
        assert g["bs"] and g["water"]
    return list(groups.values())

def period(date):
    return "locked_qc" if date[:4]>="2024" else ("selection" if date[:4]>="2022" else "fit_year")

def inspect(g):
    data={}
    grids={}
    result=dict(g)
    for b in ["bs","water","pv","npv"]:
        result[b+"_missing"]=result[b+"_invalid"]=""
        if not g[b]:continue
        with rio.open(g[b]) as d:
            assert d.count==1 and d.dtypes==("uint8",) and d.nodata==(1 if b=="water" else 255)
            assert d.scales==(1.,) and d.offsets==(0.,) and d.res==(30.,30.)
            grids[b]=(d.crs.to_string(),d.width,d.height,*tuple(d.transform)[:6])
            a=d.read(1)
        data[b]=a
        if b=="water":
            result[b+"_missing"]=int(np.count_nonzero(a & 1))
        else:
            missing=int(np.count_nonzero(a==255))
            result[b+"_missing"]=missing
            result[b+"_invalid"]=int(np.count_nonzero(a>100))-missing
    result["grid_match"]=len(set(grids.values()))==1
    result["grids"]=json.dumps(grids,separators=(",",":"))
    result["dry_valid"]=result["component_n"]=result["component_neq"]=result["component_abs_sum"]=""
    if result["grid_match"]:
        valid=(data["bs"]<=100)&(data["water"]==0)
        result["dry_valid"]=int(np.count_nonzero(valid))
        if "npv" in data and "pv" in data and g["period"]!="locked_qc":
            valid&=(data["pv"]<=100)&(data["npv"]<=100)
            delta=np.abs(data["bs"][valid].astype("int16")+data["pv"][valid]+data["npv"][valid]-100)
            result.update(component_n=delta.size,component_neq=int(np.count_nonzero(delta)),component_abs_sum=int(delta.sum(dtype=np.int64)))
    return result

def job(g):
    try:return inspect(g),""
    except Exception as exc:return g,repr(exc)

def main():
    start=time.monotonic()
    groups=catalog()
    table(OUT/"scene_pairs.csv",groups)
    dest=OUT/"dea_qc"
    dest.mkdir(exist_ok=True)
    months=sorted(set(g["date"][:7] for g in groups))
    errors=[]
    with ProcessPoolExecutor(max_workers=30) as pool:
        for i,month in enumerate(months):
            path=dest/(month+".csv")
            batch=[g for g in groups if g["date"][:7]==month]
            if path.exists() and len(rows(path))==len(batch): continue
            data=[]
            for r,err in pool.map(job,batch):
                if err:errors.append(dict(path=r["bs"],error=err))
                else:data.append(r)
            if data:table(path,data)
            if errors:
                table(OUT/"dea_errors.csv",errors)
                if not data:raise RuntimeError(errors[:2])
            if i%10==0: print(month,len(data),"errors",len(errors),round(time.monotonic()-start,2),flush=True)
    print("months",len(months),"scenes",len(groups),"errors",len(errors))
    if errors:raise RuntimeError(errors[:2])
if __name__=="__main__": main()
