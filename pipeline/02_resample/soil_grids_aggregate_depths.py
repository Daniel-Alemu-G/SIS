#!/usr/bin/env python3
"""
Reproject aggregated SoilGrids rasters to EPSG:4326 and resample to 1 km
(30 arc-seconds = 1/120 degree), snapped to a clean global grid.

Usage:
    python reproject_1km.py [IN_DIR] [-o OUT_DIR] [--method average]
"""
import argparse
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import reproject, transform_bounds, Resampling
from rasterio.transform import from_origin

RES = 1 / 120  # ~0.00833 deg, ~1 km at the equator
DST_CRS = "EPSG:4326"
NODATA = -9999.0


def process(src_path: Path, out_path: Path, method: Resampling):
    with rasterio.open(src_path) as src:
        left, bottom, right, top = transform_bounds(
            src.crs, DST_CRS, *src.bounds, densify_pts=101
        )
        # snap outward to the 1/120 degree grid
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
            crs=DST_CRS, transform=transform, width=width, height=height,
            dtype="float32", nodata=NODATA, count=1,
            compress="deflate", predictor=3, tiled=True,
            blockxsize=256, blockysize=256,
        )

    with rasterio.open(out_path, "w", **profile) as out:
        out.write(dst, 1)
    print(f"[ok] {src_path.name} -> {out_path.name} ({width}x{height})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("in_dir", type=Path, nargs="?",
                   default=Path(__file__).resolve().parent / "aggregated_0-30cm")
    p.add_argument("-o", "--out", type=Path, default=None)
    p.add_argument("--method", default="average",
                   choices=["average", "bilinear", "cubic", "med"],
                   help="resampling method (default: average)")
    a = p.parse_args()

    in_dir = a.in_dir.resolve()
    print(f"Input folder: {in_dir}")
    if not in_dir.is_dir():
        raise SystemExit(f"[error] folder does not exist: {in_dir}")

    files = sorted(f for f in in_dir.iterdir()
                   if f.suffix.lower() in (".tif", ".tiff"))
    if not files:
        raise SystemExit(f"[error] no .tif/.tiff files in {in_dir}. "
                         f"Found: {[f.name for f in in_dir.iterdir()][:10]}")

    out_dir = (a.out or in_dir.parent / "aggregated_0-30cm_1km_4326").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Output folder: {out_dir}")
    method = getattr(Resampling, a.method)

    for f in files:
        try:
            process(f, out_dir / f"{f.stem}_1km_4326.tif", method)
        except Exception as e:
            print(f"[fail] {f.name}: {e}")


if __name__ == "__main__":
    main()