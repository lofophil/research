"""Save public, non-personal provenance fields for conflicting FC and WO files."""
from inventory import *
from http.client import HTTPSConnection
import re
from datetime import datetime,timezone
HOST="dea-public-data.s3.ap-southeast-2.amazonaws.com"
def main():
    dest=OUT/"dea_conflicts.json"
    if dest.exists():
        print([(r["file"],r["eo:platform"]) for r in read(dest)])
        return
    lookup={r["path"]:r["url"] for r in read(BASE/"downloads.json")["files"] if r["path"].startswith("01_Raw_Data/DEA/")}
    mismatch=[r for p in sorted((OUT/"dea_qc").glob("*.csv")) for r in rows(p) if r["grid_match"]!="True"]
    result=[]
    for r in mismatch:
        for band in ["bs","water"]:
            url=lookup[r[band]].rsplit("_",1)[0]+".odc-metadata.yaml"
            assert url.startswith("https://"+HOST+"/derivative/")
            conn=HTTPSConnection(HOST,timeout=25)
            conn.request("GET",url.split(HOST)[1],headers={"User-Agent":"NSW-cover-research/1.0"})
            res=conn.getresponse()
            assert res.status==200
            data=res.read(200001)
            assert len(data)<200001
            item=dict(file=r[band],source=url,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),utc=datetime.now(timezone.utc).isoformat())
            for key in ["eo:platform","datetime","landsat:landsat_scene_id","landsat:landsat_product_id"]:
                item[key]=re.search("^  "+key+": (.+)$",data.decode(),flags=re.MULTILINE)[1]
            result.append(item)
    save(dest,result)
    print([(r["file"],r["eo:platform"]) for r in result])
if __name__=="__main__":main()
