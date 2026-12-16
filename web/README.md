# Soil Information System — web UI

React and TypeScript (Vite). Both screens use one MapLibre map and read the existing Django API, raster tiles, and Node display assets. No frontend credentials or changes to scoring/data are needed.

## Run locally

1. Start Django as described in [`app/README.md`](../app/README.md). Configure the **loaded** PostGIS database for place search and road/centre reports. Set `ASSET_BASE_URL=/assets` before starting Django so it advertises the overlay URLs on the frontend origin.
2. Start the display asset service from the repository root:

   ```sh
   ASSET_DIR=data/processed/display/v2 ASSET_VERSION=2 node app/assets/server.mjs
   ```

3. In `web/`, use Node 22.12+ or Node 24 LTS:

   ```sh
   npm ci
   npm run dev
   ```

   Open <http://127.0.0.1:5173/viability> (the root path redirects there). A real Ada’a test plot is `lon=38.995833&lat=8.620833`. Append `&z=8` to centre and zoom the map on that plot.

The default development proxy sends `/api/` to `127.0.0.1:8000` and versioned `/assets/v…/` to `127.0.0.1:8081`. Override these with `API_UPSTREAM` and `ASSET_UPSTREAM` in `web/.env.local` as needed. Raster PMTiles URLs are absolute URLs returned by `/api/layers/`; local builds point them at the asset host. Stack-only mode still supports coordinate search, scores and rasters. Name search requires PostGIS; the roads toggle requires the archive advertised in `/api/meta/`.

## Build and serve

Run `npm run build` in `web/` and serve `dist/` as static files. Route `/explorer` and `/viability` to `index.html` on hard refresh; the root path redirects to `/viability`. Proxy `/api/` to Django and versioned `/assets/` (everything lives under `/assets/v…/frontend/`) to the asset host. Preserve Range requests on the PMTiles routes. For separate origins, set `VITE_API_BASE_URL` at build time and advertise absolute asset URLs; then allow the frontend origin in Django and the object store CORS settings.

The basemap defaults to [OpenFreeMap Positron](https://openfreemap.org/quick_start/) with a reduced set of labels and the basemap's own roads hidden. It is a hosted service, not a downloaded project asset, and has [no uptime guarantee](https://openfreemap.org/tos/). Set `VITE_BASEMAP_STYLE_URL` to another attributed MapLibre style, or set it to an empty string to use a plain background. The advisory layers and the point report still work without this provider.

The browser stores the selected coordinates (`lon`, `lat`) separately from the optional camera centre (`cx`, `cy`). Plot selections create history entries; camera movements replace the current entry. The report cache stores per-cell data for the session and refreshes exact terrain and PostGIS values for distinct clicks in a cell. The best-crop link opens that crop's mapper at country scale, not a separate regional analysis. Fertilizer, markets, and saved plots are intentionally absent in v1.

## Checks

```sh
npm run api:types       # regenerate src/api/schema.d.ts from ../openapi.yaml
npm test               # URL state, coordinate parsing, score/range formatting, cache
npx playwright install chromium
npm run test:e2e        # browser acceptance tests with deterministic API responses
```

For a Chromium already installed as Google Chrome, set `PLAYWRIGHT_CHANNEL=chrome`. To add the live-stack test, start Django and the asset server as above and set `SOIL_LIVE=1` when running the browser suite.
