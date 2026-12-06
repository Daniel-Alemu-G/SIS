import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TransactionTestCase, override_settings
import numpy as np
from osgeo import gdal, ogr, osr

from config import grid

from app.geo.ingest.admin import PARENTS, capital_records
from app.geo.ingest.roads import NAMES
from app.geo.ingest.samples import HEADERS, clean_samples
from app.geo.ingest.stats import accumulate
from app.geo.models import Place, Road
from app.geo.road_policy import CAPITAL_CONTEXT, CAPITAL_SOURCE


class IngestTests(SimpleTestCase):
    def test_clean_samples_by_header_before_merging_duplicate_coordinates(self):
        lon, lat = grid.TRANSFORM * (500.5, 500.5)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "samples.csv"
            with path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=["N", *reversed(HEADERS.values()), "lat", "Plot Code", "lon"])
                writer.writeheader()
                for code, x, ca, zinc in (("first", lon, 2, -1), ("duplicate", lon, 1000, 3),
                                         ("second", lon + 0.01, 1, 4), ("third", lon + 0.02, 4, 1),
                                         ("bad", "NaN", 5, 10)):
                    writer.writerow({"Plot Code": code, "lon": x, "lat": lat, "N": 12,
                                     HEADERS["ca"]: ca, HEADERS["zn"]: zinc})
            rows, audit = clean_samples(path)
        self.assertEqual([row.plot_code for row in rows], ["first", "second", "third"])
        self.assertEqual(rows[0].ca, 2.0)
        self.assertEqual(rows[0].zn, 3.0)
        self.assertIsNone(rows[0].oc)
        self.assertNotIn("n", vars(rows[0]))
        self.assertEqual(audit["measurements"]["ca"]["outliers"], 1)
        self.assertEqual(audit["measurements"]["zn"]["nonpositive"], 1)
        self.assertEqual(audit["merged_rows"], 1)
        self.assertEqual(audit["invalid_coordinate_lines"], [6])

    def test_capital_ids_do_not_depend_on_feature_order_or_duplicate_pcodes(self):
        props = {key: "" for key in PARENTS.values()}
        props.update(adm0_pcode="ET", adm3_pcode="ET0420112", loc_pcode="", adm_p_lvl=3, version="v04", valid_on="2025-01-01")
        lon, lat = grid.TRANSFORM * (500.5, 500.5)
        rows = [{"type": "Feature", "properties": dict(props, name=name), "geometry": geometry} for name, geometry in (
            ("First", {"type": "Point", "coordinates": [lon, lat]}),
            ("Second", {"type": "Point", "coordinates": [lon + 0.01, lat]}), ("Rejected", None),
        )]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "capitals.geojson"
            path.write_text(json.dumps({"type": "FeatureCollection", "features": rows}), encoding="utf-8")
            places, audit = capital_records(path)
            path.write_text(json.dumps({"type": "FeatureCollection", "features": rows[::-1]}), encoding="utf-8")
            reversed_places, _ = capital_records(path)
        identities = {row.name: row.source_id for row in places}
        self.assertEqual(len(set(identities.values())), 2)
        self.assertEqual(identities, {row.name: row.source_id for row in reversed_places})
        self.assertEqual(audit["missing_local_pcode"], 2)
        self.assertEqual(audit["repeated_level_pcodes"], [{"level": 3, "pcode": "ET0420112", "rows": 2}])
        self.assertEqual(len(audit["rejected"]), 1)

    def test_woreda_statistics_exclude_nodata_unassigned_cells_and_outside_mask(self):
        counts, sums = accumulate(np.array([1, 1, 1, 2, 2, 3, 0, grid.NODATA]),
                                  np.array([1, 1, 0, 1, 1, 1, 1, 1]),
                                  np.array([0, 1, 5, grid.NODATA, np.nan, 3, 4, 5]), 4)
        self.assertEqual(counts.tolist(), [0, 2, 0, 1, 0])
        self.assertEqual(sums.tolist(), [0, 1, 0, 3, 0])


@skipUnless(settings.POSTGIS_ENABLED, "set DATABASE_URL to a disposable PostGIS database")
class RoadImportTests(TransactionTestCase):
    databases = {"default"} if settings.POSTGIS_ENABLED else set()

    @staticmethod
    def write_source(path, lon, lat):
        west = [[lon - 0.001, lat], [lon - 0.001, lat + 0.003]]
        east = [[lon + 0.02, lat], [lon + 0.02, lat + 0.003]]
        with gdal.ExceptionMgr():
            crs = osr.SpatialReference()
            crs.SetFromUserInput(grid.CRS)
            crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
            layer = ds.CreateLayer("roads", crs, ogr.wkbUnknown)
            for field in ("id", "highway", "surface", *NAMES):
                layer.CreateField(ogr.FieldDefn(field, ogr.OFTString))
            for props, kind, coords in (
                ({"id": "relation/1", "highway": "track", "surface": "gravel;ground"}, "MultiLineString", [west, east]),
                ({"id": "way/1", "highway": "primary_link", "name_am": "መንገድ"}, "LineString", west),
                ({"id": "way/2", "highway": "footway"}, "LineString", east),
                ({"id": "way/3", "highway": "primary"}, "Point", [lon, lat]),
            ):
                row = ogr.Feature(layer.GetLayerDefn())
                for key, value in props.items():
                    row.SetField(key, value)
                row.SetGeometry(ogr.CreateGeometryFromJson(json.dumps({"type": kind, "coordinates": coords})))
                layer.CreateFeature(row)
            ds = None  # Flush the GeoPackage before opening it in the loader.

    def test_road_import_replays_and_rolls_back_after_failure(self):
        lon, lat = grid.TRANSFORM * (500.5, 500.5)
        for source_id, x in (("west", lon), ("east", lon + 0.02)):
            Place.objects.create(source_id=source_id, source=CAPITAL_SOURCE, name=source_id.title(), admin_level=3,
                                 geom=Point(x, lat, srid=4326))

        def snapshot():
            return list(Road.objects.order_by("source_id", "source_part").values(
                "source_id", "source_part", "name", "source_names", "ref", "fclass", "surface", "is_main", "geom",
                "context_capital__source_id", "context_provenance", "derived_context"))

        with TemporaryDirectory() as directory:
            source, output = Path(directory) / "roads.gpkg", Path(directory) / "audit"
            self.write_source(source, lon, lat)
            with override_settings(ROADS_SOURCE_PATH=source, LOAD_AUDIT_DIR=output):
                call_command("load_roads", stdout=StringIO())
                first = snapshot()
                audit = output / "road.json"
                original_audit = audit.read_bytes()
                call_command("load_roads", stdout=StringIO())
                self.assertEqual(snapshot(), first)
                self.assertEqual(audit.read_bytes(), original_audit)

                # Fail after staging and replacing the rows but before commit.
                with patch("app.geo.ingest.roads.unchanged", side_effect=ValueError("source changed")):
                    with self.assertRaisesRegex(CommandError, "source changed"):
                        call_command("load_roads", stdout=StringIO())
                self.assertEqual(snapshot(), first)
                self.assertEqual(audit.read_bytes(), original_audit)

        self.assertEqual([(r["source_id"], r["source_part"]) for r in first], [("relation/1", 0), ("relation/1", 1), ("way/1", 0)])
        for road, capital in zip(first[:2], ("west", "east"), strict=True):
            self.assertEqual(road["name"], "")
            self.assertEqual(road["surface"], "gravel;ground")
            self.assertEqual(road["context_capital__source_id"], capital)
            self.assertEqual(road["context_provenance"], CAPITAL_CONTEXT)
        named = first[-1]
        self.assertEqual(named["name"], "መንገድ")
        self.assertEqual(named["source_names"]["name_am"], "መንገድ")
        self.assertTrue(named["is_main"])
        self.assertIsNone(named["context_capital__source_id"])
        counts = json.loads(original_audit)
        self.assertEqual((counts["source_rows"], counts["loaded"], counts["main_roads"], counts["with_derived_context"]), (4, 3, 1, 2))
        self.assertEqual(counts["non_line_excluded"], 1)
        self.assertEqual(counts["class_excluded_lines"], {"footway": 1})
