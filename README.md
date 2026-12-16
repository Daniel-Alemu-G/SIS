<h1 align="center">
  ET Soil Data and Crop Viability
</h1>

<img width="1529" height="751" alt="Screenshot from 2026-12-09 23-36-04" src="https://github.com/user-attachments/assets/9bd39896-4cf0-4461-97c4-a7753c590af0" />

An interactive map for exploring soil, growing conditions and crop suitability in Ethiopia. Click the map, enter coordinates, or search by name for a woreda (district) or an administrative centre when PostGIS is loaded.

- **Plot explorer:** View overall soil quality or individual soil, rainfall and drought layers. The plot report shows nutrients, rainfall by season, drought risk and terrain, plus nearby roads and administrative centres when PostGIS is loaded.
- **Crop viability mapper:** Choose a crop, see its suitability across Ethiopia and inspect which conditions limit its score at the selected location.

The map combines Ethiopian Soil Information System (EthioSIS) field samples from Ethiopia’s Ministry of Agriculture and Agricultural Transformation Agency with ISRIC SoilGrids, climate, terrain and land-cover data. Heavy processing happens offline. The app reads precomputed rasters for values on the map and PostGIS for named features and location lookups.



The scores are advisory estimates, not yield forecasts, field measurements or a substitute for local agronomic advice. The app does not provide live weather, market locations or prices, fertilizer rates or saved plots.

### Tech Stack

**Backend**: Django, GeoDjango | minimal NodeJS for local HTTPrange requests of PMTiles

**Database**: PostgreSQL + PostGIS

**Offline pipelining and raster manipulaiton**: GDAL, RasterIO

**Frontend**: MapLibre GL and PMTiles JS with Vite and React

**Base map**: Positron base map, OpenFreeMaps.



## Pipeline

### 1. Original sources and attributions

Licences refer to the upstream data where documented. See the [input inventory](data/inventory_report.md) for the files used, their alignment and source-specific decisions.

| Data | Source | Licence |
| --- | --- | --- |
| Soil pH, texture, cation exchange capacity, organic carbon, coarse fragments and nitrogen (250 m raster tiles) | [ISRIC SoilGrids 2.0](https://docs.isric.org/globaldata/soilgrids/SoilGrids_faqs_02.html#sec-faq8) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Extractable phosphorus (Africa-wide raster; supplied as an aligned 1 km GeoTIFF) | AfricanSoilGrids, separate from global SoilGrids | [ISRIC SoilGrids 2.0](https://docs.isric.org/globaldata/soilgrids/SoilGrids_faqs_02.html#sec-faq8) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)  |
| Soil nutrient measurements (CSV point samples) | EthioSIS — Ethiopia’s Ministry of Agriculture and Agricultural Transformation Agency (ATA) | CC 4.0 |
| Elevation (90 m COG tiles) and derived slope | [Copernicus DEM GLO-90](https://registry.opendata.aws/copernicus-dem/), found through Earth Search and downloaded from AWS Open Data | [Copernicus DEM licence](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM); free with attribution |
| Land cover (10 m raster tiles) | [ESA WorldCover 2021 v200](https://esa-worldcover.org/) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Rainfall (monthly GeoTIFFs, about 5 km; Sep 2011–Sep 2026) | [CHIRPS v3](https://www.chc.ucsb.edu/data/chirps3), Climate Hazards Center, UC Santa Barbara | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Temperature (daily minimum and maximum, about 5 km; 2002–2016 used here) | [CHIRTS-daily](https://developers.google.com/earth-engine/datasets/catalog/UCSB-CHG_CHIRTS_DAILY), Climate Hazards Center, UC Santa Barbara; exported from Google Earth Engine as monthly GeoTIFF stacks | Public domain for the upstream CHIRTS-daily data |
| Administrative boundaries and capital points (v04 GeoJSON) | [OCHA Ethiopia Common Operational Datasets](https://data.humdata.org/dataset/cod-ab-eth), via HDX | CC BY-IGO |
| Roads (GeoPackage) | [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), [Geofabrik Ethiopia extract](https://download.geofabrik.de/africa/ethiopia.html) | ODbL 1.0 |

Elevation and slope were produced using Copernicus WorldDEM-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.

### 2. Reprojection and resampling

The [source-preparation scripts](pipeline/02_resample/) use Rasterio’s GDAL-backed `reproject`. Average resampling combines valid contributing pixels; bilinear resampling interpolates neighbouring pixels. These are helper defaults, not a resampling pass applied to every input by the final stack builder.

| Input | Method |
| --- | --- |
| **SoilGrids: 250 m → nominal 1 km** | The prepared soil layers represent depth-weighted means of the 0–5, 5–15 and 15–30 cm horizons, with source values converted to conventional units. `soilgrids_reproject_EPSG4326.py` defaults to bilinear reprojection at roughly the input resolution; `soilgrids_resample_1km.py` averages valid source pixels onto the coarser grid. Despite its name, `soil_grids_aggregate_depths.py` takes **already** depth-aggregated files and reprojects and resamples them in one pass (average by default); it does not combine the horizons. |
| **AfricanSoilGrids phosphorus** | `AfricanSoilGrids_resample_extract_ethiopia.py` warps to an Ethiopia bounding box in EPSG:4326, using average by default and offering optional division of valid values. The final build uses the supplied aligned phosphorus raster as-is in `mg/100kg`; it does not apply extra scaling or back-transformation. |
| **Copernicus elevation: 90 m → nominal 1 km** | Copernicus tiles are mosaicked with Rasterio. `elevation_resample_1km.py` snaps the destination bounds outward in EPSG:4326, defaults to bilinear and also supports average. The stack build reuses the supplied 1 km elevation rather than rewarping the mosaic. |
| **CHIRPS rainfall: about 5 km → nominal 1 km** | `rain_resample_1km.py` copies the CRS, transform and dimensions of a reference SoilGrids raster and bilinearly upsamples each monthly file by default. The finer grid makes layers line up; it adds no rainfall detail. |
| **ESA WorldCover: 10 m → nominal 1 km** | The Earth Engine export uses the mode (most frequent class), not an average or a cropland percentage. The build keeps the supplied class codes. |

The build validates the prepared layers against the [canonical grid](pipeline/grid.yaml) rather than silently resampling them. It rasterizes the country boundary and woreda IDs by cell centre, masks other bands outside Ethiopia and keeps source gaps as nodata. SoilGrids nitrogen is already in `mg/kg` and is the sole nitrogen input to scoring.

### 3. Derived layers

The seasons are **Kiremt** (June–September), **Belg** (February–May) and **Bega** (October–January).

- **Slope:** [`calculate_slope.py`](pipeline/03_derive/calculate_slope.py) bilinearly warps the Copernicus DEM to a metre-based Albers equal-area grid at 90 m, then uses GDAL’s Horn slope algorithm with edge computation enabled. It outputs percent slope. The [stack preparation step](pipeline/phase1_build/build_slope_mean_deg.py) converts each valid 90 m pixel with `degrees(arctan(percent / 100))` **before** GDAL averages the degree values onto the 1 km grid. Converting a previously averaged percentage would not give mean degrees.
- **EthioSIS nutrient estimates:** `IDW_EthioSIS_estimations.py` blanks nonpositive values and nutrient values above the 99.9th percentile, then averages duplicate sample coordinates. It approximates distances in kilometres by scaling longitude at Ethiopia’s mid-latitude and scaling latitude separately. One SciPy `cKDTree` per nutrient finds up to eight samples with that measurement within 20 km of each cell centre. Inverse-distance weighting uses `1 / distance²` with a 50 m minimum distance; selected skewed nutrients are interpolated in log space and transformed back. A separate nearest-sample query gives confidence `max(0, 1 − distance_km / 20)`. A nutrient stays missing without a nearby valid measurement. The final build verifies the extra eastern column in the supplied IDW raster is empty and drops it without interpolation.
- **Seasonal rainfall:** `seasonal_rainfall.py` sums the months of each complete season-year, assigning January to the Bega that began the previous October. It calculates the long-term mean, sample standard deviation (`ddof=1`) and coefficient of variation (`std / mean`) for each season. The final build reuses the supplied nine-band seasonal product and its metadata instead of processing the monthly files again.
- **Seasonal temperature:** The CHIRTS Earth Engine export uses bilinear resampling and averages daily minimum and maximum temperatures into separate monthly stacks. `seasonal_temprature_mean.py` averages matching calendar months across 2002–2016, computes monthly mean temperature as `(Tmax + Tmin) / 2`, then takes the equal-weight mean of the months in each season. The build reuses the supplied three-band product in °C.

## Delivery Architecture

1. **Common-grid Cloud Optimized GeoTIFF (COG).** [`pipeline/grid.yaml`](pipeline/grid.yaml) defines the nominal 1 km, pixel-is-area EPSG:4326 grid. `common_stack_v1.tif` contains 38 input and derived bands; `common_stack_v2.tif` preserves those bands and appends scoring outputs, for 60 bands total. `band_manifest.json` records the current stack version, band names, units and provenance. The shared physical format is float32 with `-9999` nodata; overviews use average for continuous bands and mode for classes, masks and IDs. Native 90 m elevation and Albers slope stay in separate rasters for point sampling.
2. **PostgreSQL with PostGIS.** Full-resolution woreda polygons, administrative capital points, approved OpenStreetMap motor-road lines and cleaned EthioSIS sample locations live in spatial tables. Woreda means are precomputed by layer and stack version and returned by P-code. For map display, Tippecanoe builds a versioned `roads.pmtiles` with main roads at low zoom and all approved road classes at higher zoom. Simplified region and woreda GeoJSONs are display-only; the database keeps the lookup geometry.

## Scoring

The [shared scoring engine](scoring/engine.py) evaluates approved [soil thresholds](data/scoring/soil_thresholds.csv) and [crop requirements](data/crops/crop_requirments.csv) using linear ramps and trapezoidal optimal ranges. Both the offline build and the point-report explanations use the same rules, frozen in the accepted v2 manifest. Scores use 0–1 in the rasters and API and 0–100 in the UI.

- **Soil quality:** The basic score combines the mean and minimum factor scores equally. The detailed score uses the same aggregation with the available EthioSIS factors added. The blend weight is proximity confidence times the fraction of active EthioSIS factors present. It determines whether the report labels the result basic, partial or detailed. For each cell, drought risk uses rainfall variability in the wetter of Kiremt and Belg, scaled by the national 25th and 90th percentiles of the selected CV values. Drought risk reduces the blended score by up to 20%.
- **Crop viability:** Teff, wheat, maize, sorghum, barley and chickpea use crop-specific seasons and thresholds. When more than one season is allowed, the best rainfall score picks the season, with ties broken by higher mean rainfall. The hard limits (gates) are elevation, seasonal rainfall, temperature, rainfall reliability, pH and clay. The gate score is `sqrt(min(gates) × geometric_mean(gates))`. It is multiplied by `0.8 + 0.2 × additional_score`, where the additional score combines fertility and terrain factors. The report identifies the weakest factor in whichever component is more restrictive, except that a zero slope factor overrides the result and is reported as the limit. Water, built-up land and cells without required inputs are not scored. Rainfall reliability uses a Normal approximation for the chance of reaching 75% of the season’s mean rainfall, not the chance of meeting a crop’s water requirement.
- **Published outputs:** The v2 stack includes soil quality, drought risk, a viability band and a limiting-factor band per crop, and the best crop, score and runner-up margin. A crop is named as best only if its score reaches 0.25. The [build guide](pipeline/phase2_build/README.md) explains the validation and diagnostic reports.

## Backend

The read-only [Django and GeoDjango API](openapi.yaml) validates the accepted v2 stack and manifest at startup. `/api/point/` reads named bands for a 1 km cell, uses the frozen engine for the factor breakdown and samples the two native 90 m rasters after transforming the click into each raster’s CRS. It converts the sampled Albers slope from percent to degrees and returns missing values as JSON `null`.

With PostGIS, point-in-polygon lookup gives the woreda, and `/api/search/` supports woreda and administrative-centre name search. The API finds the nearest road, main road, capital and EthioSIS sample by using GiST-indexed geography `<->` neighbours to bound the search. It checks candidates within that bound with `ST_DWithin` and ranks them by spheroidal distance in kilometres. These are straight-line distances, not routes. An unnamed road can show its nearest capital as derived context, not as an official road name. The capitals do not represent all towns.

`/api/layers/` supplies the layer list, colour ramps and a versioned absolute URL for each layer’s pre-rendered PNG PMTiles archive. An offline build renders 256 px Web Mercator tiles from precomputed bands into those archives, including transparent tiles outside Ethiopia and where nodata, and writes a manifest that Django validates at startup. The web process only serves JSON; the browser reads raster PMTiles directly from object storage. A separate [Node.js service](app/assets/server.mjs) serves the boundary GeoJSONs and supports HTTP Range requests for PMTiles locally, so the browser can read just the parts it needs.

## Frontend

The [web implementation](https://github.com/Daniel-Alemu-G/SIS/tree/feat/frontend-ui/web) uses React, TypeScript, Vite and MapLibre GL JS. `/explorer` and `/viability` share one map and preserve the selected location when switching modes; the root URL redirects to `/viability` (the crop viability mapper). Coordinates, camera position and the active layer or crop are shareable in the URL. Legends come from the API’s layer catalogue. The map draws separate region and woreda overlays and can load PMTiles roads on demand. Its default OpenFreeMap Positron basemap is optional; the project layers and reports can work without it.

## How to Run the Project Locally

Run the Python commands from the repository root. Use Python 3.12 with system GDAL/GEOS libraries and matching GDAL Python bindings. The [backend requirements](requirements/backend.txt) include the pipeline dependencies; install them in a local virtual environment, not the system interpreter.

```sh
python3.12 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements/backend.txt
```

### Building the rasters

The source datasets and generated map assets are not bundled in Git. Obtain the prepared inputs listed in the [input inventory](data/inventory_report.md) and place them under `data/inputs/`. If you already have the accepted v2 COG, matching manifest, woreda lookup CSV and original 90 m terrain rasters, skip the raster build and point the app at those files.

To build from the prepared inputs in a fresh build workspace, run the v1 steps in order:

```sh
.venv/bin/python pipeline/phase1_build/build_admin_grid.py
.venv/bin/python pipeline/phase1_build/normalize_ethiosis.py
.venv/bin/python pipeline/phase1_build/build_slope_mean_deg.py
.venv/bin/python pipeline/phase1_build/stage_soil_elevation.py
.venv/bin/python pipeline/phase1_build/stage_landcover_climate.py
.venv/bin/python pipeline/phase1_build/stage_phosphorus.py
.venv/bin/python pipeline/phase1_build/build_storage_prototype.py
.venv/bin/python pipeline/phase1_build/build_stack_v1.py
```

Then build the v2 candidate with `.venv/bin/python pipeline/phase2_build/build_scores.py --crop-requirements data/crops/crop_requirments.csv`. Django requires an **accepted** v2 rather than a candidate. Follow the [promotion guide](pipeline/phase2_promote/README.md) to validate and publish it after approval of the exact candidate hashes. Keep `data/inputs/` read-only; the build stages work in `data/interim/` and writes finished outputs to `data/processed/`.

### Building the database

PostGIS is optional for raster layers and coordinate reports, but required for name search, road and sample lookups, and woreda statistics. Create a local PostgreSQL database with `postgis` and `pg_trgm` available. Load a private environment file based on [`.env.example`](.env.example) before running the commands below. Set `DATABASE_URL` to a loader role, then switch to a read-only role for serving; see the [backend guide](app/README.md) for grants and audit details.

```sh
export DATABASE_URL='postgresql://YOUR_LOADER_ROLE@localhost/soil_phase3'
.venv/bin/python -m app.manage migrate --noinput
.venv/bin/python -m app.manage load_woredas
.venv/bin/python -m app.manage load_places
.venv/bin/python -m app.manage load_samples
.venv/bin/python -m app.manage load_roads
.venv/bin/python -m app.manage build_woreda_stats
```

With the database loaded, install Tippecanoe and `tile-join` with PMTiles v3 support, then run `.venv/bin/python -m app.manage build_display_assets` to create boundaries and roads in `data/processed/display/v2/`. Raster map tiles are a separate offline build: install `go-pmtiles` and run `.venv/bin/python -m app.manage build_raster_tiles` to render one PNG PMTiles archive per available layer.

### Running the backend and the frontend

Copy [`.env.example`](.env.example) to a private `.env` and adjust the paths. In stack-only mode, leave `DATABASE_URL` unset. To show locally built boundaries, roads and raster tiles, also set `ASSET_BASE_URL=/assets` and `RASTER_TILES_MANIFEST_PATH=data/serving/raster_tiles_manifest.json` in the Django environment so the UI can use Vite’s asset proxy. Build the raster archives offline with `.venv/bin/python -m app.manage build_raster_tiles --output-dir data/processed/display` after installing the `go-pmtiles` release binary (`PMTILES_PATH` if not on `PATH`) so the Node asset host serves them; for production, use the default `data/processed/tiles` output and upload the archives and manifest to object storage.

```sh
set -a
. ./.env
set +a
export DJANGO_SECRET_KEY="$(openssl rand -hex 32)"
.venv/bin/python -m app.manage check_backend
.venv/bin/python -m app.manage runserver 127.0.0.1:8000 --noreload
```

For the display assets, start the Node service in a separate terminal at the repository root:

```sh
ASSET_DIR=data/processed/display/v2 ASSET_VERSION=2 node app/assets/server.mjs
```

The frontend source is on `feat/frontend-ui`. Use Node.js 22.12+ or 24 LTS. If your checkout does not include the frontend, use a separate worktree; otherwise run the npm commands in `web/`:

```sh
git fetch origin
git worktree add --detach ../sis-frontend origin/feat/frontend-ui
cd ../sis-frontend/web
npm ci
npm run dev
```

Open <http://127.0.0.1:5173/viability> (the root path redirects there). Vite proxies `/api/` to Django on port 8000 and versioned `/assets/` requests, including raster PMTiles, to the Node service on port 8081. See the [frontend guide](https://github.com/Daniel-Alemu-G/SIS/blob/feat/frontend-ui/web/README.md) for proxy overrides, production builds and tests.

## Limitations
