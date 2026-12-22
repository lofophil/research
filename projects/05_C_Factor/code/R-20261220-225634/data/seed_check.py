"""SEED native encoding diagnostics and reconstruction of fixed monthly R in validation windows.
No candidate, C formula, monthly C product or test raster read.
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from grid30 import OUT, RAW, rows, save, read, rio, np, ThreadPoolExecutor

def annual(r):
    # Preserve values as stored, including NoData, for alignment diagnostics.
    if not ('2014'<=r['date']<='2021'):raise ValueError(r['date'])
    with rio.open(r['path']) as d:
        if d.shape!=(9450,12740):raise ValueError(r['path'])
        n=uniform=joint=same=0
        for top in range(0,d.height,350):
            a=d.read(1,window=rio.windows.Window(0,top,d.width,min(350,d.height-top)))
            valid=np.isfinite(a)&(a!=d.nodata)
            linked=valid[:,1:]&valid[:,:-1]
            joint+=int(linked.sum())
            same+=int(((a[:,1:]==a[:,:-1])&linked).sum())
            block=a.reshape(a.shape[0]//5,5,a.shape[1]//5,5)
            used=valid.reshape(block.shape).any(axis=(1,3))
            n+=int(used.sum())
            uniform+=int((used&(block==block[:,:1,:,:1]).all(axis=(1,3))).sum())
    return dict(year=r['date'],blocks_with_data=n,constant_blocks=uniform,
                constant_share=uniform/n,horizontal_valid_pairs=joint,horizontal_identical_share=same/joint)

windows=[(2300,3900),(4800,6600),(7300,8800)]
def rainfall(month):
    stamp=f'{month:02}'
    ts=[]
    for year in range(2001,2021):
        with rio.open(RAW/f'SEED/R_month/r_{year}{stamp}.tif') as d:
            if year==2001:ref=(d.shape,d.transform,d.crs)
            if (d.shape,d.transform,d.crs)!=ref:raise ValueError(d.name)
            ts.append(np.stack([d.read(1,window=rio.windows.Window(col,row,128,128),masked=True).filled(np.nan)
                               for row,col in windows]))
    v=np.array(ts,dtype='float64')
    good=np.isfinite(v)&(v>=0)
    n=good.sum(axis=0)
    avg=np.where(n==20,np.where(good,v,0).sum(axis=0)/20,-9999).astype('float32')
    res=dict(month=stamp,positions=int(n.size),complete=int((n==20).sum()))
    for band,check in [('N',n),('R',avg)]:
        with rio.open(OUT/f'R_2001_2020/{band}_{stamp}.tif') as d:
            if (d.shape,d.transform,d.crs)!=ref:raise ValueError(d.name)
            actual=np.stack([d.read(1,window=rio.windows.Window(col,row,128,128)) for row,col in windows])
            res[band+'_different']=int((actual!=check).sum())
    return res

if __name__=='__main__':
    jobs=[r for r in rows(OUT/'rasters.csv') if r['group']=='C_year' and '2014'<=r['date']<='2021']
    if len(jobs)!=8:raise ValueError('C annual roster')
    archive=rows(OUT/'archives.csv')
    from inventory import digest
    def verify_member(r):
        p=Path(r['path'])
        return p.stat().st_size==int(r['bytes']) and digest(p)==r['sha256']
    with ThreadPoolExecutor(6) as pool:
        good=sum(pool.map(verify_member,archive))
        a=list(pool.map(annual,jobs))
        r=list(pool.map(rainfall,range(1,13)))
    report=dict(archives=len({row['archive'] for row in archive}),members=len(archive),members_verified=good,
                annual=a,windows_row_col=windows,side=128,rainfall=r,
                r_grid_positions=sum(x['positions'] for x in r),r_complete=sum(x['complete'] for x in r),
                r_mismatch=sum(x['N_different']+x['R_different'] for x in r))
    save(OUT/'checks/seed_recheck.json',report)
    print(report)
    if good!=len(archive) or report['r_mismatch']:raise RuntimeError('Check inputs and R means')
