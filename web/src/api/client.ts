import type { components, paths } from './schema';

type Schema = components['schemas'];
export type Meta = Schema['Meta'];
export type Catalogue = Schema['LayerCatalogue'];
export type Crops = Schema['CropCatalogue'];
export type Crop = Schema['Crop'];
export type Layer = Schema['LayerDescriptor'];
export type Ramp = NonNullable<Catalogue['ramps'][string]>['stops'];
export type Season = Schema['Season'];
export type Mode = NonNullable<Schema['PointQuery']['mode']>;
export type Point = Pick<Schema['PointQuery'], 'lon' | 'lat'>;
export type PointReport = Schema['PointReport'];
export type LocatedReport = PointReport & { cell: Schema['Cell'] };
export type SearchResult = Schema['SearchResult'];
export type Factor = Schema['Factor'];
export type Nutrient = Schema['Nutrient'];
export type Road = NonNullable<Schema['RoadAccess']>;
export type Bounds = [number, number, number, number];
export type DisplayData = { meta: Meta; layers: Catalogue; crops: Crops };

type JsonResult<P extends keyof paths> = paths[P] extends {
  get: { responses: { 200: { content: { 'application/json': infer R } } } };
} ? R : never;

export const isNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

export function isBounds(value: number[] | undefined | null): value is Bounds {
  return Boolean(value && value.length === 4 && value.every(isNumber) && value[0] < value[2] && value[1] < value[3]);
}

export function apiUrl(path: string) {
  return `${(import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')}${path}`;
}

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly code?: string) {
    super(`API error: ${status}${code ? ` (${code})` : ''}`);
  }
}

async function read<P extends keyof paths>(path: P, signal: AbortSignal, query?: URLSearchParams): Promise<JsonResult<P>> {
  const response = await fetch(apiUrl(`${path}${query ? `?${query}` : ''}`), { signal, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    const error: Schema['Error'] | null = await response.json().catch(() => null);
    throw new ApiError(response.status, error?.error?.code);
  }
  return response.json();
}

export async function getDisplayData(signal: AbortSignal): Promise<DisplayData> {
  const [meta, layers, crops] = await Promise.all([
    read('/api/meta/', signal), read('/api/layers/', signal), read('/api/crops/', signal),
  ]);
  const classes = meta.scoring.score_classes;
  if (!isBounds(meta.bounds) || meta.stack_version !== layers.stack_version || meta.stack_version !== crops.stack_version ||
      classes?.length !== 4 || !classes.every(isNumber) || !layers.ramps.score?.stops.length ||
      !crops.crops.some(crop => crop.id === crops.default)) {
    throw new Error('The API metadata and catalogues are incomplete or from different stack versions.');
  }
  return { meta, layers, crops };
}

export async function getPoint(point: Point, mode: Mode, crop: string | undefined, version: number, signal: AbortSignal): Promise<LocatedReport> {
  const params = new URLSearchParams({ lon: String(point.lon), lat: String(point.lat), mode });
  if (crop) params.set('crop', crop);
  const report = await read('/api/point/', signal, params);
  const cell = report.cell;
  if (report.stack_version !== version || !cell?.id || !isBounds(cell.bbox)) {
    throw new Error('The point report does not match the current stack.');
  }
  return { ...report, cell };
}

export function searchPlaces(query: string, signal: AbortSignal) {
  return read('/api/search/', signal, new URLSearchParams({ q: query, limit: '8' }));
}
