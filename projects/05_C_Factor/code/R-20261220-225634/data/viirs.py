"""Validate native HDF-EOS grids and calculate joint QA availability. No model inputs exported."""
from inventory import *
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime,date,timedelta
import re
os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
import h5py
import numpy as np
SUB="HDFEOS/GRIDS/VIIRS_Grid_BRDF/Data Fields"
TILES="h29v12 h30v11 h30v12 h31v11 h31v12".split()
def channels(product):
    return "M1 M2 M3 M4 M5 M7 M8 M10 M11".split() if product=="VJ143MA4" else "I1 I2 I3".split()

def index():
    catalog={}
    for f in rows(OUT/"sizes.csv"):
        if f["source"]!="VIIRS":continue
        p=Path(f["path"])
        prod,stamp,tile,ver,_,ext=p.name.split(".")
        obs=datetime.strptime(stamp,"A%Y%j").date()
        key=(prod,str(obs),tile)
        assert key not in catalog and ver=="002" and prod==p.parts[2] and str(obs.year)==p.parts[3]
        catalog[key]=p.as_posix()
    expected=[]
    for prod in ["VJ143IA4","VJ243IA4","VJ143MA4","VNP43IA4"]:
        start=date(2023,2,10) if prod=="VJ243IA4" else date(2018,1,1)
        end=date(2023,12,31) if prod in ("VJ143MA4","VNP43IA4") else date(2026,11,30)
        for y in range(start.year,end.year+1):
            for i in range(0,366,8):
                obs=date(y,1,1)+timedelta(days=i)
                if start<=obs<=end and obs.year==y:
                    for tile in TILES:
                        expected.append((prod,str(obs),tile))
    assert not (catalog.keys()-set(expected))
    schedule=[dict(product=p,date=d,tile=t,path=catalog.get((p,d,t),""),
                   period="locked_qc" if d>="2024" else ("selection" if d>="2022" else "fit_year")) for p,d,t in expected]
    table(OUT/"viirs_schedule.csv",schedule)
    print("missing",[(r["product"],r["date"],r["tile"]) for r in schedule if not r["path"]][:30],flush=True)
    return [r for r in schedule if r["path"]]

def scan(r):
    bands=channels(r["product"])
    n=1200 if bands[0]=="M1" else 2400
    wanted=["M5","M7","M10","M11"] if n==1200 else bands
    stats={}
    with h5py.File(r["path"],"r") as h:
        grid=h[SUB]
        txt=h["HDFEOS INFORMATION/StructMetadata.0"][()].decode("ascii")
        assert "HE5_GCTP_SNSOID" in txt and "6371007.181" in txt and "HE5_HDFE_GD_UL" in txt
        extent=[float(v) for k in ["UpperLeftPointMtrs","LowerRightMtrs"] for v in re.search(k+r"=\(([^)]+)\)",txt).group(1).split(",")]
        x,y,x1,y1=extent
        assert abs((x1-x)-(y-y1))<1e-4 and abs((x1-x)-1111950.519667)<1e-3
        assert abs(x-(int(r["tile"][1:3])-18)*(x1-x))<1e-3 and abs(y-(9-int(r["tile"][4:]))*(y-y1))<1e-3
        ok=np.ones((n,n),bool)
        strict=ok.copy()
        for b in bands:
            qa=grid["BRDF_Albedo_Band_Mandatory_Quality_"+b]
            ref=grid["Nadir_Reflectance_"+b]
            for ds,dtype,fill,hi in [(qa,"uint8",255,1),(ref,"int16",32767,10000)]:
                assert ds.shape==(n,n) and ds.dtype==dtype
                assert ds.attrs["_FillValue"].item()==fill and list(ds.attrs["valid_range"])==[0,hi]
            assert np.isclose(ref.attrs["scale_factor"].item(),0.0001) and ref.attrs["add_offset"].item()==0
            a=ref[:]
            q=qa[:]
            valid=(a>=0)&(a<=10000)
            stats[b]=[int(np.count_nonzero(a==32767)),int(np.count_nonzero(q==255)),
                      int(np.count_nonzero((~valid)&(a!=32767))),int(np.count_nonzero((q>1)&(q!=255)))]
            if b in wanted:
                ok&=(q<=1)&valid
                strict&=(q==0)&valid
    return dict(**r,n=n,x=x,y=y,step=(x1-x)/n,band_qc=json.dumps(stats,separators=(",",":")),
                joint_bands=" ".join(wanted),joint01=int(ok.sum()),joint0=int(strict.sum()))

def qc(r):
    try:return scan(r),None
    except Exception as e:return r,repr(e)

def main():
    t=time.monotonic()
    files=index()
    dest=OUT/"viirs_qc"
    dest.mkdir(exist_ok=True)
    errors=[]
    with ProcessPoolExecutor(max_workers=14) as pool:
        for prod,y in sorted(set((r["product"],r["date"][:4]) for r in files)):
            batch=[r for r in files if r["product"]==prod and r["date"][:4]==y]
            destfile=dest/f"{prod}_{y}.csv"
            if destfile.exists() and len(rows(destfile))==len(batch):continue
            good=[]
            for result,e in pool.map(qc,batch):
                if e: errors.append(dict(path=result["path"],error=e))
                else:good.append(result)
            if good:table(destfile,good)
            print(prod,y,len(good),"errors",len(errors),round(time.monotonic()-t,1),flush=True)
            if errors:
                table(OUT/"viirs_errors.csv",errors)
                if not good:raise RuntimeError(errors[:2])
    if errors:raise RuntimeError(errors[:2])
if __name__=="__main__":main()
