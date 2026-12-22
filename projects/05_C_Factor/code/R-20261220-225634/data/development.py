"""Create safe model input index. Verify spatial masks with no model or inter-product differences.
Inputs are the staged products, never the raw test files. Each completed month is resumable.
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from grid30 import OUT, SP, V_TR, V_H, V_W, V_CRS, rows, read, save, table, rio, np, eligible, ThreadPoolExecutor, REQ
from v310 import write
from fusion_prepare import RAW, RULE, internal, DEST as FUSION

def require(ok, where):
    if not ok:raise ValueError(str(where))

dest=OUT/'V310_fit'
def grid(d,n,nd):
    require((d.shape,d.transform,d.crs,d.count,d.nodata)==((V_H,V_W),V_TR,V_CRS,n,nd),d.name)

def process(m):
    fit=m<'2022-01'
    ok=fit_ok if fit else select_ok
    band=5 if fit else 6
    v=ref[m]
    require(v['version']==('C6' if fit else 'C61'),m)
    src=Path(v['path'])
    require(src==OUT/'V310_development'/f"{m}_{v['version']}.tif",src)
    with rio.open(src) as d:
        grid(d,1,255)
        a=d.read(1)
    require(not np.any((a!=255)&~select_ok),src)
    if fit:
        a[~ok]=255
        src=dest/src.name
        if not src.exists():write(src,a[None],['V310 C6 total cover percent, fit only, 5 km exclusion'],255)
        with rio.open(src) as d:
            grid(d,1,255)
            require(np.array_equal(a,d.read(1)),src)
    vn=int(np.count_nonzero(a!=255))
    require(vn==int(v['fit_geography_valid' if fit else 'valid']),src)
    require(not np.any(((a>100)&(a!=255))|((a!=255)&~ok)),src)
    dea=OUT/'DEA_500m'/f'{m}.tif'
    meta=read(dea.with_suffix('.json'))
    require(meta['month']==m and meta['eligible_cells']==ok.sum(),dea)
    with rio.open(dea) as d:
        grid(d,7,-9999)
        for k in (1,3,5):
            gc,f=d.read([k,k+1])
            require(np.all(gc[~ok]==-9999) and np.all(f[~ok]==-9999),dea)
            require(np.all((f[ok]>=0)&(f[ok]<=1)),dea)
            require(np.array_equal(gc!=-9999,f>0),dea)
            require(not np.any((gc!=-9999)&((gc<0)|(gc>100)|~np.isfinite(gc))),dea)
            if k==1:
                counts={q:int((f>=q/100).sum()) for q in (50,70,90)}
                require(all(counts[q]==meta[f'cells_ge{q}'] for q in counts),dea)
        require(np.all(d.read(7)[~ok]==-9999),dea)
    fine=OUT/'DEA_30m'/f'{m}.tif'
    with rio.open(fine) as d:
        require(d.count==5 and d.crs.to_epsg()==3577 and d.res==(30,30) and d.nodata==255,fine)
    # CSIRO fusion product, internal analysis only. Band 1 needs band 2 >= 0.70, as for DEA.
    fus=FUSION/f'{m}.tif'
    meta=read(fus.with_suffix('.json'))
    raw=RAW/'CSIRO_TC'/f"LS_S2_FC_{m.replace('-','_')}_AUST_TC.tif"
    require((meta['month'],meta['source'],meta['split_band'],meta['rule'],meta['eligible_cells'])==(m,raw.as_posix(),band,RULE,ok.sum()),fus)
    with rio.open(fus) as d:
        grid(d,4,-9999)
        gc,f,high,n=d.read()
        require(all(np.all(x[~ok]==-9999) for x in (gc,f,high,n)),fus)
        require(np.all((f[ok]>=0)&(f[ok]<=1)) and np.all(n[ok]>0) and np.all((high[ok]>=0)&(high[ok]<=n[ok])),fus)
        require(np.array_equal(gc!=-9999,f>0),fus)
        require(not np.any((gc!=-9999)&((gc<0)|(gc>100)|~np.isfinite(gc))),fus)
        fcounts={q:int((f>=q/100).sum()) for q in (50,70,90)}
        require(all(fcounts[q]==meta[f'cells_ge{q}'] for q in fcounts),fus)
    with rio.open(raw) as d:
        require(d.count==1 and d.crs.to_epsg()==3577 and d.res==(30,30) and d.nodata==255 and d.dtypes==('uint8',),raw)
    viirr=''
    vn01=vn0=''
    if m>='2018-01':
        viirr=OUT/'VJ143IA4_V310grid'/f'{m}.tif'
        with rio.open(viirr) as d:
            grid(d,10,-32768)
            require(d.scales==(0.0001,0.0001,0.0001,1.,1.)*2,viirr)
            for k in [1,6]:
                vals=d.read(list(range(k,k+5)))
                require(np.all(vals[:,~ok]==-32768),viirr)
                good=vals[-1]>0
                require(np.all((vals[:3,good]>=0)&(vals[:3,good]<=10000)),viirr)
                require(np.all(vals[:4,~good]==-32768),viirr)
                require(int(good.sum())==int(vj[m]['valid01' if k==1 else 'valid0']),viirr)
                if k==1:vn01=int(good.sum())
                else:vn0=int(good.sum())
    return dict(month=m,stage='fit' if fit else 'selection',split_band=band,eligible=int(ok.sum()),
                v310=src.as_posix(),v310_valid=vn,dea_30m=fine.as_posix(),dea_500m=dea.as_posix(),
                dea_ge50=counts[50],dea_ge70=counts[70],dea_ge90=counts[90],
                vj143ia4=viirr.as_posix() if viirr else '',viirs_qa01=vn01,viirs_qa0=vn0,
                fusion_500m=fus.as_posix(),fusion_ge50=fcounts[50],fusion_ge70=fcounts[70],fusion_ge90=fcounts[90],
                fusion_30m_raw=raw.as_posix(),fusion_30m_rule=RULE+' (fusion_prepare.decode)',
                fusion_30m_mask=f'split.tif band {band} > 0 and landuse.tif > 0 (grid30.eligible({band}))',
                fusion_status='internal_analysis_only')

if __name__=='__main__':
    plan=read(REQ/'protocol.json')['splits']
    held={r['BNAME'] for r in rows(SP/'basins.csv') if r['held']=='True'}
    require(held=={i.upper()+' RIVER' for i in plan['held_out_basins']},held)
    with rio.open(SP/'split.tif') as d:
        touched=d.read(3)>0
        buffer=d.read(4)>0
    fit_ok,select_ok=eligible(5)>0,eligible(6)>0
    require(not np.any(fit_ok&(~select_ok|buffer)) and not np.any(select_ok&touched),'spatial masks')
    ref={r['month']:r for r in rows(OUT/'V310_development.csv') if r['primary']=='1'}
    vj={r['month']:r for r in rows(OUT/'VJ143IA4_V310grid.csv')}
    months=[f'{y}-{i:02d}' for y in range(2016,2024) for i in range(1,13)]
    require(sorted(vj)==months[24:],'VIIRS months')
    require(sorted(k for k in ref if k>='2016')==months,'V310 months')
    require(read(FUSION/'authorisation.json')==internal(),'fusion results do not match the registered internal decision')
    require(sorted(p.stem for p in FUSION.glob('*.tif'))==months,'fusion months')
    dest.mkdir(exist_ok=True)
    with ThreadPoolExecutor(32) as pool:
        result=list(pool.map(process,months))
    require(sorted(p.name for p in dest.glob('*.tif'))==[m+'_C6.tif' for m in months[:72]],'fit files')
    table(OUT/'development.csv',result)
    counts={}
    for sw in plan['hypothetical_switches']:
        s=[r for r in result if r['stage']=='fit' and r['month']<sw['month']]
        counts[sw['id']]=dict(cutoff=sw['month'],dea=len(s),fusion=sum(bool(r['fusion_500m']) for r in s),viirs=sum(bool(r['vj143ia4']) for r in s))
    require([c['fusion'] for c in counts.values()]==[50,68,72,72],'fusion months before each switch')
    report=dict(held=sorted(held),fit_cells=int(fit_ok.sum()),selection_cells=int(select_ok.sum()),
                fit_files=len(list(dest.glob('*.tif'))),v310_checked=len(result),dea_checked=len(result),fusion_checked=len(result),
                viirs_checked=sum(bool(r['vj143ia4']) for r in result),
                excluded_cells_with_values_500m=0,scope='Primary 2016–2023 V310, DEA (7 bands), CSIRO fusion (4 bands), VJ143IA4 (10 bands). DEA and fusion 30 m headers only.',
                fit_by_switch=counts,last=result[-1]['month'],test_rows=0)
    save(OUT/'checks/development.json',report)
    print(report)
