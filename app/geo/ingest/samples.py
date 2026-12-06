"""Clean the measured EthioSIS point data without changing the input or IDW."""

from collections import defaultdict
import csv
import math

from django.contrib.gis.geos import Point
from django.db import connection, transaction
import numpy as np

from config import grid

from ..models import SoilSample
from .common import unchanged


HEADERS = {"ca": "Ca++ (mg/kg)", "oc": "OC (%)", "cu": "Cu mg/kg", "fe": "Fe (mg/kg)",
           "mg": "Mg (mg/kg)", "mn": "Mn (mg/kg)", "mo": "Molybdenium (mg/kg)", "p": "P (mg/kg)",
           "k": "K (mg/kg)", "si": "Silica (mg/kg)", "na": "Na (mg/kg)", "s": "S (mg/kg)", "zn": "Zn (mg/kg)"}


def as_number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def clean_samples(path):
    values = defaultdict(list)
    rejected, outside, count = [], [], 0
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        required = {"lon", "lat", "Plot Code", *HEADERS.values()}
        if not reader.fieldnames or not required <= set(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("sample CSV is missing required headers or has duplicate headers")
        for count, r in enumerate(reader, start=1):
            line = reader.line_num
            if None in r or any(v is None for v in r.values()):
                raise ValueError(f"sample CSV line {line} does not match the header length")
            lon, lat = as_number(r["lon"]), as_number(r["lat"])
            if lon is None or lat is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                rejected.append(line)
                continue
            if not (grid.WEST <= lon <= grid.EAST and grid.SOUTH <= lat <= grid.NORTH):
                outside.append(line)
                continue
            values[(lon, lat)].append((line, r["Plot Code"], [as_number(r[header]) for header in HEADERS.values()]))
    if not values:
        raise ValueError("no valid EthioSIS sample coordinates")
    report, limits = {}, []
    for i, field in enumerate(HEADERS):
        column = [numbers[i] for group in values.values() for _, _, numbers in group]
        positive = [v for v in column if v is not None and v > 0]
        upper = float(np.percentile(positive, 99.9)) if positive else None
        limits.append(upper)
        report[field] = {"header": HEADERS[field], "positive_p99_9": upper,
                         "blank_or_invalid": sum(v is None for v in column),
                         "nonpositive": sum(v is not None and v <= 0 for v in column),
                         "outliers": sum(v > upper for v in positive) if upper is not None else 0}
    samples, duplicates = [], []
    for (lon, lat), group in values.items():
        plot = next((code for _, code, _ in group if code.strip()), "")
        if len(group) > 1:
            duplicates.append({"source_lines": [line for line, _, _ in group],
                               "source_plot_codes": [code for _, code, _ in group], "retained_plot_code": plot})
        cleaned = {}
        for i, field in enumerate(HEADERS):
            use = [v for _, _, nums in group if (v := nums[i]) is not None and 0 < v <= limits[i]]
            cleaned[field] = math.fsum(use) / len(use) if use else None
        samples.append(SoilSample(plot_code=plot, geom=Point(lon, lat, srid=4326), **cleaned))
    merges = sum(len(group) - 1 for group in values.values())
    if len(samples) + len(rejected) + len(outside) + merges != count:
        raise ValueError("sample source row count did not reconcile")
    return samples, {"source_rows": count, "loaded": len(samples), "invalid_coordinate_lines": rejected,
                     "outside_grid_lines": outside, "duplicate_coordinate_groups": duplicates, "merged_rows": merges,
                     "measurements": report,
                     "policy": "Per-column p99.9 from finite positives at valid coordinates; blank nonpositive/outliers before coordinate mean. "
                               "First nonblank plot code retained. OC and P are sample-only; no EthioSIS nitrogen."}


def load_samples(path, initial, source):
    rows, audit = clean_samples(path)
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("LOCK TABLE soil_sample IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("DELETE FROM soil_sample")
        SoilSample.objects.bulk_create(rows, batch_size=5000)
        unchanged(path, initial)
    return audit
