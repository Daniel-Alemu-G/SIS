#!/usr/bin/env python3
"""
Resample SoilGrids rasters to 1 km (30 arc-seconds = 1/120 degree), snapped to
a clean global EPSG:4326 grid. Assumes inputs are already in EPSG:4326.

Usage:
    python soilgrids_resample_1km.py [IN_DIR] [-o OUT_DIR] [--method average]
"""
import argparse
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

RES = 1 / 120  # ~0.00833 deg, ~1 km at the equator
DST_CRS = "EPSG:4326"
NODATA = -9999.0


def process(src_path: Path, out_path: Path, method: Resampling):
    with rasterio.open(src_path) as src:
        if src.crs is None or src.crs.to_string() != DST_CRS:
            raise SystemExit(
                f"[error] {src_path.name} is not in {DST_CRS} (got {src.crs}). "
                "Run soilgrids_reproject_EPSG4326.py first."
            )

        left, bottom, right, top = src.bounds
        # Snap outward to the 1/120 degree grid.
        left = np.floor(left / RES) * RES
        right = np.ceil(right / RES) * RES
        bottom = np.floor(bottom / RES) * RES
        top = np.ceil(top / RES) * RES

        width = int(round((right - left) / RES))
        height = int(round((top - bottom) / RES))
        transform = from_origin(left, top, RES, RES)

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
        default=Path(__file__).resolve().parent / "aggregated_0-30cm_4326",
    )
    p.add_argument("-o", "--out", type=Path, default=None)
    p.add_argument(
        "--method",
        default="average",
        choices=["average", "bilinear", "cubic", "med", "nearest"],
        help="resampling method (default: average)",
    )
    a = p.parse_args()

    out_dir = a.out or a.in_dir.parent / "aggregated_0-30cm_1km_4326"
    out_dir.mkdir(parents=True, exist_ok=True)
    method = getattr(Resampling, a.method)

    for f in sorted(a.in_dir.glob("*.tif*")):
        process(f, out_dir / f"{f.stem}_1km.tif", method)


if __name__ == "__main__":
    main()
