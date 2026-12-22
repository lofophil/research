"""Offline, relative paths only. Resume after verifying size, mtime and expected hash."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv, hashlib, json, os, time
RUN = "R-20261220-225634"
BASE = Path("08_Results") / RUN / "data"
OUT = Path("02_Processed_Data") / RUN
REQ = Path("00_Requirements") / RUN
CODE = Path("04_Code") / RUN / "data"
RAW = Path("01_Raw_Data")

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def save(p, obj):
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    os.replace(tmp,p)

def table(p,rows,fields=None):
    tmp=p.with_suffix(p.suffix+".tmp")
    with tmp.open("w",encoding="utf-8",newline="") as stream:
        w=csv.DictWriter(stream,fieldnames=fields or list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp,p)

def rows(p):
    with p.open(encoding="utf-8",newline="") as f:
        return list(csv.DictReader(f))

def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        while buf:=f.read(4*1024**2):
            h.update(buf)
    return h.hexdigest()

def inputs():
    log=read(BASE/"download_log.json")
    plan=read(BASE/"downloads.json")
    assert log["run"]==RUN and not log["not_used"] and not log["skipped"],"Changed exclusions, stop before reading raw files"
    a={r["path"]:r for r in plan["files"]}
    b={r["path"]:r for r in log["files"]}
    assert len(a)==len(plan["files"])==len(b)==len(log["files"]) and set(a)==set(b)
    assert sum(r["bytes"] for r in b.values())==log["total_bytes"]
    result=[]
    for path,r in b.items():
        p=Path(path)
        assert p.as_posix()==path and p.is_relative_to(RAW) and ".." not in p.parts
        assert all(a[path].get(k)==r.get(k) for k in ["url","bbox"]) and r["status"]=="done",path
        assert not a[path]["sha256"] or a[path]["sha256"]==r["sha256"]
        result.append(dict(path=path,source=p.parts[1],bytes=r["bytes"],sha256=r["sha256"]))
    return result

def verify(r):
    p=Path(r["path"])
    try:
        sha=digest(p)
        s=p.stat()
        same=(s.st_size,s.st_mtime_ns)==(r["size"],r["mtime_ns"])
        return dict(**r,observed_sha256=sha,check="ok" if same and sha==r["sha256"] else "mismatch")
    except OSError as e:
        return dict(**r,observed_sha256="",check=str(e))

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    t=time.monotonic()
    items=inputs()
    for r in items:
        p=Path(r["path"])
        if not p.resolve().is_relative_to(RAW.resolve()):raise ValueError(p)
        s=p.stat() if p.is_file() else None
        r.update(size=s.st_size if s else -1,mtime_ns=s.st_mtime_ns if s else 0)
    table(OUT/"sizes.csv",items)
    bad=[r for r in items if r["size"]!=r["bytes"]]
    print("paths",len(items),"bytes",sum(r["size"] for r in items),"missing/wrong size",len(bad),flush=True)
    if bad:raise ValueError(bad[:3])
    folder=OUT/"hash_parts"
    folder.mkdir(exist_ok=True)
    groups={}
    for r in items:
        p=Path(r["path"])
        key="_".join(p.parts[1:-1])
        groups.setdefault(key,[]).append(r)
    checked=[]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for key,group in sorted(groups.items(),key=lambda pair:pair[0].startswith("DEA")):
            piece=folder/(key+".csv")
            prior={r["path"]:r for r in rows(piece) if r["check"]=="ok"} if piece.exists() else {}
            need=[r for r in group if not all(prior.get(r["path"],{}).get(k)==str(v) for k,v in r.items())]
            prior.update({v["path"]:v for v in pool.map(verify,need)})
            part=[prior[r["path"]] for r in group]
            table(piece,part)
            checked.extend(part)
            if len(checked)//2500!=(len(checked)-len(part))//2500 or key=="CSIRO_TC":
                print(len(checked),key,round(time.monotonic()-t,1),flush=True)
    table(OUT/"inventory.csv",checked)
    bad=[r["path"] for r in checked if r["check"]!="ok"]
    print("hashed",len(checked),"failed",len(bad),bad[:5],flush=True)
    if bad:raise RuntimeError("Hash mismatch")
if __name__=="__main__": main()
