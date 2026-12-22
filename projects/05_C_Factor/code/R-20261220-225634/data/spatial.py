"""Static geographic eligibility, independent of cover values. All outputs on the actual V310 grid."""
from inventory import *
import sys
os.environ.update(GDAL_DATA=str(Path(sys.prefix)/"Library/share/gdal"),PROJ_DATA=str(Path(sys.prefix)/"Library/share/proj"),
                  PROJ_NETWORK="OFF",GDAL_PAM_ENABLED="NO")
import numpy as np
import geopandas as gp
import pyogrio, pyproj, shapely
from pyproj.transformer import TransformerGroup
from osgeo import gdal,ogr
from rasterio.features import rasterize
import rasterio as rio
from affine import Affine
gdal.UseExceptions()
ogr.UseExceptions()
DEST=OUT/"spatial"
EX=OUT/"extracted"
REF=next((RAW/"V310/C6").glob("*.Tot.tif"))
with rio.open(REF) as d:
    H,W=d.shape
    TR=d.transform
    CRS=d.crs
    BOX=d.bounds
HOLD=[k.upper()+" RIVER" for k in read(REQ/"protocol.json")["splits"]["held_out_basins"]]
# 6 aggregate only, 7 excluded, 0 unmapped.
ALUM={1:[110,120,220,310,410],2:[210],3:[320,420],4:[330],5:[340,350,430,440,450,510],
      6:[130,360,460,520],7:[530,540,550,560,570,580,590,610,620,630,640,650,660]}

def write_grid(name,arr,labels,nodata=None):
    if arr.ndim==2:arr=arr[None,:,:]
    assert arr.shape==(len(labels),H,W)
    path=DEST/(name+".tif")
    tmp=path.with_suffix(".tmp")
    with rio.open(tmp,"w",driver="GTiff",width=W,height=H,count=len(labels),dtype=arr.dtype,
                  crs=CRS,transform=TR,nodata=nodata,tiled=True,compress="deflate") as d:
        d.write(arr)
        d.descriptions=labels
    os.replace(tmp,path)

def polygonal(geom):
    if geom.geom_type in ("Polygon","MultiPolygon"):return geom
    return shapely.union_all([g for g in shapely.get_parts(geom) if g.geom_type in ("Polygon","MultiPolygon")])

def boundaries():
    state=pyogrio.read_dataframe(next((OUT/"ABS").glob("*.shp")))
    state=state[state.STE_CODE21=="1"]
    assert len(state)==1 and state.iloc[0].STE_NAME21=="New South Wales"
    nsw=shapely.make_valid(state.to_crs(3577).geometry.iloc[0])
    frame=gp.GeoSeries([shapely.box(*BOX)],crs=4326).segmentize(0.01).to_crs(3577).iloc[0]
    ga=pyogrio.read_dataframe(next(EX.glob("GA/*/*polygon.shp")),bbox=(140.8,-37.8,159.2,-27.9))
    assert ga.crs.to_epsg()==4202
    trans=next(t for t in TransformerGroup(4202,3577,always_xy=True).transformers if "AGD66 to GDA94 (4)" in t.description)
    ga.geometry=shapely.transform(ga.geometry.array,trans.transform,interleaved=False)
    ga=ga.set_crs(3577,allow_override=True)
    ga=ga.dissolve(by=["DNUM","RNUM","BNUM","BNAME"],as_index=False)[["DNUM","RNUM","BNUM","BNAME","geometry"]]
    ga.geometry=ga.geometry.make_valid().intersection(nsw).apply(polygonal)
    ga=ga[ga.area>0].sort_values(["DNUM","RNUM","BNUM"]).reset_index(drop=True)
    ga["id"]=ga.index+1
    ga["held"]=ga.BNAME.isin(HOLD)
    ga["km2"]=ga.area/1e6
    assert sorted(ga[ga.held].BNAME)==sorted(HOLD)
    ga.drop(columns=["geometry"]).to_csv(DEST/"basins.csv",index=False)
    held=ga[ga.held].geometry.union_all()
    union=ga.geometry.union_all()
    buffer=held.buffer(5000,quad_segs=64)
    for name,g in [("basins",ga),("exclusion_5km",gp.GeoDataFrame(geometry=[buffer],crs=3577))]:
        # WKB hex preserves projected coordinates, no implicit reprojection.
        table(DEST/(name+"_3577.csv"),[dict(id=i+1,wkb_hex=v.wkb_hex) for i,v in enumerate(g.geometry)])
    nsw_ll=state.to_crs(4326).geometry.iloc[0]
    nsw_g=rasterize([(nsw_ll,1)],out_shape=(H,W),transform=TR,dtype="uint8")
    ids=rasterize(zip(ga.to_crs(4326).geometry,ga.id),out_shape=(H,W),transform=TR,dtype="uint16")
    ids[nsw_g==0]=0
    h=np.isin(ids,ga[ga.held].id.values)
    def touches(g):
        ll=gp.GeoSeries([g],crs=3577).to_crs(4326).iloc[0]
        return rasterize([(ll,1)],out_shape=(H,W),transform=TR,all_touched=True,dtype="uint8")>0
    mixed=touches(held)
    margin=touches(buffer)
    assert not np.any(h&~mixed) and not np.any(mixed&~margin)
    masks=np.stack([nsw_g,h,mixed,margin,(ids>0)&~margin,(ids>0)&~mixed]).astype("uint8")
    write_grid("basin_id",ids,["GA basin id"],0)
    write_grid("split",masks,["NSW centre","held centre","held touched","held + 5km touched","fit geography","selection and threshold geography"])
    # Exact per latitude strip areas on the WGS84 ellipsoid.
    geod=pyproj.Geod(ellps="WGS84")
    area=np.array([abs(geod.polygon_area_perimeter([0,TR.a,TR.a,0],[top,top,top+TR.e,top+TR.e])[0]) for top in TR.f+TR.e*np.arange(H)])
    write_grid("cell_area_m2",np.broadcast_to(area[:,None],(H,W)),["full cell area m2"])
    summary=dict(transform=trans.description,pipeline=trans.definition,accuracy_m=trans.accuracy,
                 source_features=pyogrio.read_info(next(EX.glob("GA/*/*polygon.shp")))["features"],
                 nsw_km2=nsw.area/1e6,nsw_outside_v310_km2=nsw.difference(frame).area/1e6,
                 nsw_outside_ga_km2=nsw.difference(union).area/1e6,held_km2=held.area/1e6,held_share=held.area/nsw.area,
                 masks=[int(x.sum()) for x in masks],basin_centres=int(np.count_nonzero(ids)))
    save(DEST/"domain.json",summary)
    print(summary,flush=True)

def landuse():
    p=next(EX.glob("SEED/landuse/*/*.shp"))
    fields=pyogrio.read_dataframe(p,columns=["SecondaryA","Secondary"],read_geometry=False)
    lookup=np.zeros(1000,dtype="uint8")
    for k,v in ALUM.items():lookup[v]=k
    assert set(fields.SecondaryA.unique())==set(i for block in ALUM.values() for i in block)
    counts=fields.groupby(["SecondaryA","Secondary"]).size().rename("n").reset_index()
    counts["class_id"]=lookup[counts.SecondaryA]
    counts.to_csv(DEST/"alum.csv",index=False)
    # 10x10 deterministic centre quadrature on the parent grid. Last feature wins overlaps.
    k=10
    sub=TR*Affine.scale(1/k)
    mem=gdal.GetDriverByName("MEM").Create("",W*k,H*k,1,gdal.GDT_UInt16)
    mem.SetGeoTransform(sub.to_gdal())
    mem.SetProjection(CRS.to_wkt())
    data=ogr.Open(str(p),0)
    layer=data.GetLayer(0)
    assert layer.GetSpatialRef().GetAuthorityCode(None)=="4283"
    layer.SetIgnoredFields(["Secondary","Tertiary","Commodity","Note"])
    assert gdal.RasterizeLayer(mem,[1],layer,options=["ATTRIBUTE=SecondaryA","ALL_TOUCHED=FALSE"])==0
    print("burned",layer.GetFeatureCount(),flush=True)
    state=pyogrio.read_dataframe(next((OUT/"ABS").glob("*.shp")))
    ll=state[state.STE_CODE21=="1"].to_crs(4326).geometry.iloc[0]
    inside=rasterize([(ll,1)],out_shape=(H*k,W*k),transform=sub,dtype="uint8")
    scores=np.zeros((8,H,W),dtype="uint8")
    for i in range(0,H,64):
        n=min(64,H-i)
        a=lookup[mem.ReadAsArray(0,i*k,W*k,n*k)]
        a[inside[i*k:(i+n)*k]==0]=0
        for c in range(8):
            scores[c,i:i+n]=(a==c).reshape(n,k,W,k).sum(axis=(1,3))
    assert (scores.sum(axis=0)==k*k).all()
    write_grid("landuse_pct",scores,["outside or unknown","protected and forest","native grazing","modified grazing","dry cropping","irrigated crop or horticulture","aggregate only","excluded"])
    with rio.open(DEST/"split.tif") as d:m=d.read()
    with rio.open(DEST/"basin_id.tif") as d:ids=d.read(1)
    eligible=(m[0]>0)&(scores[1:7].sum(axis=0)>0)
    group=np.where(scores[1:6].max(axis=0)>=60,scores[1:6].argmax(axis=0)+1,6).astype("uint8")
    group[~eligible]=0
    write_grid("landuse",group,["ALUM grouped, 6 aggregate only"],0)
    units=[]
    for code in np.unique(ids):
        if code==0:continue
        ix=(ids==code)
        for c in range(1,6):
            t=ix&(group==c)
            if np.any(t):units.append(dict(basin=int(code),landuse=c,centres=int(t.sum()),fit_geo=int(m[4][t].sum()),selection_geo=int(m[5][t].sum()),held=int(m[1][t].sum())))
    table(DEST/"potential_units.csv",units)
    save(DEST/"landuse_summary.json",dict(features=len(fields),centres=np.bincount(group.ravel()).tolist(),
        unclassified_centre=int(((m[0]==1)&(scores[0]==100)).sum()),fit=int((eligible&m[4].astype(bool)).sum()),
        selection=int((eligible&m[5].astype(bool)).sum()),held=int((eligible&m[1].astype(bool)).sum())))
    print(read(DEST/"landuse_summary.json"),flush=True)

if __name__=="__main__":
    DEST.mkdir(exist_ok=True)
    if not (DEST/"domain.json").exists():boundaries()
    landuse()
