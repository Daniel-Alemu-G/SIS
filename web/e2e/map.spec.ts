import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

const crops = [
  { id: 'teff', index: 1, display_name: 'Teff', scientific_name: 'Eragrostis tef', seasons: ['kiremt'], layer_id: 'viability_teff' },
  { id: 'wheat', index: 2, display_name: 'Wheat', scientific_name: 'Triticum aestivum', seasons: ['belg', 'kiremt'], layer_id: 'viability_wheat' },
  { id: 'chickpea', index: 6, display_name: 'Chickpea', scientific_name: 'Cicer arietinum', seasons: ['kiremt'], layer_id: 'viability_chickpea' },
];
const cropLegend = { labels: ['WORST (0)', 'MODERATE (50)', 'BEST (100)'], ticks: [0, 25, 50, 75, 100] };
const layers = [
  { id: 'soil_score_overall', category: 'overall', label: 'Overall soil quality' },
  { id: 'sg_n', category: 'nutrient', label: 'Nitrogen', unit: 'mg/kg', display: { unit: '%', scale: 0.0001 } },
  { id: 'es_zn', category: 'nutrient', label: 'Zinc', unit: 'mg/kg' },
  { id: 'es_si', category: 'nutrient', label: 'Silicon', unit: 'TBD' },
  { id: 'drought_risk', category: 'drought', label: 'Drought risk' },
  ...['belg', 'kiremt', 'bega'].map(season => ({ id: `rainfall_${season}`, band: `${season}_mean_mm`, category: 'rainfall', label: `Rainfall ${season}`, season, unit: 'mm' })),
  ...crops.map(crop => ({ id: crop.layer_id, category: 'viability', label: `${crop.display_name} viability`, legend: cropLegend })),
].map(row => ({ available: true, min: 0, max: 1, ramp: 'score', band: row.id, ...row }));
const meta = {
  stack_version: 2, bounds: [33, 4, 47, 14],
  display_assets: { regions: '/assets/v2/frontend/regions.geojson', woredas: '/assets/v2/frontend/woredas.geojson' },
  scoring: { score_classes: [25, 50, 70, 85], best_crop_min_score: 0.25 },
  attribution: ['SoilGrids', 'OpenStreetMap contributors'],
  sources: [{ id: 'soilgrids', name: 'SoilGrids', licence: 'TBD', date: 'TBD' }],
  disclaimer: 'Advisory estimates from public data; not a substitute for local agronomic advice.',
};
const searchLabel = 'Search for a woreda, administrative centre or coordinates';
const search = (page: Page) => page.getByRole('combobox', { name: searchLabel });
const report = (page: Page) => page.locator('.report-scroll');
const sample = { lon: 39, lat: 9 };

function point(url: URL) {
  const lon = Number(url.searchParams.get('lon'));
  const lat = Number(url.searchParams.get('lat'));
  const mode = url.searchParams.get('mode');
  const crop = url.searchParams.get('crop') ?? 'teff';
  const built = lon === 40;
  const basic = lon === 41;
  const partial = lon === 45;
  const steep = lon === 43;
  const border = 0.004;
  const factor = {
    id: 'rain', name: 'Seasonal rainfall', group: 'climate', value: 120, unit: 'mm', ideal_min: 200, ideal_max: 650,
    a: 50, b: 200, c: 650, d: 800, score: 0.45, status: 'low', limiting: !steep, value_source: 'CHIRPS', resolution: 'nominal 1 km cell',
  };
  const slope = { id: 'slope', name: 'Slope', group: 'terrain', value: steep ? 20 : 9, unit: '°',
    ideal_min: null, ideal_max: 4, a: 4, b: 18, score: steep ? 0 : 0.64, limiting: steep, status: 'high' };
  const tier = basic ? 'basic' : partial ? 'partial' : 'detailed';
  const tier_label = basic ? 'Basic estimate (SoilGrids only, micronutrients not checked)' :
    partial ? 'Partly detailed' : 'Detailed (backed by nearby measured samples)';
  const best = built ? { status: 'no_data' } : basic || steep ? { status: 'none_reach_minimum' }
    : { status: 'ok', crop: 'teff', display_name: 'Teff', score: 0.72, multiple_suited: false };
  return {
    stack_version: 2, query: { lon, lat, mode, crop }, cell: { id: `cell-${lon}-${lat}`, row: 1, col: 1, center: { lon, lat },
      bbox: [lon - border, lat - border, lon + border, lat + border], resolution: 'nominal 1 km' },
    location: { woreda: { name: "Ada'a", pcode: 'ET1' }, region: { name: 'Oromia' } },
    landcover: { label: built ? 'Built-up' : 'Cropland' },
    rainfall: { belg: { mean_mm: 213 }, kiremt: { mean_mm: 638 }, bega: { mean_mm: 92 }, drought_risk: 0.52, main_season: 'kiremt', source: 'CHIRPS' },
    soil: {
      overall_score: 0.72, drought_penalty: 0.04, quality: { tier, tier_label, limiting_factors: [{ text: 'acidic pH' }],
        factors: [{ id: 'zinc', band: 'es_zn', name: 'Zinc', value: basic ? null : 1.2, unit: 'mg/kg', source: 'EthioSIS (IDW)', tier: 'detailed' }] },
      nutrients: [{ id: 'nitrogen', band: 'sg_n', name: 'Nitrogen (total)', value: 1200, unit: 'mg/kg', display_value: 0.12, display_unit: '%',
        display_a: 0.05, display_ideal_min: 0.25, status: 'low', source: 'SoilGrids' },
      { id: 'potassium', band: 'es_k', name: 'Potassium', display_value: null, display_unit: 'mg/kg' }],
    },
    viability: {
      status: built ? 'excluded_land_cover' : 'ok', all: [{ crop: 'teff', display_name: 'Teff', score: built ? null : basic || steep ? 0 : 0.72 }], best,
      selected: mode === 'viability' && !built ? {
        crop, score: steep ? 0 : crop === 'teff' ? 0.24 : 0.52, gate: crop === 'teff' ? 0.3 : 0.65, modifier: 0.8,
        tier, tier_label, slope_hard_zero: steep,
        limiting: steep ? { id: slope.id, name: slope.name, kind: 'slope_hard_zero' } : { id: factor.id, name: factor.name, kind: 'gate', text: 'too little rainfall' },
        factors: steep ? [slope, factor] : [factor, { ...factor, id: 'ph', name: 'pH', score: 0.08, limiting: false, group: 'soil_chemistry' }, slope],
      } : undefined,
    },
    access: { nearest_road: { class: 'track', class_label: 'track', distance_km: 1.8, name: null, surface: null,
      derived_context: 'Nearest administrative capital: Bishoftu', context_provenance: 'derived_nearest_administrative_capital' },
    nearest_main_road: { class_label: 'main road', distance_km: 6.1, name: 'Debre Zeit Road', source_names: { name: 'Debre Zeit Road' } },
    nearest_town: { name: 'Bishoftu', type: 'administrative_centre', admin_level: 2, source: 'administrative_capitals', distance_km: 9.8,
      coverage: 'Approved administrative capitals only; not a complete town or market catalogue.' } },
    unavailable: [{ section: 'fertilizer' }, { section: 'markets' }],
  };
}

async function markTutorialsSeen(page: Page) {
  await page.addInitScript(() => {
    for (const mode of ['soil', 'viability']) localStorage.setItem(`crop-viability-tutorial-v3:${mode}`, 'done');
    localStorage.setItem('crop-viability-tutorial-v3:intro', 'done');
  });
}

async function fixture(page: Page, options: { failOnce?: boolean; slow?: Promise<void>; firstVisit?: boolean } = {}) {
  const calls: URL[] = [];
  if (!options.firstVisit) await markTutorialsSeen(page);
  await page.route('https://tiles.openfreemap.org/**', route => route.abort());
  await page.route('**/assets/v2/frontend/*.geojson', route => route.fulfill({ json: { type: 'FeatureCollection', features: [] } }));
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    switch (url.pathname) {
      case '/api/meta/': await route.fulfill({ json: meta }); break;
      case '/api/crops/': await route.fulfill({ json: { stack_version: 2, default: 'teff', crops } }); break;
      case '/api/layers/': await route.fulfill({ json: { stack_version: 2, maxzoom: 10, raster_tiles: null,
        layers, ramps: { score: { stops: [[0, '#ba3b21'], [0.5, '#e9b207'], [1, '#20603c']] } } } }); break;
      case '/api/search/': {
        const q = url.searchParams.get('q')?.toLowerCase();
        const rows = q?.startsWith('ad') ? [{ type: 'woreda', name: "Ada'a", pcode: 'ET1', bbox: [38.7, 8.7, 39.1, 9.1], parents: ['East Shewa', 'Oromia'] }]
          : q?.startsWith('bi') ? [{ type: 'administrative_centre', name: 'Bishoftu', source_id: '1', lon: 40, lat: 9, parents: ['Oromia'] }] : [];
        await route.fulfill({ json: rows }); break;
      }
      case '/api/point/': {
        calls.push(url);
        const lon = Number(url.searchParams.get('lon'));
        if (Math.abs(lon - 42) < 0.02) await route.fulfill({ status: 404, json: { error: { code: 'outside_ethiopia' } } });
        else if (options.failOnce) {
          options.failOnce = false;
          await route.fulfill({ status: 503, json: { error: { code: 'unavailable' } } });
        } else {
          if (lon === 44 && options.slow) await options.slow;
          await route.fulfill({ json: point(url) }).catch(error => { if (lon !== 44) throw error; });
        }
        break;
      }
      default: await route.fallback();
    }
  });
  return calls;
}

async function enter(page: Page, text: string) {
  await search(page).fill(text);
  await search(page).press('Enter');
}

async function expectSpotlight(page: Page, key: string, arrow?: 'left' | 'right' | 'top' | 'bottom') {
  const highlight = page.locator('.tour-spotlight');
  await expect(highlight).toBeVisible();
  if (arrow) await expect(page.locator('.tour-card')).toHaveAttribute('data-arrow', arrow);
  const spot = await highlight.boundingBox();
  const target = await page.locator(`[data-tour-target="${key}"]`).boundingBox();
  if (!spot || !target) throw new Error('Expected a spotlight over the tutorial target');
  expect(spot.x).toBeLessThanOrEqual(target.x + 1);
  expect(spot.y).toBeLessThanOrEqual(target.y + 1);
  expect(spot.x + spot.width).toBeGreaterThanOrEqual(target.x + target.width - 1);
  expect(spot.y + spot.height).toBeGreaterThanOrEqual(target.y + target.height - 1);
}

test('first visits teach the map layers, Plot explorer factors and the viability switch', async ({ page }) => {
  await fixture(page, { firstVisit: true });
  await page.goto('/explorer');
  const explorer = page.getByRole('dialog', { name: 'Plot explorer tutorial' });
  await expect(report(page).getByText(/Select a plot to see/)).toBeVisible();
  await expect(explorer.getByText('Step 1 of 4')).toBeVisible();
  await expect(explorer.getByText('Click anywhere on the map to see values')).toBeVisible();
  await enter(page, '39, 9');
  await expect(explorer.getByText('Step 2 of 4')).toBeVisible();
  await expect(explorer.getByText(/Overall Soil quality, Rainfall, Drought/)).toBeVisible();
  await expect(explorer.getByRole('button', { name: 'Next' })).toBeFocused();
  await expectSpotlight(page, 'explorerLayers');
  await page.keyboard.press('Enter');
  await expect(explorer.getByText('Step 3 of 4')).toBeVisible();
  await expect(explorer.getByText(/Select Show all factors/)).toBeVisible();
  await expectSpotlight(page, 'moreFactors', 'right');
  await page.keyboard.press('Enter');
  await expect(explorer.getByText('Step 4 of 4')).toBeVisible();
  await expect(explorer.getByText(/coefficient of variation.*main rainy season.*15 years/)).toBeVisible();
  await expectSpotlight(page, 'climate', 'right');
  await explorer.getByRole('button', { name: 'Finish' }).click();
  await expect(explorer).toBeHidden();
  await report(page).getByText('Show all factors', { exact: true }).click();
  await expect(report(page).locator('.more-factors')).toHaveAttribute('open', '');

  await page.reload();
  await expect(report(page).getByText('Good · 72 / 100')).toBeVisible();
  await expect(explorer).toHaveCount(0);
  await page.getByRole('link', { name: 'Crop viability mapper' }).click();
  const viability = page.getByRole('dialog', { name: 'Crop viability mapper tutorial' });
  await expect(viability.getByText('Step 1 of 2')).toBeVisible();
  await expect(viability.getByText(/Scroll down the Score panel.*Terrain/)).toBeVisible();
  await expectSpotlight(page, 'terrain', 'right');
  await viability.getByRole('button', { name: 'Next' }).click();
  await expect(viability.getByText('Step 2 of 2')).toBeVisible();
  await expect(viability.getByText(/Select Plot explorer/)).toBeVisible();
  await expectSpotlight(page, 'explorerSwitch');
  await viability.getByRole('button', { name: 'Finish' }).click();
  await expect(viability).toBeHidden();
  await report(page).getByText('Terrain', { exact: true }).click();
  await expect(report(page).locator('details[open]').filter({ has: page.locator('[data-tour-target="terrain"]') })).toBeVisible();
});

test('waits for the chickpea warning on mobile and remembers skipping the tutorial', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  await fixture(page, { firstVisit: true });
  await page.goto('/viability?crop=chickpea&lon=39&lat=9&z=8');
  const viability = page.getByRole('dialog', { name: 'Crop viability mapper tutorial' });
  const warning = page.getByRole('dialog', { name: 'Chickpea: work in progress' });
  await expect(warning).toBeVisible();
  await expect(viability).toHaveCount(0);
  await warning.getByRole('button', { name: 'Got it' }).click();
  await expect(viability.getByText('Step 1 of 2')).toBeVisible();
  await expect(page.locator('.score-panel')).toHaveAttribute('data-expanded', 'true');
  await expectSpotlight(page, 'terrain', 'bottom');
  await page.keyboard.press('Escape');
  await expect(viability).toBeHidden();

  await page.goto('/viability?lon=39&lat=9&z=8');
  await expect(page.locator('.report-peek')).toContainText('Very low viability');
  await expect(viability).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Score', exact: true })).toHaveAttribute('aria-expanded', 'false');
});

test('keeps the map, camera and plot when switching modes; supports crop changes and history', async ({ page }) => {
  const requests = await fixture(page);
  await page.goto('/explorer?lon=39&lat=9&z=8&layer=sg_n');
  const mapCanvas = await page.locator('.maplibregl-canvas').elementHandle();
  await expect(report(page).getByText('Good · 72 / 100')).toBeVisible();
  await expect(report(page).getByText('0.12 %', { exact: true })).toHaveAttribute('title', 'SoilGrids');
  await expect(page.getByRole('radio', { name: 'Nitrogen' })).toHaveAttribute('aria-checked', 'true');
  await expect(report(page).getByText('Nearest administrative centre', { exact: true })).toBeVisible();
  await expect(report(page).getByText('(derived)', { exact: false })).toBeVisible();
  await expect(report(page).getByText('– No data', { exact: true })).toBeVisible();
  await expect(report(page).getByText(/fertilizer recommendation|nearest markets|all-weather/iu)).toHaveCount(0);
  await page.getByRole('button', { name: 'Zoom in' }).click();
  await page.waitForURL(url => url.searchParams.get('z') === '9');
  const view = new URL(page.url()).searchParams;
  await page.getByRole('link', { name: 'Crop viability mapper' }).click();
  expect(await mapCanvas?.evaluate(canvas => canvas === document.querySelector('.maplibregl-canvas'))).toBe(true);
  const nextView = new URL(page.url()).searchParams;
  for (const key of ['lon', 'lat', 'z', 'cx', 'cy']) expect(nextView.get(key)).toBe(view.get(key));
  await expect(report(page).getByText('Very low viability')).toBeVisible();
  await expect(report(page).getByText(/Hard limits 30 × fertility and terrain modifier 0.80 = 24/)).toBeVisible();
  await expect(report(page).getByText('Source of this value: CHIRPS · nominal 1 km cell')).toBeVisible();
  const groups = report(page).locator('details.factor-group');
  await expect(groups).toHaveCount(6);
  await expect(groups.first().locator('li').first()).toContainText('Seasonal rainfall');
  await expect(report(page).locator('details[open]')).toHaveCount(1);
  await report(page).getByText('Terrain', { exact: true }).click();
  await report(page).getByText('Soil Chemistry', { exact: true }).click();
  await expect(report(page).locator('details[open]')).toHaveCount(3);
  await page.getByLabel('Select a Crop').selectOption('wheat');
  await expect(page.getByRole('button', { name: 'Wheat: Triticum aestivum' })).toBeVisible();
  await expect(page.getByText(/Belg and Kiremt totals/)).toBeVisible();
  await expect(report(page).getByText('Moderate viability')).toBeVisible();
  await page.goBack();
  await expect(report(page).getByText('Very low viability')).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('radio', { name: 'Nitrogen' })).toHaveAttribute('aria-checked', 'true');
  await page.goForward();
  await expect(report(page).getByText('Very low viability')).toBeVisible();
  expect(requests.filter(url => url.searchParams.get('mode') === 'soil')).toHaveLength(1);
  expect(requests.filter(url => url.searchParams.get('crop') === 'teff')).toHaveLength(1);
});

test('keyboard search fits woredas, selects centres and accepts coordinate orders', async ({ page }) => {
  const requests = await fixture(page);
  await page.goto('/viability');
  await search(page).fill('Ada');
  await expect(page.getByRole('option', { name: /Ada'a Woreda/ })).toBeVisible();
  await search(page).press('ArrowDown');
  await search(page).press('Enter');
  await page.waitForURL(url => url.searchParams.has('cx'));
  expect(requests).toHaveLength(0);
  await search(page).fill('Bi');
  await expect(page.getByRole('option', { name: /Bishoftu Administrative centre/ })).toBeVisible();
  await search(page).press('Enter');
  await expect(report(page).getByText('Built-up', { exact: true })).toBeVisible();
  await expect(report(page).getByText('This land cover is not scored for crop viability.')).toBeVisible();
  await enter(page, '9, 39');
  await expect(report(page).getByText('Very low viability')).toBeVisible();
  await enter(page, '9N 41E');
  await expect(report(page).getByText(/^Basic estimate/)).toBeVisible();
  await enter(page, '0, 0');
  await expect(page.getByText('Outside Ethiopia', { exact: true })).toBeVisible();
  await enter(page, '42, 9');
  await expect(page.getByText('Outside Ethiopia', { exact: true })).toBeVisible();
  await expect(report(page).getByText(/^Basic estimate/)).toBeVisible();
  expect(new URL(page.url()).searchParams.get('lon')).toBe('41');
  await page.getByRole('button', { name: 'Open this plot in explorer' }).click();
  await expect(report(page).getByText('No crop reaches the minimum score here.')).toBeVisible();
  await expect(report(page).getByText(/viability across regions/)).toHaveCount(0);
});

test('a failed or superseded request does not block the map; retry uses the selected location', async ({ page }) => {
  let release!: () => void;
  const slow = new Promise<void>(resolve => { release = resolve; });
  await fixture(page, { failOnce: true, slow });
  await page.goto('/viability?lon=43&lat=9&z=8');
  await expect(report(page).getByText('The plot report could not be loaded.')).toBeVisible();
  await report(page).getByRole('button', { name: 'Retry' }).click();
  await expect(report(page).getByText('Zero because the slope is too steep.')).toBeVisible();
  await expect(report(page).getByText(/× fertility and terrain modifier/)).toHaveCount(0);
  const pending = page.waitForRequest(url => url.url().includes('/api/point/') && url.url().includes('lon=44'));
  await enter(page, '44, 9');
  await pending;
  await expect(report(page).getByText('Still loading the plot report…')).toBeVisible();
  await enter(page, '39, 9');
  await expect(report(page).getByText('Very low viability')).toBeVisible();
  release();
  expect(new URL(page.url()).searchParams.get('lon')).toBe(String(sample.lon));
});

test('has a usable map and expandable score peek at 375 px', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  await fixture(page);
  await page.goto('/explorer?lon=39&lat=9&z=8');
  await expect(page.locator('.maplibregl-canvas')).toBeVisible();
  await expect(page.locator('.report-peek')).toHaveText('72 Good · 72 / 100');
  await expect(report(page)).toBeHidden();
  await page.getByRole('button', { name: 'Selected plot' }).click();
  await expect(report(page).getByRole('heading', { name: 'Overall soil quality' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Selected plot' })).toHaveAttribute('aria-expanded', 'true');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
});

test('a map click fills the soil report from one response; unsupported layers and outside clicks are handled', async ({ page }) => {
  const requests = await fixture(page);
  await page.goto('/explorer?cx=39&cy=9&z=8');
  const canvas = page.locator('.maplibregl-canvas');
  await expect(canvas).toBeVisible();
  await expect(page.getByText('Click anywhere on the map to inspect a plot')).toBeVisible();
  await canvas.click();
  await expect(report(page).getByText('Good · 72 / 100')).toBeVisible();
  await expect(report(page).getByText('640 mm', { exact: true })).toBeVisible();
  await expect(report(page).getByRole('meter', { name: 'Drought risk' })).toHaveAttribute('aria-valuenow', '3');
  expect(requests).toHaveLength(1);
  await page.getByRole('radio', { name: 'Select Nutrient' }).press('Space');
  await expect(page.getByRole('button', { name: /Nitrogen/ })).toBeFocused();
  await expect(page.getByRole('button', { name: /Silicon/ })).toHaveCount(0);
  await page.getByRole('button', { name: /Nitrogen/ }).press('Escape');
  await expect(page.getByRole('radio', { name: 'Select Nutrient' })).toBeFocused();
  await page.getByRole('radio', { name: 'Rainfall', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Kiremt', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: 'Bega', exact: true }).click();
  await expect(page).toHaveURL(/layer=rainfall_bega/);
  await page.goto('/explorer?cx=42&cy=9&z=8&lon=39&lat=9');
  await expect(report(page).getByText('Good · 72 / 100')).toBeVisible();
  const rejected = page.waitForResponse(response => response.url().includes('/api/point/') && response.status() === 404);
  await canvas.click();
  await rejected;
  await expect(page.getByText('No data outside Ethiopia', { exact: true })).toBeVisible();
  await expect(report(page).getByText('Good · 72 / 100')).toBeVisible();
  expect(new URL(page.url()).searchParams.get('lon')).toBe('39');
});

test('a plot click reveals and highlights an additional nutrient and shows its source on the map', async ({ page }) => {
  const requests = await fixture(page);
  await page.setViewportSize({ width: 1280, height: 680 });
  await page.goto('/explorer?cx=39&cy=9&z=8&layer=es_zn');
  await expect(page).toHaveTitle('Crop Viability Information System');
  await expect(page.getByRole('heading', { name: 'Crop Viability Information System' })).toBeVisible();
  await expect(page.locator('.brand__map')).toHaveAttribute('src', '/ethiopia.svg');
  const canvas = page.locator('.maplibregl-canvas');
  await canvas.click();
  const box = page.getByRole('status', { name: 'Selected layer reading' });
  await expect(box).toContainText('Zinc');
  await expect(box).toContainText('1.2 mg/kg');
  await expect(box).toContainText('Source: EthioSIS (IDW)');
  const panel = report(page);
  await expect(panel.locator('.soil-score .score-quality')).toContainText('Detailed');
  await expect(panel.locator('.soil-score .score-quality')).toHaveCSS('border-top-width', '1px');
  await expect(panel.locator('.soil-score .quality-badge')).toHaveCount(0);
  const zinc = panel.locator('[data-layer-reading="es_zn"]');
  await expect(panel.locator('.more-factors')).toHaveAttribute('open', '');
  await expect(zinc).toHaveClass(/report-reading--highlight/);
  await expect(zinc).toBeInViewport();
  expect(await panel.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  await expect(zinc).not.toHaveClass(/report-reading--highlight/);
  await canvas.click();
  await expect(zinc).toHaveClass(/report-reading--highlight/);
  expect(requests).toHaveLength(1); // The exact same plot still reuses its report.
  await page.getByRole('radio', { name: 'Overall Soil quality' }).click();
  await expect(box).toBeHidden();
});

test('opens the mobile report sheet and highlights the selected rainfall season', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  await fixture(page);
  await page.goto('/explorer?cx=39&cy=9&z=8&layer=rainfall_bega');
  const button = page.getByRole('button', { name: 'Selected plot' });
  await expect(button).toHaveAttribute('aria-expanded', 'false');
  await page.locator('.maplibregl-canvas').click();
  await expect(button).toHaveAttribute('aria-expanded', 'true');
  const season = report(page).locator('[data-layer-reading="rainfall:bega"]');
  await expect(season).toHaveClass(/report-reading--highlight/);
  await expect(season).toContainText('90 mm');
  await expect(season).toBeInViewport();
  const box = page.getByRole('status', { name: 'Selected layer reading' });
  await expect(box).toContainText('90 mm');
  await expect(box).toContainText('Source: CHIRPS');
});

test('centres the crop panel and raises the score panel without moving the mobile drawers', async ({ page }) => {
  await fixture(page);
  await page.goto('/viability');
  const selector = page.getByLabel('Select a Crop');
  await expect(selector).toBeVisible();

  for (const height of [720, 925]) {
    await page.setViewportSize({ width: 1280, height });
    const map = await page.locator('.map-shell').boundingBox();
    const crop = await page.locator('.method-panel').boundingBox();
    const score = await page.locator('.score-panel').boundingBox();
    if (!map || !crop || !score) throw new Error('Expected all desktop panels to be visible');
    expect(crop.y + crop.height / 2).toBeCloseTo(map.y + map.height / 2, 0);
    expect(score.y - map.y).toBeCloseTo(map.height * 0.04, 0);
  }

  await page.setViewportSize({ width: 375, height: 820 });
  await expect(selector).toBeHidden();
  await expect(page.getByRole('button', { name: 'Crop and method' })).toBeInViewport();
  const score = await page.locator('.score-panel').boundingBox();
  if (!score) throw new Error('Expected the mobile score drawer to be visible');
  expect(score.y + score.height).toBeCloseTo(820, 0);
});

test('shows a dismissible warning every time chickpea becomes the selected crop', async ({ page }) => {
  await fixture(page);
  await page.goto('/viability?lon=39&lat=9&z=8');
  const select = page.getByLabel('Select a Crop');
  const warning = page.getByRole('dialog', { name: 'Chickpea: work in progress' });
  await expect(warning).toBeHidden();
  await select.selectOption('chickpea');
  await expect(warning).toBeVisible();
  await warning.getByRole('button', { name: 'Got it' }).click();
  await expect(warning).toBeHidden();
  await page.getByRole('button', { name: 'Zoom in' }).click();
  await expect(warning).toBeHidden();
  await select.selectOption('wheat');
  await select.selectOption('chickpea');
  await expect(warning).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(warning).toBeHidden();
  await page.goto('/viability?crop=chickpea');
  await expect(warning).toBeVisible();
});

test('score explanations work with mouse and keyboard and all viability tiers share the divider style', async ({ page }) => {
  await fixture(page);
  await page.goto('/explorer?lon=39&lat=9&z=8');
  const soilHelp = page.getByRole('button', { name: 'About the overall soil score' });
  const explanation = page.getByRole('region', { name: 'About the overall soil score' });
  const method = explanation.getByRole('link', { name: 'Methodology (coming soon)' });
  await expect(soilHelp).toHaveAttribute('aria-expanded', 'false');
  await soilHelp.hover();
  await expect(explanation).toContainText('Rainfall variability can lower the score.');
  await method.hover();
  await expect(explanation).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(explanation).toBeHidden();
  await soilHelp.press('Enter');
  await expect(method).toHaveAttribute('href', '/methodology');
  await expect(method).toHaveAttribute('aria-disabled', 'true');
  await page.keyboard.press('Tab');
  await expect(method).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/explorer\?/);
  await page.keyboard.press('Escape');
  await expect(soilHelp).toBeFocused();
  await expect(explanation).toBeHidden();

  await page.getByRole('link', { name: 'Crop viability mapper' }).click();
  const quality = report(page).locator('.viability-score > .score-quality');
  const qualityHelp = quality.getByRole('button', { name: 'About data quality' });
  await expect(quality).toHaveAttribute('data-tier', 'detailed');
  await expect(quality.getByRole('paragraph').first()).toHaveText('Detailed (backed by nearby measured samples)');
  await expect(quality).toHaveCSS('border-top-width', '1px');
  await expect(quality).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await qualityHelp.click();
  const qualityExplanation = quality.getByRole('region', { name: 'About data quality' });
  await expect(qualityExplanation).toContainText('Basic uses SoilGrids alone');
  await expect(qualityExplanation.getByRole('link', { name: 'Methodology (coming soon)' })).toHaveAttribute('href', '/methodology');
  await report(page).getByRole('heading', { name: 'Score', exact: true }).click();
  await expect(qualityExplanation).toBeHidden();

  await enter(page, '45, 9');
  await expect(quality).toHaveAttribute('data-tier', 'partial');
  await expect(quality.getByText('Partly detailed', { exact: true })).toBeVisible();
  await enter(page, '41, 9');
  await expect(quality).toHaveAttribute('data-tier', 'basic');
  await expect(quality.getByText(/^Basic estimate/)).toBeVisible();
});

test('live v2 stack, raster PMTiles, road byte ranges and layer switching', async ({ page }) => {
  test.skip(process.env.SOIL_LIVE !== '1', 'requires the running Django and asset services');
  test.setTimeout(60_000);
  await markTutorialsSeen(page);
  const tile = page.waitForResponse(response => /\/frontend\/.*\.pmtiles/.test(response.url()) && response.status() < 300);
  await page.goto('/explorer?lon=38.995833&lat=8.620833&z=8');
  await tile;
  await expect(report(page).getByText('Best crop for this plot')).toBeVisible();
  await expect(report(page).getByText('Nearest administrative centre', { exact: true })).toBeVisible();
  const roads = page.waitForResponse(response => response.url().includes('roads.pmtiles') && response.status() === 206);
  await page.getByRole('button', { name: 'Roads', exact: true }).click();
  await roads;
  await expect(page.getByRole('radio', { name: 'Overall Soil quality' })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('radio', { name: 'Select Nutrient' }).click();
  await page.getByRole('button', { name: /^Zinc/ }).click();
  await expect(page.getByRole('status', { name: 'Selected layer reading' })).toContainText('Source: EthioSIS estimate (IDW)');
  await page.getByRole('link', { name: 'Crop viability mapper' }).click();
  await expect(report(page).getByText('Key Site Constraints')).toBeVisible();
});
