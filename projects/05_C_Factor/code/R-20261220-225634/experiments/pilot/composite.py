"""Monthly composites (protocol 4.1), for checking the composites delivered by the data step on small windows."""
import numpy as np


def dea_month(stack, day, mid):
    """stack: dates x pixels, percent, NaN unusable. >=3 dates: medoid; 1-2 dates: the one closest to mid-month.

    Ties go to the date closest to mid-month. Returns cover and number of usable dates.
    """
    o = np.argsort(np.abs(np.asarray(day, "float64") - mid), kind="stable")
    x = np.asarray(stack, "float64")[o]
    ok = np.isfinite(x)
    n = ok.sum(0)
    d = np.nansum(np.abs(x[:, None] - x[None]), axis=1)
    d[~ok] = np.inf
    k = np.where(n >= 3, d.argmin(0), ok.argmax(0))
    return np.where(n > 0, np.take_along_axis(x, k[None], 0)[0], np.nan), n


def viirs_month(refl, qa, max_qa=1):
    """refl: dates x pixels x bands, qa: dates x pixels (worst band). Medoid by summed Euclidean distance, earliest date wins ties."""
    x = np.asarray(refl, "float64")
    ok = np.isfinite(x).all(-1) & (qa <= max_qa)
    x = np.where(ok[..., None], x, np.nan)
    d = np.nansum(np.sqrt(((x[:, None] - x[None]) ** 2).sum(-1)), axis=1)
    d[~ok] = np.inf
    v = np.take_along_axis(x, d.argmin(0)[None, :, None], 0)[0]
    return np.where(ok.any(0)[:, None], v, np.nan), ok.sum(0)
