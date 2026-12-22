"""Calendar and SLATS staging. No threshold, residual or accuracy calculation. V310 staging is in v310.py.

    python -I prepare.py calendars     months.csv only
    python prepare.py                  months.csv and the SLATS tables (environment A, needs pyogrio)
"""
import sys, re
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from inventory import *
os.environ.update(GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"),PROJ_DATA=str(Path(sys.prefix)/"Library/share/proj"),
                  PROJ_NETWORK="OFF",GDAL_PAM_ENABLED="NO",OPENBLAS_NUM_THREADS="1")
import numpy as np
import pandas as pd
import rasterio as rio
SP=OUT/"spatial"
def monthseq(a,b):return pd.period_range(a,b,freq="M").astype(str).tolist()
def calendars():
    catalog=rows(OUT/"rasters.csv")
    data={(r["group"],r["date"]):r["path"] for r in catalog if r["band"]=="1"}
    result=[]
    for m in monthseq("2001-01","2026-11"):
        year=int(m[:4])
        use="C61" if year>=2022 else "C6"
        a=data.get(("C6_Tot",m),"")
        b=data.get(("C61_Tot",m),"")
        assert bool(a)==(m<="2023-01") and bool(b)==(m>="2022-01")
        assert bool(data.get(("C6_components",m)))==bool(a) and bool(data.get(("C61_components",m)))==bool(b)
        assert bool(data.get(("fusion_quarantine",m)))==(m>="2016-01")
        split="locked_qc" if year>=2024 else "selection" if year>=2022 else "fit" if year>=2016 else "history"
        result.append(dict(month=m,primary=use,overlap=int(bool(a and b)),C6=a,C61=b,
            R=data.get(("R_month",m),""),monthly_C_locked=data.get(("C_month",m),""),
            annual_C=data.get(("C_year",m[:4]),""),formula="choose" if year<=2015 else "confirm" if year<=2023 else "locked",
            dea=split if year>=2016 else "",viirs=split if year>=2018 else "",fusion=split if year>=2016 else "",
            v310=split))
    table(OUT/"months.csv",result)
    print("missing R",[r["month"] for r in result if not r["R"]],flush=True)
    return result

def sites():
    import shapely,pyogrio
    p=RAW/"SLATS/star_transects.csv"
    df=pd.read_csv(p,usecols="site obs_key obs_time ref_x ref_y geom green dead litter num_points unoccluded".split())
    points=shapely.from_wkt(df.geom)
    # Do not feed the raw WKT directly to a GIS. Reconcile with independent decimal degree columns.
    x,y=shapely.get_y(points),shapely.get_x(points)
    dx,dy=abs(x-df.ref_x),abs(y-df.ref_y)
    assert (dx<=0.000051).all() and (dy<=0.000051).all()
    assert df.obs_key.is_unique and not df.site.isna().any()
    df["longitude"]=x
    df["latitude"]=y
    state=pyogrio.read_dataframe(next((OUT/"ABS").glob("*.shp")))
    area=state[state.STE_CODE21=="1"].to_crs(4326).geometry.iloc[0]
    df["nsw"]=shapely.contains_xy(area,x,y)
    df["date"]=pd.to_datetime(df.obs_time,errors="raise").dt.strftime("%Y-%m-%d")
    df["first_at_site"]=df.date==df.groupby("site").date.transform("min")
    cols=["green","dead","litter"]
    df["components_valid"]=df[cols].ge(0).all(axis=1)&df[cols].le(100).all(axis=1)
    summary=dict(n=len(df),sites=df.site.nunique(),unique_visits=df.obs_key.nunique(),
        missing=df.isna().sum().to_dict(),max_lon_diff=float(dx.max()),max_lat_diff=float(dy.max()),
        date_min=df.date.min(),date_max=df.date.max(),nsw=int(df.nsw.sum()))
    df=df[df.nsw].copy()
    with rio.open(SP/"split.tif") as src:
        tr=src.transform
        assert tr.b==tr.d==0
        row=np.floor((df.latitude.to_numpy()-tr.f)/tr.e).astype(int)
        col=np.floor((df.longitude.to_numpy()-tr.c)/tr.a).astype(int)
        inside=(row>=0)&(row<src.height)&(col>=0)&(col<src.width)
        def sample_grid(src,band):
            sampled=np.zeros(len(row),dtype="uint8")
            sampled[inside]=src.read(band)[row[inside],col[inside]]
            return sampled
        df["geo_ok"]=sample_grid(src,6)==1
        df["held_centre"]=sample_grid(src,2)==1
        df["row"],df["col"]=row,col
    with rio.open(SP/"landuse.tif") as src:
        assert tr==src.transform
        df["landuse"]=sample_grid(src,1)
    df["time_ok"]=(df.date>="2001-01-01")&(df.date<"2024-01-01")
    df["staged"]=df.geo_ok&df.time_ok&df.components_valid&(df.landuse>0)
    summary.update(nsw_sites=df.site.nunique(),nsw_held_centre=int(df.held_centre.sum()),
                   nsw_time_ok=int(df.time_ok.sum()),staged=int(df.staged.sum()),staged_sites=df[df.staged].site.nunique())
    df["independence"]="unknown"
    df[["obs_key","site","date","first_at_site","longitude","latitude","row","col","geo_ok","held_centre","time_ok","components_valid","landuse","staged","independence"]].to_csv(OUT/"slats_index.csv",index=False)
    df.loc[df.staged,["obs_key","site","date","row","col","green","dead","litter","num_points","unoccluded","independence"]].to_csv(OUT/"slats_development.csv",index=False)
    save(OUT/"slats_qc.json",summary)
    print(summary,flush=True)

if __name__=="__main__":
    if sys.argv[1:] not in ([],["calendars"]):raise SystemExit("Usage: prepare.py [calendars]")
    calendars()
    if not sys.argv[1:]:sites()
