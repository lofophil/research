"""Recheck actual bytes against both the download log and the first inventory.
Fresh run by default. Use --resume only within the same interrupted recheck.
No raster values are decoded. Checkpoints are private to this run's scratch folder.
"""
from pathlib import Path
import sys, time
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import (RUN, BASE, RAW, OUT, read, rows, save, digest, inputs, verify,
                       ThreadPoolExecutor, table)
from collections import Counter
from datetime import datetime, timezone

def main():
    if sys.flags.optimize:
        raise RuntimeError("Run without -O")
    work=Path('12_Logs')/RUN/'scratch'/'data_recheck'
    work.mkdir(exist_ok=True, parents=True)
    start=time.monotonic()
    items=sorted(inputs(),key=lambda r:r['path'])
    ref=rows(OUT/'inventory.csv')
    old={r['path']:r for r in ref}
    if len(items)!=len(old) or len(ref)!=len(old):
        raise ValueError("Inventory differs from download log")
    for r in items:
        p=Path(r['path'])
        if not p.resolve().is_relative_to(RAW.resolve()):
            raise ValueError(p)
        s=p.stat()
        r.update(size=s.st_size,mtime_ns=s.st_mtime_ns)
        prev=old[r['path']]
        if (any(prev[k]!=str(v) for k,v in r.items()) or prev['check']!='ok'
            or prev['observed_sha256']!=r['sha256'] or r['size']!=r['bytes']):
            raise ValueError(p)
    print('Reconciled paths and sizes',len(items),round(time.monotonic()-start,2),flush=True)
    parts=[]
    with ThreadPoolExecutor(max_workers=10) as pool:
        for i in range(0,len(items),500):
            block=items[i:i+500]
            part=work/f'{i:06}.csv'
            cache={r['path']:r for r in rows(part)} if '--resume' in sys.argv and part.is_file() else {}
            todo=[r for r in block if cache.get(r['path'])!=old[r['path']]]
            for got in pool.map(verify,todo):
                if got['check']!='ok':
                    raise ValueError(got['path'])
                cache[got['path']]=got
            records=[cache[r['path']] for r in block]
            table(part,records)
            parts.append(dict(first=i,count=len(block),reread=len(todo),sha256=digest(part)))
            if i%5000==0:
                print(i+len(block),round(time.monotonic()-start,2),flush=True)
    log=read(BASE/'download_log.json')
    result=dict(run=RUN,utc=datetime.now(timezone.utc).isoformat(),planned=len(items),
                done=len(log['files']),skipped=len(log['skipped']),not_used=len(log['not_used']),
                bytes=log['total_bytes'],by_source=Counter(r['source'] for r in items),
                manual=[dict(path=m['path'],required=m['required'],exists=Path(m['path']).is_file()) for m in log['manual']],
                sha256_checked=sum(p['count'] for p in parts),mismatches=0,
                inventory_sha256=digest(OUT/'inventory.csv'),log_sha256=digest(BASE/'download_log.json'),
                plan_sha256=digest(BASE/'downloads.json'),chunks=parts)
    save(OUT/'checks'/'raw_recheck.json',result)
    print('Verified',result['sha256_checked'],result['bytes'],round(time.monotonic()-start,2),flush=True)

if __name__=='__main__':
    main()
