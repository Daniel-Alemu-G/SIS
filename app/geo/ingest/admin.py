"""Load the approved v04 administrative polygons and administrative capitals."""

from collections import Counter
import hashlib
import json

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Point
from django.db import connection, transaction
from osgeo import ogr

from ..models import Place, Road, Woreda
from ..road_policy import CAPITAL_SOURCE, CENTRE_COVERAGE
from ..runtime import load_package, load_woreda_lookup
from .common import unchanged, update_rows, vector_layer


PARENTS = {f"{kind}_{field}": f"adm{level}_{field}"
           for kind, level in (("woreda", 3), ("zone", 2), ("region", 1)) for field in ("pcode", "name")}


def polygon_parts(geom):
    if geom.geom_type == "Polygon":
        yield geom
    elif geom.geom_type in {"MultiPolygon", "GeometryCollection"}:
        for part in geom:
            yield from polygon_parts(part)


def load_woredas(path, initial, source):
    package = load_package()
    lookup = {row.pcode: row for row in load_woreda_lookup(package).values() if row is not None}
    expected = package.manifest["build_inputs"]["data/inputs/Admin boundaries/eth_admin3_woreda.geojson"]
    if source["sha256"] != expected["sha256"]:
        raise ValueError("woreda source SHA-256 must match the approved polygons used for the accepted woreda_id band")
    seen, rows, repaired = set(), [], []
    with vector_layer(path, "GeoJSON", {*PARENTS.values(), "version", "valid_on"}) as layer:
        count = layer.GetFeatureCount()
        for feature in layer:
            pcode = feature["adm3_pcode"]
            row = lookup.get(pcode)
            if row is None or pcode in seen:
                raise ValueError(f"unexpected or duplicate P-code: {pcode}")
            fields = dict(pcode=pcode, name=row.name, zone_pcode=row.zone_pcode, zone_name=row.zone_name,
                          region_pcode=row.region_pcode, region_name=row.region_name)
            for attr, field in {**PARENTS, "source_version": "version", "valid_on": "valid_on"}.items():
                if getattr(row, attr.removeprefix("woreda_")) != feature[field]:
                    raise ValueError(f"{pcode}: {field} does not match the accepted lookup")
            geometry = feature.GetGeometryRef()
            if geometry is None or geometry.IsEmpty() or geometry.GetGeometryName() not in {"POLYGON", "MULTIPOLYGON"}:
                raise ValueError(f"{pcode}: expected a nonempty polygon/multipolygon")
            geom = GEOSGeometry(memoryview(geometry.ExportToWkb()), srid=4326)
            if not geom.valid:
                repaired.append({"pcode": pcode, "reason": geom.valid_reason})
                geom = geom.make_valid()
            geom = MultiPolygon(*polygon_parts(geom), srid=4326)
            if geom.empty or not geom.valid:
                raise ValueError(f"{pcode}: repair did not yield a valid multipolygon")
            rows.append(Woreda(**fields, raster_id=row.raster_id, geom=geom, centroid=geom.centroid))
            seen.add(pcode)
    if seen != lookup.keys() or len(rows) != count or not rows:
        raise ValueError(f"woreda count or P-code set does not match the active lookup ({len(rows)} / {len(lookup)})")
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("LOCK TABLE woreda IN SHARE ROW EXCLUSIVE MODE")
        unchanged(path, initial)
        update_rows(Woreda, rows, "pcode")
    return {"source_rows": count, "loaded": len(rows), "repaired": repaired, "rejected": 0,
            "stack_version": package.version, "lookup_sha256": package.manifest["lookup"]["sha256"],
            "geometry": "Approved source polygons, no display simplification"}


def capital_records(path):
    fields = {*PARENTS.values(), "name", "loc_pcode", "adm0_pcode", "adm_p_lvl", "version", "valid_on"}
    rows, mapping, rejected = [], [], []
    keys, identities, levels = Counter(), Counter(), Counter()
    with vector_layer(path, "GeoJSON", fields) as layer:
        count = layer.GetFeatureCount()
        for feature in layer:
            fid, properties = feature.GetFID(), feature.items()
            g = feature.GetGeometryRef()
            level, name, version = properties["adm_p_lvl"], properties["name"], properties["version"]
            reason = None
            if not g or g.IsEmpty() or g.GetGeometryType() != ogr.wkbPoint:
                reason = "expected a nonempty 2D point"
            elif not (-180 <= g.GetX() <= 180 and -90 <= g.GetY() <= 90):
                reason = "invalid WGS 84 coordinate"
            elif type(level) is not int or level not in range(4) or not name or not name.strip():
                reason = "invalid administrative level or missing name"
            elif version != "v04" or properties["valid_on"] != "2025/01/01":
                reason = "not from the approved v04 boundaries valid 2025-01-01"
            if reason:
                rejected.append({"source_fid": fid, "reason": reason})
                continue
            coords = g.GetX(), g.GetY()
            # The canonical record, not loc_pcode, level/P-code or feature order,
            # identifies a capital. Even indistinguishable repeats are retained.
            record = {"properties": properties, "coordinates": coords}
            raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            digest = hashlib.sha256(raw.encode()).hexdigest()
            identities[digest] += 1
            source_id = f"cod-ab:{version}:capital:{digest}:{identities[digest]}"
            keys[(level, properties[f"adm{level}_pcode"] or "")] += 1
            levels[level] += 1
            rows.append(Place(source_id=source_id, source=CAPITAL_SOURCE, source_version=version, name=name,
                              admin_level=level, local_pcode=properties["loc_pcode"] or "", geom=Point(*coords, srid=4326),
                              **{attr: properties[field] or "" for attr, field in PARENTS.items()}))
            mapping.append({"source_id": source_id, "source_fid": fid, **record})
    if not rows or len(rows) + len(rejected) != count:
        raise ValueError("capital source produced no accepted rows or the row count did not reconcile")
    audit = {"source_rows": count, "loaded": len(rows), "rejected": rejected, "levels": dict(levels),
             "missing_local_pcode": sum(not row.local_pcode for row in rows),
             "missing_level_pcode": sum(n for (_, pcode), n in keys.items() if not pcode),
             "repeated_level_pcodes": [{"level": level, "pcode": pcode, "rows": n}
                                      for (level, pcode), n in sorted(keys.items()) if pcode and n > 1],
             "identical_repeats": sum(n - 1 for n in identities.values()), "record_mapping": sorted(mapping, key=lambda r: r["source_id"]),
             "coverage": CENTRE_COVERAGE}
    return rows, audit


def load_places(path, initial, source):
    rows, audit = capital_records(path)
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("LOCK TABLE place IN SHARE ROW EXCLUSIVE MODE")
        new = {row.source_id for row in rows}
        if Road.objects.exists() and new != set(Place.objects.values_list("source_id", flat=True)):
            raise ValueError("capital records changed while roads have stored context; load the release into a fresh database")
        unchanged(path, initial)
        update_rows(Place, rows, "source_id")
    return audit
