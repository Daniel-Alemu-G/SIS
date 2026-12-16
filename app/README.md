# Phase 3 backend (local setup)

Run these commands from the repository root. The app also resolves relative local data paths from the repository root, so `manage.py` can be launched from `app/` with `PYTHONPATH=..`. The app reads the **already accepted v2 stack**. It does not build a raster, update thresholds or serve a full map UI. The HTTP contract is in [`openapi.yaml`](../openapi.yaml).

## Stack-only API

Use Python 3.12 with system GDAL/GEOS bindings. Reuse the pipeline `.venv`, or create it with `python3.12 -m venv --system-site-packages .venv`. Use only trusted local inputs; GDAL 3.9+ is recommended for production (Django warns about spatial reference handling on the local GDAL 3.8.4).

```bash
.venv/bin/python -m pip install -r requirements/backend.txt
set -a
. ./.env.example                 # or source a private .env using these settings
set +a
export DJANGO_SECRET_KEY="$(openssl rand -hex 32)"
unset DATABASE_URL
.venv/bin/python -m app.manage check_backend
.venv/bin/python -m app.manage runserver 127.0.0.1:8000 --noreload
```

The example paths point to `common_stack_v2.tif`, its accepted manifest, `woreda_id_lookup.csv`, the original 90 m DEM and Albers percent slope, and the four presentation files under `data/serving/`. Startup checks the stack size, grid, bands and COG metadata against the manifest, validates the lookup, and restores the scoring engine. It does not recalculate file hashes. Do not substitute the 1 km terrain rasters for the exact-point inputs: startup checks their native resolution and CRS. Keep the files immutable while serving. Configure `DJANGO_ALLOWED_HOSTS` and `CORS_ALLOWED_ORIGINS` for the origins you actually use.

Try `/api/health/`, `/api/layers/`, `/api/crops/`, `/api/meta/`, or `/api/point/?lon=38.7584762&lat=9.0105067&mode=viability`. `/api/layers/` returns each available layer’s absolute `pmtiles` URL; the browser reads those archives directly from object storage. With no database, point reports use the raster cell-centre woreda; search and woreda statistics are unavailable. If no layer palette has been approved (currently `best_crop`), the layer is flagged unavailable and has no PMTiles archive. The best crop still appears in the point report.

## Read rasters directly from R2

Put the unchanged `common_stack_v2.tif` and the two native terrain TIFFs listed in [`../.env.example`](../.env.example) in a private R2 bucket. Upload the matching `data/processed/band_manifest.json` and `data/processed/woreda_id_lookup.csv` and the four JSON files in `data/serving/` alongside them. Upload the browser-fetched assets (`roads.pmtiles`, both boundary GeoJSONs, the raster archives and the manifest) under `release/v2/frontend/` as described below. Upload the files without `Content-Encoding`. Keep the serving objects under the same release prefix and use a new prefix for each release; never overwrite the objects a running backend is reading. On Heroku, set:

```dotenv
STACK_PATH=s3://cvis-runtime/releases/v2-release-001/common_stack_v2.tif
DEM90_PATH=s3://cvis-runtime/releases/v2-release-001/ethiopia_copernicus_dem_90m.tif
SLOPE90_PATH=s3://cvis-runtime/releases/v2-release-001/slope_albers_90m.tif
SLOPE90_UNIT=percent
MANIFEST_PATH=s3://cvis-runtime/releases/v2-release-001/band_manifest.json
WOREDA_LOOKUP_PATH=s3://cvis-runtime/releases/v2-release-001/woreda_id_lookup.csv
LAYERS_PATH=s3://cvis-runtime/releases/v2-release-001/layers.json
FACTOR_LABELS_PATH=s3://cvis-runtime/releases/v2-release-001/factor_labels.json
CROPS_META_PATH=s3://cvis-runtime/releases/v2-release-001/crops_meta.json
ATTRIBUTION_PATH=s3://cvis-runtime/releases/v2-release-001/attribution.json
RASTER_TILES_MANIFEST_PATH=s3://cvis-runtime/release/v2/frontend/raster_tiles_manifest.json
ASSET_BASE_URL=https://assets.example.com/release
R2_ENDPOINT_URL=https://ACCOUNT_ID.r2.cloudflarestorage.com
AWS_ACCESS_KEY_ID=R2_READ_ONLY_ACCESS_KEY_ID
AWS_SECRET_ACCESS_KEY=R2_READ_ONLY_SECRET_ACCESS_KEY
```

Use bucket-scoped read-only R2 S3 credentials from Heroku config, not in source control or frontend variables. Both system GDAL and Rasterio need `/vsis3/` support (GDAL built with libcurl). The app uses HTTPS, path-style addressing and signing region `auto`. Each path setting also accepts a local path. Keep [`pipeline/grid.yaml`](../pipeline/grid.yaml) with the deployed code as the canonical grid definition; it is not fetched from R2. Use local paths for offline loaders, build commands and `check_backend`.

At startup, each worker reads the JSON and CSV objects once into memory (up to 1 MiB per object), validates them and keeps the parsed data. TIFFs are still read by byte range for reports. Map tiles are not rendered by Django: the browser reads pre-rendered PNG PMTiles directly from object storage. Startup checks sizes and ETags, fails if a required object is missing or invalid, and never falls back to a local copy. `/api/health/` checks object metadata without re-downloading the files and caches the result for 15 seconds. Failed raster reads return `503`. In staging, start with none of the data files on disk and confirm that raster `GET`s are ranged (`206`). Benchmark clicks against both native terrain TIFFs before deciding whether to convert them to COGs.

## PostGIS data and validation

Use a **disposable database** for local checks. PostgreSQL 16 with PostGIS 3.4 was used here. The database needs `postgis` and `pg_trgm`. A privileged local account can let GeoDjango enable `postgis` and the migration enable `pg_trgm`; otherwise have the DBA enable them first.

```bash
export DATABASE_URL='postgresql://YOUR_LOADER_ROLE@localhost/soil_phase3'
.venv/bin/python -m app.manage migrate --noinput
.venv/bin/python -m app.manage load_woredas
.venv/bin/python -m app.manage load_places
.venv/bin/python -m app.manage load_samples
.venv/bin/python -m app.manage load_roads
.venv/bin/python -m app.manage build_woreda_stats
```

The loaders replace their own rows transactionally. `load_roads` needs the capitals and may take several minutes. Load changed capital sources into a fresh database so road context cannot reference an outdated source. See the source hashes, count reconciliation and exclusions under `LOAD_AUDIT_DIR` (`data/interim/postgis_load/` by default). The supplied release reconciles to:

| Dataset | Loaded | Notes |
|---|---:|---|
| Woredas | 1,148 | Full-resolution v04 polygons matched by P-code and raster ID |
| Administrative capitals | 857 | 15 repeated level/P-code keys retained as distinct records; `loc_pcode` is empty |
| EthioSIS samples | 52,004 | 52,055 input rows; 45 invalid coordinates and 6 duplicate-coordinate merges |
| Roads | 395,963 | 3,013 non-line records and 51,071 disallowed lines excluded; 14,581 main roads |
| Woreda statistics | 35,588 | 31 continuous layers; unweighted mean by raster ID, null when no valid cells |

Use a separate **read-only role** for Django, not the loader account. For example, as the database owner, after creating a login role named `soil_reader` with your local authentication method:

```sql
GRANT CONNECT ON DATABASE soil_phase3 TO soil_reader;
GRANT USAGE ON SCHEMA public TO soil_reader;
GRANT SELECT ON woreda, place, soil_sample, road, woreda_stat TO soil_reader;
ALTER ROLE soil_reader IN DATABASE soil_phase3 SET default_transaction_read_only = on;
```

Switch `DATABASE_URL` to the reader URL before starting Django or running `check_backend`. That command compares point reports against direct COG and independent distance queries, checks the PostGIS spatial query plans and reports warm repeated-site latency. Django uses full polygons for `location.method: point_in_polygon`; a raster ID of zero still means `location: null`. Road names and raw surfaces are preserved. The capital association is derived context for unnamed roads, not an official name or route. The centres do not cover all towns and are not market locations.

## Display assets (separate Node service)

Install Tippecanoe and `tile-join` with PMTiles v3 output (verified with 2.49.0); set `TIPPECANOE_PATH` and `TILE_JOIN_PATH` if the tools are not on `PATH`. With PostGIS loaded, run:

```bash
.venv/bin/python -m app.manage build_display_assets
ASSET_DIR=data/processed/display/v2 ASSET_VERSION=2 \
  ASSET_CORS_ORIGINS=http://127.0.0.1:8080 ASSET_CACHE_SECONDS=0 \
  node app/assets/server.mjs
```

Use a supported Node.js LTS. The host defaults to `127.0.0.1:8081`, and serves `roads.pmtiles`, the two boundary GeoJSONs and any raster PMTiles from `frontend/`, all under `/assets/v{N}/frontend/`. `roads.pmtiles` contains `roads_main` at z4–8 and `roads_all` at z9–12; dense tiles can be thinned for display without changing the PostGIS roads. The archive is served as raw bytes with single-range HTTP 206 support. Both display-only GeoJSONs negotiate gzip. A build stages its work in `DISPLAY_WORK_DIR` and copies the validated files and `display_build.json` to `DISPLAY_OUTPUT_DIR/v2/`. Set `ASSET_BASE_URL=http://127.0.0.1:8081/assets` in Django to advertise these URLs via `/api/meta/` and `/api/layers/`. Restart the host after a rebuild. For deployed caches (default one year), don't replace the bytes behind a versioned URL without a cache purge or a new versioned base URL.

### Raster map tiles (PMTiles)

Raster layers are pre-rendered offline into one PNG PMTiles archive per available layer. PMTiles holds one image per z/x/y, so styling and the confidence alpha are baked into each archive. Install the [`go-pmtiles`](https://github.com/protomaps/go-pmtiles) release binary and set `PMTILES_PATH` if it is not on `PATH`; it is build-only and is not installed on Heroku. With the same serving settings as Django, run:

```bash
.venv/bin/python -m app.manage build_raster_tiles
```

The command uses the accepted stack through `get_runtime()`, writes intermediate MBTiles under `data/interim/tiles/v{N}/`, publishes `data/processed/tiles/v{N}/frontend/{layer_id}.{hash}.pmtiles`, and writes `data/serving/raster_tiles_manifest.json`. For local preview, pass `--output-dir data/processed/display` so the Node asset host (`ASSET_DIR=data/processed/display/v2`) serves the `frontend/` archives.

Every browser-fetched asset is advertised under `{ASSET_BASE_URL}/v{N}/frontend/`: the raster archives from the manifest, and `roads.pmtiles` plus the two boundary GeoJSONs. The Node host maps its directory-root display files onto the same `/assets/v{N}/frontend/` URL prefix. Upload `roads.pmtiles`, both `.geojson` files, the `frontend/` archives and the manifest to `release/v{N}/frontend/` in R2.

The renderer is built for speed on a workstation. `--jobs N` renders N layers in parallel worker processes, and `--gdal-cache-mb` sets the GDAL block cache per worker; leaving both unset sizes them from `MemAvailable`, keeping about 2 GB free so the machine does not swap. The builder also holds one GDAL environment open per layer, which avoids the 3.6x penalty seen when the serving-scale 64 MB cache was re-entered per tile. `--png-compress-level` defaults to 6; level 3 encodes about twice as fast and produces roughly 24% larger archives, while level 9 is very slow. Rendering all 32 layers at zoom 10 is roughly 18,000 seconds of single-process work, so expect roughly 40-60 minutes with six workers.

It renders transparent tiles for every bbox tile so MapLibre does not request missing images, skips unavailable layers in the manifest with a reason, and only rebuilds an archive when its render inputs change (`--force` overrides this, `--layers` limits the run). Upload the `frontend/` directory and manifest to `release/v{N}/frontend/` in the R2 bucket, set `ASSET_BASE_URL` to the URL ending at `release`, and point `RASTER_TILES_MANIFEST_PATH` at the uploaded manifest. Django validates its `stack_version` against the served stack and returns each layer's absolute `pmtiles` URL from `/api/layers/`. Never edit an archive behind its hashed URL; rebuilds create a new filename.

To view both road layers, run `.venv/bin/python -m http.server 8080 --bind 127.0.0.1 --directory app/assets` and open `http://127.0.0.1:8080/smoke.html`. This test page uses pinned MapLibre and PMTiles scripts from a CDN. Use its buttons to check main roads at zoom 7 and all roads plus woreda boundaries at zoom 11.

## Tests

```bash
TEST_STACK_V2=data/processed/stack_v2_validation.json .venv/bin/python -m app.manage test app.geo.tests
node --test app/assets/server.test.mjs
```

Source the dev settings first. `TEST_STACK_V2` enables the real-stack tests, including bitwise batch/click agreement at the 42 accepted samples and 20 additional random cells. It also enables the loopback S3 tests, which check signed byte ranges for TIFFs, one startup `GET` per JSON/CSV, and local/remote API response parity. The PostGIS tests run only when `DATABASE_URL` is set; for those use a disposable writer with permission to create, migrate and drop the separate Django test database. Keep the throttling and long-cache defaults for normal local operation; the limiter is per worker and not a substitute for a shared proxy limit.

Neither fertilizer rates nor market locations are served pending approved sources. Unconfirmed licences and dates remain `TBD` in `/api/meta/`. No optional access raster bands were added, and the existing accepted package is unchanged.
