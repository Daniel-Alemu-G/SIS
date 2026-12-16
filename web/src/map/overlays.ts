import type { FeatureCollection, Polygon } from 'geojson';
import type { GeoJSONSource, Map as GLMap, StyleSpecification } from 'maplibre-gl';
import { isBounds } from '../api/client';
import type { Bounds, Catalogue, Layer, LocatedReport, Meta } from '../api/client';

export const DEFAULT_BASEMAP = 'https://tiles.openfreemap.org/styles/positron';
export const basemapUrl: string = import.meta.env.VITE_BASEMAP_STYLE_URL ?? DEFAULT_BASEMAP;
export const OPENFREEMAP = basemapUrl === DEFAULT_BASEMAP;
export const accent = '#0f766e';
export const RASTER = 'advisory-tiles';
export const WOREDA_HIT = 'woreda-hover-area';
export const WOREDA_HIGHLIGHT = 'woreda-highlight';
const CELL = 'selected-cell';

export const emptyStyle: StyleSpecification = {
  version: 8, sources: {}, layers: [{ id: 'quiet-background', type: 'background', paint: { 'background-color': '#e9e3dd' } }],
};

export async function loadBasemap(url: string, signal: AbortSignal): Promise<StyleSpecification> {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error('Basemap style unavailable');
  const style = await response.json() as StyleSpecification;
  if (style.version !== 8 || !Array.isArray(style.layers) || !style.sources) throw new Error('Invalid basemap style');
  // Preserve the base-map attribution and place context, but keep its own roads
  // and dense labels out so the dedicated roads switch is unambiguous.
  if (OPENFREEMAP) {
    style.layers = style.layers.filter(layer => {
      if ('source-layer' in layer && layer['source-layer']?.startsWith('transportation')) return false;
      if (layer.type === 'raster' && layer.source === 'ne2_shaded') return false;
      return layer.type !== 'symbol' || (layer['source-layer'] === 'place' && /^label_(country|state|city|town)/.test(layer.id));
    }).map(layer => {
      if (layer.type !== 'symbol') return layer;
      return { ...layer, ...(layer.id === 'label_town' ? { minzoom: Math.max(9, layer.minzoom ?? 0) } : {}),
        paint: { ...layer.paint, 'text-opacity': 0.76 } };
    });
  }
  // A JSON object passed to MapLibre has no style document URL for relative resources.
  const absolute = (path: string) => new URL(path, response.url || new URL(url, location.href)).href
    .replace(/%7B/gi, '{').replace(/%7D/gi, '}');
  if (typeof style.sprite === 'string') style.sprite = absolute(style.sprite);
  else if (Array.isArray(style.sprite)) style.sprite = style.sprite.map(item => ({ ...item, url: absolute(item.url) }));
  if (style.glyphs) style.glyphs = absolute(style.glyphs);
  for (const source of Object.values(style.sources)) {
    if ('url' in source && source.url) source.url = absolute(source.url);
    if ('tiles' in source && source.tiles) source.tiles = source.tiles.map(absolute);
    if (source.type === 'geojson' && typeof source.data === 'string') source.data = absolute(source.data);
  }
  return style;
}

export function putBoundaries(map: GLMap, assets: Meta['display_assets']) {
  if (assets?.woredas) {
    map.addSource('woredas', { type: 'geojson', data: assets.woredas });
    map.addLayer({ id: WOREDA_HIT, type: 'fill', source: 'woredas', minzoom: 7, paint: { 'fill-opacity': 0 } });
    map.addLayer({ id: 'woreda-lines', type: 'line', source: 'woredas', minzoom: 7,
      paint: { 'line-color': '#35433f', 'line-opacity': 0.52, 'line-width': 0.8 } });
  }
  if (assets?.regions) {
    map.addSource('regions', { type: 'geojson', data: assets.regions });
    map.addLayer({ id: 'region-lines', type: 'line', source: 'regions', paint: { 'line-color': '#8b93a1', 'line-width': 1, 'line-opacity': 0.5 } });
  }
  if (assets?.woredas) {
    map.addLayer({ id: WOREDA_HIGHLIGHT, type: 'line', source: 'woredas', filter: ['==', ['get', 'pcode'], ''],
      paint: { 'line-color': accent, 'line-width': 3.2 } });
  }
  map.addSource(CELL, { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({ id: 'plot-cell-fill', source: CELL, type: 'fill', paint: { 'fill-color': '#fff', 'fill-opacity': 0.16 } });
  map.addLayer({ id: 'plot-cell-line', source: CELL, type: 'line', paint: { 'line-color': '#1d4d47', 'line-width': 1.7, 'line-opacity': 0.8 } });
}

export function setHighlight(map: GLMap, pcode?: string) {
  if (map.getLayer(WOREDA_HIGHLIGHT)) map.setFilter(WOREDA_HIGHLIGHT, ['==', ['get', 'pcode'], pcode ?? '']);
}

export function setCellOutline(map: GLMap, cell?: LocatedReport['cell']) {
  const source = map.getSource<GeoJSONSource>(CELL);
  if (!source) return;
  const box = cell?.bbox;
  const data: FeatureCollection<Polygon> = { type: 'FeatureCollection', features: [] };
  if (isBounds(box)) {
    const [west, south, east, north] = box;
    data.features.push({ type: 'Feature', properties: {}, geometry: { type: 'Polygon',
      coordinates: [[[west, south], [east, south], [east, north], [west, north], [west, south]]] } });
  }
  source.setData(data);
}

export function setRaster(map: GLMap, layer: Layer | undefined, catalogue: Catalogue, bounds: Bounds) {
  if (map.getLayer(RASTER)) map.removeLayer(RASTER);
  if (map.getSource(RASTER)) map.removeSource(RASTER);
  if (!layer?.pmtiles) return;
  map.addSource(RASTER, { type: 'raster', url: `pmtiles://${layer.pmtiles}`,
    tileSize: 256, maxzoom: catalogue.maxzoom, bounds });
  const below = map.getLayer(WOREDA_HIT) ? WOREDA_HIT : map.getLayer('region-lines') ? 'region-lines' : 'plot-cell-fill';
  map.addLayer({ id: RASTER, type: 'raster', source: RASTER, paint: { 'raster-opacity': 0.8, 'raster-fade-duration': 150 } }, below);
}

export function roadsSourceUrl(path: string) {
  return new URL(path, window.location.href).href;
}

export function clearRoads(map: GLMap) {
  for (const id of ['roads-main', 'roads-all']) if (map.getLayer(id)) map.removeLayer(id);
  if (map.getSource('roads')) map.removeSource('roads');
}

export function setRoads(map: GLMap, path: string | undefined, visible: boolean) {
  if (!path) return;
  if (!map.getSource('roads')) {
    if (!visible) return;
    map.addSource('roads', { type: 'vector', url: `pmtiles://${roadsSourceUrl(path)}` });
    map.addLayer({ id: 'roads-main', type: 'line', source: 'roads', 'source-layer': 'roads_main', minzoom: 4, maxzoom: 9,
      paint: { 'line-color': '#50373b', 'line-opacity': 0.83, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 0.5, 9, 1.8] } }, 'plot-cell-fill');
    map.addLayer({ id: 'roads-all', type: 'line', source: 'roads', 'source-layer': 'roads_all', minzoom: 9,
      paint: { 'line-color': ['case', ['==', ['get', 'is_main'], true], '#50373b', '#4a4750'],
        'line-opacity': 0.85, 'line-width': ['case', ['==', ['get', 'is_main'], true], 1.9, 1.0] } }, 'plot-cell-fill');
  }
  for (const id of ['roads-main', 'roads-all']) map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
}
