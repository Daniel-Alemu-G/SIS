"""Indexed point lookups and autocomplete on the named-object store."""

from django.contrib.gis.geos import Point
from django.db import connection

from .models import Place, Road, SoilSample, Woreda, WoredaStat
from .road_policy import CAPITAL_SOURCE, CENTRE_COVERAGE, LABELS
from .woreda_lookup import location


_POINT = "ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)"
WOREDA_SQL = f"SELECT id FROM woreda WHERE ST_Covers(geom, {_POINT}) ORDER BY pcode LIMIT 1"


def nearest_sql(table, point, *, main=False, guard="TRUE", single_seed=False):
    """Use geography KNN then refine on the spheroid, without a fixed search radius.

    KNN uses spherical distances. An exact distance to any candidate bounds
    the true answer. Use several candidates to tighten the bound for point
    queries, but only one for the bulk road-to-capital load. An indexed
    ST_DWithin search corrects any difference in spherical ordering, including ties.
    All SQL fragments here are supplied by the application, never a request.
    """
    if table not in {"road", "place", "soil_sample"} or (main and table != "road"):
        raise ValueError("unknown nearest-feature table")
    restriction = "is_main AND " if main else ""
    seeds = 1 if single_seed else 8
    return f"""
        SELECT exact.id, exact.metres / 1000.0 AS distance_km
        FROM (
            SELECT min(ST_Distance(candidate.geom::geography, {point})) AS metres
            FROM (SELECT geom FROM {table}
                  WHERE {restriction}({guard})
                  ORDER BY geom::geography <-> {point} LIMIT {seeds}) AS candidate
        ) AS bound
        CROSS JOIN LATERAL (
            SELECT id, ST_Distance(geom::geography, {point}) AS metres
            FROM {table}
            WHERE {restriction}ST_DWithin(geom::geography, {point}, bound.metres + 0.001)
            ORDER BY metres, id LIMIT 1
        ) AS exact
    """


QUERIES = {"road": nearest_sql("road", f"{_POINT}::geography"),
           "main_road": nearest_sql("road", f"{_POINT}::geography", main=True),
           "place": nearest_sql("place", f"{_POINT}::geography"),
           "soil_sample": nearest_sql("soil_sample", f"{_POINT}::geography")}


def loaded_datasets():
    with connection.cursor() as cursor:
        cursor.execute("SELECT " + ", ".join(f"EXISTS (SELECT 1 FROM {model._meta.db_table})"
                                             for model in (Woreda, Road, Place, SoilSample)))
        return dict(zip(("woredas", "roads", "places", "samples"), cursor.fetchone(), strict=True))


def _nearest(query, lon, lat):
    with connection.cursor() as cursor:
        cursor.execute(QUERIES[query], {"lon": lon, "lat": lat})
        return cursor.fetchone()


def _road(query, lon, lat):
    result = _nearest(query, lon, lat)
    if result is None:
        return None
    pk, distance = result
    road = Road.objects.select_related("context_capital").defer("geom", "context_capital__geom").filter(pk=pk).first()
    if road is None:  # A loader can replace the selected row between these two reads.
        return None
    row = {"name": road.name or None, "source_names": road.source_names, "ref": road.ref or None,
           "source_id": road.source_id, "source_part": road.source_part, "class": road.fclass,
           "class_label": LABELS[road.fclass], "surface": road.surface or None, "distance_km": distance,
           "source": "OpenStreetMap"}
    label = road.name or road.ref
    if not label and road.context_capital_id and road.derived_context:
        row.update(derived_context=road.derived_context, context_provenance=road.context_provenance,
                   context_capital={"source_id": road.context_capital.source_id, "name": road.context_capital.name})
        label = road.derived_context
    row["display_name"] = label or f"Unnamed {LABELS[road.fclass]}"
    return row


def exact_woreda(lon, lat):
    woreda = Woreda.objects.filter(geom__covers=Point(lon, lat, srid=4326)).defer("geom", "centroid").order_by("pcode").first()
    return location(woreda, "point_in_polygon")


def access(lon, lat):
    nearest_place = None
    if result := _nearest("place", lon, lat):
        pk, distance = result
        place = Place.objects.defer("geom").filter(pk=pk).first()
        if place is not None:
            nearest_place = {"source_id": place.source_id, "source": place.source, "name": place.name,
                             "type": "administrative_centre", "admin_level": place.admin_level,
                             "distance_km": distance, "coverage": CENTRE_COVERAGE}
    return {"nearest_main_road": _road("main_road", lon, lat), "nearest_road": _road("road", lon, lat),
            "nearest_town": nearest_place}


def nearest_sample(lon, lat):
    if result := _nearest("soil_sample", lon, lat):
        pk, distance = result
        sample = SoilSample.objects.only("plot_code").filter(pk=pk).first()
        if sample is not None:
            return {"plot_code": sample.plot_code or None, "distance_km": distance, "source": "EthioSIS field samples"}
    return None


def search_places(text, limit):
    # ILIKE and the pg_trgm % operator both use the GIN trigram indexes. A
    # prefix is literal even when the user searches for SQL wildcard characters.
    prefix = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    sql = """
        WITH names AS (
            (SELECT 'woreda' AS type, pcode AS key, name, NULL::smallint AS admin_level,
                    '' AS woreda_name, zone_name, region_name, centroid AS point,
                    ARRAY[ST_XMin(geom), ST_YMin(geom), ST_XMax(geom), ST_YMax(geom)] AS bbox,
                    name ILIKE %(prefix)s AS is_prefix, similarity(name, %(q)s) AS score
             FROM woreda WHERE name ILIKE %(prefix)s OR name %% %(q)s
             ORDER BY is_prefix DESC, score DESC, name, key LIMIT %(limit)s)
            UNION ALL
            (SELECT 'administrative_centre', source_id, name, admin_level, woreda_name, zone_name, region_name, geom, NULL,
                    name ILIKE %(prefix)s AS is_prefix, similarity(name, %(q)s) AS score
             FROM place WHERE name ILIKE %(prefix)s OR name %% %(q)s
             ORDER BY is_prefix DESC, score DESC, name, source_id LIMIT %(limit)s)
        )
        SELECT type, key, name, admin_level, woreda_name, zone_name, region_name, ST_X(point), ST_Y(point), bbox
        FROM names ORDER BY is_prefix DESC, score DESC, name, key, type LIMIT %(limit)s
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, {"prefix": prefix, "q": text, "limit": limit})
        results = cursor.fetchall()
    rows = []
    for kind, key, name, level, woreda, zone, region, lon, lat, bbox in results:
        row = {"type": kind, "name": name, "parents": [v for v in (woreda, zone, region) if v], "lon": lon, "lat": lat}
        if kind == "woreda":
            row.update(pcode=key, bbox=bbox)
        else:
            row.update(source_id=key, admin_level=level, source=CAPITAL_SOURCE, coverage=CENTRE_COVERAGE)
        rows.append(row)
    return rows


def woreda_stats(layer_id, version):
    return dict(WoredaStat.objects.filter(layer=layer_id, stack_version=version)
                .order_by("woreda__pcode").values_list("woreda__pcode", "mean"))
