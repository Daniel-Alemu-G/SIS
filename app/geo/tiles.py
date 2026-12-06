"""Render a single versioned tile from the COG, never a derived map layer."""

from io import BytesIO
import math

from affine import Affine
import numpy as np
from PIL import Image
from pyproj import CRS
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT

from config import grid

from .rasters import dataset, transformer


SIZE = 256
WEB = "EPSG:3857"
HALF_WORLD = math.pi * CRS.from_user_input(WEB).ellipsoid.semi_major_metre
_GRID_BBOX = transformer(WEB).transform_bounds(grid.WEST, grid.SOUTH, grid.EAST, grid.NORTH)


def tile_transform(z, x, y):
    width = 2 * HALF_WORLD / (1 << z)
    west, north = x * width - HALF_WORLD, HALF_WORLD - y * width
    return Affine(width / SIZE, 0, west, 0, -width / SIZE, north)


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


def png(pixels):
    out = BytesIO()
    Image.fromarray(pixels).save(out, format="PNG")
    return out.getvalue()


EMPTY = png(np.zeros((SIZE, SIZE, 4), dtype=np.uint8))


def tile_png(runtime, layer, z, x, y):
    transform = tile_transform(z, x, y)
    west, north = transform * (0, 0)
    east, south = transform * (SIZE, SIZE)
    left, bottom, right, top = _GRID_BBOX
    if west >= right or east <= left or south >= top or north <= bottom:
        return EMPTY

    package = runtime.package
    index = package.indices[layer["band"]]
    src = dataset(package.stack_path)
    options = dict(crs=WEB, transform=transform, width=SIZE, height=SIZE, src_nodata=grid.NODATA, nodata=grid.NODATA)
    # Independently clip to the country's nearest mask and to valid source cells,
    # so the bilinear image cannot bleed across country/no-data edges.
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with WarpedVRT(src, resampling=Resampling.nearest, **options) as vrt:
            nearest, mask = vrt.read([index, package.indices["ethiopia_mask"]])
        valid = (mask == 1) & (nearest != grid.NODATA) & np.isfinite(nearest)
        if not valid.any():
            return EMPTY
        confidence = None
        if layer["type"] == "continuous":
            fade = layer.get("fade_by_confidence")
            indices = [index, package.indices["es_confidence"]] if fade else [index]
            with WarpedVRT(src, resampling=Resampling.bilinear, **options) as vrt:
                result = vrt.read(indices)
            values = result[0]
            valid &= (values != grid.NODATA) & np.isfinite(values)
            if fade:
                confidence = np.where(np.isfinite(result[1]) & (result[1] != grid.NODATA), result[1], 0)
        else:
            values = nearest
    return png(render_pixels(values, valid, layer, runtime.ramps.get(layer.get("ramp")), confidence))
