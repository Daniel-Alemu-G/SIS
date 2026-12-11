"""Validate and restore the accepted stack package once per serving process."""

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from osgeo import gdal
from scoring.engine import ScoringEngine

from config import stack_v2

from .catalogue import layer_catalogue
from .raster_sources import RasterPath, raster_options, raster_path
from .rasters import validate_terrain
from .storage import InputPath, R2Object, RemoteObjectChecks, head_object, input_path, open_text
from .woreda_lookup import read_lookup


SEASONS = ("kiremt", "belg", "bega")


def _configured_value(name):
    value = getattr(settings, name, None)
    if not value:
        raise ImproperlyConfigured(f"Set {name} to the input file path.")
    return value


def configured_path(name):
    return Path(_configured_value(name)).absolute()


def configured_input(name) -> InputPath:
    try:
        return input_path(_configured_value(name))
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name}: {exc}") from exc


def read_json(path: InputPath, *, identities=None):
    def reject_constant(value):
        raise ValueError(f"non-JSON constant {value} in {path}")
    with open_text(path, identities=identities) as file:
        try:
            return json.load(file, parse_constant=reject_constant)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Cannot parse JSON from {path}: {exc}") from exc


def signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True)
class Package:
    stack_path: RasterPath
    manifest: dict
    indices: dict[str, int]
    bands: dict[str, dict]
    engine: ScoringEngine

    @property
    def version(self):
        return self.manifest["stack_version"]


def load_package():
    return _load_package(configured_input("STACK_PATH"), read_json(configured_input("MANIFEST_PATH")))


def _load_package(source: InputPath, manifest, *, size: int | None = None):
    if not isinstance(manifest, dict) or manifest.get("status") != "accepted":
        raise ValueError("MANIFEST_PATH must describe the accepted stack v2, not a candidate build")
    if size is None:
        size = source.stat().st_size if isinstance(source, Path) else head_object(source).size
    if size != manifest["raster_size_bytes"]:
        raise ValueError("STACK_PATH size does not match the frozen manifest")
    path = raster_path(source)
    with gdal.config_options(raster_options(path), thread_local=True), gdal.ExceptionMgr():
        indices = stack_v2.assert_stack_matches_manifest(path, manifest)
    return Package(path, manifest, indices, {band["name"]: band for band in manifest["bands"]}, stack_v2.frozen_engine(manifest))


def load_woreda_lookup(package, path: InputPath | None = None, *, identities=None):
    if path is None:
        path = configured_input("WOREDA_LOOKUP_PATH")
    contract = package.manifest["lookup"]
    with open_text(path, identities=identities) as file:
        lookup = read_lookup(file)
    if len(lookup) != contract["rows"]:
        raise ValueError("woreda lookup row count does not match the manifest")
    return lookup


@dataclass(frozen=True)
class Runtime:
    package: Package
    dem: RasterPath
    slope: RasterPath
    lookup: dict
    crops: dict
    layers: dict
    ramps: dict
    labels: dict
    meta: dict
    signatures: dict
    remote: RemoteObjectChecks

    def files_unchanged(self, *, cache_remote=False):
        return (all(signature(path) == initial for path, initial in self.signatures.items())
                and self.remote.unchanged(cached=cache_remote))


@lru_cache(maxsize=1)
def get_runtime():
    try:
        paths = {name: configured_input(name) for name in (
            "MANIFEST_PATH", "WOREDA_LOOKUP_PATH", "LAYERS_PATH", "FACTOR_LABELS_PATH", "CROPS_META_PATH", "ATTRIBUTION_PATH",
        )}
        rasters = tuple(configured_input(name) for name in ("STACK_PATH", "DEM90_PATH", "SLOPE90_PATH"))
        stack, dem_source, slope_source = rasters
        signatures = {path: signature(path) for path in (*paths.values(), *rasters) if isinstance(path, Path)}
        identities = {source: head_object(source) for source in dict.fromkeys(rasters) if isinstance(source, R2Object)}
        manifest = read_json(paths["MANIFEST_PATH"], identities=identities)
        package = _load_package(stack, manifest, size=identities[stack].size if isinstance(stack, R2Object) else None)
        lookup = load_woreda_lookup(package, paths["WOREDA_LOOKUP_PATH"], identities=identities)
        dem, slope = raster_path(dem_source), raster_path(slope_source)
        validate_terrain(dem, slope, settings.SLOPE90_UNIT)
        labels = read_json(paths["FACTOR_LABELS_PATH"], identities=identities)
        crop_meta = read_json(paths["CROPS_META_PATH"], identities=identities)
        attribution = read_json(paths["ATTRIBUTION_PATH"], identities=identities)
        crops = {crop.crop: {
            "id": crop.crop, "display_name": crop.display_name, "index": crop.index,
            "scientific_name": crop_meta[crop.crop]["scientific_name"],
            "seasons": list(crop.seasons), "layer_id": f"viability_{crop.crop}",
        } for crop in package.engine.config.crops}
        ramps, layers = layer_catalogue(read_json(paths["LAYERS_PATH"], identities=identities), package.bands, crops)
        params = manifest["scoring"]["configuration"]["params"]
        initial_grid = manifest["grid"]
        meta = {"stack_version": package.version, "raster_sha256": manifest["raster_sha256"],
                "formula_version": manifest["scoring"]["formula_version"], "grid": initial_grid,
                "bounds": [initial_grid["extent"][key] for key in ("west", "south", "east", "north")],
                "scoring": {
                    "score_classes": params["score_classes"],
                    "soil_quality_weights": {"mean": params["soil_quality"]["mean_weight"],
                                             "min": params["soil_quality"]["min_weight"]},
                    "drought_weight": params["drought"]["weight"],
                    **params["viability"], **params["blend"],
                    "reliability_threshold_ratio": params["rainfall_reliability"]["threshold_ratio"],
                    **{key: manifest["scoring"]["calibration"][key] for key in ("cv_low", "cv_high")},
                }, "sources": attribution["sources"], "attribution": [row["attribution"] for row in attribution["sources"]],
            "disclaimer": attribution["disclaimer"]}
        if settings.ASSET_BASE_URL:
            base = f"{settings.ASSET_BASE_URL}/v{package.version}"
            meta["display_assets"] = {"roads": f"{base}/roads.pmtiles",
                                      "regions": f"{base}/eth_admin1_region.geojson",
                                      "woredas": f"{base}/eth_admin3_woreda.geojson"}
        runtime = Runtime(package, dem, slope, lookup, crops, layers, ramps, labels, meta, signatures, RemoteObjectChecks(identities))
        if not runtime.files_unchanged():
            raise ValueError("serving inputs changed during startup; deploy immutable files and restart")
        return runtime
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise ImproperlyConfigured(f"Cannot initialize the frozen stack v2 and serving data: {exc}") from exc
