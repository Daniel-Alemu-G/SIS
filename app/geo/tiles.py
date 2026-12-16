"""Render a tile from the COG for the offline PMTiles build, never per request."""

from contextlib import nullcontext
from io import BytesIO
import math

from affine import Affine
import numpy as np
from PIL import Image
from pyproj import CRS
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT

from config import grid

from .rasters import dataset, raster_env, transformer


SIZE = 256
WEB = "EPSG:3857"
HALF_WORLD = math.pi * CRS.from_user_input(WEB).ellipsoid.semi_major_metre
_GRID_BBOX = transformer(WEB).transform_bounds(grid.WEST, grid.SOUTH, grid.EAST, grid.NORTH)
_GRID_PIXEL_SIZE = max((_GRID_BBOX[2] - _GRID_BBOX[0]) / grid.COLS, (_GRID_BBOX[3] - _GRID_BBOX[1]) / grid.ROWS)


def tile_transform(z, x, y):
    width = 2 * HALF_WORLD / (1 << z)
    west, north = x * width - HALF_WORLD, HALF_WORLD - y * width
    return Affine(width / SIZE, 0, west, 0, -width / SIZE, north)


def tiles_covering_grid(z):
    """XYZ column and row ranges whose 256 px tiles intersect the grid extent."""
    if not 0 <= z <= 22:
        raise ValueError("z must be an integer between 0 and 22")
    count = 1 << z
    width = 2 * HALF_WORLD / count
    left, bottom, right, top = _GRID_BBOX

    def column(lon):
        return math.floor((lon + HALF_WORLD) / width)

    def row(lat):
        return math.floor((HALF_WORLD - lat) / width)

    last = count - 1
    first_col = max(0, min(last, column(left)))
    last_col = max(0, min(last, column(math.nextafter(right, -math.inf))))
    first_row = max(0, min(last, row(math.nextafter(top, -math.inf))))
    last_row = max(0, min(last, row(bottom)))
    return range(first_col, last_col + 1), range(first_row, last_row + 1)


def overview_level(factors, pixel_size):
    """Pick the coarsest stored overview no coarser than the display pixels."""
    for index in range(len(factors) - 1, -1, -1):
        if factors[index] * _GRID_PIXEL_SIZE <= pixel_size:
            return index
    return None


def render_pixels(values, valid, layer, ramp, confidence=None):
    rgba = np.zeros((*values.shape, 4), dtype=np.uint8)
    if layer["type"] == "categorical":
        for code, item in layer["classes"].items():
            rgba[valid & (values == int(code))] = (*bytes.fromhex(item["color"][1:]), 255)
    else:
        low, high = layer["min"], layer["max"]
        scaled = np.clip((values[valid].astype(np.float64) - low) / (high - low), 0, 1)
        positions, colors = zip(*ramp["stops"], strict=True)
        channels = np.array([list(bytes.fromhex(color[1:])) for color in colors]).T
        rgb = np.stack([np.rint(np.interp(scaled, positions, channel)) for channel in channels], axis=1)
        rgba[valid, :3] = rgb.astype(np.uint8)
        rgba[valid, 3] = (255 if confidence is None else
                          np.rint(255 * (0.3 + 0.7 * np.clip(confidence[valid], 0, 1))).astype(np.uint8))
    return rgba


def png(pixels, *, compress_level=6):
    out = BytesIO()
    Image.fromarray(pixels).save(out, format="PNG", compress_level=compress_level)
    return out.getvalue()


EMPTY = png(np.zeros((SIZE, SIZE, 4), dtype=np.uint8))


def tile_png(runtime, layer, z, x, y, *, cache_mb=None, manage_env=True, compress_level=6):
    """Render one tile. manage_env=False lets the offline builder keep one GDAL
    environment (and its block cache) alive across many tiles."""
    transform = tile_transform(z, x, y)
    west, north = transform * (0, 0)
    east, south = transform * (SIZE, SIZE)
    left, bottom, right, top = _GRID_BBOX
    if west >= right or east <= left or south >= top or north <= bottom:
        return EMPTY

    package = runtime.package
    index = package.indices[layer["band"]]
    # WarpedVRT alone can read the native grid even for a zoomed-out tile.
    overview = overview_level(package.manifest["overview_factors"], transform.a)
    options = dict(crs=WEB, transform=transform, width=SIZE, height=SIZE, src_nodata=grid.NODATA, nodata=grid.NODATA)
    categorical = layer["type"] != "continuous"
    # Independently clip to the country's nearest mask and to valid source cells,
    # so the bilinear image cannot bleed across country/no-data edges. Continuous
    # layers read only the mask here; their values come from the bilinear pass.
    env = raster_env(package.stack_path, cache_mb=cache_mb)
    with env if manage_env else nullcontext():
        src = dataset(package.stack_path, overview=overview, cache_mb=cache_mb)
        if categorical:
            with WarpedVRT(src, resampling=Resampling.nearest, **options) as vrt:
                values, mask = vrt.read([index, package.indices["ethiopia_mask"]])
            valid = (mask == 1) & (values != grid.NODATA) & np.isfinite(values)
        else:
            with WarpedVRT(src, resampling=Resampling.nearest, **options) as vrt:
                mask = vrt.read(package.indices["ethiopia_mask"])
            valid = mask == 1
        if not valid.any():
            return EMPTY
        confidence = None
        if not categorical:
            fade = layer.get("fade_by_confidence")
            indices = [index, package.indices["es_confidence"]] if fade else [index]
            with WarpedVRT(src, resampling=Resampling.bilinear, **options) as vrt:
                result = vrt.read(indices)
            values = result[0]
            valid &= (values != grid.NODATA) & np.isfinite(values)
            if fade:
                confidence = np.where(np.isfinite(result[1]) & (result[1] != grid.NODATA), result[1], 0)
            if not valid.any():
                return EMPTY
    return png(render_pixels(values, valid, layer, runtime.ramps.get(layer.get("ramp")), confidence),
               compress_level=compress_level)
