import { describe, expect, it } from 'vitest';
import type { Bounds } from '../api/client';
import { readCoordinates, readRoute, routeUrl, withinBounds } from './navigation';

const bounds: Bounds = [33, 4, 47, 14];

describe('coordinate search', () => {
  it.each(['39.01, 8.74', '8.74, 39.01', '39.01 8.74', '8.74N 39.01E', '39.01°E, 8.74°N'])(
    'reads either order and directions: %s', value => {
      expect(readCoordinates(value, bounds)).toEqual({ point: { lon: 39.01, lat: 8.74 } });
    },
  );
  it('distinguishes invalid locations from a place-name query', () => {
    expect(readCoordinates("Ada'a", bounds)).toBeNull();
    expect(readCoordinates('0, 0', bounds)).toEqual({ point: undefined });
    expect(readCoordinates('8S 39E', bounds)).toEqual({ point: undefined });
    expect(readCoordinates('8N 39N', bounds)).toEqual({ point: undefined });
  });
  it('uses the cell and grid edge semantics served by the API', () => {
    expect(withinBounds({ lon: 33, lat: 14 }, bounds)).toBe(true);
    expect(withinBounds({ lon: 47, lat: 10 }, bounds)).toBe(false);
    expect(withinBounds({ lon: 35, lat: 4 }, bounds)).toBe(false);
  });
});

describe('map links', () => {
  it('restores a shared plot and a distinct map centre', () => {
    const route = readRoute('/viability', '?crop=teff&lon=39.01&lat=8.74&z=9.5&cx=38.65&cy=9.12');
    expect(route).toEqual({ mode: 'viability', plot: { lon: 39.01, lat: 8.74 }, crop: 'teff', layer: undefined,
      camera: { center: { lon: 38.65, lat: 9.12 }, zoom: 9.5 } });
    expect(readRoute('/viability', routeUrl(route).split('?')[1])).toEqual(route);
  });
  it('does not turn empty, infinite or incomplete coordinates into a plot', () => {
    expect(readRoute('/explorer', 'lon=&lat=9').plot).toBeUndefined();
    expect(readRoute('/explorer', 'lon=39&lat=Infinity').plot).toBeUndefined();
    expect(readRoute('/explorer', 'lon=39').plot).toBeUndefined();
  });
});
