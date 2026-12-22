"""30 m Albers lattice (EPSG:3577, anchored at 0,0) and its assignment to V310 500 m cells.

Lattice pixel (c, r) covers x in [30c, 30c+30], y in [-30r-30, -30r]. EPSG:3577 is equal-area, so
counting pixel centres per V310 cell is an area weighting. Centre coordinates are projected exactly every
32 pixels and interpolated bilinearly in between (error about 0.02 m over 960 m).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import *
os.environ.update(GDAL_PAM_ENABLED="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", PROJ_NETWORK="OFF",
                  OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", GDAL_CACHEMAX="512")
import math
import numpy as np
import rasterio as rio
from rasterio.warp import transform as project, transform_bounds
from affine import Affine
from numba import njit

B = 1536
STEP = 32
SP = OUT / "spatial"
with rio.open(SP / "split.tif") as _d:
    V_TR, V_CRS, (V_H, V_W) = _d.transform, _d.crs, _d.shape


def low_priority():
    import psutil
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)


def eligible(band):
    """split.tif band 1 = all NSW, 5 = fit geography, 6 = selection/threshold geography."""
    with rio.open(SP / "split.tif") as s, rio.open(SP / "landuse.tif") as l:
        return ((s.read(band) > 0) & (l.read(1) > 0)).astype("uint8")


def nodes(c0, r0, size=B):
    k = np.arange(0, size + 1, STEP)
    x, y = np.meshgrid((c0 + k + 0.5) * 30.0, -(r0 + k + 0.5) * 30.0)
    lon, lat = project("EPSG:3577", V_CRS, x.ravel(), y.ravel())
    col = (np.asarray(lon) - V_TR.c) / V_TR.a
    row = (np.asarray(lat) - V_TR.f) / V_TR.e
    return row.reshape(x.shape), col.reshape(x.shape)


def span(nr, nc):
    """Bounding V310 rows and columns of a block, clipped to the grid."""
    r0, r1 = max(0, math.floor(nr.min())), min(V_H, math.floor(nr.max()) + 1)
    c0, c1 = max(0, math.floor(nc.min())), min(V_W, math.floor(nc.max()) + 1)
    return r0, r1, c0, c1


def blocks(mask):
    """Fixed NSW-wide block layout. Returns {(c0, r0): (nodes, span)} for blocks touching the mask."""
    y, x = np.nonzero(eligible(1))
    left, top = V_TR * (x.min(), y.min())
    right, bottom = V_TR * (x.max() + 1, y.max() + 1)
    x0, y0, x1, y1 = transform_bounds(V_CRS, "EPSG:3577", left, bottom, right, top, densify_pts=101)
    c0, c1 = math.floor(x0 / 30 / B) * B, math.ceil(x1 / 30 / B) * B
    r0, r1 = math.floor(-y1 / 30 / B) * B, math.ceil(-y0 / 30 / B) * B
    out = {}
    for r in range(r0, r1, B):
        for c in range(c0, c1, B):
            nr, nc = nodes(c, r)
            a, b, d, e = span(nr, nc)
            if a < b and d < e and mask[a:b, d:e].any():
                out[c, r] = (nr, nc, (a, b, d, e))
    return out, c0, r0, c1 - c0, r1 - r0


@njit(nogil=True, inline="always")
def locate(nr, nc, y, x):
    i, j = y // STEP, x // STEP
    fy, fx = (y - i * STEP) / STEP, (x - j * STEP) / STEP
    a, b, c, d = (1 - fy) * (1 - fx), (1 - fy) * fx, fy * (1 - fx), fy * fx
    r = a * nr[i, j] + b * nr[i, j + 1] + c * nr[i + 1, j] + d * nr[i + 1, j + 1]
    q = a * nc[i, j] + b * nc[i, j + 1] + c * nc[i + 1, j] + d * nc[i + 1, j + 1]
    return int(np.floor(r)), int(np.floor(q))
