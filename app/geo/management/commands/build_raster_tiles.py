"""Pre-render versioned raster PMTiles from the accepted stack.

Run this offline. The web process never renders map tiles; it only reads the
small raster tile manifest and advertises the object-storage URLs. go-pmtiles
is a build-only tool and is not installed on the web host.

Speed comes from four changes over rendering one tile at a time with defaults:
one GDAL block cache per worker instead of a 64 MB serving cap, one GDAL
environment held open for a whole layer, a nearest pass that reads only the
country mask for continuous layers, and one worker process per layer.
"""

from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.geo.rasters import raster_env
from app.geo.runtime import get_runtime
from app.geo.tiles import EMPTY, tile_png, tiles_covering_grid
from config import grid


RENDER_KEYS = ("id", "band", "type", "min", "max", "ramp", "classes", "fade_by_confidence", "resampling")
RENDER_VERSION = 1
RESERVED_MB = 2048  # Leave the OS and the parent process room to breathe.
WORKER_BASE_MB = 900  # Rough resident cost of one worker before its GDAL cache.


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def layer_fingerprint(runtime, layer, maxzoom):
    """Hash only the inputs that change the rendered pixels."""
    body = {
        "render_version": RENDER_VERSION,
        "stack_version": runtime.package.version,
        "raster_sha256": runtime.meta["raster_sha256"],
        "maxzoom": maxzoom,
        "tile_size": 256,
        "bounds": [grid.WEST, grid.SOUTH, grid.EAST, grid.NORTH],
        "layer": {key: layer.get(key) for key in RENDER_KEYS},
        "ramp": runtime.ramps.get(layer.get("ramp")),
    }
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()[:12]


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def available_memory_mb():
    """MemAvailable on Linux; None when it cannot be read."""
    try:
        with open("/proc/meminfo", encoding="ascii") as file:
            for line in file:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def plan_workers(requested_jobs, requested_cache):
    """Choose a worker count and per-worker cache that fit in free memory."""
    cpus = os.cpu_count() or 1
    available = available_memory_mb()
    if requested_jobs:
        jobs = max(1, min(requested_jobs, cpus))
    elif available is None:
        jobs = min(cpus, 4)
    else:
        budget = max(0, available - RESERVED_MB)
        jobs = max(1, min(cpus, 8, budget // WORKER_BASE_MB))
    if requested_cache is not None:
        cache = max(0, requested_cache)
    elif available is None:
        cache = 512
    else:
        budget = max(256, available - RESERVED_MB)
        cache = max(256, min(1536, budget // jobs))
    return jobs, cache


def rooted(path):
    """Resolve a local CLI path from the repository root, not the process directory."""
    path = Path(path).expanduser()
    return path if path.is_absolute() else settings.BASE_DIR / path


def tool_path(value):
    candidate = Path(value).expanduser()
    if candidate.is_absolute() or os.sep in value:
        if not candidate.is_absolute():
            candidate = settings.BASE_DIR / candidate
        if candidate.is_file():
            return str(candidate)
    elif executable := shutil.which(value):
        return executable
    raise CommandError("go-pmtiles was not found. Set PMTILES_PATH or install the pmtiles release binary.")


def tool_version(binary):
    for argument in ("--version", "version"):
        try:
            return subprocess.check_output([binary, argument], text=True, stderr=subprocess.STDOUT).strip()
        except (subprocess.CalledProcessError, OSError):
            continue
    return "unknown"


def create_mbtiles(path, maxzoom):
    connection = sqlite3.connect(path)
    connection.executescript("""
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        CREATE TABLE metadata (name TEXT, value TEXT);
        CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);
        CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);
    """)
    metadata = {
        "name": "Ethiopia soil and crop viability advisory",
        "format": "png",
        "bounds": f"{grid.WEST},{grid.SOUTH},{grid.EAST},{grid.NORTH}",
        "minzoom": "0",
        "maxzoom": str(maxzoom),
        "type": "overlay",
        "version": "1.1",
    }
    connection.executemany("INSERT INTO metadata VALUES (?, ?)", metadata.items())
    return connection


def render_layer(connection, runtime, layer, maxzoom, *, cache_mb=None, compress_level=6):
    """Write every tile intersecting the grid, including transparent ones.

    One GDAL environment is held open for the whole layer so the block cache
    survives between tiles; re-entering it per tile cost 3.6x at zoom 8.
    """
    tiles = 0
    empty = 0
    path = runtime.package.stack_path
    with raster_env(path, cache_mb=cache_mb):
        for zoom in range(maxzoom + 1):
            columns, rows = tiles_covering_grid(zoom)
            batch = []
            for column in columns:
                for row in rows:
                    body = tile_png(runtime, layer, zoom, column, row, cache_mb=cache_mb,
                                    manage_env=False, compress_level=compress_level)
                    batch.append((zoom, column, (1 << zoom) - 1 - row, body))
                    tiles += 1
                    empty += body == EMPTY
            connection.executemany("INSERT INTO tiles VALUES (?, ?, ?, ?)", batch)
            connection.commit()
    return tiles, empty


def publish(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as source_file, tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            shutil.copyfileobj(source_file, temp)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            path.chmod(0o644)
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)


def write_json(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as temp:
        path_temp = Path(temp.name)
        try:
            json.dump(body, temp, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        finally:
            temp.close()
    path_temp.chmod(0o644)
    path_temp.replace(path)


def read_manifest(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _init_worker():
    """Runs once per pool worker so the stack is validated a single time."""
    get_runtime(with_raster_tiles=False)


def build_layer(layer_id, *, binary, maxzoom, work_dir, output_dir, cache_mb, keep_mbtiles, compress_level):
    """Render, convert and publish one layer; safe to run in a pool worker."""
    runtime = get_runtime(with_raster_tiles=False)
    layer = runtime.layers[layer_id]
    fingerprint = layer_fingerprint(runtime, layer, maxzoom)
    name = f"{layer_id}.{fingerprint}.pmtiles"
    destination = Path(output_dir) / name
    mbtiles = Path(work_dir) / f"{layer_id}.mbtiles"
    archive = Path(work_dir) / name
    mbtiles.unlink(missing_ok=True)
    archive.unlink(missing_ok=True)
    started = time.monotonic()
    try:
        with closing(create_mbtiles(mbtiles, maxzoom)) as connection:
            tiles, empty = render_layer(connection, runtime, layer, maxzoom,
                                        cache_mb=cache_mb, compress_level=compress_level)
        subprocess.run([binary, "convert", str(mbtiles), str(archive)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not archive.is_file() or archive.stat().st_size <= 0:
            raise CommandError(f"{layer_id}: go-pmtiles produced no archive")
        publish(archive, destination)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", "replace").strip() if exc.stderr else "no output"
        raise CommandError(f"{layer_id}: go-pmtiles convert failed: {detail}") from exc
    finally:
        if not keep_mbtiles:
            mbtiles.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)
    return {
        "id": layer_id,
        "entry": {
            "file": name, "fingerprint": fingerprint, "sha256": sha256_file(destination),
            "bytes": destination.stat().st_size, "tiles": tiles, "empty_tiles": empty,
            "minzoom": 0, "maxzoom": maxzoom,
        },
        "seconds": time.monotonic() - started,
    }


class Command(BaseCommand):
    help = "Pre-render versioned PNG PMTiles from the accepted stack for object-storage serving."

    def add_arguments(self, parser):
        parser.add_argument("--output-dir", default=str(settings.BASE_DIR / "data/processed/tiles"))
        parser.add_argument("--work-dir", default=str(settings.BASE_DIR / "data/interim/tiles"))
        parser.add_argument("--manifest-out", default=str(settings.BASE_DIR / "data/serving/raster_tiles_manifest.json"))
        parser.add_argument("--maxzoom", type=int, default=settings.RASTER_TILES_MAX_ZOOM)
        parser.add_argument("--layers", default="", help="Comma-separated layer ids; default every available layer.")
        parser.add_argument("--force", action="store_true", help="Rebuild archives even when a matching one exists.")
        parser.add_argument("--keep-mbtiles", action="store_true", help="Keep intermediate MBTiles files.")
        parser.add_argument("--pmtiles-path", default=settings.PMTILES_PATH)
        parser.add_argument("--jobs", type=int, default=0,
                            help="Worker processes, one per layer. 0 sizes the pool from free memory.")
        parser.add_argument("--gdal-cache-mb", type=int, default=None,
                            help="GDAL block cache per worker in MB. Defaults to a safe share of free memory.")
        parser.add_argument("--png-compress-level", type=int, default=6,
                            help="PNG compression 1-9. 3 is about twice as fast and ~24%% larger; 9 is very slow.")

    def handle(self, *args, **options):
        maxzoom = options["maxzoom"]
        if not 0 <= maxzoom <= 18:
            raise CommandError("--maxzoom must be between 0 and 18")
        if not 1 <= options["png_compress_level"] <= 9:
            raise CommandError("--png-compress-level must be between 1 and 9")
        runtime = get_runtime(with_raster_tiles=False)
        version = runtime.package.version
        available = {key: layer for key, layer in runtime.layers.items() if layer["available"]}
        requested = [item.strip() for item in options["layers"].split(",") if item.strip()]
        unknown = [item for item in requested if item not in available]
        if unknown:
            raise CommandError(f"Unavailable layer ids: {', '.join(unknown)}")
        selected = [available[item] for item in requested] if requested else list(available.values())

        work_dir = rooted(options["work_dir"]) / f"v{version}"
        output_dir = rooted(options["output_dir"]) / f"v{version}" / "frontend"
        manifest_out = rooted(options["manifest_out"]) if options["manifest_out"] else None
        if work_dir.resolve() == output_dir.resolve():
            raise CommandError("--work-dir and --output-dir must be separate")
        work_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        binary = tool_path(options["pmtiles_path"])
        version_text = tool_version(binary)
        previous = read_manifest(manifest_out) if manifest_out else {}
        reusable = (previous.get("stack_version") == version
                    and previous.get("raster_sha256") == runtime.meta["raster_sha256"]
                    and previous.get("maxzoom") == maxzoom)
        previous_layers = previous.get("layers") if reusable and isinstance(previous.get("layers"), dict) else {}
        entries = {key: entry for key, entry in previous_layers.items() if key in available} if requested else {}
        skipped = {key: layer.get("unavailable_reason", "unavailable")
                   for key, layer in runtime.layers.items() if not layer["available"]}
        jobs, cache_mb = plan_workers(options["jobs"], options["gdal_cache_mb"])
        compress_level = options["png_compress_level"]

        pending = []
        for layer in selected:
            layer_id = layer["id"]
            fingerprint = layer_fingerprint(runtime, layer, maxzoom)
            name = f"{layer_id}.{fingerprint}.pmtiles"
            old = previous_layers.get(layer_id)
            if (not options["force"] and (output_dir / name).is_file()
                    and isinstance(old, dict) and old.get("fingerprint") == fingerprint and old.get("file") == name):
                entries[layer_id] = old
                self.stdout.write(f"{layer_id}: unchanged")
                continue
            pending.append(layer_id)

        memory = available_memory_mb()
        self.stdout.write(
            f"Stack v{version}: {len(pending)} of {len(selected)} layer(s) to build, z0-{maxzoom}, "
            f"{jobs} worker(s), {cache_mb} MB GDAL cache each, PNG level {compress_level}, "
            f"go-pmtiles {version_text}")
        if memory is not None:
            self.stdout.write(f"Free memory: {memory} MB; planned GDAL cache total: {jobs * cache_mb} MB")
        if jobs * cache_mb > (memory or 0) - 512:
            self.stdout.write(self.style.WARNING(
                "Planned GDAL caches exceed free memory; lower --jobs or --gdal-cache-mb if the machine swaps."))

        built = 0
        started = time.monotonic()
        kwargs = dict(binary=binary, maxzoom=maxzoom, work_dir=str(work_dir), output_dir=str(output_dir),
                      cache_mb=cache_mb, keep_mbtiles=options["keep_mbtiles"], compress_level=compress_level)

        def record(result):
            nonlocal built
            entries[result["id"]] = result["entry"]
            built += 1
            entry = result["entry"]
            self.stdout.write(f"{result['id']}: {entry['tiles']} tiles ({entry['empty_tiles']} transparent), "
                              f"{entry['bytes'] / 1024 ** 2:.1f} MB in {result['seconds']:.1f}s")

        if pending and jobs > 1 and len(pending) > 1:
            context = multiprocessing.get_context("spawn")
            try:
                with ProcessPoolExecutor(max_workers=min(jobs, len(pending)), mp_context=context,
                                         initializer=_init_worker) as pool:
                    futures = {pool.submit(build_layer, layer_id, **kwargs): layer_id for layer_id in pending}
                    for future in as_completed(futures):
                        record(future.result())
            except BrokenProcessPool as exc:
                raise CommandError("A render worker died, usually from running out of memory. "
                                   "Retry with fewer --jobs or a smaller --gdal-cache-mb.") from exc
        else:
            for layer_id in pending:
                record(build_layer(layer_id, **kwargs))

        render_sha256 = hashlib.sha256(canonical({key: entry["fingerprint"] for key, entry in entries.items()}).encode()).hexdigest()
        manifest = {
            "stack_version": version,
            "raster_sha256": runtime.meta["raster_sha256"],
            "render_sha256": render_sha256,
            "format": "pmtiles",
            "tile_size": 256,
            "maxzoom": maxzoom,
            "bounds": [grid.WEST, grid.SOUTH, grid.EAST, grid.NORTH],
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tool": {"pmtiles": version_text},
            "layers": entries,
            "skipped": skipped,
        }
        write_json(output_dir / "raster_tiles_manifest.json", manifest)
        if manifest_out:
            write_json(manifest_out, manifest)
        total = sum(entry["bytes"] for entry in entries.values())
        self.stdout.write(f"Built {built} archive(s), {total / 1024 ** 2:.0f} MB total, "
                          f"in {(time.monotonic() - started) / 60:.1f} min: {output_dir}")
        if manifest_out:
            self.stdout.write(f"Manifest: {manifest_out}")
        if skipped:
            self.stdout.write("Skipped layers: " + ", ".join(f"{key} ({reason})" for key, reason in skipped.items()))
