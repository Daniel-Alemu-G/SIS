"""Normalize approved motor lines and associate unnamed lines with capitals."""

from collections import Counter
import json
import math
import re

from django.db import connection, transaction
from osgeo import ogr

from ..road_policy import CAPITAL_CONTEXT, LABELS, MAIN
from ..spatial import nearest_sql
from .common import unchanged, vector_layer


NAMES = ("name", "name_en", "name_am", "name_latin")
IDENTITY = re.compile(r"(?:way|relation)/[0-9]+\Z")
COLUMNS = "source_id, source_part, fclass, name, source_names, ref, surface, is_main, geom"


def line_parts(geometry):
    if geometry is not None and not geometry.IsEmpty():
        if geometry.GetGeometryType() == ogr.wkbLineString:
            yield geometry
        elif geometry.GetGeometryType() == ogr.wkbMultiLineString:
            yield from (geometry.GetGeometryRef(i) for i in range(geometry.GetGeometryCount()))


def stage_roads(cursor, path):
    geometries, excluded, loaded_classes = Counter(), Counter(), Counter()
    rejected_parts = []
    non_line = source_lines = multipart = blanks = surface_count = scanned = 0
    with vector_layer(path, "GPKG", {"id", "highway", "surface", *NAMES}, "roads") as layer:
        source_rows = layer.GetFeatureCount()
        with cursor.copy(f"COPY stage_road ({COLUMNS}) FROM STDIN") as writer:
            for feature in layer:
                scanned += 1
                g = feature.GetGeometryRef()
                kind = g.GetGeometryName() if g is not None and not g.IsEmpty() else "MISSING_OR_EMPTY"
                geometries[kind] += 1
                parts = tuple(line_parts(g))
                if not parts:
                    non_line += 1
                    continue
                highway = feature["highway"]
                if highway not in LABELS:
                    excluded[highway or "(blank)"] += 1
                    continue
                source_lines += 1
                multipart += len(parts) - 1
                sid = feature["id"]
                if not isinstance(sid, str) or not IDENTITY.fullmatch(sid):
                    raise ValueError(f"expected a typed OSM way/relation id, got {sid!r}")
                original = {key: feature[key] for key in NAMES}
                name = next((value for value in original.values() if value and value.strip()), "")
                names = json.dumps(original, ensure_ascii=False, separators=(",", ":"))
                surface = feature["surface"] or ""
                for i, part in enumerate(parts):
                    west, east, south, north = part.GetEnvelope()
                    if (part.IsEmpty() or part.GetGeometryType() != ogr.wkbLineString or not part.IsValid()
                            or not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90)
                            or any(not math.isfinite(v) for pt in part.GetPoints() for v in pt)):
                        rejected_parts.append({"source_id": sid, "source_part": i, "reason": "invalid line part"})
                        continue
                    writer.write_row((sid, i, highway, name, names, "", surface, highway in MAIN, part.ExportToWkb().hex()))
                    loaded_classes[highway] += 1
                    blanks += not name
                    surface_count += bool(surface)
    total = sum(loaded_classes.values())
    if not total or scanned != source_rows or source_rows != non_line + sum(excluded.values()) + source_lines:
        raise ValueError("road source counts did not reconcile")
    if source_lines + multipart != total + len(rejected_parts):
        raise ValueError("road line part counts did not reconcile")
    return {"source_rows": source_rows, "source_geometry_counts": dict(geometries), "non_line_excluded": non_line,
            "class_excluded_lines": dict(excluded), "approved_line_records": source_lines, "extra_multipart_parts": multipart,
            "rejected_line_parts": rejected_parts, "loaded": total, "loaded_by_highway": dict(loaded_classes),
            "main_roads": sum(loaded_classes[c] for c in MAIN), "with_surface": surface_count,
            "with_source_name": total - blanks, "without_source_name": blanks}


def load_roads(path, initial, source):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("""CREATE TEMP TABLE stage_road (
            source_id text, source_part integer, fclass text, name text, source_names jsonb,
            ref text, surface text, is_main boolean, geom geometry(LineString,4326)
        ) ON COMMIT DROP""")
        audit = stage_roads(cursor, path)
        # Prevent the capital set changing during the associations or replacement.
        cursor.execute("LOCK TABLE place IN SHARE MODE")
        cursor.execute("SELECT EXISTS (SELECT 1 FROM place)")
        if not cursor.fetchone()[0]:
            raise ValueError("load_places must succeed before load_roads")
        cursor.execute("LOCK TABLE road IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("DELETE FROM road")
        associations = nearest_sql("place", "r.geom::geography", guard="r.name = '' AND r.ref = ''", single_seed=True)
        # Run context lookup only on unnamed lines; named lines do not get
        # generated names or claims about routes or road endpoints.
        cursor.execute(f"""
            INSERT INTO road ({COLUMNS}, context_capital_id, derived_context, context_provenance)
            SELECT r.*, p.id, 'Nearest administrative capital: ' || p.name, %s
            FROM stage_road AS r CROSS JOIN LATERAL ({associations}) AS nearest
            JOIN place AS p ON p.id = nearest.id WHERE r.name = '' AND r.ref = ''
        """, [CAPITAL_CONTEXT])
        audit["with_derived_context"] = cursor.rowcount
        if cursor.rowcount != audit["without_source_name"]:
            raise ValueError("not every unnamed approved road was assigned capital context")
        cursor.execute(f"""
            INSERT INTO road ({COLUMNS}, derived_context, context_provenance)
            SELECT r.*, '', '' FROM stage_road AS r WHERE r.name <> '' OR r.ref <> ''
        """)
        if cursor.rowcount != audit["with_source_name"]:
            raise ValueError("named road insert count did not reconcile")
        unchanged(path, initial)
    return audit
