from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.gis.geos import LineString, MultiPolygon, Point, Polygon
from django.db import DatabaseError
from django.test import TestCase, override_settings
from pyproj import Geod

from config import grid

from app.geo.models import Place, Road, SoilSample, Woreda, WoredaStat
from app.geo.rasters import cell_at
from app.geo.road_policy import CAPITAL_CONTEXT, CAPITAL_SOURCE, CENTRE_COVERAGE
from app.geo.spatial import exact_woreda


@skipUnless(settings.POSTGIS_ENABLED, "set DATABASE_URL to a disposable PostGIS database")
@override_settings(SOIL_REQUESTS_PER_MINUTE=0)
class NamedObjectApiTests(TestCase):
    databases = {"default"} if settings.POSTGIS_ENABLED else set()

    @classmethod
    def setUpTestData(cls):
        # Deliberately bisect a nominal cell so the click can disagree with its
        # centre without loading or changing any accepted raster.
        lon, lat = grid.TRANSFORM * (500.5, 500.5)
        west, south, east, north = cell_at(lon, lat)["bbox"]
        cls.boundary = west + 0.6 * grid.RES
        cls.lon, cls.lat = west + 0.8 * grid.RES, lat
        for number, (name, bbox) in enumerate((("Bahir Plain", (west, south, cls.boundary, north)),
                                                ("Inner Bahir", (cls.boundary, south, east, north))), start=1):
            geom = MultiPolygon(Polygon.from_bbox(bbox), srid=4326)
            Woreda.objects.create(pcode=f"ET01010{number}", raster_id=number, name=name,
                                  zone_pcode="ET0101", zone_name="Zone", region_pcode="ET01", region_name="Region",
                                  geom=geom, centroid=geom.centroid)
        centre = Place.objects.create(source_id="capital-a", source=CAPITAL_SOURCE, name="Bahir Centre", admin_level=3,
                                      woreda_name="Inner Bahir", zone_name="Zone", region_name="Region",
                                      geom=Point(cls.lon, cls.lat + 0.01, srid=4326))
        Place.objects.create(source_id="capital-b", source=CAPITAL_SOURCE, name="Bahir Centre", admin_level=2,
                             geom=Point(cls.lon, cls.lat + 0.03, srid=4326))
        Road.objects.create(source_id="way/2", source_part=0, fclass="primary_link", is_main=True,
                            name="Original Road", source_names={"name": "Original Road", "name_am": "መንገድ"},
                            geom=LineString((west, south), (west, north), srid=4326))
        Road.objects.create(source_id="relation/2", source_part=0, fclass="track", surface="gravel;ground",
                            source_names={"name": None}, context_capital=centre,
                            derived_context=f"Nearest administrative capital: {centre.name}", context_provenance=CAPITAL_CONTEXT,
                            geom=LineString((cls.lon, south), (cls.lon, north), srid=4326))
        SoilSample.objects.create(plot_code="field-sample", geom=Point(cls.lon, cls.lat, srid=4326))

    def point(self, woreda_id):
        raster_report = {"location": {"method": "cell_centre", "woreda": {"pcode": "ET010101"}} if woreda_id else None,
                         "soil": {}, "unavailable": []}
        with (patch("app.geo.views.get_runtime") as runtime,
              patch("app.geo.views.read_cell", return_value={"ethiopia_mask": 1, "woreda_id": woreda_id}),
              patch("app.geo.views.point_report", return_value=raster_report)):
            runtime.return_value.crops = {}
            response = self.client.get("/api/point/", {"lon": self.lon, "lat": self.lat})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_exact_boundary_and_no_location_for_raster_id_zero(self):
        self.assertEqual(exact_woreda(self.boundary, self.lat)["woreda"]["pcode"], "ET010101")
        report = self.point(1)
        self.assertEqual(report["location"]["method"], "point_in_polygon")
        self.assertEqual(report["location"]["woreda"]["pcode"], "ET010102")
        self.assertIsNone(self.point(0)["location"])

    def test_nearest_features_keep_raw_fields_and_mark_derived_context(self):
        report = self.point(1)
        nearest = report["access"]["nearest_road"]
        self.assertAlmostEqual(nearest["distance_km"], 0)
        self.assertEqual(nearest["source_id"], "relation/2")
        self.assertIsNone(nearest["name"])
        self.assertIsNone(nearest["ref"])
        self.assertEqual(nearest["class_label"], "track")
        self.assertEqual(nearest["surface"], "gravel;ground")
        self.assertEqual(nearest["context_provenance"], CAPITAL_CONTEXT)
        self.assertEqual(nearest["context_capital"], {"name": "Bahir Centre", "source_id": "capital-a"})
        main = report["access"]["nearest_main_road"]
        self.assertEqual(main["source_id"], "way/2")
        self.assertEqual(main["source_names"]["name_am"], "መንገድ")
        self.assertEqual(main["display_name"], "Original Road")
        self.assertNotIn("context_provenance", main)
        self.assertIsNone(main["surface"])
        place = report["access"]["nearest_town"]
        expected = Geod(ellps="WGS84").inv(self.lon, self.lat, self.lon, self.lat + 0.01)[2] / 1000
        self.assertAlmostEqual(place["distance_km"], expected, places=8)
        self.assertEqual(place["type"], "administrative_centre")
        self.assertEqual(place["coverage"], CENTRE_COVERAGE)
        self.assertEqual(report["soil"]["nearest_sample"], {"plot_code": "field-sample", "source": "EthioSIS field samples", "distance_km": 0})

    def test_search_prefix_then_similarity_preserves_distinct_capitals(self):
        response = self.client.get("/api/search/", {"q": "  BaHiR  ", "limit": 4})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Stack-Version"], "2")
        rows = response.json()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1]["name"], "Inner Bahir")
        self.assertEqual([row["source_id"] for row in rows if row["type"] == "administrative_centre"], ["capital-a", "capital-b"])
        self.assertEqual(next(row["parents"] for row in rows if row.get("source_id") == "capital-a"), ["Inner Bahir", "Zone", "Region"])
        woreda = next(row for row in rows if row.get("pcode") == "ET010101")
        self.assertEqual(woreda["bbox"][2], self.boundary)
        self.assertEqual(woreda["parents"], ["Zone", "Region"])

    def test_stats_keep_nulls_and_ignore_previous_stack_versions(self):
        first, second = Woreda.objects.order_by("raster_id")
        for woreda, version, mean, count in ((first, 1, 0.9, 10), (first, 2, 0.0, 12), (second, 2, None, 0)):
            WoredaStat.objects.create(woreda=woreda, layer="score", stack_version=version, mean=mean, valid_cells=count)
        runtime = SimpleNamespace(package=SimpleNamespace(version=2), layers={
            "score": {"available": True, "type": "continuous", "band": "soil_score_overall"},
            "landcover": {"available": True, "type": "categorical", "band": "landcover"},
            "elevation": {"available": True, "type": "continuous", "band": "elevation_m"},
        })
        with patch("app.geo.views.get_runtime", return_value=runtime):
            response = self.client.get("/api/stats/woreda/", {"layer": "score"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["X-Stack-Version"], "2")
            self.assertEqual(response.json(), {first.pcode: 0, second.pcode: None})
            self.assertEqual(self.client.get("/api/stats/woreda/", {"layer": "landcover"}).status_code, 404)
            self.assertEqual(self.client.get("/api/stats/woreda/", {"layer": "elevation"}).status_code, 503)

    def test_database_failure_retains_raster_location(self):
        with patch("app.geo.spatial.loaded_datasets", side_effect=DatabaseError):
            report = self.point(1)
            self.assertEqual(report["location"]["method"], "cell_centre")
            self.assertNotIn("access", report)
            self.assertNotIn("nearest_sample", report["soil"])
            self.assertEqual(report["unavailable"][0]["section"], "access")
            response = self.client.get("/api/search/", {"q": "Bahir"})
            self.assertEqual(response.status_code, 503)
