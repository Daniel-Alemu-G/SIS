"""Validate and restore the accepted stack package once per serving process."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from osgeo import gdal
from scoring.engine import ScoringEngine

from config import stack_v2

from .catalogue import layer_catalogue
from .rasters import validate_terrain
from .woreda_lookup import read_lookup


SEASONS = ("kiremt", "belg", "bega")


def configured_path(name):
    value = getattr(settings, name, None)
    if not value:
        raise ImproperlyConfigured(f"Set {name} to the input file path.")
    return Path(value).absolute()


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def read_json(path):
    def reject_constant(value):
        raise ValueError(f"non-JSON constant {value} in {path}")
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True)
class Package:
    stack_path: Path
    manifest: dict
    indices: dict[str, int]
    bands: dict[str, dict]
    engine: ScoringEngine

    @property
    def version(self):
        return self.manifest["stack_version"]


def load_package():
    path, manifest_path = configured_path("STACK_PATH"), configured_path("MANIFEST_PATH")
    manifest = read_json(manifest_path)
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")  # No stats sidecars on read, even for inspected inputs.
    with gdal.ExceptionMgr():
        indices = stack_v2.assert_stack_matches_manifest(path, manifest)
    if manifest.get("status") != "accepted":
        raise ValueError("MANIFEST_PATH must describe the accepted stack v2, not a candidate build")
    if path.stat().st_size != manifest["raster_size_bytes"] or sha256(path) != manifest["raster_sha256"]:
        raise ValueError("STACK_PATH size or SHA-256 does not match the frozen manifest")
    return Package(path, manifest, indices, {band["name"]: band for band in manifest["bands"]}, stack_v2.frozen_engine(manifest))


def load_woreda_lookup(package):
    path = configured_path("WOREDA_LOOKUP_PATH")
    contract = package.manifest["lookup"]
    if sha256(path) != contract["sha256"]:
        raise ValueError("WOREDA_LOOKUP_PATH SHA-256 does not match the frozen manifest")
    lookup = read_lookup(path)
    if len(lookup) != contract["rows"]:
        raise ValueError("woreda lookup row count does not match the manifest")
    return lookup


@dataclass(frozen=True)
class Runtime:
    package: Package
    dem: Path
    slope: Path
    lookup: dict
    crops: dict
    layers: dict
    ramps: dict
    labels: dict
    meta: dict
    signatures: dict

    def files_unchanged(self):
        return all(signature(path) == initial for path, initial in self.signatures.items())


@lru_cache(maxsize=1)
def get_runtime():
    try:
        paths = {name: configured_path(name) for name in (
            "STACK_PATH", "MANIFEST_PATH", "DEM90_PATH", "SLOPE90_PATH", "WOREDA_LOOKUP_PATH",
            "LAYERS_PATH", "FACTOR_LABELS_PATH", "CROPS_META_PATH", "ATTRIBUTION_PATH",
        )}
        signatures = {path: signature(path) for path in paths.values()}
        package = load_package()
        lookup = load_woreda_lookup(package)
        dem, slope = paths["DEM90_PATH"], paths["SLOPE90_PATH"]
        validate_terrain(dem, slope, settings.SLOPE90_UNIT)
        labels = read_json(paths["FACTOR_LABELS_PATH"])
        crop_meta = read_json(paths["CROPS_META_PATH"])
        attribution = read_json(paths["ATTRIBUTION_PATH"])
        crops = {crop.crop: {
            "id": crop.crop, "display_name": crop.display_name, "index": crop.index,
            "scientific_name": crop_meta[crop.crop]["scientific_name"],
            "seasons": list(crop.seasons), "layer_id": f"viability_{crop.crop}",
        } for crop in package.engine.config.crops}
        ramps, layers = layer_catalogue(read_json(paths["LAYERS_PATH"]), package.bands, crops)
        manifest = package.manifest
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
        runtime = Runtime(package, dem, slope, lookup, crops, layers, ramps, labels, meta, signatures)
        if not runtime.files_unchanged():
            raise ValueError("serving inputs changed during startup; deploy immutable files and restart")
        return runtime
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise ImproperlyConfigured(f"Cannot initialize the frozen stack v2 and serving data: {exc}") from exc
