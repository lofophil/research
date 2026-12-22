"""Copy only an area of a remote GeoTIFF (COG) to a local file. Started by downloader.py, one process per file.

GDAL sometimes never ends a process that has read over HTTP on Windows, so the parent stops this process
as soon as the line "DONE" arrives; the output file is already closed then."""
import sys, os, json


def main(url, box, out):
    os.environ.update(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='120', GDAL_HTTP_CONNECTTIMEOUT='30', GDAL_HTTP_MAX_RETRY='6',
                      GDAL_HTTP_RETRY_DELAY='3', GDAL_HTTP_NETRC='NO', GDAL_NUM_THREADS='4', VSI_CACHE='TRUE', GDAL_CACHEMAX='512')
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds, bounds
    say = lambda x: print(json.dumps(x), flush=True)
    source = url if os.path.isabs(url) else '/vsicurl/' + url
    with rasterio.open(source, driver='GTiff') as d:
        if not d.crs:
            raise ValueError('文件没有坐标系，不能按范围裁剪')
        w = from_bounds(*transform_bounds('EPSG:4326', d.crs, *box, densify_pts=51), d.transform)
        bh, bw = d.block_shapes[0]
        bw = bw if bw < d.width else 1
        x0, y0 = max(int(w.col_off) // bw * bw, 0), max(int(w.row_off) // bh * bh, 0)  # whole source blocks: exact pixels, no resampling
        x1 = min(-(-int(w.col_off + w.width + 1) // bw) * bw, d.width)
        y1 = min(-(-int(w.row_off + w.height + 1) // bh) * bh, d.height)
        if x1 <= x0 or y1 <= y0:
            raise ValueError('裁剪范围与文件没有重叠')
        win = Window(x0, y0, x1 - x0, y1 - y0)
        profile = dict(driver='GTiff', width=win.width, height=win.height, count=d.count, dtype=d.dtypes[0], crs=d.crs, nodata=d.nodata,
                       transform=d.window_transform(win), tiled=True, blockxsize=512, blockysize=512, compress='deflate', BIGTIFF='IF_SAFER')
        step, total, n = 2048, 0, 0
        cells = [(r, c) for r in range(0, win.height, step) for c in range(0, win.width, step)]
        with rasterio.open(out, 'w', **profile) as o:
            o.update_tags(**d.tags())
            o.update_tags(AIWF_SOURCE=url if not os.path.isabs(url) else os.path.basename(url), AIWF_BBOX=','.join(map(str, box)))
            for i in range(1, d.count + 1):
                if d.descriptions[i - 1]:
                    o.set_band_description(i, d.descriptions[i - 1])
            o.scales, o.offsets = d.scales, d.offsets
            for r, c in cells:
                h, k = min(step, win.height - r), min(step, win.width - c)
                a = d.read(window=Window(x0 + c, y0 + r, k, h))
                o.write(a, window=Window(c, r, k, h))
                n += 1
                say(dict(share=round(n / len(cells), 4)))
        info = dict(width=win.width, height=win.height, bounds=[round(v, 6) for v in bounds(win, d.transform)], crs=d.crs.to_string()[:80])
    with rasterio.open(out) as o:  # the written file must be readable to its last block
        o.read(1, window=Window(max(o.width - 64, 0), max(o.height - 64, 0), min(64, o.width), min(64, o.height)))
    say(dict(DONE=info))


if __name__ == '__main__':
    try:
        main(sys.argv[1], json.loads(sys.argv[2]), sys.argv[3])
    except Exception as e:
        print(json.dumps(dict(ERROR=f'{type(e).__name__}: {e}'[:400])), flush=True)
