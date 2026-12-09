#!/usr/bin/env python3
"""
Seasonal rainfall statistics from monthly CHIRPS GeoTIFFs (Ethiopia, 1 km).

Input files:  chirps-v3.0.YYYY.MM_eth_1km.tif   (monthly total, mm)
Output:       rainfall_seasonal_1km.tif  (multiband COG)
              rainfall_seasonal_1km.json (band manifest)

Seasons (Ethiopia):
    kiremt : Jun-Sep
    belg   : Feb-May
    bega   : Oct-Jan  (Oct-Dec of year Y + Jan of Y+1 belong to bega year Y)

Method:
    1. Sum months within each season for each year  -> yearly seasonal total
    2. Across years: mean, sample std (ddof=1), CV = std / mean
    Only COMPLETE season-years are used (partial ones at the ends are dropped).

Usage:
    pip install rasterio numpy
    python seasonal_rainfall.py --input ./chirps --output ./data/processed
"""
import argparse
import json
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import rasterio
from rasterio.shutil import copy as rio_copy

FILE_RE = re.compile(r"chirps-v\d+(?:\.\d+)*\.(\d{4})\.(\d{2})_eth_1km\.tif$", re.IGNORECASE)

SEASONS = {
    "kiremt": [6, 7, 8, 9],
    "belg": [2, 3, 4, 5],
    "bega": [10, 11, 12, 1],
}
NODATA_OUT = -9999.0


def season_of(year: int, month: int):
    """Return (season_name, season_year) for a calendar month."""
    for name, months in SEASONS.items():
        if month in months:
            # January belongs to the bega that started in the previous year
            if name == "bega" and month == 1:
                return name, year - 1
            return name, year
    raise ValueError(month)


def expected_months(season: str, season_year: int):
    """The (year, month) pairs a complete season-year must contain."""
    out = []
    for m in SEASONS[season]:
        y = season_year + 1 if (season == "bega" and m == 1) else season_year
        out.append((y, m))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, type=Path, help="folder with monthly tifs")
    ap.add_argument("--output", required=True, type=Path, help="output folder")
    ap.add_argument("--save-yearly", action="store_true",
                    help="also write yearly seasonal totals as a multiband tif")
    args = ap.parse_args()

    # ---- index files ------------------------------------------------------
    files = {}
    for p in sorted(args.input.glob("*.tif")):
        m = FILE_RE.search(p.name)
        if m:
            files[(int(m.group(1)), int(m.group(2)))] = p
    if not files:
        raise SystemExit(f"No matching files found in {args.input}")
    print(f"Found {len(files)} monthly files "
          f"({min(files)[0]}-{min(files)[1]:02d} to {max(files)[0]}-{max(files)[1]:02d})")

    # ---- group by season-year ---------------------------------------------
    groups = defaultdict(list)  # (season, season_year) -> [(y, m), ...]
    for (y, m) in files:
        groups[season_of(y, m)].append((y, m))

    complete = {}
    for (season, sy), ym in groups.items():
        need = set(expected_months(season, sy))
        if need.issubset(set(ym)):
            complete[(season, sy)] = sorted(need)
        else:
            print(f"  dropping incomplete {season} {sy} "
                  f"(missing {sorted(need - set(ym))})")

    # ---- reference grid ---------------------------------------------------
    ref_path = next(iter(files.values()))
    with rasterio.open(ref_path) as ref:
        profile = ref.profile.copy()
        shape = (ref.height, ref.width)
        crs, transform = ref.crs, ref.transform

    def read_month(path):
        with rasterio.open(path) as src:
            if (src.height, src.width) != shape or src.transform != transform:
                raise SystemExit(f"Grid mismatch: {path.name}")
            a = src.read(1).astype("float32")
            nd = src.nodata
        a[~np.isfinite(a)] = np.nan
        if nd is not None:
            a[a == nd] = np.nan
        a[a < 0] = np.nan  # CHIRPS uses -9999 for missing
        return a

    # ---- yearly seasonal totals -------------------------------------------
    yearly = defaultdict(dict)  # season -> {year: total array}
    for (season, sy), months in sorted(complete.items()):
        total = np.zeros(shape, dtype="float32")
        for ym in months:
            total += read_month(files[ym])  # any NaN month -> NaN total
        yearly[season][sy] = total
        print(f"  {season} {sy}: summed {len(months)} months")

    # ---- statistics across years ------------------------------------------
    bands, names, manifest = [], [], []
    for season in SEASONS:
        years = sorted(yearly[season])
        if len(years) < 2:
            print(f"Skipping {season}: only {len(years)} complete years")
            continue
        stack = np.stack([yearly[season][y] for y in years])  # (n, H, W)
        mean = np.nanmean(stack, axis=0)
        std = np.nanstd(stack, axis=0, ddof=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            cv = np.where(mean > 0, std / mean, np.nan)

        for stat, arr in (("mean_mm", mean), ("std_mm", std), ("cv", cv)):
            bands.append(arr.astype("float32"))
            names.append(f"{season}_{stat}")
            manifest.append({
                "band": len(bands),
                "name": f"{season}_{stat}",
                "season": season,
                "stat": stat,
                "months": SEASONS[season],
                "years_used": years,
                "n_years": len(years),
            })

    # ---- write outputs ----------------------------------------------------
    args.output.mkdir(parents=True, exist_ok=True)
    write_cog(args.output / "rainfall_seasonal_1km.tif", bands, names, profile)
    (args.output / "rainfall_seasonal_1km.json").write_text(json.dumps(manifest, indent=2))

    if args.save_yearly:
        yb, yn = [], []
        for season in SEASONS:
            for y in sorted(yearly[season]):
                yb.append(yearly[season][y])
                yn.append(f"{season}_{y}_total_mm")
        write_cog(args.output / "rainfall_seasonal_yearly_1km.tif", yb, yn, profile)

    print(f"Done -> {args.output}")


def write_cog(path: Path, bands, names, base_profile):
    profile = base_profile.copy()
    profile.update(driver="GTiff", dtype="float32", count=len(bands),
                   nodata=NODATA_OUT, compress="deflate", tiled=True,
                   blockxsize=256, blockysize=256)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "tmp.tif"
        with rasterio.open(tmp_path, "w", **profile) as dst:
            for i, (arr, name) in enumerate(zip(bands, names), start=1):
                out = np.where(np.isnan(arr), NODATA_OUT, arr).astype("float32")
                dst.write(out, i)
                dst.set_band_description(i, name)
        try:
            rio_copy(tmp_path, path, driver="COG", compress="deflate")
        except Exception:
            # GDAL < 3.1 has no COG driver: fall back to plain tiled GeoTIFF
            shutil.copy(tmp_path, path)


if __name__ == "__main__":
    main()