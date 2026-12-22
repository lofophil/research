"""DEA component audit and pre-test pilot only. Never substitute 100-BS as observed PV+NPV."""
from inventory import *
import calendar,sys,math
os.environ.update(GDAL_PAM_ENABLED="NO",GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",PROJ_NETWORK="OFF",
                  GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"),OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
import numpy as np
import rasterio as rio
from rasterio.warp import reproject,transform_bounds,Resampling
from rasterio.windows import Window
from affine import Affine
from numba import njit
from collections import defaultdict
# Albers tile lattice anchored at coordinate origin, 30 m. Window computed from the geography mask.
B=1536
DEST=OUT/"DEA_components"
CRS="EPSG:3577"
PILOTS=["2020-01","2020-04","2020-07","2020-10"]

def warp(r,explicit=False):
    assert r["grid_match"]=="True" and r["date"][:7] in PILOTS and r["period"]=="fit_year"
    with rio.open(r["bs"]) as src:
        ref=src.crs
        tr=src.transform
        x,y,X,Y=transform_bounds(ref,CRS,*src.bounds,densify_pts=31)
        bs=src.read(1)
    with rio.open(r["water"]) as src:ok=(src.read(1)==0)&(bs<=100)
    with rio.open(r["pv"]) as src:pv=src.read(1)
    with rio.open(r["npv"]) as src:npv=src.read(1)
    total=pv.astype("uint16")+npv
    ok&=(pv<=100)&(npv<=100)&(total<=100)
    # Pack two observed percentages per pixel to guarantee exactly the same nearest neighbour.
    code=(total<<8)+(100-bs)
    code[~ok]=65535
    del total,ok,bs,pv,npv
    left,top=math.floor(x/30)-1,math.ceil(Y/30)+1
    out=np.full((top-math.floor(y/30)+1,math.ceil(X/30)-left+1),65535,dtype="uint16")
    new=Affine(30,0,30*left,0,-30,30*top)
    if explicit:
        from rasterio.io import MemoryFile
        base=dict(driver="GTiff",count=1,dtype="uint16",nodata=65535)
        with MemoryFile() as srcfile,MemoryFile() as destfile:
            with srcfile.open(**base,crs=ref,transform=tr,height=code.shape[0],width=code.shape[1]) as a:
                a.write(code,1)
            with srcfile.open() as a,destfile.open(**base,crs=CRS,transform=new,height=out.shape[0],width=out.shape[1]) as b:
                assert a.crs==ref and a.transform==tr and b.crs.to_epsg()==3577 and b.transform==new
                reproject(rio.band(a,1),rio.band(b,1),src_nodata=65535,dst_nodata=65535,
                          resampling=Resampling.nearest,warp_mem_limit=128)
                b.read(1,out=out)
    else:
        reproject(code,out,src_transform=tr,src_crs=ref,dst_transform=new,dst_crs=CRS,
                  src_nodata=65535,dst_nodata=65535,resampling=Resampling.nearest,warp_mem_limit=128)
    return r["overpass"],left,-top,out

@njit(nogil=True,cache=False)
def medoid(stack,order,allow):
    # One scalar GC per overpass. Minimise absolute distance sum. Order breaks ties.
    n,h,w=stack.shape
    out=np.full((6,h,w),255,dtype=np.uint8)
    vals=np.empty(n,dtype=np.int32)
    proxy=np.empty(n,dtype=np.int32)
    obs=np.empty(n,dtype=np.int32)
    for y in range(h):
        for x in range(w):
            if not allow[y,x]:continue
            count=0
            for j in range(n):
                z=int(stack[j,y,x])
                if z!=65535:
                    vals[count]=z>>8
                    proxy[count]=z&255
                    obs[count]=order[j]
                    count+=1
            out[2,y,x]=count
            if not count:continue
            best=0
            if count>=3:
                loss=999999
                for i in range(count):
                    s=0
                    for j in range(count):
                        s+=abs(vals[i]-vals[j])
                    if s<loss:
                        best=i
                        loss=s
            out[0,y,x]=vals[best]
            out[1,y,x]=proxy[best]
            out[3,y,x]=obs[best]
            out[4,y,x]=int(count<3)
            out[5,y,x]=int(count>=3)
    return out

def grid():
    with rio.open(OUT/"spatial/split.tif") as src,rio.open(OUT/"spatial/landuse.tif") as land:
        a=src.read(5)&(land.read(1)>0)
        y,x=np.nonzero(a)
        x0,y0,x1,y1=transform_bounds(src.crs,CRS,*rio.windows.bounds(Window(x.min(),y.min(),x.max()-x.min()+1,y.max()-y.min()+1),src.transform))
        c0=math.floor(x0/(B*30))
        r0=math.floor(-y1/(B*30))
        w=(math.ceil(x1/(B*30))-c0)*B
        h=(math.ceil(-y0/(B*30))-r0)*B
        dst=np.zeros((h,w),"uint8")
        tr=Affine(30,0,c0*B*30,0,-30,-r0*B*30)
        reproject(a,dst,src_transform=src.transform,src_crs=src.crs,dst_transform=tr,dst_crs=CRS,resampling=Resampling.nearest)
    blocks={}
    for i in range(0,h,B):
        for j in range(0,w,B):
            part=dst[i:i+B,j:j+B]
            if part.any():blocks[(j+B*c0,i+B*r0)]=part.copy()
    return blocks,tr,w,h,c0*B,r0*B

def work(month,domain,verify=False):
    start=time.monotonic()
    assert month in PILOTS
    dest=DEST/f"{month}.tif"
    if not verify and dest.exists() and dest.with_suffix(".json").exists():return
    blocks,tr,w,h,x0,y0=domain
    inputs=rows(OUT/f"dea_qc/{month}.csv")
    assert all(r["grid_match"]=="True" and r["pv"] and r["npv"] and r["date"][:7]==month for r in inputs)
    mid=(calendar.monthrange(int(month[:4]),int(month[-2:]))[1]+1)/2
    passes=sorted({r["overpass"] for r in inputs},key=lambda s:(abs(int(s[8:10])-mid),s))
    indices={k:i+1 for i,k in enumerate(passes)}
    assert len(indices)<255
    refs=defaultdict(list)
    # The arrays are shared as views across blocks. Keep only tiles intersecting the pre-test footprint.
    with ThreadPoolExecutor(max_workers=10) as pool:
        for key,x,y,arr in pool.map(lambda r:warp(r,verify),sorted(inputs,key=lambda r:r["pathrow"])):
            for bx in range(x//B*B,x+arr.shape[1],B):
                for by in range(y//B*B,y+arr.shape[0],B):
                    if (bx,by) not in blocks:continue
                    xx,yy=max(bx,x),max(by,y)
                    v=arr[yy-y:by+B-y,xx-x:bx+B-x]
                    if np.any(v!=65535):
                        refs[bx,by].append((indices[key],xx-bx,yy-by,v))
    print(month,"warped",len(inputs),round(time.monotonic()-start,1),flush=True)
    def reduce_block(b):
        indexes=sorted({t[0] for t in refs[b]})
        stack=np.full((len(indexes),B,B),65535,"uint16")
        for code,x,y,v in refs[b]:
            view=stack[indexes.index(code),y:y+v.shape[0],x:x+v.shape[1]]
            np.copyto(view,v,where=view==65535)
        result=medoid(stack,np.asarray(indexes,dtype=np.int32),blocks[b])
        return b,result
    tmp=dest.with_suffix(".tmp")
    stats=np.zeros(6,"int64")
    medoid(np.zeros((1,1,1),dtype="uint16"),np.ones(1,"int32"),np.ones((1,1),"uint8"))
    if verify:
        keys=sorted(blocks,key=lambda b:(b[1],b[0]))
        wrong=np.zeros(6,dtype="int64")
        with rio.open(dest) as d,ThreadPoolExecutor(max_workers=8) as pool:
            assert d.transform==tr and d.crs.to_epsg()==3577 and d.shape==(h,w)
            for first in range(0,len(keys),24):
                for (x,y),data in pool.map(reduce_block,keys[first:first+24]):
                    prior=d.read(window=Window(x-x0,y-y0,B,B))
                    wrong+=(prior!=data).sum(axis=(1,2))
        info=dict(month=month,blocks=len(keys),cells_checked=len(keys)*B*B,unequal_by_band=wrong.tolist())
        print(info,flush=True)
        save(OUT/f"warp_check_{month}.json",info)
        assert not wrong.any()
        return
    with rio.open(tmp,"w",driver="GTiff",width=w,height=h,count=6,transform=tr,crs=CRS,nodata=255,
                  dtype="uint8",tiled=True,blockxsize=512,blockysize=512,compress="deflate",zlevel=1,
                  predictor=2,sparse_ok=True,bigtiff="YES",num_threads=6) as d, ThreadPoolExecutor(max_workers=12) as pool:
        d.descriptions=["PV+NPV percent","100-BS same date percent","valid overpasses","selected overpass id","1-2 obs flag",">=3 obs flag"]
        keys=sorted(blocks,key=lambda b:(b[1],b[0]))
        for first in range(0,len(keys),24):
            for (x,y),data in pool.map(reduce_block,keys[first:first+24]):
                valid=data[0]<=100
                delta=data[1][valid].astype("int16")-data[0][valid]
                stats+=np.array([len(delta),np.count_nonzero(delta),delta.sum(),np.abs(delta).sum(),
                                 np.count_nonzero(data[4]==1),np.count_nonzero(data[5]==1)],"int64")
                d.write(data,window=Window(x-x0,y-y0,B,B))
    os.replace(tmp,dest)
    meta=dict(zip(["valid","unequal","sum_proxy_minus_components","sum_abs","one_or_two","at_least_three"],stats.tolist()))
    assert meta["valid"]==meta["one_or_two"]+meta["at_least_three"]
    print(month,meta,round(time.monotonic()-start,1),flush=True)
    save(dest.with_suffix(".json"),dict(month=month,overpasses=indices,**meta))

if __name__=="__main__":
    DEST.mkdir(exist_ok=True)
    domain=grid()
    if sys.argv[1:2]==["--verify"]:
        for m in sys.argv[2:]:work(m,domain,True)
    else:
        for m in (sys.argv[1:] or PILOTS):work(m,domain)
