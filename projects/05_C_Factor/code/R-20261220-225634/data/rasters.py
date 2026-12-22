"""Native-grid file QC. No test summaries beyond encoding and missing data."""
from inventory import *
from concurrent.futures import ProcessPoolExecutor
import re,sys
os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",GDAL_PAM_ENABLED="NO",
                  GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",PROJ_NETWORK="OFF",
                  GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"))
import numpy as np
import rasterio as rio
from rasterio.windows import Window

def grid(d):
    return dict(crs=d.crs.to_string() if d.crs else "",nx=d.width,ny=d.height,
                transform=json.dumps(list(d.transform[:6])),bands=d.count,dtype="/".join(d.dtypes),
                nodata=d.nodata,scale=json.dumps(d.scales),offset=json.dumps(d.offsets),
                units=json.dumps(d.units),names=json.dumps(d.descriptions))

def valid(a,nd):
    return np.isfinite(a)&(a!=nd)

def paths():
    for r in rows(OUT/"sizes.csv"):
        p=Path(r["path"])
        if p.suffix!=".tif" or r["source"]=="DEA":continue
        if r["source"]=="V310":
            tag="Tot" if ".Tot." in p.name else "components"
            yield p,p.parent.name+"_"+tag,re.search(r"\.A(\d{4}\.\d\d)",p.name)[1].replace(".","-")
        elif r["source"]=="CSIRO_TC":
            yield p,"fusion_quarantine",p.name[9:16].replace("_","-")
        else:
            yield p,p.parent.name,p.stem[2:6]+"-"+p.stem[6:8]
    for r in rows(OUT/"archives.csv"):
        p=Path(r["path"])
        if p.suffix==".tif":
            yield p,p.parents[1].name,p.stem[-4:] if "C_year" in r["path"] else ""
        elif p.name=="hdr.adf":yield p.parent,"KLS_compare",""

def check(ds):
    p,kind,month=ds
    with rio.open(p) as d:
        lock=month>="2024"
        mode="header_only" if kind=="fusion_quarantine" else ("locked_qc" if lock else "native_qc")
        r=dict(path=p.as_posix(),group=kind,date=month,mode=mode,**grid(d))
        for i in d.indexes:
            invalid=missing=low=high=""
            if mode!="header_only":
                a=d.read(i)
                good=valid(a,d.nodata)
                missing=a.size-int(good.sum())
                if kind.startswith("C6"):
                    invalid=int(np.count_nonzero(good & (a>100)))
                elif kind in ["R_month","KLS_main","KLS_compare"]:
                    invalid=int(np.count_nonzero(good & (a<0)))
                else:
                    invalid=int(np.count_nonzero(good & ((a<0)|(a>1))))
                if not lock and missing<a.size:
                    low,high=a[good].min().item(),a[good].max().item()
            yield dict(**r,band=i,missing=missing,outside_expected=invalid,raw_min=low,raw_max=high)

def inspect(ds):return list(check(ds))

def kls():
    data=[]
    for key in ("rusle_k","rusle_ls"):
        main,comp=[next(p for p,g,m in paths() if g=="KLS_"+v and p.stem==key) for v in ["main","compare"]]
        with rio.open(main) as a,rio.open(comp) as b:
            assert a.shape==b.shape and a.crs==b.crs and a.transform.almost_equals(b.transform,precision=1e-12)
            x=a.read(1)
            y=b.read(1)
            gx,gy=valid(x,a.nodata),valid(y,b.nodata)
            shared=gx&gy
            delta=np.abs(x[shared].astype(np.float64)-y[shared])
            data.append(dict(factor=key,main=main.as_posix(),compare=comp.as_posix(),joint=delta.size,
                             mask_mismatch=int(np.count_nonzero(gx!=gy)),non_equal=int(np.count_nonzero(delta)),
                             mean_abs=float(delta.mean()),max_abs=float(delta.max())))
    table(OUT/"kls_comparison.csv",data)

def clim(month):
    dest=OUT/"R_2001_2020"
    dst=dest/f"R_{month:02d}.tif"
    cnt=dest/f"N_{month:02d}.tif"
    if dst.exists() and cnt.exists():return
    for y in range(2001,2021):
        p=RAW/"SEED/R_month"/f"r_{y}{month:02d}.tif"
        with rio.open(p) as d:
            if y==2001:
                ref=grid(d)
                profile=d.profile
                s=np.zeros(d.shape,dtype=np.float64)
                n=np.zeros(d.shape,dtype=np.uint8)
            assert grid(d)==ref,p
            a=d.read(1)
            ok=valid(a,d.nodata)&(a>=0)
            np.add(s,a,where=ok,out=s)
            n+=ok
    # Only the full 20-year window, no partial-year means.
    np.divide(s,20,out=s)
    s[n!=20]=-9999
    for file,a,typ,nd in [(dst,s,"float32",-9999),(cnt,n,"uint8",255)]:
        tmp=file.with_suffix(".tmp")
        profile.update(driver="GTiff",dtype=typ,compress="deflate",predictor=3 if typ=="float32" else 2,
                       tiled=True,blockxsize=512,blockysize=512,nodata=nd)
        with rio.open(tmp,"w",**profile) as d:
            d.write(a.astype(typ),1)
            d.update_tags(month=month,years="2001-2020",method="native grid, finite nonnegative, no interpolation, require 20")
        os.replace(tmp,file)
    print("R",month,"complete",int(np.count_nonzero(n==20)),flush=True)

def main():
    t=time.monotonic()
    dest=OUT/"raster_qc"
    dest.mkdir(exist_ok=True)
    allpaths=list(paths())
    records=[]
    with ProcessPoolExecutor(max_workers=8) as pool:
        for group in sorted(set(g for p,g,m in allpaths)):
            path=dest/(group+".csv")
            if not path.exists():
                scans=[v for v in allpaths if v[1]==group]
                stats=[r for block in pool.map(inspect,scans) for r in block]
                table(path,stats)
            records.extend(rows(path))
            print(group,len(records),round(time.monotonic()-t,2),flush=True)
        table(OUT/"rasters.csv",records)
        kls()
        (OUT/"R_2001_2020").mkdir(exist_ok=True)
        list(pool.map(clim,range(1,13)))
if __name__=="__main__":main()
