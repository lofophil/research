"""CSIRO fusion product: 500 m mean cover and valid fraction for 2016-01 to 2023-12.

Two ways to be allowed to read the national files. Neither opens the test period.
    python -I fusion_prepare.py --internal
        Phil's decision of 2026-12-23 registered in fusion_rights.json#internal_analysis: internal analysis only, no
        distribution, licence to be confirmed before submission. This is not a CSIRO licence.
    python -I fusion_prepare.py --licence 01_Raw_Data/CSIRO_requested/CSIRO_GA_reply.pdf
        A documented CSIRO authorisation whose hash is registered in fusion_rights.json.
    python -I fusion_prepare.py --self-test 2019-09
        The same aggregation on the DEA 30 m composite must reproduce the DEA 500 m file exactly.
    python -I fusion_prepare.py --check-hold
        Refusals still work: unrelated proof, altered registration, wrong file, test month.

Code rule (checks/fusion_codes.json, data_decisions.json): 0-100 are cover, every code above 100 is missing. Apply
decode() whenever the raw 30 m files are read directly, together with the mask of the period. The number of 101-110
pixels per cell is kept in band 3 so that clipping them to 100 can be tested as a sensitivity analysis:
    clipped mean = (band1 * valid + 100 * band3) / (valid + band3), with valid = band2 * band4.
"""
import sys, re, argparse, copy
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from grid30 import *
from rasterio.windows import Window
from concurrent.futures import ProcessPoolExecutor
DEST = OUT / "fusion_500m"
PROOF = RAW / "CSIRO_requested/CSIRO_GA_reply.pdf"
DECISION = Path("12_Logs") / RUN / "agents/07_data.answer4.prompt.md"
DECISION_SHA256 = "10cac4a4abfe6e4cf5c9bd8a1a7e916baad6e97c4c1bb4aad82519be676664bf"
PRODUCT = "LS_S2_FC_YYYY_MM_AUST_TC.tif"
RULE = "0-100 cover; 101-255 missing"
BANDS = ["mean cover percent", "valid area fraction", "30 m pixels coded 101-110 (missing in band 1)", "30 m pixels in cell"]


def decode(a):
    """Raw 30 m values to cover percent, 255 missing."""
    return np.where(a <= 100, a, 255).astype("uint8")


def authorisation(proof):
    rights=read(OUT/"fusion_rights.json")
    if (proof != PROOF or rights.get("run") != RUN or
        rights.get("expected_reply") != PROOF.as_posix() or
        rights.get("product") != PRODUCT or
        rights.get("status") != "confirmed" or
        rights.get("research_processing_authorised") is not True or
        not rights.get("licence_statement") or
        not re.fullmatch("[0-9a-f]{64}",rights.get("proof_sha256") or "")):
        raise PermissionError("National GeoTIFF research rights have not been documented")
    if not proof.resolve().is_relative_to(RAW.resolve()) or not proof.is_file():
        raise PermissionError("Missing in-project licence evidence")
    if digest(proof)!=rights["proof_sha256"]:
        raise PermissionError("Licence evidence has changed")
    return dict(basis="csiro_licence",path=proof.as_posix(),sha256=rights["proof_sha256"],
                statement=rights["licence_statement"],policy_sha256=digest(OUT/"fusion_rights.json"))


def internal(rights=None):
    """Phil's registered decision. The licence itself must still be recorded as unconfirmed."""
    rights = rights or read(OUT / "fusion_rights.json")
    r = rights.get("internal_analysis") or {}
    if (rights.get("run") != RUN or rights.get("product") != PRODUCT or rights.get("status") != "unconfirmed" or
            rights.get("release_allowed") is not False or r.get("approved") is not True or r.get("is_csiro_licence") is not False or
            not r.get("statement") or not r.get("scope") or not r.get("conditions") or
            r.get("source") != DECISION.as_posix() or r.get("source_sha256") != DECISION_SHA256):
        raise PermissionError("Internal analysis has not been registered")
    line = f"- [数据质检与预处理 决定 {r.get('decided_local')}] {r['statement']}"
    if not DECISION.is_file() or digest(DECISION) != DECISION_SHA256 or line not in DECISION.read_text(encoding="utf-8").splitlines():
        raise PermissionError("The registered decision does not match its source")
    return dict(basis="internal_analysis_only", licence_status="unconfirmed", path=r["source"], sha256=DECISION_SHA256, statement=r["statement"],
                decided_local=r["decided_local"], scope=r["scope"], conditions=r["conditions"], policy_sha256=digest(OUT / "fusion_rights.json"),
                code_rule=RULE, code_evidence_sha256=digest(OUT / "checks/fusion_codes.json"))


def granted(basis):
    if basis == "internal":
        return internal()
    if basis == "licence":
        return authorisation(PROOF)
    raise PermissionError("No basis given for reading the fusion product")


def development_jobs():
    by_month={}
    for r in inputs():
        if r["source"]!="CSIRO_TC":
            continue
        p=Path(r["path"])
        match=re.fullmatch(r"LS_S2_FC_(\d{4})_(0[1-9]|1[0-2])_AUST_TC\.tif",p.name)
        if not match or p.parent!=RAW/"CSIRO_TC" or not p.resolve().is_relative_to(RAW.resolve()):
            raise ValueError(p)
        month="-".join(match.groups())
        if month in by_month:raise ValueError(month)
        by_month[month]=p
    expected=[f"{y}-{m:02d}" for y in range(2016,2027) for m in range(1,13) if (y,m)<(2026,12)]
    if sorted(by_month)!=expected:raise ValueError("National file schedule has changed")
    return [(by_month[m],m) for m in expected if m<"2024-01"]


@njit(nogil=True)
def add(a, nr, nc, elig, r0, c0, agg):
    for y in range(a.shape[0]):
        for x in range(a.shape[1]):
            r, c = locate(nr, nc, y, x)
            if r < 0 or c < 0 or r >= elig.shape[0] or c >= elig.shape[1] or elig[r, c] == 0:
                continue
            g = agg[r - r0, c - c0]
            g[0] += 1
            v = a[y, x]
            if v <= 100:
                g[1] += v
                g[2] += 1
            elif v <= 110:
                g[3] += 1
            elif v != 255:
                g[4] += 1


def aggregate(path, month, basis=None):
    """Bands of BANDS and the totals [pixels, sum, valid, 101-110, 111-254]."""
    if not re.fullmatch(r"(201[6-9]|202[0-3])-(0[1-9]|1[0-2])",month):
        raise ValueError("Only development months are allowed")
    path=Path(path)
    if path != OUT / f"DEA_30m/{month}.tif":
        granted(basis)
        if path != RAW/"CSIRO_TC"/("LS_S2_FC_"+month.replace("-","_")+"_AUST_TC.tif"):
            raise ValueError("Source and month differ")
    elig = eligible(5 if month < "2022" else 6)
    total = np.zeros((V_H, V_W, 5), "int64")
    with rio.open(path) as d:
        if d.crs.to_epsg()!=3577 or d.res!=(30,30) or d.nodata!=255 or d.dtypes[0]!="uint8" or d.transform.c%30 or d.transform.f%30:
            raise ValueError("Unexpected grid or encoding")
        c0, r0, (h, w) = int(d.transform.c / 30), int(-d.transform.f / 30), d.shape

    def block(b):
        x, y = b
        nr, nc = nodes(c0 + x, r0 + y)
        s = span(nr, nc)
        if s[0] >= s[1] or s[2] >= s[3] or not elig[s[0]:s[1], s[2]:s[3]].any():
            return None
        with rio.open(path) as d:
            a = d.read(1, window=Window(x, y, min(B, w - x), min(B, h - y)))
        agg = np.zeros((s[1] - s[0], s[3] - s[2], 5), "int64")
        add(a, nr, nc, elig, s[0], s[2], agg)
        return s, agg
    with ThreadPoolExecutor(4) as pool:
        for got in pool.map(block, [(x, y) for y in range(0, h, B) for x in range(0, w, B)]):
            if got:
                s, agg = got
                total[s[0]:s[1], s[2]:s[3]] += agg
    out = np.full((4, V_H, V_W), -9999, "float32")
    np.divide(total[..., 1], total[..., 2], out=out[0], where=total[..., 2] > 0, casting="unsafe")
    np.divide(total[..., 2], total[..., 0], out=out[1], where=total[..., 0] > 0, casting="unsafe")
    inside = total[..., 0] > 0
    out[2][inside], out[3][inside] = total[..., 3][inside], total[..., 0][inside]
    return out, total.sum(axis=(0, 1)), int(elig.sum())


def job(item):
    path, month, basis = item
    low_priority()
    dest, meta = DEST / f"{month}.tif", DEST / f"{month}.json"
    if not (dest.exists() and meta.exists()):
        out, n, cells = aggregate(path, month, basis)
        tmp = dest.with_suffix(".tmp")
        with rio.open(tmp, "w", driver="GTiff", width=V_W, height=V_H, count=4, dtype="float32", nodata=-9999, crs=V_CRS, transform=V_TR,
                      compress="deflate", predictor=3, tiled=True) as d:
            d.write(out)
            d.descriptions = BANDS
        os.replace(tmp, dest)
        save(meta, dict(month=month, source=path.as_posix(), use="internal analysis only, do not distribute" if basis == "internal" else "licensed", rule=RULE,
                        split_band=5 if month < "2022" else 6, eligible_cells=cells, pixels=int(n[0]), valid=int(n[2]), codes_101_110=int(n[3]), codes_111_254=int(n[4]),
                        **{f"cells_ge{q}": int((out[1] >= q / 100).sum()) for q in (50, 70, 90)}))
    return month


def refused(call, kind):
    try:
        call()
    except kind:
        return True
    raise RuntimeError("Unexpected release")


def check_hold():
    jobs = development_jobs()
    if len(jobs) != 96:
        raise RuntimeError("Check release status")
    record, rights = internal(), read(OUT / "fusion_rights.json")
    changes = [("approved", False), ("statement", "批准"), ("statement", ""), ("decided_local", "2026-12-24T08:27"), ("source_sha256", "0" * 64), ("source", "README.md"), ("is_csiro_licence", True)]
    altered = []
    for k, v in changes:
        x = copy.deepcopy(rights)
        x["internal_analysis"][k] = v
        altered.append(x)
    altered.append({k: v for k, v in rights.items() if k != "internal_analysis"})
    first = jobs[0][0]
    res = dict(queued=len(jobs), start=jobs[0][1], end=jobs[-1][1], basis=record["basis"], licence_status=rights["status"], release_allowed=rights["release_allowed"],
               internal_analysis_accepted=True,
               altered_registration_denied=all([refused(lambda x=x: internal(x), PermissionError) for x in altered]),
               unrelated_file_denied=refused(lambda: authorisation(OUT / "inventory.csv"), PermissionError)
               and refused(lambda: aggregate(RAW / "V310/C6/FC.v310.MCD43A4.A2016.01.aust.006.Tot.tif", "2016-01", "internal"), ValueError)
               and refused(lambda: aggregate(first, "2016-02", "internal"), ValueError),
               unconfirmed_rights_denied=refused(lambda: authorisation(PROOF), PermissionError) and refused(lambda: aggregate(first, "2016-01", "licence"), PermissionError),
               no_basis_denied=refused(lambda: aggregate(first, "2016-01"), PermissionError),
               test_month_denied=refused(lambda: aggregate(RAW / "CSIRO_TC/LS_S2_FC_2024_01_AUST_TC.tif", "2024-01", "internal"), ValueError)
               and refused(lambda: aggregate(OUT / "DEA_30m/2024-01.tif", "2024-01"), ValueError))
    names = sorted(p.stem for p in DEST.glob("*.tif"))
    if names and (names != [m for _, m in jobs] or read(DEST / "authorisation.json") != record):
        raise RuntimeError("Incomplete results or different provenance")
    res["prepared"] = len(names)
    save(OUT / "checks/fusion_hold.json", res)
    print(res)


def main():
    t = time.monotonic()
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-test")
    mode.add_argument("--licence",type=Path)
    mode.add_argument("--internal",action="store_true")
    mode.add_argument("--check-hold",action="store_true")
    args=parser.parse_args()
    if args.self_test:
        m = args.self_test
        got = aggregate(OUT / f"DEA_30m/{m}.tif", m)[0][:2]
        with rio.open(OUT / f"DEA_500m/{m}.tif") as d:
            ref = d.read([1, 2])
        res = dict(month=m, values=int(ref.size), different=int((got != ref).sum()), seconds=round(time.monotonic() - t, 1))
        if res["different"]:raise RuntimeError(res)
        save(OUT / "checks/fusion_self_test.json", res)
        print(res)
    elif args.check_hold:
        check_hold()
    else:
        if read(OUT / "checks/fusion_codes.json")["rule"] != "missing":
            raise RuntimeError("Code rule and evidence differ")
        basis = "internal" if args.internal else "licence"
        record = internal() if args.internal else authorisation(args.licence)
        name = "authorisation.json" if args.internal else "licence.json"
        jobs=development_jobs()
        if DEST.exists() and (not (DEST/name).exists() or read(DEST/name)!=record):
            raise RuntimeError("Existing results have different provenance")
        DEST.mkdir(exist_ok=True)
        save(DEST / name,record)
        with ProcessPoolExecutor(max_workers=24) as ex:
            print("months", len(list(ex.map(job,[(p, m, basis) for p, m in jobs]))), "seconds", round(time.monotonic() - t))


if __name__ == "__main__":
    main()
