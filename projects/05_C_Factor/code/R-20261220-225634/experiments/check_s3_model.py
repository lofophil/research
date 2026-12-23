"""S3 (switch 2022-06) reads the main VIIRS model. Assert that the S3 refit, whose structure was chosen with data before the switch only,
gives the same predictions, so no information from after the switch enters S3. Writes checks/viirs_S3_equals_main.json."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def main():
    c, ms = Cells(), months("2018-01", "2023-12")
    a = np.load(WORK / "cubes/dev_VJ1_pred_S3.npy", mmap_mode="r")
    b, f = np.load(WORK / "cubes/dev_VJ1_pred_S4.npy", mmap_mode="r"), np.load(WORK / "final/viirs_main.npy", mmap_mode="r")
    rec = []
    for m in months("2022-06", "2023-12")[::3]:
        i = ms.index(m)
        x, y, z = (np.asarray(v[i]) for v in (a, b, f))
        ok = c.sel & np.isfinite(x)
        rec.append(dict(month=m, cells=int(ok.sum()), max_abs_S3_minus_S4_refit=float(np.abs(x[ok] - y[ok]).max()), max_abs_S3_minus_main_model=float(np.abs(x[ok] - z[ok]).max()), valid_only_in_development=int((ok & ~np.isfinite(z)).sum()), valid_only_in_full_run=int((c.sel & ~np.isfinite(x) & np.isfinite(z)).sum())))
    print(rec)
    worst = max(r["max_abs_S3_minus_main_model"] for r in rec)
    save(RES / "checks/viirs_S3_equals_main.json", dict(largest_difference_points=worst, months=rec))
    # the data step left out a strip of cells along the edge of the development area; the full run has them, the reverse must not occur
    assert worst < 1e-3 and all(r["valid_only_in_development"] == 0 for r in rec)


if __name__ == "__main__":
    main()
