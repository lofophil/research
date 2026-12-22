"""Snapshot public metadata indicators only. No external raster downloads or login.
Indicators never grant rights. A confirmed licence must be recorded separately.
"""
from pathlib import Path
import sys, json, re, hashlib
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import BASE, OUT, RAW, read, rows, save, ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from xml.etree import ElementTree
import os
os.environ.update(GDAL_PAM_ENABLED="NO", PROJ_NETWORK="OFF")
import rasterio

ROOT="https://eo-data.csiro.au/remotesensing/landsat-s2-fc/"
PATTERN=r"LS_S2_FC_\d{4}_\d\d_AUST_TC\.tif"
EXP="https://explorer.csiro.easi-eo.solutions/"
OWS="https://ows.csiro.easi-eo.solutions/"
META={
  "index":ROOT,
  "first_head":ROOT+"LS_S2_FC_2016_01_AUST_TC.tif",
  "last_development_head":ROOT+"LS_S2_FC_2023_12_AUST_TC.tif",
  "agriculture":"https://www.agriculture.gov.au/abares/aclump/land-cover/ground-cover-monitoring-for-australia",
  "wms":OWS+"wms?service=WMS&version=1.3.0&request=GetCapabilities",
  "wcs":OWS+"wcs?service=WCS&version=2.0.1&request=GetCapabilities",
  "coverage_description":OWS+"wcs?service=WCS&version=2.0.1&request=DescribeCoverage&coverageId=ls_s2_fc_tc",
  "rapp":"https://map.geo-rapp.org/init/catalog.json",
  "manual":"https://eo-data.csiro.au/remotesensing/rapp-help/disclaimer/",
  "copyright":"https://www.csiro.au/en/about/Policies/Legal/Copyright",
  "stac":EXP+"stac/collections/ls_s2_fc_c3",
  "audit":EXP+"audit/product-overview",
  "odc":EXP+"products/ls_s2_fc_c3.odc-product.yaml",
  "stac_item":EXP+"stac/collections/ls_s2_fc_c3/items?limit=1",
  "mcd43a4":EXP+"stac/collections/lpdaac_mcd43a4v061_nbar",
  "stac_implementation":"https://raw.githubusercontent.com/opendatacube/datacube-explorer/develop/cubedash/_stac.py",
  "basin":"https://researchdata.edu.au/australias-river-basins-1997/3408915",
  "factor_units":"https://datasets.seed.nsw.gov.au/dataset/modelled-hillslope-erosion-over-new-south-wales/resource/data_quality_report/pdf",
}
MARK=r"licen[cs]e|copyright|creativecommons|terms of use|CC[ -]BY|attribution"
def probe(item):
    key,url=item
    method="HEAD" if key.endswith("_head") else "GET"
    r=dict(id=key,url=url,method=method,utc=datetime.now(timezone.utc).isoformat())
    try:
        with urlopen(Request(url,method=method),timeout=35) as response:
            r.update(http=response.status,content_type=response.headers.get_content_type())
            if method=="HEAD":
                r.update(remote_size=int(response.headers.get("Content-Length",0)),
                         rights_headers=[k for k in ("Link","License","Copyright") if response.headers.get(k)])
                return r
            data=response.read(8_000_001)
            if len(data)>8_000_000:raise ValueError("Metadata size")
            s=data.decode("utf-8","ignore")
            r.update(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
            if key!="factor_units":
                r["rights_word_hits"]=len(re.findall(MARK,s,re.I))
            if key=="index":
                names=set(re.findall(PATTERN,s))
                r.update(listed=len(names),listed_local_names=len(names & local))
            if key=="agriculture":r["links_national_index"]=ROOT.rstrip("/") in s
            if key in ("wms","wcs","coverage_description"):
                xml=ElementTree.fromstring(data)
                r["access_constraints"]=[x.text for x in xml.findall(".//{*}AccessConstraints")]
                r["mentions_tc"]="ls_s2_fc_tc" in s
            if key=="audit":
                for tr in re.findall(r'<tr\b.*?</tr>',s,re.S):
                    for name in ('ls_s2_fc_c3','lpdaac_mcd43a4v061_nbar'):
                        if name in tr:
                            r[name+"_missing_license"]=bool(re.search(r'missing-license.>\s*None\s*</td>',tr))
            if key=="stac_item":
                item=json.loads(data)["features"][0]
                tc=item["assets"]["tc"]["href"].split("?")[0]
                r.update(id_sample=item["id"],assets=sorted(item["assets"]),tc_filename=tc.rsplit("/",1)[-1],
                         tc_in_national_directory=tc.startswith(ROOT),item_license=item.get("license"))
            if key in ("stac","mcd43a4"):
                c=json.loads(data)
                r.update(collection=c.get("id"),collection_license=c.get("license"),
                         national_directory_named=ROOT.rstrip("/") in s)
            if key=="rapp":r["mentions_tc"]="ls_s2_fc_tc" in s
            if key=="manual":
                r.update(publication="this publication" in s.lower(),cc_by_4="CC BY 4.0" in s,
                         national_directory_named=ROOT.rstrip("/") in s)
            if key=="stac_implementation":r["default_license_supported"]="CUBEDASH_DEFAULT_LICENSE" in s
            if key=="basin":r.update(pid="dataset/ga/42343" in s,cc_by_4="Creative Commons Attribution 4.0" in s)
    except HTTPError as ex:r["http"]=ex.code
    except Exception as ex:r["error"]=type(ex).__name__
    return r

if __name__=="__main__":
    if read(BASE/"download_log.json")["not_used"]:
        raise RuntimeError("Exclusion list changed")
    local={Path(r["path"]).name for r in rows(OUT/"inventory.csv") if r["source"]=="CSIRO_TC"}
    if not all(re.fullmatch(PATTERN,n) for n in local) or len(local)!=131:raise ValueError("Unexpected series")
    tags={}
    for n in sorted(local):
        with rasterio.open(RAW/"CSIRO_TC"/n) as ds:
            found={k for b in (0,1) for k,v in ds.tags(b).items() if re.search(MARK,k+' '+v,re.I)}
            if found:tags[n]=sorted(found)
    output=OUT/"checks/source_evidence.json"
    previous={r["id"]:r for r in read(output)["web"]} if output.exists() and "--resume" in sys.argv else {}
    todo=[(k,v) for k,v in META.items() if k not in previous or (k=="audit" and
          "ls_s2_fc_c3_missing_license" not in previous[k]) or previous[k].get('http') in (None,503)]
    with ThreadPoolExecutor(6) as pool:
        for row in pool.map(probe,todo):
            if row.get("http")==200 or row["id"] not in previous or previous[row["id"]].get("http")!=200:
                previous[row["id"]]=row
    web=[previous[k] for k in META]
    result=dict(local_headers=len(local),default_and_band1_rights_keys=tags,web=web,
                scope="Metadata only. No automatic licence inference from access, absence of terms or service defaults.")
    save(output,result)
    print([(r["id"],r.get("http")) for r in web])
    print([r for r in web if r["id"] in ("odc","stac_item","mcd43a4","audit")])
