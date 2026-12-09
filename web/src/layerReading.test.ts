import { expect, it } from 'vitest';
import type { Layer, LocatedReport } from './api/client';
import { selectedLayerReading } from './layerReading';

const report: LocatedReport = {
  stack_version: 2, query: { lon: 39, lat: 9, mode: 'soil' },
  cell: { id: 'r1c2', row: 1, col: 2, center: { lon: 39, lat: 9 }, bbox: [38.9, 8.9, 39.1, 9.1], resolution: 'nominal 1 km' },
  soil: {
    nutrients: [{ band: 'sg_n', value: 1200, display_value: 0.12, display_unit: '%', source: 'SoilGrids' },
      { band: 'es_k', value: 140, display_value: null, display_unit: 'mg/kg' }],
    quality: { factors: [{ band: 'es_zn', value: 1.2, unit: 'mg/kg', value_source: 'EthioSIS (IDW)', source: 'Threshold study' }] },
    properties: { sg_sand: { value: 0, unit: '%', source: 'SoilGrids', resolution: 'nominal 1 km' } },
  },
  rainfall: { kiremt: { mean_mm: 638 }, drought_risk: 0.52, source: 'CHIRPS' },
};

function layer(id: string, category: string, band = id): Layer {
  return { id, category, band, label: id, mode: 'soil', type: 'continuous', unit: null, available: true, resampling: 'bilinear' };
}

it('uses the report display unit and does not substitute raw stack values for missing readings', () => {
  expect(selectedLayerReading(report, layer('sg_n', 'nutrient'))).toMatchObject({ amount: '0.12 %', source: 'SoilGrids', resolution: 'nominal 1 km' });
  expect(selectedLayerReading(report, layer('es_k', 'nutrient'))).toMatchObject({ amount: '– No data' });
});

it('reads additional soil factors and raw soil properties with their value provenance', () => {
  expect(selectedLayerReading(report, layer('es_zn', 'nutrient'))).toMatchObject({ amount: '1.2 mg/kg', source: 'EthioSIS (IDW)' });
  expect(selectedLayerReading(report, layer('sg_sand', 'soil_property'))).toMatchObject({ amount: '0 %', source: 'SoilGrids' });
});

it('reports the selected season and distinguishes a derived drought result', () => {
  expect(selectedLayerReading(report, { ...layer('rainfall_kiremt', 'rainfall', 'kiremt_mean_mm'), season: 'kiremt' })).toMatchObject({
    key: 'rainfall:kiremt', amount: '640 mm', source: 'CHIRPS',
  });
  expect(selectedLayerReading(report, layer('drought_risk', 'drought'))).toMatchObject({ amount: 'Moderate · 3 of 5', source: 'Derived from CHIRPS' });
  expect(selectedLayerReading({ ...report, rainfall: undefined }, layer('drought_risk', 'drought'))).toMatchObject({ amount: '– No data' });
  expect(selectedLayerReading(report, layer('soil_score_overall', 'overall'))).toBeUndefined();
});
