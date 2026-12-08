import { expect, it } from 'vitest';
import type { LocatedReport } from '../api/client';
import { PointCache } from './pointCache';
import type { Variant } from './pointCache';

it('caches by cell, version, mode and crop, without reusing exact click values at a new location', () => {
  const cache = new PointCache();
  const plot = { lon: 39, lat: 9 };
  const variant: Variant = { version: 2, mode: 'viability', crop: 'teff' };
  const report: LocatedReport = {
    stack_version: 2, query: { ...plot, mode: variant.mode, crop: variant.crop },
    cell: { id: 'r1c2', row: 1, col: 2, center: plot, bbox: [38.9, 8.9, 39.1, 9.1], resolution: 'nominal 1 km' },
    soil: { overall_score: 0.75, nearest_sample: { distance_km: 0.8 } },
    terrain: { slope: { value_deg: 2.7, native_value: 4.7, cell_mean_1km_deg: 5.2 } },
    location: { method: 'point_in_polygon' }, access: { nearest_road: { distance_km: 0.5 } },
  };
  cache.set(plot, variant, report);
  expect(cache.get(plot, variant).exact).toBe(report);
  const next = { lon: 39.02, lat: 9 };
  const preview = cache.get(next, variant);
  expect(preview.exact).toBeUndefined();
  expect(preview.cell?.query).toMatchObject(next);
  expect(preview.cell?.soil?.overall_score).toBe(0.75);
  expect(preview.cell?.soil?.nearest_sample).toBeUndefined();
  expect(preview.cell?.access).toBeUndefined();
  expect(preview.cell?.location).toBeUndefined();
  expect(preview.cell?.terrain?.slope?.value_deg).toBeUndefined();
  expect(preview.cell?.terrain?.slope?.cell_mean_1km_deg).toBe(5.2);
  expect(cache.get(plot, { ...variant, version: 3 })).toEqual({});
  expect(cache.get(plot, { ...variant, mode: 'soil' })).toEqual({});
  expect(cache.get(plot, { ...variant, crop: 'wheat' })).toEqual({});
  expect(cache.get({ lon: 39.1, lat: 9 }, variant)).toEqual({});
});
