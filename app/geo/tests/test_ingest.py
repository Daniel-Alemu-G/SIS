import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase
import numpy as np

from config import grid

from app.geo.ingest.admin import PARENTS, capital_records
from app.geo.ingest.samples import HEADERS, clean_samples
from app.geo.ingest.stats import accumulate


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
