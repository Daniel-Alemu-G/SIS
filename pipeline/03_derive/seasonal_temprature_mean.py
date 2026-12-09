#!/usr/bin/env python3
"""
CHIRTS monthly Tmax/Tmin stacks -> checks, 12-band Tmean climatology, 3 seasonal Tmean rasters.

Input : two multiband GeoTIFFs, 180 bands each, ordered 2002-01 ... 2016-12.
Output: data/interim/tmean_climatology_12.tif   (12 bands, Jan..Dec, degC)
        data/processed/tmean_seasonal.tif       (3 bands: kiremt, belg, bega)

Usage:
  python chirts_seasonal_tmean.py --tmax chirts_tmax_monthly_eth_2002_2016.tif \
                                  --tmin chirts_tmin_monthly_eth_2002_2016.tif
Install: pip install rasterio numpy
"""
import argparse
import os

import numpy as np
import rasterio

START_YEAR, N_YEARS = 2002, 15
# Months in each season (1 = Jan). Change to match your rainfall seasons.
SEASONS = {
    "kiremt": [6, 7, 8, 9],
    "belg": [2, 3, 4, 5],
    "bega": [10, 11, 12, 1],   # wraps the year; fine because we use the climatology
}


def check(path, label):
    with rasterio.open(path) as src:
        print(f"[{label}] {path}")
        print(f"  size {src.width} x {src.height}, bands {src.count}, crs {src.crs}")
        print(f"  west/north {src.bounds.left:.4f} / {src.bounds.top:.4f}, "
              f"cell {src.res[0]:.6f}, nodata {src.nodata}")
        print(f"  band names (first 3): {src.descriptions[:3]}")
        assert src.count == N_YEARS * 12, f"expected {N_YEARS * 12} bands, got {src.count}"
        assert (src.width, src.height) == (1812, 1380), "grid size differs from 1812 x 1380"
        # Sanity: one mid-year band
        arr = src.read(7, masked=True)
        print(f"  band 7 (2002-07): min {arr.min():.1f}, mean {arr.mean():.1f}, max {arr.max():.1f}")


def climatology(path):
    """Return (12, H, W) float32 array, NaN where no data; also the profile."""
    with rasterio.open(path) as src:
        profile = src.profile
        nodata = src.nodata
        out = np.full((12, src.height, src.width), np.nan, dtype="float32")
        for m in range(12):
            idx = [(y * 12 + m) + 1 for y in range(N_YEARS)]  # 1-based band numbers
            stack = np.stack([src.read(i) for i in idx]).astype("float32")
            if nodata is not None:
                stack[stack == nodata] = np.nan
            out[m] = np.nanmean(stack, axis=0)
    return out, profile


def write(path, arr, profile, descs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    profile = profile.copy()
    profile.update(count=arr.shape[0], dtype="float32", nodata=-9999.0, compress="lzw")
    out = np.where(np.isnan(arr), -9999.0, arr).astype("float32")
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(out)
        for i, d in enumerate(descs, start=1):
            dst.set_band_description(i, d)
    print("wrote", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmax", required=True)
    ap.add_argument("--tmin", required=True)
    ap.add_argument("--interim", default="data/interim/tmean_climatology_12.tif")
    ap.add_argument("--processed", default="data/processed/tmean_seasonal.tif")
    a = ap.parse_args()

    check(a.tmax, "tmax")
    check(a.tmin, "tmin")

    tmax, profile = climatology(a.tmax)
    tmin, _ = climatology(a.tmin)
    print("tmin > tmax pixels (should be ~0):", int(np.nansum(tmin > tmax)))

    tmean = (tmax + tmin) / 2.0
    write(a.interim, tmean, profile, [f"tmean_m{m:02d}" for m in range(1, 13)])

    seasonal = np.stack([np.nanmean(tmean[[m - 1 for m in months]], axis=0)
                         for months in SEASONS.values()])
    write(a.processed, seasonal, profile, [f"tmean_{s}" for s in SEASONS])
    for s, band in zip(SEASONS, seasonal):
        print(f"  {s}: min {np.nanmin(band):.1f}, mean {np.nanmean(band):.1f}, max {np.nanmax(band):.1f}")


if __name__ == "__main__":
    main()