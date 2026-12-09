"""
Estimate EthioSIS soil nutrients for every square (grid cell) of a grid over Ethiopia.

Input : ethiosis V2.csv 
Output: ethiosis_estimates.tif  (one band per nutrient + a "confidence" band)

How it works, in one sentence:
  for each grid square, find the nearest samples within CUTOFF_KM and take an
  average of their values where closer samples count more (inverse distance weighting).

Usage:
  pip install rasterio scipy pandas numpy
  python estimate_ethiosis_grid.py
"""

import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin
from scipy.spatial import cKDTree

# ---------------------------------------------------------------------------
# SETTINGS (change these, nothing else needs editing)
# ---------------------------------------------------------------------------
INPUT_CSV = "ethiosis V2.csv"
OUTPUT_TIF = "ethiosis_estimates_grid.tif"

# Bounding box around Ethiopia (degrees)
WEST, EAST = 32.9, 48.0
SOUTH, NORTH = 3.4, 14.9

CELL_SIZE_DEG = 1/120        # ~1 km. Use 0.0025 for ~250 m once everything works.
CUTOFF_KM = 20               # samples farther than this are ignored
K_NEIGHBORS = 8              # use at most this many nearest samples per square
POWER = 2                    # weight = 1 / distance**POWER
MIN_DIST_KM = 0.05           # avoids dividing by ~0 when a square sits on a sample
ROWS_PER_CHUNK = 100         # process the grid in strips to save memory

CLEAN = True                # set False if your CSV is already fully cleaned

# Nutrients to estimate (phosphorus is too sparse, nitrogen looks unreliable,
# organic carbon comes from SoilGrids in the plan. Add them here if you want them).
NUTRIENTS = ["ca", "cu", "fe", "mg", "mn", "mo", "k", "si", "na", "s", "zn"]

# Skewed nutrients (a few very high values): interpolate their log, then convert back.
LOG_NUTRIENTS = {"cu", "fe", "mn", "k", "s", "zn", "na", "ca"}


# ---------------------------------------------------------------------------
# STEP 1: Load the CSV (and optionally clean it)
# ---------------------------------------------------------------------------
def load_samples(path):
    df = pd.read_csv(path)
    
    # Rename columns to match the script's expected internal variables
    rename_map = {
        'Ca++ (mg/kg)': 'ca',
        'Cu mg/kg': 'cu',
        'Fe (mg/kg)': 'fe',
        'Mg (mg/kg)': 'mg',
        'Mn (mg/kg)': 'mn',
        'Molybdenium (mg/kg)': 'mo',
        'K (mg/kg)': 'k',
        'Silica (mg/kg)': 'si',
        'Na (mg/kg)': 'na',
        'S (mg/kg)': 's',
        'Zn (mg/kg)': 'zn',
        'OC (%)': 'oc',
        'N total (%)': 'n',
        'P (mg/kg)': 'p'
    }
    df = df.rename(columns=rename_map)

    df = df.dropna(subset=["lon", "lat"])

    # Keep only points inside the bounding box
    df = df[df.lon.between(WEST, EAST) & df.lat.between(SOUTH, NORTH)]

    if CLEAN:
        for c in NUTRIENTS:
            df.loc[df[c] <= 0, c] = np.nan                     # negatives/zeros -> blank
            df.loc[df[c] > df[c].quantile(0.999), c] = np.nan  # extreme outliers -> blank
        # Average samples that share the exact same coordinates
        df = df.groupby(["lon", "lat"], as_index=False)[NUTRIENTS].mean()

    print(f"Step 1: {len(df)} samples")
    return df


# ---------------------------------------------------------------------------
# STEP 2: Convert coordinates from degrees to kilometers
# ---------------------------------------------------------------------------
# Degrees are not equal lengths in both directions, so distances must be in km.
LAT0 = (SOUTH + NORTH) / 2
KM_PER_DEG_LON = 111.32 * np.cos(np.radians(LAT0))
KM_PER_DEG_LAT = 110.57


def to_km(lon, lat):
    return np.column_stack([lon * KM_PER_DEG_LON, lat * KM_PER_DEG_LAT])


# ---------------------------------------------------------------------------
# STEP 3: Define the grid
# ---------------------------------------------------------------------------
def make_grid_definition():
    n_cols = int(np.ceil((EAST - WEST) / CELL_SIZE_DEG))
    n_rows = int(np.ceil((NORTH - SOUTH) / CELL_SIZE_DEG))
    # Row 0 is the NORTH edge (standard for raster files).
    transform = from_origin(WEST, NORTH, CELL_SIZE_DEG, CELL_SIZE_DEG)
    print(f"Step 3: grid is {n_rows} rows x {n_cols} cols = {n_rows * n_cols:,} squares")
    return n_rows, n_cols, transform


def cell_centers(row_start, row_end, n_cols):
    """Longitude/latitude of the center of every square in a strip of rows."""
    cols = np.arange(n_cols)
    rows = np.arange(row_start, row_end)
    lons = WEST + (cols + 0.5) * CELL_SIZE_DEG
    lats = NORTH - (rows + 0.5) * CELL_SIZE_DEG
    return np.meshgrid(lons, lats)                     # shape: (strip rows, n_cols)


# ---------------------------------------------------------------------------
# STEP 4: Build a fast "find nearest samples" structure for each nutrient
# ---------------------------------------------------------------------------
# Each nutrient gets its own list, because a sample may have zinc but no sulfur.
def build_lookup(df, nutrient):
    values = df[nutrient].to_numpy()
    has_value = ~np.isnan(values)
    xy = to_km(df.lon.to_numpy()[has_value], df.lat.to_numpy()[has_value])
    tree = cKDTree(xy)
    vals = values[has_value]
    if nutrient in LOG_NUTRIENTS:
        vals = np.log(vals)
    # Extra NaN at the end: the tree uses index len(vals) for "no neighbor found".
    vals = np.append(vals, np.nan)
    return tree, vals


# ---------------------------------------------------------------------------
# STEP 5: Estimate one nutrient for a strip of squares
# ---------------------------------------------------------------------------
def estimate_strip(tree, vals, nutrient, grid_xy):
    # For every square: distances (d) and positions (idx) of its nearest samples.
    # Samples beyond CUTOFF_KM come back with d = inf.
    d, idx = tree.query(grid_xy, k=K_NEIGHBORS, distance_upper_bound=CUTOFF_KM)

    weights = 1.0 / np.maximum(d, MIN_DIST_KM) ** POWER   # closer sample = bigger say
    weights[np.isinf(d)] = 0                               # too far = no say

    weighted_sum = np.nansum(weights * vals[idx], axis=1)
    total_weight = weights.sum(axis=1)

    with np.errstate(invalid="ignore", divide="ignore"):
        est = np.where(total_weight > 0, weighted_sum / total_weight, np.nan)

    if nutrient in LOG_NUTRIENTS:
        est = np.exp(est)                                  # convert back from log
    return est


# ---------------------------------------------------------------------------
# STEP 6: Confidence = how close is the nearest sample (1 = on it, 0 = at cutoff)
# ---------------------------------------------------------------------------
def confidence_strip(any_tree, grid_xy):
    d, _ = any_tree.query(grid_xy, k=1, distance_upper_bound=CUTOFF_KM)
    conf = 1.0 - d / CUTOFF_KM
    conf[np.isinf(d)] = 0.0
    return np.clip(conf, 0, 1)


# ---------------------------------------------------------------------------
# STEP 7: Run everything, strip by strip, and save as a GeoTIFF
# ---------------------------------------------------------------------------
def main():
    df = load_samples(INPUT_CSV)
    n_rows, n_cols, transform = make_grid_definition()

    print("Step 4: building nearest-sample lookups")
    lookups = {n: build_lookup(df, n) for n in NUTRIENTS}
    any_tree = cKDTree(to_km(df.lon.to_numpy(), df.lat.to_numpy()))

    band_names = NUTRIENTS + ["confidence"]
    stack = np.full((len(band_names), n_rows, n_cols), np.nan, dtype="float32")

    print("Steps 5-6: estimating each strip of the grid")
    for start in range(0, n_rows, ROWS_PER_CHUNK):
        end = min(start + ROWS_PER_CHUNK, n_rows)
        lon_grid, lat_grid = cell_centers(start, end, n_cols)
        grid_xy = to_km(lon_grid.ravel(), lat_grid.ravel())

        for b, nutrient in enumerate(NUTRIENTS):
            tree, vals = lookups[nutrient]
            est = estimate_strip(tree, vals, nutrient, grid_xy)
            stack[b, start:end, :] = est.reshape(end - start, n_cols)

        conf = confidence_strip(any_tree, grid_xy)
        stack[-1, start:end, :] = conf.reshape(end - start, n_cols)
        print(f"  rows {start}-{end} of {n_rows}")

    print(f"Step 7: writing {OUTPUT_TIF}")
    with rasterio.open(
        OUTPUT_TIF, "w", driver="GTiff",
        height=n_rows, width=n_cols, count=len(band_names),
        dtype="float32", crs="EPSG:4326", transform=transform,
        tiled=True, blockxsize=256, blockysize=256,
        compress="deflate", nodata=np.nan,
    ) as dst:
        for i, name in enumerate(band_names, start=1):
            dst.write(stack[i - 1], i)
            dst.set_band_description(i, name)

    print("\nDone. Share of squares with an estimate, per band:")
    for i, name in enumerate(band_names):
        share = np.mean(~np.isnan(stack[i])) * 100
        print(f"  {name:11s} {share:5.1f}%")

if __name__ == "__main__":
    main()