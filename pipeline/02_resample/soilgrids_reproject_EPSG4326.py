#!/usr/bin/env python3
"""
Reproject aggregated SoilGrids rasters to EPSG:4326, keeping the source
resolution and grid alignment (no resampling to 1 km).

Usage:
    python soilgrids_reproject_EPSG4326.py [IN_DIR] [-o OUT_DIR]
"""
import argparse
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import Resampling, calculate_default_transform, reproject

DST_CRS = "EPSG:4326"
NODATA = -9999.0


def process(src_path: Path, out_path: Path, method: Resampling):
    with rasterio.open(src_path) as src:
        transform, width, height = calculate_default_transform(
            src.crs, DST_CRS, src.width, src.height, *src.bounds
        )
        dst = np.full((height, width), NODATA, dtype="float32")
        reproject(
            source=rasterio.band(src, 1),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            src_nodata=src.nodata,
            dst_transform=transform,
            dst_crs=DST_CRS,
            dst_nodata=NODATA,
            resampling=method,
        )

        profile = src.profile.copy()
        profile.update(
            crs=DST_CRS,
            transform=transform,
            width=width,
            height=height,
            dtype="float32",
            nodata=NODATA,
            count=1,
            compress="deflate",
            predictor=3,
            tiled=True,
        )
        # Drop stale tiling keys if source was striped/tiled differently.
        profile.pop("blockxsize", None)
        profile.pop("blockysize", None)
        profile["blockxsize"] = profile["blockysize"] = 256

    with rasterio.open(out_path, "w", **profile) as out:
        out.write(dst, 1)
    print(f"[ok] {src_path.name} -> {out_path.name} ({width}x{height})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "in_dir",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parent / "aggregated_0-30cm",
    )
    p.add_argument("-o", "--out", type=Path, default=None)
    p.add_argument(
        "--method",
        default="bilinear",
        choices=["nearest", "bilinear", "cubic", "average", "med"],
        help="resampling method (default: bilinear for reprojection)",
    )
    a = p.parse_args()

    out_dir = a.out or a.in_dir.parent / "aggregated_0-30cm_4326"
    out_dir.mkdir(parents=True, exist_ok=True)
    method = getattr(Resampling, a.method)

    for f in sorted(a.in_dir.glob("*.tif*")):
        process(f, out_dir / f"{f.stem}_4326.tif", method)


if __name__ == "__main__":
    main()
