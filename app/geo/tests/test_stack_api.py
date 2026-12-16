from contextlib import redirect_stdout
from io import StringIO
import json
import math
import os
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
import numpy as np
from osgeo import gdal, osr
import rasterio
from rasterio.windows import Window

from app.geo import views
from app.geo.catalogue import layer_catalogue
from app.geo.rasters import cell_at, dataset, gdal_cache_stats, raster_env, read_cell, validate_terrain
from app.geo.runtime import get_runtime, load_package, load_raster_tiles
from app.geo.tiles import render_pixels, tiles_covering_grid
from config import grid


class StackApiUnitTests(SimpleTestCase):
    def test_invalid_coordinates_mode_and_http_method(self):
        for values in ({}, {"lon": "inf", "lat": 9}, {"lon": 39, "lat": "NaN"}, {"lon": grid.EAST, "lat": grid.NORTH}):
            response = self.client.get("/api/point/", values)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"]["code"], "invalid_coordinates")
            self.assertEqual(response.headers["X-Stack-Version"], "2")
        response = self.client.get("/api/point/", {"lon": 39, "lat": 9, "mode": "invalid"})
        self.assertEqual(response.json()["error"]["code"], "invalid_mode")
        self.assertEqual(self.client.post("/api/point/").status_code, 405)

    def test_grid_footprint_includes_only_north_and_west_edges(self):
        col, row = 700, 200
        x, y = grid.TRANSFORM * (col, row)
        c = cell_at(x, y)
        self.assertEqual((c["col"], c["row"]), (col, row))
        self.assertEqual(cell_at(math.nextafter(x, -math.inf), y)["col"], col - 1)
        self.assertEqual(cell_at(x, math.nextafter(y, math.inf))["row"], row - 1)
        a, b = grid.TRANSFORM * (col + 1, row + 1)
        self.assertEqual(c["bbox"], [x, b, a, y])
        self.assertIsNone(cell_at(x, grid.SOUTH))

    def test_tile_colours_keep_zero_and_nodata_separate(self):
        values = np.array([[0, 1, -9999]])
        valid = values != -9999
        classes = {"type": "categorical", "classes": {"0": {"color": "#aaaaaa"}, "1": {"color": "#0011ff"}}}
        rgba = render_pixels(values, valid, classes, None)
        self.assertEqual(rgba.tolist(), [[[170, 170, 170, 255], [0, 17, 255, 255], [0, 0, 0, 0]]])
        gradient = {"type": "continuous", "min": 0, "max": 1}
        ramp = {"stops": [[0, "#000000"], [1, "#ffffff"]]}
        rgba = render_pixels(values, valid, gradient, ramp, confidence=np.array([[0, 1, 1]]))
        self.assertEqual(rgba.tolist(), [[[0, 0, 0, 76], [255, 255, 255, 255], [0, 0, 0, 0]]])

    def test_do_not_label_a_resampled_dem_as_exact_90m(self):
        with tempfile.TemporaryDirectory() as directory:
            dem = Path(directory) / "dem-1km.tif"
            with rasterio.open(dem, "w", driver="GTiff", count=1, width=2, height=2,
                               dtype="float32", crs=grid.CRS, transform=grid.TRANSFORM) as dst:
                dst.write(np.ones((2, 2), dtype=np.float32), 1)
            with self.assertRaisesRegex(ValueError, "DEM90_PATH must be .*90 m"):
                validate_terrain(dem, dem, "percent")

    def test_unconfirmed_units_and_palettes_are_not_served(self):
        config = {"ramps": {"sequential": {"stops": [[0, "#000000"], [1, "TBD"]]}}, "layers": [
            {"id": "sg_p", "category": "nutrient"}, {"id": "sg_n", "category": "nutrient"},
            {"id": "missing", "category": "nutrient"},
        ]}
        bands = {"sg_p": {"unit": "mg/100kg", "statistics": {"min": 0, "max": 3000}}, "sg_n": {"unit": "TBD"}}
        ramps, layers = layer_catalogue(config, bands, {})
        self.assertEqual(ramps, {})
        self.assertFalse(layers["sg_p"]["available"])
        self.assertFalse(layers["missing"]["available"])
        self.assertNotIn("sg_n", layers)
        self.assertNotIn("TBD", json.dumps(layers))

    def test_local_path_settings_are_anchored_to_the_project(self):
        from app.settings import BASE_DIR, path_env

        with patch.dict(os.environ, {"SOIL_TEST_PATH": "data/processed/example.tif"}):
            self.assertEqual(path_env("SOIL_TEST_PATH"), str(BASE_DIR / "data/processed/example.tif"))
        with patch.dict(os.environ, {"SOIL_TEST_PATH": str(BASE_DIR / "data/absolute.tif")}):
            self.assertEqual(path_env("SOIL_TEST_PATH"), str(BASE_DIR / "data/absolute.tif"))
        with patch.dict(os.environ, {"SOIL_TEST_PATH": "~/example.tif"}):
            self.assertEqual(path_env("SOIL_TEST_PATH"), str(Path.home() / "example.tif"))
        with patch.dict(os.environ, {"SOIL_TEST_PATH": "s3://bucket/release/file.tif"}):
            self.assertEqual(path_env("SOIL_TEST_PATH"), "s3://bucket/release/file.tif")

    def test_grid_tile_ranges_cover_the_extent(self):
        columns, rows = tiles_covering_grid(10)
        self.assertEqual((len(columns), len(rows)), (44, 34))
        self.assertEqual((columns.start, rows.start), (605, 469))
        for zoom in (0, 5):
            columns, rows = tiles_covering_grid(zoom)
            self.assertTrue(columns and rows)
            self.assertGreaterEqual(columns.start, 0)
            self.assertLessEqual(columns.stop, 1 << zoom)
            self.assertGreaterEqual(rows.start, 0)
            self.assertLessEqual(rows.stop, 1 << zoom)

    def test_layer_catalogue_publishes_manifest_pmtiles_urls(self):
        runtime = SimpleNamespace(
            package=SimpleNamespace(version=2),
            layers={"soil_score_overall": {"id": "soil_score_overall", "available": True},
                    "best_crop": {"id": "best_crop", "available": False}},
            ramps={},
            raster_tiles={"maxzoom": 10, "layers": {
                "soil_score_overall": "https://assets.example/release/v2/frontend/soil_score_overall.0123456789ab.pmtiles",
            }},
        )
        with patch("app.geo.views.get_runtime", return_value=runtime):
            data = self.client.get("/api/layers/").json()
        self.assertEqual(data["raster_tiles"], {"format": "pmtiles", "maxzoom": 10})
        self.assertEqual(data["maxzoom"], 10)
        self.assertEqual(data["layers"][0]["pmtiles"],
                         "https://assets.example/release/v2/frontend/soil_score_overall.0123456789ab.pmtiles")
        self.assertNotIn("pmtiles", data["layers"][1])

    def test_raster_tile_manifest_urls_and_validation(self):
        package = SimpleNamespace(version=2)
        layers = {"soil_score_overall": {"id": "soil_score_overall", "available": True},
                  "best_crop": {"id": "best_crop", "available": False}}
        valid = {"format": "pmtiles", "stack_version": 2, "maxzoom": 10, "layers": {
            "soil_score_overall": {"file": "soil_score_overall.0123456789ab.pmtiles"},
            "best_crop": {"file": "best_crop.0123456789ab.pmtiles"},
        }}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "raster_tiles_manifest.json"
            path.write_text(json.dumps(valid))
            with override_settings(ASSET_BASE_URL="https://assets.example/release/"):
                data = load_raster_tiles(path, package, layers)
            self.assertEqual(data["maxzoom"], 10)
            self.assertEqual(data["base_url"], "https://assets.example/release/v2/frontend")
            self.assertEqual(data["layers"], {
                "soil_score_overall": "https://assets.example/release/v2/frontend/soil_score_overall.0123456789ab.pmtiles",
            })
            for changes, error in (
                ({"format": "mbtiles"}, "format"),
                ({"stack_version": 3}, "stack_version"),
                ({"maxzoom": True}, "maxzoom"),
                ({"layers": {"soil_score_overall": {"file": "../escape.pmtiles"}}}, "invalid raster tile file"),
            ):
                path.write_text(json.dumps({**valid, **changes}))
                with override_settings(ASSET_BASE_URL="https://assets.example/release"), \
                        self.assertRaisesRegex(ValueError, error):
                    load_raster_tiles(path, package, layers)
            with override_settings(ASSET_BASE_URL=""):
                with self.assertRaisesRegex(ValueError, "ASSET_BASE_URL"):
                    load_raster_tiles(path, package, layers)

    def test_frontend_assets_share_one_versioned_base(self):
        from app.geo.runtime import public_asset_base
        with override_settings(ASSET_BASE_URL="https://assets.example/release/"):
            self.assertEqual(public_asset_base(2), "https://assets.example/release/v2/frontend")

    def test_gdal_cache_log_is_opt_in(self):
        with patch.dict(os.environ):
            os.environ.pop("GDAL_CACHE_LOG", None)
            out = StringIO()
            with redirect_stdout(out):
                views.log_gdal_cache("point")
            self.assertEqual(out.getvalue(), "")
        for disabled in ("0", "false", "off"):
            with patch.dict(os.environ, {"GDAL_CACHE_LOG": disabled}):
                out = StringIO()
                with redirect_stdout(out):
                    views.log_gdal_cache("tiles")
                self.assertEqual(out.getvalue(), "")
        with patch.dict(os.environ, {"GDAL_CACHE_LOG": "1"}):
            with patch.object(views, "gdal_cache_stats", return_value=(1024 ** 2, 64 * 1024 ** 2)):
                out = StringIO()
                with redirect_stdout(out):
                    views.log_gdal_cache("point")
            self.assertEqual(out.getvalue(), "GDAL cache [point]: 1.0 MB used / 64.0 MB max\n")
            with patch.object(views, "gdal_cache_stats", return_value=(1024 ** 2, 786 * 1024 ** 2)):
                out = StringIO()
                with redirect_stdout(out):
                    views.log_gdal_cache("point")
            self.assertEqual(out.getvalue(), "GDAL cache [point]: 1.0 MB used / 64.0 MB max\n")
            with override_settings(GDAL_CACHE_MAX_MB=0):
                with patch.object(views, "gdal_cache_stats", return_value=(1024 ** 2, 786 * 1024 ** 2)):
                    out = StringIO()
                    with redirect_stdout(out):
                        views.log_gdal_cache("point")
            self.assertEqual(out.getvalue(), "GDAL cache [point]: 1.0 MB used / 786.0 MB max\n")
            with patch.object(views, "gdal_cache_stats", return_value=None):
                out = StringIO()
                with redirect_stdout(out):
                    views.log_gdal_cache("tiles")
            self.assertIn("GDAL cache [tiles]: unavailable", out.getvalue())

    def test_gdal_cache_stats_reads_rasterio_gdal_in_bytes(self):
        stats = gdal_cache_stats()
        if stats is None:
            self.skipTest("rasterio's bundled GDAL library is not discoverable here")
        used, maximum = stats
        self.assertIsInstance(used, int)
        self.assertGreaterEqual(used, 0)
        self.assertGreater(maximum, 0)

    def test_raster_env_bounds_the_gdal_cache(self):
        with override_settings(GDAL_CACHE_MAX_MB=64):
            self.assertEqual(raster_env("stack.tif").options["GDAL_CACHEMAX"], 64 * 1024 * 1024)
        with override_settings(GDAL_CACHE_MAX_MB=0):
            self.assertNotIn("GDAL_CACHEMAX", raster_env("stack.tif").options)

    @override_settings(SOIL_REQUESTS_PER_MINUTE=1)
    def test_throttle_returns_retry_after_and_does_not_log_query(self):
        cache.clear()
        with self.assertLogs("soil.requests", level="INFO") as logs:
            self.client.get("/api/point/?lon=unlogged", REMOTE_ADDR="192.0.2.4")
            response = self.client.get("/api/point/?lon=unlogged", REMOTE_ADDR="192.0.2.4")
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response.headers["Retry-After"]), 0)
        self.assertNotIn("unlogged", " ".join(logs.output))
        cache.clear()


@skipUnless(os.environ.get("TEST_STACK_V2"), "set TEST_STACK_V2 to the accepted stack_v2_validation.json")
@override_settings(SOIL_REQUESTS_PER_MINUTE=0, POSTGIS_ENABLED=False)
class PublishedStackApiTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.runtime = get_runtime()
        cls.validation = json.loads(Path(os.environ["TEST_STACK_V2"]).read_text())

    def coord(self, item):
        lon, lat = grid.TRANSFORM * (item["col"] + 0.5, item["row"] + 0.5)
        return cell_at(lon, lat), (lon, lat)

    def get_cell(self, item, **query):
        _, (lon, lat) = self.coord(item)
        return self.client.get("/api/point/", {"lon": lon, "lat": lat, **query})

    def example(self, label):
        return next(item for item in self.validation["scalar_checks"]["cells"] if label in item["selection"])

    def test_every_score_bitwise_at_frozen_samples_and_additional_random_cells(self):
        package = self.runtime.package
        cells = self.validation["scalar_checks"]["cells"]
        self.assertEqual(len(cells), 42)
        src = dataset(package.stack_path)
        mask = src.read(package.indices["ethiopia_mask"])
        inds = np.flatnonzero(mask == 1)
        extra = random.Random(310).sample(range(len(inds)), 20)
        for i in extra:
            row, col = np.unravel_index(inds[i], mask.shape)
            cells = [*cells, {"row": row, "col": col}]
        for item in cells:
            with self.subTest(row=item["row"], col=item["col"]):
                cell, _ = self.coord(item)
                bands = read_cell(package, cell)
                expected = package.engine.score_cell(bands)["scores"]
                # Compare to a separate direct read and to the stored report's explanation.
                for name, score in expected.items():
                    raw = src.read(package.indices[name], window=Window(cell["col"], cell["row"], 1, 1)).item()
                    if raw == grid.NODATA:
                        self.assertIsNone(score, name)
                    else:
                        self.assertEqual(np.float32(raw).tobytes(), np.float32(score).tobytes(), name)
                    if "scores" in item:
                        self.assertEqual(score, item["scores"][name], name)
                response = self.get_cell(item, mode="viability")
                if not bands["ethiopia_mask"]:
                    self.assertEqual(response.json()["error"]["code"], "outside_ethiopia")
                    continue
                self.assertEqual(response.status_code, 200)
                report = response.json()
                self.assertEqual(report["soil"]["overall_score"], expected["soil_score_overall"])
                quality = report["soil"]["quality"]
                self.assertEqual(quality["score"], expected["soil_quality"])
                if quality["limiting_factors"]:
                    self.assertEqual(quality["limiting_factors"][0]["id"], quality["limiting_factor"]["id"])
                selected = report["viability"]["selected"]
                for crop in report["viability"]["all"]:
                    self.assertEqual(crop["score"], expected[f"viability_{crop['crop']}"])
                if selected["score"] is not None:
                    code = bands["viability_teff_limiting"]
                    self.assertEqual(selected["limiting"]["id"], package.bands["viability_teff_limiting"]["lookup"][str(code)])
                    factors = selected["factors"]
                    self.assertTrue(factors[0]["limiting"])
                    self.assertEqual(sum(row["limiting"] for row in factors), 1)
                    formula = 0 if selected["slope_hard_zero"] else selected["gate"] * selected["modifier"]
                    self.assertAlmostEqual(selected["score"], formula, places=6)

    def test_exact_slope_uses_source_crs_and_preserves_units(self):
        lon, lat = 38.74, 9.03
        report = self.client.get("/api/point/", {"lon": lon, "lat": lat}).json()
        slope = report["terrain"]["slope"]
        with gdal.ExceptionMgr():
            ds = gdal.Open(str(self.runtime.slope))
            wgs84 = osr.SpatialReference()
            wgs84.SetFromUserInput(grid.CRS)
            wgs84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            x, y, _ = osr.CoordinateTransformation(wgs84, ds.GetSpatialRef()).TransformPoint(lon, lat)
            col, row = gdal.ApplyGeoTransform(gdal.InvGeoTransform(ds.GetGeoTransform()), x, y)
            native = float(ds.GetRasterBand(1).ReadAsArray(int(col), int(row), 1, 1).item())
        self.assertEqual(slope["native_value"], native)
        self.assertEqual(slope["value_deg"], math.degrees(math.atan(native / 100)))
        self.assertEqual(slope["resolution_m"], 90)
        self.assertEqual(slope["cell_mean_1km_deg"], report["soil"]["properties"]["slope_mean_deg"]["value"])

    def test_basic_missing_nutrients_and_validation(self):
        item = self.example("basic_only")
        p = self.get_cell(item, crop="teff").json()
        self.assertEqual(p["soil"]["quality"]["tier"], "basic")
        n, phosphorus, k, oc, ph = p["soil"]["nutrients"]
        self.assertEqual(n["band"], "sg_n")
        self.assertEqual(n["unit"], "mg/kg")
        self.assertEqual(n["display_value"], n["value"] / 10_000)
        self.assertEqual(n["display_a"], n["a"] / 10_000)
        self.assertEqual(oc["display_value"], oc["value"] / 10)
        self.assertEqual(phosphorus["unit"], "mg/100kg")
        self.assertEqual(k["unit"], "mg/kg")
        self.assertIsNone(k["status"])
        self.assertIsNone(k["value"])
        self.assertNotIn("factors", p["viability"]["selected"])
        self.assertEqual(self.get_cell(item, crop="unknown").json()["error"]["code"], "unknown_crop")
        for label in ("open_water", "built_up", "unknown_landcover"):
            report = self.get_cell(self.example(label)).json()
            self.assertEqual(report["viability"]["status"], "excluded_land_cover")
            self.assertEqual(report["viability"]["best"]["status"], "no_data")
            self.assertTrue(all(crop["score"] is None for crop in report["viability"]["all"]))

    def test_best_crop_holdout_reliability_and_zero_woreda_id(self):
        item = self.example("no_best_crop_above_minimum")
        cell, _ = self.coord(item)
        bands = read_cell(self.runtime.package, cell)
        with patch("app.geo.views.read_cell", return_value={**bands, "woreda_id": 0}):
            report = self.get_cell(item, mode="viability").json()
        self.assertIsNone(report["location"])
        self.assertEqual(report["viability"]["best"]["status"], "none_reach_minimum")
        selected = report["viability"]["selected"]
        reliability = next(row for row in selected["factors"] if row["id"] == "rain_reliability")
        from scoring.functions import rainfall_reliability_normal
        cv = np.float32(bands[f"{selected['chosen_season']}_cv"])
        ratio = self.runtime.meta["scoring"]["reliability_threshold_ratio"]
        self.assertEqual(reliability["value"], float(rainfall_reliability_normal(cv, threshold_ratio=ratio)))
        self.assertEqual(reliability["unit"], "%")

    def test_catalogues_health_and_removed_tile_endpoint(self):
        with override_settings(RASTER_TILES_MANIFEST_PATH=None, ASSET_BASE_URL=""):
            get_runtime.cache_clear()
            try:
                layer_data = self.client.get("/api/layers/").json()
                self.assertTrue(all(row["band"] in self.runtime.package.indices for row in layer_data["layers"] if row["available"]))
                self.assertFalse(next(row for row in layer_data["layers"] if row["id"] == "best_crop")["available"])
                self.assertNotIn("tiles", layer_data)
                self.assertIsNone(layer_data["raster_tiles"])
                self.assertEqual(layer_data["maxzoom"], settings.RASTER_TILES_MAX_ZOOM)
                self.assertTrue(all("pmtiles" not in row for row in layer_data["layers"]))
                self.assertEqual(self.client.get("/api/crops/").json()["default"], "teff")
                self.assertEqual(self.client.get("/api/health/").json()["raster_sha256"], self.validation["raster_sha256"])
                self.assertEqual(self.client.get("/tiles/v2/soil_score_overall/5/0/0.png").status_code, 404)
            finally:
                get_runtime.cache_clear()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tampered.json"
            manifest = self.runtime.package.manifest
            for changes, error in (({"stack_version": 1}, "stack_version"),
                                   ({"raster_size_bytes": manifest["raster_size_bytes"] + 1}, "size"),
                                   ({"bands": list(reversed(manifest["bands"]))}, "band")):
                path.write_text(json.dumps({**manifest, **changes}))
                with override_settings(MANIFEST_PATH=path), self.assertRaisesRegex(ValueError, error):
                    load_package()
