import { isNumber } from '../api/client';
import type { Bounds, Mode, Point } from '../api/client';

export const SOIL_LAYER = 'soil_score_overall';
export const MIN_ZOOM = 5;
export const MAX_ZOOM = 12;
export type Camera = { center?: Point; zoom?: number };
export type Route = { mode: Mode; plot?: Point; layer?: string; crop?: string; camera: Camera };

export function withinBounds(point: Point, [west, south, east, north]: Bounds) {
  // The API reports half-open pixel footprints. Use their published bounds, not a second grid.
  return point.lon >= west && point.lon < east && point.lat > south && point.lat <= north;
}

export function samePoint(first?: Point, second?: Point) {
  return first?.lon === second?.lon && first?.lat === second?.lat;
}

export function pointKey(point: Point) {
  return `${point.lon},${point.lat}`;
}

function readNumber(params: URLSearchParams, key: string) {
  const raw = params.get(key);
  if (!raw?.trim()) return undefined;
  const number = Number(raw);
  return isNumber(number) ? number : undefined;
}

function readPoint(params: URLSearchParams, lonKey: string, latKey: string): Point | undefined {
  const lon = readNumber(params, lonKey);
  const lat = readNumber(params, latKey);
  return lon === undefined || lat === undefined ? undefined : { lon, lat };
}

export function readRoute(path: string, search: string): Route {
  const params = new URLSearchParams(search);
  const mode = /^\/viability\/?$/i.test(path) ? 'viability' : 'soil';
  const zoom = readNumber(params, 'z');
  return {
    mode,
    plot: readPoint(params, 'lon', 'lat'),
    layer: mode === 'soil' ? params.get('layer') || undefined : undefined,
    crop: mode === 'viability' ? params.get('crop') || undefined : undefined,
    camera: {
      center: readPoint(params, 'cx', 'cy'),
      zoom: zoom === undefined ? undefined : Math.max(0, Math.min(zoom, MAX_ZOOM)),
    },
  };
}

export function routeUrl({ mode, plot, layer, crop, camera }: Route) {
  const params = new URLSearchParams();
  if (plot) {
    params.set('lon', String(plot.lon));
    params.set('lat', String(plot.lat));
  }
  if (mode === 'soil' && layer) params.set('layer', layer);
  if (mode === 'viability' && crop) params.set('crop', crop);
  if (camera.zoom !== undefined) params.set('z', String(Number(camera.zoom.toFixed(4))));
  if (camera.center) {
    params.set('cx', String(Number(camera.center.lon.toFixed(6))));
    params.set('cy', String(Number(camera.center.lat.toFixed(6))));
  }
  return `/${mode === 'soil' ? 'explorer' : 'viability'}${params.size ? `?${params}` : ''}`;
}

export function paddedBounds([west, south, east, north]: Bounds): Bounds {
  const x = (east - west) * 0.12;
  const y = (north - south) * 0.12;
  return [west - x, south - y, east + x, north + y];
}

const decimal = String.raw`[+-]?(?:\d+(?:\.\d*)?|\.\d+)`;
const pair = new RegExp(String.raw`^\s*(${decimal})\s*°?\s*([nsew])?(?:\s*,\s*|\s+)(${decimal})\s*°?\s*([nsew])?\s*$`, 'i');

export function readCoordinates(text: string, bounds?: Bounds): { point?: Point } | null {
  const match = pair.exec(text);
  if (!match) return null;
  const [, rawFirst, firstSuffix, rawSecond, secondSuffix] = match;
  function coordinate(raw: string, suffix?: string) {
    const axis = suffix && ('ns'.includes(suffix.toLowerCase()) ? 'lat' : 'lon');
    const signed = Number(raw);
    return { axis, value: suffix && 'sw'.includes(suffix.toLowerCase()) ? -Math.abs(signed) : signed };
  }
  const first = coordinate(rawFirst, firstSuffix);
  const second = coordinate(rawSecond, secondSuffix);
  const candidates: Point[] = [];
  if (first.axis !== 'lat' && second.axis !== 'lon') candidates.push({ lon: first.value, lat: second.value });
  if (first.axis !== 'lon' && second.axis !== 'lat') candidates.push({ lon: second.value, lat: first.value });
  return { point: bounds && candidates.find(candidate => withinBounds(candidate, bounds)) };
}
