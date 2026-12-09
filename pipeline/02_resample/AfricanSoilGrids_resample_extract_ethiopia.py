#!/usr/bin/env python3
"""
Clip an Africa-wide raster (e.g. 250 m nitrogen) to Ethiopia's bounding box,
reproject to EPSG:4326 and resample to 1 km (1/120 degree), snapped to a clean grid.

Usage:
    python extract_ethiopia_1km.py africa_nitrogen.tif -o nitrogen_ethiopia_1km.tif
    python extract_ethiopia_1km.py africa_nitrogen.tif --divide 10 --method average

Install: pip install rasterio numpy
"""
import argparse
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling

WEST, SOUTH, EAST, NORTH = 32.9, 3.4, 48.0, 14.9   # Ethiopia bbox (same as download script)
DST_CRS = "EPSG:4326"
NODATA = -9999.0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("src", type=Path)
    p.add_argument("-o", "--out", type=Path, default=None)
    p.add_argument("--res", type=float, default=1 / 120,
                   help="output resolution in degrees (default 1/120 = ~1 km)")
    p.add_argument("--method", default="average",
                   choices=["average", "bilinear", "cubic", "med", "nearest"])
    p.add_argument("--divide", type=float, default=1.0,
                   help="divide valid values by this (unit scaling, e.g. 10)")
    p.add_argument("--band", type=int, default=1)
    a = p.parse_args()

    res = a.res
    out_path = a.out or a.src.with_name(a.src.stem + "_ethiopia_1km_4326.tif")

    # snap bbox outward to the output grid
    left = np.floor(WEST / res) * res
    right = np.ceil(EAST / res) * res
    bottom = np.floor(SOUTH / res) * res
    top = np.ceil(NORTH / res) * res
    width = int(round((right - left) / res))
    height = int(round((top - bottom) / res))
    transform = from_origin(left, top, res, res)

    dst = np.full((height, width), NODATA, dtype="float32")

    with rasterio.open(a.src) as src:
        print(f"Source: {src.crs}, {src.width}x{src.height}, res={src.res}, "
              f"dtype={src.dtypes[a.band - 1]}, nodata={src.nodata}")
        # GDAL only reads the source area needed for the destination grid,
        # so the full Africa raster is never loaded into memory.
        reproject(
            source=rasterio.band(src, a.band),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            src_nodata=src.nodata,
            dst_transform=transform,
            dst_crs=DST_CRS,
            dst_nodata=NODATA,
            resampling=getattr(Resampling, a.method),
        )

    valid = dst != NODATA
    if a.divide != 1.0:
        dst[valid] /= a.divide

    profile = dict(
        driver="GTiff", height=height, width=width, count=1, dtype="float32",
        crs=DST_CRS, transform=transform, nodata=NODATA,
        compress="deflate", predictor=3, tiled=True, blockxsize=256, blockysize=256,
    )
    with rasterio.open(out_path, "w", **profile) as out:
        out.write(dst, 1)

    v = dst[valid]
    print(f"[ok] {out_path} ({width}x{height})")
    if v.size:
        print(f"min={v.min():.3f} max={v.max():.3f} mean={v.mean():.3f} valid={v.size:,}")
    else:
        print("[warn] no valid pixels: check the source CRS/extent")



if __name__ == "__main__":
    main()