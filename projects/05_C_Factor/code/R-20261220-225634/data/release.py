"""Summarize four pre-test pilots, list missing component identifiers and check outputs."""
from inventory import *
from collections import Counter
import sys
os.environ.update(GDAL_PAM_ENABLED="NO",PROJ_NETWORK="OFF",GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"))
import rasterio as rio
import numpy as np

def missing():
    todo=[]
    for r in rows(OUT/"scene_pairs.csv"):
        gaps=[b for b in ("pv","npv") if not r[b]]
        if any(r["water"]==i["file"] for i in conflicts):gaps.append("water_L9_replacement")
        for gap in gaps:
            todo.append(dict(period=r["period"],satellite=r["satellite"],date=r["date"],pathrow=r["pathrow"],
                             band_needed=gap,match_to=r["bs"],source_product="ga_ls_wo_3" if "water" in gap else "ga_ls_fc_3"))
    table(OUT/"dea_requirements.csv",todo)
    return dict(Counter(r["band_needed"] for r in todo))

def verify_pilot(j):
    doc=read(j)
    with rio.open(j.with_suffix(".tif")) as src:
        assert src.crs.to_epsg()==3577 and src.res==(30,30) and src.nodata==255 and src.count==6
        s=np.zeros(6,dtype="int64")
        for i in range(0,src.height,512):
            a,b,n,ids,f1,f3=src.read(window=rio.windows.Window(0,i,src.width,min(src.height-i,512)))
            val=a!=255
            assert np.array_equal(val,(n>0)&(n<255)) and np.array_equal(val,b!=255)
            assert (a[val]<=100).all() and (b[val]<=100).all()
            assert ((ids[val]>=1)&(ids[val]<=len(doc["overpasses"]))).all()
            assert np.array_equal(f1==1,val&(n<3)) and np.array_equal(f3==1,val&(n>=3))
            delta=b[val].astype("int16")-a[val]
            s+=np.array([len(delta),np.count_nonzero(delta),delta.sum(),np.abs(delta).sum(),
                         np.count_nonzero(f1==1),np.count_nonzero(f3==1)],"int64")
    names=["valid","unequal","sum_proxy_minus_components","sum_abs","one_or_two","at_least_three"]
    assert s.tolist()==[doc[k] for k in names]
    return dict(month=doc["month"],**dict(zip(names,s.tolist())),proxy_signed_pp=s[2]/s[0],proxy_absolute_pp=s[3]/s[0])

def checks():
    schedules=rows(OUT/"months.csv")
    assert len(schedules)==311 and sum(r["v310"]=="locked_qc" for r in schedules)==35
    locked={r["month"] for r in schedules if r["v310"]=="locked_qc"}
    for key in ["V310_development","VJ143IA4_development"]:
        assert all(r["month"] not in locked for r in rows(OUT/(key+".csv")))
    assert all(r["date"][:7] not in locked and r["water"] not in {i["file"] for i in conflicts} for r in rows(OUT/"dea_development.csv"))
    assert not any(r["held_centre"]=="True" or r["geo_ok"]!="True" or r["time_ok"]!="True" for r in rows(OUT/"slats_index.csv") if r["staged"]=="True")
    assert all(int(r["fit_geo"])==0 and int(r["selection_geo"])==0 for r in rows(OUT/"spatial/potential_units.csv") if int(r["held"])>0)
    for f in CODE.glob("*.py"):compile(f.read_text(encoding="utf-8"),str(f),"exec")
    print("date, mask, exception and Python syntax checks completed",flush=True)

if __name__=="__main__":
    conflicts=read(OUT/"dea_conflicts.json")
    checks()
    gaps=missing()
    print("gaps",gaps,flush=True)
    pilots=sorted((OUT/"DEA_components").glob("*.json"))
    assert len(pilots)==4
    with ThreadPoolExecutor(max_workers=4) as pool:result=list(pool.map(verify_pilot,pilots))
    table(OUT/"dea_pilot.csv",result)
    total=sum(r["valid"] for r in result)
    s=dict(needs=gaps,pilot_cells=total,pilot_signed_pp=sum(r["sum_proxy_minus_components"] for r in result)/total,
           pilot_abs_pp=sum(r["sum_abs"] for r in result)/total,pilot_unequal=sum(r["unequal"] for r in result))
    save(OUT/"dea_summary.json",s)
    print(s)
