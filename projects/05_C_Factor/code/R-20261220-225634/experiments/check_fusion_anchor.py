"""Show why fusion cell counts differ from the data step: rebuild both pixel-to-cell assignments and compare them with the stored counts.

Counts 30 m pixels per 500 m cell twice, with projection nodes anchored at the fixed layout (thirty.py) and at the file origin
(fusion_prepare.py). Only geometry is used, no cover values. Writes checks/fusion_anchor.json.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from thirty import *


@njit(nogil=True)
def count(nr, nc, h, w, idx, out):
    for y in range(h):
        for x in range(w):
            r, c = g30_locate(nr, nc, y, x)
            if 0 <= r < idx.shape[0] and 0 <= c < idx.shape[1] and idx[r, c] >= 0:
                out[idx[r, c]] += 1


def main(month="2022-10"):
    cells = Cells()
    idx = index_for("dev", month, cells)
    with rio.open(RAW / f"CSIRO_TC/LS_S2_FC_{month.replace('-', '_')}_AUST_TC.tif") as d:
        c0, r0, h, w = int(d.transform.c / 30), int(-d.transform.f / 30), d.height, d.width

    def tally(jobs):
        def one(j):
            nr, nc, hh, ww = j
            o = np.zeros(cells.n, "int32")
            count(nr, nc, hh, ww, idx, o)
            return o
        tot = np.zeros(cells.n, "int64")
        with ThreadPoolExecutor(16) as ex:
            for o in ex.map(one, jobs):
                tot += o
        return tot
    layout = g30.blocks((idx >= 0).astype("uint8"))[0]
    fixed = tally([(v[0], v[1], B, B) for v in layout.values()])

    def file_jobs():
        for y in range(0, h, B):
            for x in range(0, w, B):
                nr, nc = g30.nodes(c0 + x, r0 + y)
                yield nr, nc, min(B, h - y), min(B, w - x)
    anchored = tally(list(file_jobs()))
    k = cells.sel
    mine = np.asarray(np.load(OUTD / f"fusion_{month}.npy", mmap_mode="r")[0])[k]
    with rio.open(DATA / f"fusion_500m/{month}.tif") as d:
        step = d.read(4)[cells.r, cells.c][k]
    out = dict(month=month, file_origin_mod_32=[c0 % 32, r0 % 32], layout_origin_mod_32=[0, 0], cells=int(k.sum()),
               cells_where_the_two_anchors_differ=int((fixed[k] != anchored[k]).sum()),
               stored_counts_of_this_step_reproduced=bool((fixed[k] == mine).all()), stored_counts_of_data_step_reproduced=bool((anchored[k] == step).all()))
    print(out)
    save(RES / "checks/fusion_anchor.json", out)
    assert out["stored_counts_of_this_step_reproduced"] and out["stored_counts_of_data_step_reproduced"]


if __name__ == "__main__":
    main()
