"""Public ABS supplement. No login, redirects or credentials. Archive retained locally."""
from inventory import *
from zipfile import ZipFile
from datetime import datetime,timezone
from http.client import HTTPSConnection
from urllib.parse import urlsplit
URL="https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs/edition-3-july-2021-june-2026/access-and-downloads/digital-boundary-files/STE_2021_AUST_SHP_GDA2020.zip"

def main():
    dest=OUT/"ABS"
    dest.mkdir(exist_ok=True)
    u=urlsplit(URL)
    p=dest/Path(u.path).name
    manifest=dest/"source.json"
    if not p.exists():
        conn=HTTPSConnection(u.hostname,timeout=90)
        conn.request("GET",u.path,headers={"User-Agent":"NSW-cover-research/1.0 (public ASGS boundary download)","Accept":"application/zip,*/*"})
        res=conn.getresponse()
        if res.status!=200:raise OSError(res.status)
        buf=res.read(50000001)
        if len(buf)>50000000 or buf[:2]!=b"PK":raise ValueError("Unexpected archive")
        with p.open("xb") as f:f.write(buf)
        save(manifest,dict(source=URL,license="CC BY 4.0",credit="Australian Bureau of Statistics, ASGS Edition 3, 2021 STE, GDA2020",utc=datetime.now(timezone.utc).isoformat(),bytes=len(buf),sha256=digest(p)))
    assert digest(p)==read(manifest)["sha256"]
    with ZipFile(p) as z:
        for info in z.infolist():
            if info.is_dir():continue
            name=Path(info.filename)
            assert name.name==info.filename and ":" not in info.filename and (dest/name).resolve().is_relative_to(dest.resolve())
            (dest/name).write_bytes(z.read(info))
    print(read(manifest),[v.name for v in dest.glob("*.shp")])
if __name__=="__main__":main()
