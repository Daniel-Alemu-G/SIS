#!/usr/bin/env python3
"""
Resample CHIRPS rasters onto the exact grid of a reference SoilGrids
1 km raster (EPSG:4326, 1/120 degree), so all layers stack pixel for pixel.

Usage:
    python process_chirps.py IN_DIR --ref soil_ph_1km_4326.tif [-o OUT_DIR]
"""
import argparse
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling

NODATA = -9999.0


def process(src_path: Path, out_path: Path, method: Resampling, ref_path: Path):
    with rasterio.open(ref_path) as ref:
        transform, width, height = ref.transform, ref.width, ref.height
        crs = ref.crs

    with rasterio.open(src_path) as src:
        src_nodata = src.nodata if src.nodata is not None else NODATA

        dst = np.full((height, width), NODATA, dtype="float32")
        reproject(
            source=rasterio.band(src, 1),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            src_nodata=src_nodata,
            dst_transform=transform,
            dst_crs=crs,
            dst_nodata=NODATA,
            resampling=method,
        )

        profile = src.profile.copy()
        profile.update(
            crs=crs, transform=transform, width=width, height=height,
            dtype="float32", nodata=NODATA, count=1,
            compress="deflate", predictor=3, tiled=True,
            blockxsize=256, blockysize=256,
        )

    with rasterio.open(out_path, "w", **profile) as out:
        out.write(dst, 1)
    print(f"[ok] {src_path.name} -> {out_path.name} ({width}x{height})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("in_dir", type=Path, help="Directory of CHIRPS .tif files")
    p.add_argument("--ref", type=Path, required=True,
                   help="SoilGrids 1 km raster whose grid to copy exactly")
    p.add_argument("-o", "--out", type=Path, default=None)
    p.add_argument("--method", default="bilinear",
                   choices=["average", "bilinear", "cubic", "nearest"])
    a = p.parse_args()

    out_dir = a.out or a.in_dir.parent / "chirps_ethiopia_1km"
    out_dir.mkdir(parents=True, exist_ok=True)
    method = getattr(Resampling, a.method)

    for f in sorted(a.in_dir.glob("*.tif")):
        process(f, out_dir / f"{f.stem}_eth_1km.tif", method, a.ref)


if __name__ == "__main__":
    main()