"""Create display-only vector assets; never simplify any lookup geometry in place."""

from collections import Counter
from contextlib import ExitStack
import gzip
import json
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from django.conf import settings
from django.contrib.gis.geos import GEOSGeometry
from django.db import connection, transaction

from ..runtime import signature
from .common import fingerprint, unchanged, vector_layer, write_audit


ROAD_ZOOMS = {"roads_main": (4, 8), "roads_all": (9, 12)}
REGION_METRES = 150
WOREDA_METRES = 25
ASSETS = ("roads.pmtiles", "eth_admin1_region.geojson", "eth_admin3_woreda.geojson")
ROAD_ATTRIBUTION = "© OpenStreetMap contributors (ODbL 1.0)"


def encode_json(body):
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def feature(geometry, properties):
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def export_roads(stage):
    counts = Counter()
    with connection.connection.cursor(name="export_display_roads") as cursor, ExitStack() as files:
        streams = {name: files.enter_context((stage / f"{name}.ndjson").open("w", encoding="utf-8")) for name in ROAD_ZOOMS}
        cursor.itersize = 5000
        cursor.execute("SELECT fclass, is_main, ST_AsGeoJSON(geom, 7, 0) FROM road ORDER BY source_id, source_part")
        for fclass, main, geometry in cursor:
            row = encode_json(feature(json.loads(geometry), {"class": fclass, "is_main": main})) + "\n"
            streams["roads_all"].write(row)
            counts["roads_all"] += 1
            if main:
                streams["roads_main"].write(row)
                counts["roads_main"] += 1
    if not all(counts.get(key) for key in ROAD_ZOOMS):
        raise ValueError("load_roads must succeed before building display assets")
    return dict(counts)


def tiler_path(name):
    if executable := shutil.which(name):
        return str(Path(executable).absolute())
    raise ValueError(f"Display tool not found: {name}")


def tile_roads(stage, workdir, tippecanoe, tile_join):
    # Build each zoom span separately: per-feature zoom overrides alone leave
    # both layers advertised at the full archive zoom range in the metadata.
    parts = []
    log = stage / "tippecanoe.log"
    try:
        with log.open("wb") as stream:
            for layer, (low, high) in ROAD_ZOOMS.items():
                archive = f"{layer}.pmtiles"
                parts.append(archive)
                # Tippecanoe saves its command line in the public tile metadata.
                subprocess.run(["tippecanoe", f"--minimum-zoom={low}", f"--maximum-zoom={high}",
                                "--no-progress-indicator", "--drop-densest-as-needed", f"--layer={layer}",
                                "--description=Approved motor roads for display", f"--attribution={ROAD_ATTRIBUTION}",
                                "--temporary-directory=.", f"--output={archive}", f"{layer}.ndjson"],
                               executable=tippecanoe, cwd=stage, stdout=stream, stderr=subprocess.STDOUT, check=True)
            subprocess.run(["tile-join", "--no-tile-size-limit", "-q",
                            "--name=Ethiopia motor roads", f"--attribution={ROAD_ATTRIBUTION}",
                            f"--output={ASSETS[0]}", *parts],
                           executable=tile_join, cwd=stage, stdout=stream, stderr=subprocess.STDOUT, check=True)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Road tiling failed; see {workdir / log.name}") from exc
    finally:
        if log.is_file():
            copy_atomic(log, workdir / log.name)


def simplify_polygon(geom, tolerance):
    geom.transform(3857)
    geom = geom.simplify(tolerance, preserve_topology=True)
    geom.transform(4326)
    return geom


def export_regions(path):
    records = {}
    with vector_layer(path, "GeoJSON", {"adm1_pcode", "adm1_name", "version", "valid_on"}) as layer:
        expected = layer.GetFeatureCount()
        for row in layer:
            pcode, name, geom = row["adm1_pcode"], row["adm1_name"], row.GetGeometryRef()
            if not pcode or pcode in records or not name or row["version"] != "v04" or row["valid_on"] != "2025/01/01":
                raise ValueError(f"unexpected region metadata: {pcode}")
            if geom is None or geom.GetGeometryName() not in {"POLYGON", "MULTIPOLYGON"} or geom.IsEmpty() or not geom.IsValid():
                raise ValueError(f"invalid region geometry: {pcode}")
            display = simplify_polygon(GEOSGeometry(memoryview(geom.ExportToWkb()), srid=4326), REGION_METRES)
            records[pcode] = feature(json.loads(display.geojson), {"pcode": pcode, "name": name})
    if not records or len(records) != expected:
        raise ValueError("region count did not reconcile")
    return [records[pcode] for pcode in sorted(records)]


def export_woredas(runtime):
    expected = {row.pcode: row.raster_id for row in runtime.lookup.values() if row is not None}
    records, ids = [], {}
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT pcode, raster_id, name, zone_pcode, zone_name, region_pcode, region_name,
                   ST_AsGeoJSON(ST_Transform(ST_SimplifyPreserveTopology(ST_Transform(geom, 3857), %s), 4326), 7, 0)
            FROM woreda ORDER BY pcode
        """, [WOREDA_METRES])
        for pcode, number, name, zone, zone_name, region, region_name, geometry in cursor:
            ids[pcode] = number
            records.append(feature(json.loads(geometry), {"pcode": pcode, "name": name, "zone_pcode": zone,
                                                         "zone_name": zone_name, "region_pcode": region, "region_name": region_name}))
    if ids != expected:
        raise ValueError("load_woredas must succeed before building display assets (P-code or raster ID mismatch)")
    return records


def write_boundaries(path, features):
    for row in features:
        geom = GEOSGeometry(encode_json(row["geometry"]))
        if geom.empty or not geom.valid or geom.geom_type not in {"Polygon", "MultiPolygon"}:
            raise ValueError(f"simplification did not yield a valid polygon for {row['properties']['pcode']}")
    path.write_text(encode_json({"type": "FeatureCollection", "features": features}) + "\n", encoding="utf-8")
    with path.open("rb") as src, path.with_suffix(".geojson.gz").open("wb") as out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as compressed:
            shutil.copyfileobj(src, compressed)


def check_pmtiles(path):
    with path.open("rb") as file:
        header = file.read(127)
        if len(header) != 127 or header[:8] != b"PMTiles\x03" or header[100:102] != bytes((4, 12)):
            raise ValueError("Tippecanoe did not generate a PMTiles v3 archive for zooms 4–12")
        offset, length = struct.unpack_from("<QQ", header, 24)
        if not 0 < length <= 1_000_000 or not 127 <= offset <= path.stat().st_size - length:
            raise ValueError("PMTiles has an invalid metadata range")
        file.seek(offset)
        data = file.read(length)
    metadata = json.loads(gzip.decompress(data) if header[97] == 2 else data)
    layers = {layer["id"]: (layer["minzoom"], layer["maxzoom"]) for layer in metadata["vector_layers"]}
    if layers != ROAD_ZOOMS:
        raise ValueError(f"unexpected PMTiles layers/zooms: {layers}")
    return metadata


def copy_atomic(source, destination):
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            with source.open("rb") as input_file:
                shutil.copyfileobj(input_file, temp)
            temp.close()
            path.chmod(0o644)
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)


def build_display(runtime, regions, workdir, output):
    version = f"v{runtime.package.version}"
    workdir, output = workdir / version, output / version
    if workdir.resolve() == output.resolve():
        raise ValueError("DISPLAY_WORK_DIR and DISPLAY_OUTPUT_DIR must be separate")
    workdir.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    tippecanoe, tile_join = tiler_path(settings.TIPPECANOE_PATH), tiler_path(settings.TILE_JOIN_PATH)
    initial = signature(regions)
    report = {"stack_version": runtime.package.version, "raster_sha256": runtime.meta["raster_sha256"],
              "woreda_lookup_sha256": runtime.package.manifest["lookup"]["sha256"], "region_source": fingerprint(regions),
              "tippecanoe": subprocess.check_output([tippecanoe, "--version"], text=True,
                                                    stderr=subprocess.STDOUT).strip()}
    with TemporaryDirectory(prefix="build-", dir=workdir) as work:
        stage = Path(work)
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            report["roads"] = export_roads(stage)
            woredas = export_woredas(runtime)
        region_rows = export_regions(regions)
        write_boundaries(stage / ASSETS[1], region_rows)
        write_boundaries(stage / ASSETS[2], woredas)
        tile_roads(stage, workdir, tippecanoe, tile_join)
        metadata = check_pmtiles(stage / ASSETS[0])
        unchanged(regions, initial)
        if not runtime.files_unchanged():
            raise ValueError("serving files changed during asset build")
        files = (*ASSETS, *(asset + ".gz" for asset in ASSETS[1:]))
        report.update(roads_zoom=ROAD_ZOOMS, pmtiles_metadata=metadata,
                      boundaries={"regions": len(region_rows), "woredas": len(woredas),
                                  "tolerance_web_mercator_metres": {"regions": REGION_METRES, "woredas": WOREDA_METRES}},
                      artifacts={name: {k: v for k, v in fingerprint(stage / name).items() if k != "path"} for name in files})
        for name in files:
            copy_atomic(stage / name, workdir / name)
        copy_atomic(Path(__file__), workdir / "build_display_snapshot.py")
        audit = write_audit(workdir, "display_build.json", report)
        for name in files:
            copy_atomic(workdir / name, output / name)
        copy_atomic(audit, output / audit.name)
    return report, output
