"""Read-only checks against the local release and, when set, the loaded database."""

import json
from math import ceil, isclose
from time import perf_counter

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection
from django.test import Client, override_settings
import numpy as np
from rasterio.windows import Window

from config import grid

from app.geo.catalogue import stats_layers
from app.geo.ingest.stats import accumulate
from app.geo.models import Place, Road, SoilSample, Woreda, WoredaStat
from app.geo.rasters import cell_at, dataset, number
from app.geo.runtime import configured_path, get_runtime, read_json
from app.geo.spatial import QUERIES, WOREDA_SQL


# Four accepted Phase 1 validation locations (data/inventory_report.md)
# and one point inside the grid but outside the country mask.
POINTS = {
    "Addis Ababa": (38.7584762, 9.0105067),
    "Bahir Dar": (37.3870568, 11.5918028),
    "Danakil/Dallol": (40.3, 14.24),
    "Godey": (43.5521774, 5.9553966),
    "outside Ethiopia": grid.TRANSFORM * (0.5, 0.5),
}
NEAR = {
    "main_road": ("road", "road_main_geography_gist", "nearest_main_road", "is_main"),
    "road": ("road", "road_geography_gist", "nearest_road", "TRUE"),
    "place": ("place", "place_geography_gist", "nearest_town", "TRUE"),
    "soil_sample": ("soil_sample", "sample_geography_gist", "nearest_sample", "TRUE"),
}


def require(condition, message):
    if not condition:
        raise CommandError(message)


def index_nodes(plan):
    if "Index Name" in plan:
        yield plan["Index Name"], plan
    for child in plan.get("Plans", ()):
        yield from index_nodes(child)


def check_indexes(cursor, coords):
    used = []
    for key, sql in QUERIES.items():
        cursor.execute("EXPLAIN (FORMAT JSON) " + sql, coords)
        scans = list(index_nodes(cursor.fetchone()[0][0]["Plan"]))
        index = NEAR[key][1]
        require(any(name == index and node.get("Order By") and "<->" in str(node["Order By"])
                    for name, node in scans), f"{key}: missing KNN index scan ({index})")
        used.append(index)
    cursor.execute("EXPLAIN (FORMAT JSON) " + WOREDA_SQL, coords)
    scans = index_nodes(cursor.fetchone()[0][0]["Plan"])
    require(any(name.startswith("woreda_") and node.get("Index Cond") and "geom" in node["Index Cond"]
                for name, node in scans), "woreda: missing spatial index scan")
    return used


def check_spatial(cursor, coords, report):
    cursor.execute("""
        SELECT pcode FROM woreda
        WHERE ST_Covers(geom, ST_GeomFromText(%s, 4326)) ORDER BY pcode LIMIT 1
    """, [f"POINT({coords['lon']} {coords['lat']})"])
    expected = cursor.fetchone()
    location = report["location"]
    # The accepted raster deliberately leaves ID zero as no woreda, even in DB mode.
    if report["soil"]["properties"]["woreda_id"]["value"] and expected is not None:
        require(location and location["method"] == "point_in_polygon" and location["woreda"]["pcode"] == expected[0],
                "woreda point-in-polygon disagrees with PostGIS")
    else:
        require(location is None, "missing woreda must be reported as null")
    for key, (table, _, field, condition) in NEAR.items():
        row = report["soil" if key == "soil_sample" else "access"].get(field)
        require(row is not None, f"{field} missing from the PostGIS report")
        # Independent radius query: a true distance smaller than the returned
        # candidate must be inside this bound. Unlike the API, it uses no KNN.
        cursor.execute(f"""
            SELECT to_jsonb(t) - 'geom', ST_Distance(t.geom::geography, q.geom) AS metres
            FROM {table} AS t, (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography AS geom) AS q
            WHERE ({condition}) AND ST_DWithin(t.geom::geography, q.geom, %s)
            ORDER BY metres, id LIMIT 1
        """, [coords["lon"], coords["lat"], row["distance_km"] * 1000 + 0.001])
        match = cursor.fetchone()
        require(match and isclose(match[1] / 1000, row["distance_km"], abs_tol=1e-8), f"{field}: wrong distance")
        # Django supplies raw jsonb as text; JSONField decoding happens in the ORM.
        expected = json.loads(match[0])
        if key == "soil_sample":
            require(row["plot_code"] == (expected["plot_code"] or None), "nearest sample identity does not match")
        else:
            require(row["source_id"] == expected["source_id"], f"{field}: wrong source identity")
        if table == "road":
            require(row["name"] == (expected["name"] or None) and row["surface"] == (expected["surface"] or None)
                    and row["source_names"] == expected["source_names"] and row["ref"] == (expected["ref"] or None)
                    and row["source_part"] == expected["source_part"] and row["class"] == expected["fclass"],
                    f"{field}: source fields not preserved")
            if not row["name"] and not row["ref"]:
                cursor.execute("""
                    SELECT p.source_id, p.name FROM place p, road r WHERE r.id = %s
                    ORDER BY ST_Distance(p.geom::geography, r.geom::geography), p.id LIMIT 1
                """, [expected["id"]])
                source_id, name = cursor.fetchone()
                require(row.get("context_capital") == {"source_id": source_id, "name": name}
                        and row.get("context_provenance") == "derived_nearest_administrative_capital",
                        f"{field}: incorrect capital context or provenance")
            else:
                require("derived_context" not in row, f"{field}: named road unexpectedly has context")
        if key == "place":
            require(row["name"] == expected["name"] and row["type"] == "administrative_centre" and bool(row["coverage"]),
                    "nearest centre is missing source name, coverage, or type")


def check_counts(runtime):
    directory = configured_path("LOAD_AUDIT_DIR")
    counts = {}
    for model in (Woreda, Place, Road, SoilSample):
        table = model._meta.db_table
        audit = read_json(directory / f"{table}.json")
        counts[table] = model.objects.count()
        require(counts[table] == audit["loaded"], f"{table}: database count disagrees with the loader audit")
        if model is Road:
            require(model.objects.filter(is_main=True).count() == audit["main_roads"], "main road count disagrees with the audit")
    require(counts["woreda"] == sum(row is not None for row in runtime.lookup.values()), "woreda count does not match lookup")
    version = runtime.package.version
    stats = WoredaStat.objects.filter(stack_version=version)
    expected = counts["woreda"] * len(stats_layers(runtime.layers))
    require(stats.count() == expected, f"missing or stale woreda statistics for stack v{version}")
    counts["woreda_stat"] = expected
    return counts


def check_stats(client, runtime):
    layer = "soil_score_overall"
    response = client.get("/api/stats/woreda/", {"layer": layer})
    require(response.status_code == 200 and response.headers["X-Stack-Version"] == str(runtime.package.version), "stats failed")
    stats = response.json()
    src, indices = dataset(runtime.package.stack_path), runtime.package.indices
    ids, mask, values = src.read([indices[name] for name in ("woreda_id", "ethiopia_mask", layer)])
    lookup = {number: row.pcode for number, row in runtime.lookup.items() if row is not None}
    counts, sums = accumulate(ids.astype(np.int32), mask, values, max(lookup))
    require(stats.keys() == set(lookup.values()), "stats did not return every woreda P-code")
    for number, pcode in lookup.items():
        value = stats[pcode]
        require((isclose(value, sums[number] / counts[number], abs_tol=1e-10) if value is not None and counts[number]
                 else value is None and counts[number] == 0), f"{layer}/{pcode}: API mean disagrees with the COG")


class Command(BaseCommand):
    help = "Check stack identity, raster/DB agreement, query plans, and warm point-report latency."

    def handle(self, *args, **options):
        try:
            self.run_checks()
        except (OSError, KeyError, ValueError, DatabaseError, ImproperlyConfigured) as exc:
            raise CommandError(str(exc)) from exc

    @override_settings(ALLOWED_HOSTS=["testserver"], SOIL_REQUESTS_PER_MINUTE=0)
    def run_checks(self):
        client, runtime = Client(), get_runtime()
        version = runtime.package.version
        health = client.get("/api/health/")
        require(health.status_code == 200, f"health check failed: {health.json()}")
        self.stdout.write(f"Stack v{version} ready: {runtime.meta['raster_sha256']}")
        src, indices = dataset(runtime.package.stack_path), runtime.package.indices
        if settings.POSTGIS_ENABLED:
            counts = check_counts(runtime)
            with connection.cursor() as cursor:
                lon, lat = POINTS["Addis Ababa"]
                indexes = check_indexes(cursor, {"lon": lon, "lat": lat})
            self.stdout.write(f"PostGIS counts: {counts}; KNN indexes: {', '.join(indexes)}")
        for name, (lon, lat) in POINTS.items():
            coords = {"lon": lon, "lat": lat}
            response = client.get("/api/point/", {**coords, "mode": "viability"})
            data = response.json()
            if name == "outside Ethiopia":
                require(response.status_code == 404 and data["error"]["code"] == "outside_ethiopia", "country mask check failed")
                continue
            require(response.status_code == 200, f"point report failed for {name}: {data}")
            cell = cell_at(lon, lat)
            window = Window(cell["col"], cell["row"], 1, 1)
            for band, index in indices.items():
                value = number(src.read(index, window=window, masked=True)[0, 0])
                require(data["soil"]["properties"][band]["value"] == value, f"{name}: direct COG read differs for {band}")
            if settings.POSTGIS_ENABLED:
                with connection.cursor() as cursor:
                    check_spatial(cursor, coords, data)
                approximate = runtime.lookup.get(data["soil"]["properties"]["woreda_id"]["value"])
                if approximate and (data["location"] is None or data["location"]["woreda"]["pcode"] != approximate.pcode):
                    west, south, east, north = cell["bbox"]
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT ST_Intersects(ST_Boundary(geom), ST_MakeEnvelope(%s,%s,%s,%s,4326)) "
                                       "FROM woreda WHERE pcode = %s", [west, south, east, north, approximate.pcode])
                        require(cursor.fetchone()[0], f"{name}: cell/point woreda discrepancy not on a boundary")
            self.stdout.write(f"{name}: report matches source reads")
        if runtime.raster_tiles:
            missing = [key for key, layer in runtime.layers.items()
                       if layer["available"] and key not in runtime.raster_tiles["layers"]]
            require(not missing, f"raster tile manifest is missing layers: {', '.join(missing)}")
            self.stdout.write(f"Raster PMTiles: {len(runtime.raster_tiles['layers'])} archive(s), "
                              f"z0-{runtime.raster_tiles['maxzoom']} at {runtime.raster_tiles['base_url']}")
        else:
            self.stdout.write("Raster PMTiles: RASTER_TILES_MANIFEST_PATH is not configured")
        require(client.get("/api/search/", {"q": "x"}).status_code == 400, "search validation failed")
        if settings.POSTGIS_ENABLED:
            search = client.get("/api/search/", {"q": "Bahir Dar"})
            require(search.status_code == 200 and any(row["type"] == "administrative_centre" for row in search.json()),
                    "administrative-centre search failed")
            check_stats(client, runtime)
        timings = []
        for _ in range(8):
            for lon, lat in list(POINTS.values())[:-1]:
                start = perf_counter()
                require(client.get("/api/point/", {"lon": lon, "lat": lat}).status_code == 200, "warm point failed")
                timings.append((perf_counter() - start) * 1000)
        p95 = sorted(timings)[ceil(len(timings) * 0.95) - 1]
        self.stdout.write(f"Warm repeated-site p95: {p95:.1f} ms ({len(timings)} reports; proposed target 150 ms)")
