import sys
"""Seal this step only. --revise takes the exact previous manifest digest, preserving both old indexes."""
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from inventory import *
from fusion_prepare import internal
from datetime import datetime,timezone

MANIFEST=OUT/"SHA256.csv"
SEAL=OUT/"freeze.json"

def files():
    listing=[BASE/k for k in ("downloads.json","download_log.json","data_sources.md","data_card.md")]
    listing.extend(REQ/k for k in ("protocol.md","protocol.json"))
    listing.extend(CODE.glob("*.py"))
    listing.append(CODE/"README.md")
    listing.extend(p for p in OUT.rglob("*") if p.is_file() and p not in [MANIFEST,SEAL])
    assert not any(p.suffix in (".tmp",".part") for p in listing)
    return sorted(listing,key=lambda p:p.as_posix())

def fingerprint(p):
    return dict(path=p.as_posix(),bytes=str(p.stat().st_size),sha256=digest(p))

def main():
    if sys.flags.optimize:raise RuntimeError("Assertions must be enabled")
    import argparse, shutil
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--verify",action="store_true")
    mode.add_argument("--revise",metavar="PRIOR_MANIFEST_SHA256")
    args=parser.parse_args()
    if args.revise:
        previous=read(SEAL)
        if previous["run"]!=RUN or previous["sha256"]!=args.revise or digest(MANIFEST)!=args.revise:
            raise ValueError("Prior seal does not match")
        archive=OUT/"previous_manifests"/args.revise
        archive.mkdir(parents=True,exist_ok=True)
        for p in (SEAL,MANIFEST):
            dst=archive/p.name
            if not dst.exists():shutil.copyfile(p,dst)
            if digest(dst)!=digest(p):raise ValueError(dst)
    rights=read(OUT/"fusion_rights.json")
    checks=OUT/"checks"
    raw=read(checks/"raw_recheck.json")
    assert raw["mismatches"]==0 and raw["sha256_checked"]==len(inputs())
    for k,p in (("inventory_sha256",OUT/"inventory.csv"),("log_sha256",BASE/"download_log.json"),("plan_sha256",BASE/"downloads.json")):
        assert raw[k]==digest(p),p
    # The licence is still unconfirmed. internal() checks the registered decision against its source file.
    assert rights["status"]=="unconfirmed" and rights["release_allowed"] is False and rights["research_processing_authorised"] is False
    assert rights["licence_statement"] is None and rights["proof_sha256"] is None
    fusion=OUT/"fusion_500m"
    months=[f"{y}-{m:02d}" for y in range(2016,2024) for m in range(1,13)]
    assert read(fusion/"authorisation.json")==internal() and not (fusion/"licence.json").exists()
    assert sorted(p.stem for p in fusion.glob("*.tif"))==months
    hold,made,again=(read(checks/f"{k}.json") for k in ("fusion_hold","fusion_500m","fusion_recompute"))
    assert hold["prepared"]==96 and all(hold[k] is True for k in hold if k.endswith(("_denied","_accepted")))
    assert made["months"]==96 and made["excluded_cells_with_values"]==0 and made["pixel_counts_equal_fusion_codes"] is True
    assert {"2016-09","2022-10"}<={r["month"] for r in again["months"]} and len(again["months"])>=4 and again["max_abs_points"]<0.5
    assert read(checks/"fusion_codes.json")["rule"]=="missing" and read(checks/"fusion_self_test.json")["different"]==0
    assert read(checks/"development.json")["excluded_cells_with_values_500m"]==0 and read(checks/"development.json")["fusion_checked"]==96
    index=rows(OUT/"development.csv")
    assert [r["month"] for r in index]==months and all(r["fusion_status"]=="internal_analysis_only" for r in index)
    assert read(checks/"viirs_recompute.json")["different"]==0 and read(checks/"seed_recheck.json")["r_mismatch"]==0
    assert (OUT/"data_decisions.json").is_file()
    listing=files()
    assert (OUT/"qc.json").is_file() and (OUT/"summary.json").is_file()
    assert not any(p.name.endswith("errors.csv") for p in listing)
    for r in rows(OUT/"inventory.csv"):
        info=Path(r["path"]).stat()
        if info.st_size!=int(r["size"]) or info.st_mtime_ns!=int(r["mtime_ns"]) or r["check"]!="ok":
            raise ValueError("Raw file changed: "+r["path"])
    with ThreadPoolExecutor(max_workers=48) as pool:
        data=list(pool.map(fingerprint,listing))
    if SEAL.exists() and not args.revise:
        seal=read(SEAL)
        assert seal["run"]==RUN and seal["entries"]==len(data) and seal["raw_index_sha256"]==raw["inventory_sha256"]
        assert digest(MANIFEST)==seal["sha256"] and rows(MANIFEST)==data
        print("unchanged",seal)
    else:
        if args.verify:raise FileNotFoundError(SEAL)
        if args.revise:
            now={r["path"]:r for r in data}
            permitted={p.as_posix() for p in (BASE/"data_card.md",
                    *(OUT/k for k in ("summary.json","development.csv","months.csv","fusion_rights.json","data_decisions.json",
                      "checks/fusion_self_test.json","checks/development.json","checks/fusion_hold.json")),
                    *(CODE/k for k in ("README.md","freeze.py","fusion_prepare.py","summary.py","development.py","prepare.py")))}
            unexpected=[r["path"] for r in rows(MANIFEST) if r!=now.get(r["path"]) and r["path"] not in permitted]
            if unexpected:raise ValueError(unexpected[:10])
        table(MANIFEST,data)
        seal=dict(run=RUN,utc=datetime.now(timezone.utc).isoformat(),status="development data complete, 2016-01 to 2023-12",
                  restriction="CSIRO 融合产品：许可未确认，仅限内部分析，不得分发，投稿前确认",
                  previous_manifest_sha256=args.revise,scope="data only, no protocol, threshold, formula or test release",
                  manifest=MANIFEST.as_posix(),entries=len(data),sha256=digest(MANIFEST),
                  raw_index_sha256=digest(OUT/"inventory.csv"),raw_files=len(rows(OUT/"inventory.csv")))
        save(SEAL,seal)
        print(seal)
if __name__=="__main__":main()
