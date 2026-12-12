"""Read-only Django endpoints for stack v2."""

import math
import os

from django.conf import settings
from django.db import DatabaseError
from django.http import HttpResponse
from rasterio.errors import RasterioError

from . import spatial
from .catalogue import stats_layers
from .http import endpoint, error, json_response
from .rasters import cell_at, gdal_cache_stats, read_cell
from .report import point_report
from .runtime import get_runtime
from .tiles import tile_png


def log_gdal_cache(api):
    """Print process-wide GDAL block-cache use when GDAL_CACHE_LOG is enabled."""
    if os.environ.get("GDAL_CACHE_LOG", "").strip().lower() in ("", "0", "false", "no", "off"):
        return
    stats = gdal_cache_stats()
    if stats is None:
        print(f"GDAL cache [{api}]: unavailable, rasterio's GDAL library was not found", flush=True)
        return
    used, maximum = stats
    if settings.GDAL_CACHE_MAX_MB > 0:
        # The Env-scoped cap is restored after each read, so report the configured one.
        maximum = settings.GDAL_CACHE_MAX_MB * 1024 ** 2
    print(f"GDAL cache [{api}]: {used / 1024 ** 2:.1f} MB used / {maximum / 1024 ** 2:.1f} MB max", flush=True)


def add_named_objects(report, lon, lat, woreda_id):
    reason = "PostGIS named-object data is not configured"
    if settings.POSTGIS_ENABLED:
        try:
            loaded = spatial.loaded_datasets()
            if loaded["woredas"] and woreda_id:
                report["location"] = spatial.exact_woreda(lon, lat)
            if loaded["samples"]:
                report["soil"]["nearest_sample"] = spatial.nearest_sample(lon, lat)
            if loaded["roads"] and loaded["places"]:
                report["access"] = spatial.access(lon, lat)
                return
            reason = "PostGIS road or administrative-capital data is not loaded"
        except DatabaseError:
            reason = "PostGIS named-object data is temporarily unavailable"
    report["unavailable"].append({"section": "access", "reason": reason})


@endpoint(throttle=True)
def point(request):
    try:
        lon, lat = float(request.GET["lon"]), float(request.GET["lat"])
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError()
    except (KeyError, ValueError, OverflowError):
        return error("invalid_coordinates", "lon and lat must be finite decimal coordinates.", 400)
    cell = cell_at(lon, lat)
    if cell is None:
        return error("invalid_coordinates", "lon and lat must be inside the common grid extent.", 400)
    mode, crop = request.GET.get("mode", "soil"), request.GET.get("crop")
    if mode not in ("soil", "viability"):
        return error("invalid_mode", "mode must be soil or viability.", 400)
    runtime = get_runtime()
    if crop is not None and crop not in runtime.crops:
        return error("unknown_crop", "Unknown crop id. See /api/crops/.", 400)
    if crop is None and mode == "viability":
        crop = next(iter(runtime.crops))
    try:
        bands = read_cell(runtime.package, cell)
        if bands["ethiopia_mask"] != 1:
            return error("outside_ethiopia", "No data for this location.", 404)
        report = point_report(runtime, cell, bands, lon, lat, mode, crop)
    except RasterioError:
        return error("raster_unavailable", "Raster report is temporarily unavailable.", 503)
    add_named_objects(report, lon, lat, bands["woreda_id"])
    log_gdal_cache("point")
    return json_response(report)


@endpoint(throttle=True)
def search(request):
    text = request.GET.get("q", "").strip()
    if not 2 <= len(text) <= 120 or any(ord(char) < 32 or ord(char) == 127 for char in text):
        return error("invalid_query", "q must contain 2 to 120 characters without control characters.", 400)
    raw_limit = request.GET.get("limit", "8")
    if not raw_limit.isascii() or not raw_limit.isdecimal() or len(raw_limit) > 2 or not 1 <= int(raw_limit) <= 25:
        return error("invalid_limit", "limit must be an integer between 1 and 25.", 400)
    if settings.POSTGIS_ENABLED:
        try:
            loaded = spatial.loaded_datasets()
            if loaded["woredas"] and loaded["places"]:
                return json_response(spatial.search_places(text, int(raw_limit)))
        except DatabaseError:
            pass
    return error("search_unavailable", "PostGIS search data is not ready.", 503)


@endpoint()
def stats(request):
    runtime = get_runtime()
    layer = request.GET.get("layer")
    if layer not in stats_layers(runtime.layers):
        return error("unknown_layer", "Woreda statistics are not supported for that layer.", 404)
    if settings.POSTGIS_ENABLED:
        try:
            values = spatial.woreda_stats(layer, runtime.package.version)
            if values:
                return json_response(values)
        except DatabaseError:
            pass
    return error("stats_unavailable", "Woreda statistics for this stack have not been loaded or are temporarily unavailable.", 503)


@endpoint()
def layers(request):
    runtime = get_runtime()
    version = runtime.package.version
    return json_response({"stack_version": version, "tiles": f"/tiles/v{version}/{{layer_id}}/{{z}}/{{x}}/{{y}}.png",
                          "maxzoom": settings.TILE_MAX_ZOOM, "layers": list(runtime.layers.values()), "ramps": runtime.ramps})


@endpoint()
def crops(request):
    runtime = get_runtime()
    return json_response({"stack_version": runtime.package.version, "default": next(iter(runtime.crops)),
                          "crops": list(runtime.crops.values())})


@endpoint()
def meta(request):
    return json_response(get_runtime().meta)


@endpoint()
def health(request):
    runtime = get_runtime()
    try:
        ready = runtime.files_unchanged(cache_remote=True)
    except OSError:
        ready = False
    state = {"stack_version": runtime.package.version, "raster_sha256": runtime.meta["raster_sha256"],
             "engine_loaded": True, "stack": "ok" if ready else "serving_files_changed", "database": "not_configured"}
    if settings.POSTGIS_ENABLED:
        try:
            state["datasets"] = spatial.loaded_datasets()
            state["database"] = "ok" if all(state["datasets"].values()) else "not_loaded"
        except DatabaseError:
            state["database"] = "unavailable"
        ready &= state["database"] == "ok"
    return json_response({"status": "ok" if ready else "unavailable", **state}, 200 if ready else 503)


@endpoint()
def tile(request, version, layer_id, z, x, y):
    runtime = get_runtime()
    version, z, x, y = map(int, (version, z, x, y))
    if version != runtime.package.version:
        return error("unknown_stack_version", "Tile stack version is unavailable.", 404)
    layer = runtime.layers.get(layer_id)
    if layer is None or not layer["available"]:
        return error("unknown_layer", "Tile layer is unavailable.", 404)
    if z > settings.TILE_MAX_ZOOM or x >= 1 << z or y >= 1 << z:
        return error("invalid_tile", "Tile coordinates are outside the supported zoom or tile grid.", 404)
    try:
        content = tile_png(runtime, layer, z, x, y)
    except RasterioError:
        return error("raster_unavailable", "Raster tile is temporarily unavailable.", 503)
    log_gdal_cache("tiles")
    response = HttpResponse(content, content_type="image/png")
    response["Cache-Control"] = f"public, max-age={settings.TILE_CACHE_SECONDS}"
    return response
