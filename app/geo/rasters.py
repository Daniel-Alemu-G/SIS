"""Read-only raster access. GDAL dataset handles are never shared across threads."""

import ctypes
from functools import lru_cache
import math
import os
from pathlib import Path
import threading

from django.conf import settings
import numpy as np
from pyproj import CRS, Transformer
import rasterio
from rasterio.session import DummySession
from rasterio.windows import Window

from config import grid

from .raster_sources import raster_options


_local = threading.local()


def raster_env(path, *, cache_mb=None):
    # /vsis3/ signs with the AWS credentials in the process environment.
    options = raster_options(path)
    limit = settings.GDAL_CACHE_MAX_MB if cache_mb is None else cache_mb
    if limit > 0:
        # Bound the process-wide block cache instead of GDAL's 5%-of-RAM default,
        # which can exceed a small dyno's memory limit. rasterio requires an int and
        # GDAL >= 3.9 reads a bare GDAL_CACHEMAX value as bytes, so convert from MB.
        options["GDAL_CACHEMAX"] = limit * 1024 * 1024
    return rasterio.Env(session=DummySession(), **options)


def dataset(path, *, overview=None, cache_mb=None):
    if getattr(_local, "pid", None) != os.getpid():
        _local.pid = os.getpid()
        _local.handles = {}
    key = (path, overview)
    if key not in _local.handles:
        options = {} if overview is None else {"OVERVIEW_LEVEL": overview}
        with raster_env(path, cache_mb=cache_mb):
            _local.handles[key] = rasterio.open(path, sharing=False, **options)
    return _local.handles[key]


def cell_at(lon, lat):
    """Use half-open pixel footprints: west/north included, east/south excluded."""
    if not (grid.WEST <= lon < grid.EAST and grid.SOUTH < lat <= grid.NORTH):
        return None
    col = min(grid.COLS - 1, math.floor((lon - grid.WEST) / grid.RES))
    row = min(grid.ROWS - 1, math.floor((grid.NORTH - lat) / grid.RES))
    # Correct division rounding at pixel edges using the footprint itself.
    col += int(col + 1 < grid.COLS and lon >= grid.WEST + (col + 1) * grid.RES)
    col -= int(col > 0 and lon < grid.WEST + col * grid.RES)
    row += int(row + 1 < grid.ROWS and lat <= grid.NORTH - (row + 1) * grid.RES)
    row -= int(row > 0 and lat > grid.NORTH - row * grid.RES)
    west, north = grid.TRANSFORM * (col, row)
    east, south = grid.TRANSFORM * (col + 1, row + 1)
    x, y = grid.TRANSFORM * (col + 0.5, row + 0.5)
    return {"id": f"r{row}c{col}", "row": row, "col": col, "center": {"lon": x, "lat": y},
            "bbox": [west, south, east, north], "resolution": "nominal 1 km"}


def number(value):
    return float(value) if not np.ma.is_masked(value) and np.isfinite(value) else None


def read_cell(package, cell):
    names = package.indices
    with raster_env(package.stack_path):
        src = dataset(package.stack_path)
        values = src.read(list(names.values()), window=Window(cell["col"], cell["row"], 1, 1), masked=True)[:, 0, 0]
    result = {}
    for name, raw in zip(names, values, strict=True):
        value = number(raw)
        if value is not None and package.bands[name]["logical_dtype"] != "float32":
            value = int(round(value))
        result[name] = value
    return result


@lru_cache(maxsize=8)
def transformer(crs):
    return Transformer.from_crs(grid.CRS, crs, always_xy=True)


def gdal_cache_stats():
    """GDAL block-cache use and limit in bytes, from the GDAL rasterio reads through.

    osgeo.gdal and rasterio can bundle different GDAL libraries in one process; only
    rasterio's serves these reads, so its cache is the one that grows. The 64-bit
    getters return bytes. Returns None when the library or the getters are missing.
    """
    try:
        libraries = Path(rasterio.__file__).resolve().parent.parent / "rasterio.libs"
        gdal = ctypes.CDLL(str(next(libraries.glob("libgdal*"))))
        used, maximum = gdal.GDALGetCacheUsed64, gdal.GDALGetCacheMax64
    except (OSError, StopIteration, AttributeError):
        return None
    used.restype = maximum.restype = ctypes.c_longlong
    return used(), maximum()


def sample_exact(path, lon, lat):
    with raster_env(path):
        src = dataset(path)
        x, y = transformer(src.crs.to_wkt()).transform(lon, lat)
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        row, col = src.index(x, y)
        if not (0 <= row < src.height and 0 <= col < src.width):
            return None
        return number(src.read(1, window=Window(col, row, 1, 1), masked=True)[0, 0])


def validate_terrain(dem, slope, slope_unit):
    if slope_unit != "percent":
        raise ValueError("SLOPE90_UNIT must be percent for the original Albers slope input")
    for path, label in ((dem, "DEM90_PATH"), (slope, "SLOPE90_PATH")):
        with raster_env(path), rasterio.open(path) as src:
            if src.count != 1 or src.crs is None:
                raise ValueError(f"{label} must have one band and an explicit CRS")
            crs = CRS.from_user_input(src.crs)
            # GLO-90 is a 3-arcsecond source, not the resampled 1 km DEM.
            if label == "DEM90_PATH" and (
                not crs.equals(CRS.from_user_input(grid.CRS), ignore_axis_order=True)
                or not math.isclose(src.transform.a, 3 / 3600) or not math.isclose(src.transform.e, -3 / 3600)
                or src.transform.b != 0 or src.transform.d != 0
            ):
                raise ValueError(f"{label} must be the supplied WGS 84 90 m (3 arcsecond) Copernicus DEM")
            if label == "SLOPE90_PATH" and (
                not crs.is_projected or "albers" not in crs.coordinate_operation.method_name.lower()
                or not math.isclose(abs(src.transform.a), 90) or not math.isclose(abs(src.transform.e), 90)
            ):
                raise ValueError(f"{label} must be the 90 m Albers percentage slope raster")
