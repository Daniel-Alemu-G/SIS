import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import maplibregl from 'maplibre-gl';
import type { GeoJSONSource, LngLatBoundsLike } from 'maplibre-gl';
import { Protocol } from 'pmtiles';
import type { Bounds, Catalogue, Layer, LocatedReport, Meta, Point } from '../api/client';
import { clamp } from '../format';
import { MAX_ZOOM, MIN_ZOOM, paddedBounds } from '../state/navigation';
import type { Camera } from '../state/navigation';
import { text } from '../text';
import { basemapUrl, emptyStyle, loadBasemap, OPENFREEMAP, putBoundaries, RASTER, clearRoads, roadsSourceUrl, setCellOutline, setHighlight, setRaster, setRoads, WOREDA_HIT, accent } from './overlays';

const protocol = new Protocol();
maplibregl.addProtocol('pmtiles', protocol.tile);
const RETRY_MS = 2000;

type FullCamera = Required<Camera>;
export type MapController = {
  camera: () => FullCamera;
  restore: (view: Camera, plot?: Point) => void;
  zoom: (delta: number) => void;
  fit: (bounds?: Bounds, pcode?: string) => void;
  fly: (point: Point) => void;
};

type Props = {
  bounds: Bounds;
  initial: Camera;
  initialPlot?: Point;
  selected?: Point;
  cell?: LocatedReport['cell'];
  layer?: Layer;
  catalogue: Catalogue;
  assets: Meta['display_assets'];
  roads: boolean;
  controller: RefObject<MapController | null>;
  onClick: (point: Point) => void;
  onMove: (camera: FullCamera) => void;
  dimCountry?: boolean;
};

const asLngLatBounds = ([west, south, east, north]: Bounds): LngLatBoundsLike => [[west, south], [east, north]];
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function MapView(props: Props) {
  const { bounds, controller, layer, catalogue, roads, assets, selected, cell, dimCountry } = props;
  const element = useRef<HTMLDivElement>(null);
  const dimCanvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  latest.current = props;
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markerRef = useRef<maplibregl.Marker | null>(null);
  const styleReady = useRef(false);
  const currentLayer = useRef<string | undefined>(undefined);
  const [failure, setFailure] = useState(false);
  const [loading, setLoading] = useState(false);
  const [tileError, setTileError] = useState(false);
  const [overlayError, setOverlayError] = useState<string>();
  const cancelNotice = useRef<() => void>(() => {});

  useEffect(() => {
    const container = element.current;
    if (!container) return;
    const [west, south, east, north] = paddedBounds(bounds);
    const country = asLngLatBounds(bounds);
    let map: maplibregl.Map;
    try {
      map = new maplibregl.Map({ container, style: emptyStyle, maxZoom: MAX_ZOOM, minZoom: 0, maxPitch: 0,
        attributionControl: basemapUrl && !OPENFREEMAP ? { compact: true } : false,
        renderWorldCopies: false, dragRotate: false, pitchWithRotate: false, touchPitch: false,
        center: [(west + east) / 2, (south + north) / 2],
        // Constrain the centre, not the entire viewport. Changing the map width
        // on a tab switch should not silently force a different zoom or centre.
        transformCameraUpdate: ({ center }) => ({ center: new maplibregl.LngLat(clamp(center.lng, west, east), clamp(center.lat, south, north)) }),
      });
    } catch {
      setFailure(true);
      return;
    }
    mapRef.current = map;
    map.touchZoomRotate.disableRotation();
    const canvas = map.getCanvas();
    canvas.setAttribute('aria-label', text.map.label);
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, maxWidth: '220px', className: 'woreda-popup', offset: 14 });
    const marker = new maplibregl.Marker({ color: accent });
    marker.getElement().classList.add('selected-plot-marker');
    marker.getElement().setAttribute('aria-hidden', 'true');
    marker.getElement().removeAttribute('aria-label');
    marker.getElement().removeAttribute('role');
    markerRef.current = marker;
    const run = new AbortController();
    let silenceMoves = false;
    let highlightTimer: number | undefined;
    let highlight: string | undefined;
    const countryView = () => map.cameraForBounds(country, { padding: 18, maxZoom: MAX_ZOOM });
    const read = (): FullCamera => ({ center: { lon: map.getCenter().lng, lat: map.getCenter().lat }, zoom: map.getZoom() });
    const restore = (view: Camera, plot?: Point) => {
      silenceMoves = true;
      map.stop();
      const national = countryView();
      // A smaller zoom is necessary to fit all of Ethiopia on narrow/short screens.
      const minZoom = Math.min(MIN_ZOOM, national?.zoom ?? MIN_ZOOM, view.zoom ?? MIN_ZOOM);
      map.setMinZoom(minZoom);
      const center = view.center ?? plot;
      if (!center && view.zoom === undefined && national) map.jumpTo(national);
      else map.jumpTo({ center: center ? [center.lon, center.lat] : national?.center,
        zoom: view.zoom ?? (plot ? Math.max(national?.zoom ?? MIN_ZOOM, 8) : national?.zoom) });
      silenceMoves = false;
    };
    const fit = (box: Bounds = bounds, pcode?: string) => {
      map.fitBounds(asLngLatBounds(box), { padding: box === bounds ? 18 : 42, maxZoom: MAX_ZOOM, duration: reducedMotion() ? 0 : 650 });
      if (pcode) {
        highlight = pcode;
        setHighlight(map, highlight);
        window.clearTimeout(highlightTimer);
        highlightTimer = window.setTimeout(() => { highlight = undefined; setHighlight(map); }, 4000);
      }
    };
    controller.current = {
      camera: read, restore, fit,
      zoom: delta => map.easeTo({ zoom: clamp(map.getZoom() + delta, map.getMinZoom(), MAX_ZOOM), duration: reducedMotion() ? 0 : 200 }),
      fly: point => map.flyTo({ center: [point.lon, point.lat], zoom: Math.max(9, map.getZoom()), duration: reducedMotion() ? 0 : 650 }),
    };
    restore(latest.current.initial, latest.current.initialPlot);
    let last = read();

    function syncOverlays() {
      const state = latest.current;
      putBoundaries(map, state.assets);
      setHighlight(map, highlight);
      setRaster(map, state.layer, state.catalogue, bounds);
      currentLayer.current = state.layer?.id;
      setRoads(map, state.assets?.roads, state.roads);
      setCellOutline(map, state.cell);
      styleReady.current = true;
      setLoading(Boolean(state.layer?.pmtiles));
    }
    map.on('style.load', syncOverlays);
    let noticeTimer: number | undefined;
    const dismissNotice = () => {
      if (noticeTimer !== undefined) {
        window.clearTimeout(noticeTimer);
        noticeTimer = undefined;
      }
    };
    cancelNotice.current = dismissNotice;
    const retrySource = (kind: 'tile' | 'roads' | 'boundaries') => {
      const state = latest.current;
      if (kind === 'tile') {
        if (!state.layer?.pmtiles) return;
        // The pmtiles Protocol caches each archive's header promise, so drop the
        // failed archive before re-adding the source or the retry stays cached.
        protocol.tiles.delete(state.layer.pmtiles);
        setLoading(true);
        setRaster(map, state.layer, state.catalogue, bounds);
      } else if (kind === 'roads') {
        const path = state.assets?.roads;
        if (!path) return;
        protocol.tiles.delete(roadsSourceUrl(path));
        clearRoads(map);
        setRoads(map, path, state.roads);
      } else {
        const assets = state.assets;
        if (assets?.woredas) map.getSource<GeoJSONSource>('woredas')?.setData(assets.woredas);
        if (assets?.regions) map.getSource<GeoJSONSource>('regions')?.setData(assets.regions);
      }
    };
    const reportUnavailable = (kind: 'tile' | 'roads' | 'boundaries') => {
      if (kind === 'tile') setTileError(true);
      else setOverlayError(kind === 'roads' ? text.map.roadsError : text.map.boundaryError);
      setLoading(false);
      dismissNotice();
      // Hide the notice after two seconds, then ask for the source again.
      noticeTimer = window.setTimeout(() => {
        noticeTimer = undefined;
        if (kind === 'tile') setTileError(false);
        else setOverlayError(undefined);
        retrySource(kind);
      }, RETRY_MS);
    };
    map.on('sourcedataloading', event => { if (event.sourceId === RASTER) setLoading(true); });
    map.on('sourcedata', event => { if (event.sourceId === RASTER && event.isSourceLoaded) setLoading(false); });
    map.on('idle', () => setLoading(false));
    map.on('error', event => {
      const source = (event as typeof event & { sourceId?: string }).sourceId;
      if (source === RASTER) reportUnavailable('tile');
      else if (source === 'roads') reportUnavailable('roads');
      else if (source === 'woredas' || source === 'regions') reportUnavailable('boundaries');
    });
    map.on('click', event => latest.current.onClick({ lon: event.lngLat.lng, lat: event.lngLat.lat }));
    map.on('moveend', () => {
      const next = read();
      const changed = next.center.lon !== last.center.lon || next.center.lat !== last.center.lat || next.zoom !== last.zoom;
      last = next;
      if (changed && !silenceMoves) latest.current.onMove(next);
    });
    map.on('mousemove', event => {
      if (!window.matchMedia('(hover: hover)').matches || !map.getLayer(WOREDA_HIT) || map.getZoom() < 7 || map.isMoving()) { popup.remove(); return; }
      const name = map.queryRenderedFeatures(event.point, { layers: [WOREDA_HIT] })[0]?.properties.name;
      if (typeof name === 'string') {
        popup.setLngLat(event.lngLat).setText(name);
        if (!popup.isOpen()) popup.addTo(map);
      } else popup.remove();
    });
    const hidePopup = () => popup.remove();
    canvas.addEventListener('mouseleave', hidePopup);
    const resize = new ResizeObserver(() => {
      map.resize();
      const min = Math.min(MIN_ZOOM, countryView()?.zoom ?? MIN_ZOOM, map.getZoom());
      if (map.getMinZoom() !== min) map.setMinZoom(min);
    });
    resize.observe(container);
    if (basemapUrl) {
      loadBasemap(basemapUrl, run.signal).then(style => {
        if (run.signal.aborted) return;
        styleReady.current = false;
        map.setStyle(style, { diff: false });
      }).catch(() => { /* Keep the local background and data layers if the basemap is offline. */ });
    }
    return () => {
      run.abort();
      dismissNotice();
      cancelNotice.current = () => {};
      window.clearTimeout(highlightTimer);
      resize.disconnect();
      canvas.removeEventListener('mouseleave', hidePopup);
      popup.remove();
      marker.remove();
      map.remove();
      controller.current = null;
      mapRef.current = null;
      markerRef.current = null;
      styleReady.current = false;
    };
  }, [bounds, controller]);

  useEffect(() => {
    const canvas = dimCanvas.current;
    const map = mapRef.current;
    const regions = assets?.regions;
    if (!dimCountry || !canvas || !map || !regions) return;
    const surface: HTMLCanvasElement = canvas;
    const viewer: maplibregl.Map = map;
    const controller = new AbortController();
    const rings: number[][][] = [];
    let frame = 0;
    function draw() {
      frame = 0;
      const box = surface.getBoundingClientRect();
      const width = box.width;
      const height = box.height;
      const ctx = surface.getContext('2d');
      if (!ctx) return;
      if (!width || !height || !rings.length) {
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, surface.width, surface.height);
        return;
      }
      const ratio = window.devicePixelRatio || 1;
      const widthPx = Math.round(width * ratio);
      const heightPx = Math.round(height * ratio);
      if (surface.width !== widthPx || surface.height !== heightPx) {
        surface.width = widthPx;
        surface.height = heightPx;
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = 'rgba(22, 39, 35, 0.56)';
      ctx.fillRect(0, 0, width, height);
      ctx.globalCompositeOperation = 'destination-out';
      ctx.fillStyle = '#000000';
      for (const ring of rings) {
        ctx.beginPath();
        ring.forEach(([lon, lat], index) => {
          const point = viewer.project([lon, lat]);
          if (index === 0) ctx.moveTo(point.x, point.y);
          else ctx.lineTo(point.x, point.y);
        });
        ctx.closePath();
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
    }
    function schedule() {
      if (!frame) frame = window.requestAnimationFrame(draw);
    }
    fetch(regions, { signal: controller.signal })
      .then(response => response.ok ? response.json() : undefined)
      .then((data: { features?: Array<{ geometry?: { type?: string; coordinates?: unknown } }> } | undefined) => {
        if (!data?.features) return;
        for (const feature of data.features) {
          const geometry = feature.geometry;
          if (geometry?.type === 'Polygon') {
            const exterior = (geometry.coordinates as number[][][])[0];
            if (exterior) rings.push(exterior);
          } else if (geometry?.type === 'MultiPolygon') {
            for (const polygon of geometry.coordinates as number[][][][]) {
              if (polygon[0]) rings.push(polygon[0]);
            }
          }
        }
        schedule();
      })
      .catch(() => { /* Without boundary geometry the map stays undimmed. */ });
    viewer.on('move', schedule);
    viewer.on('resize', schedule);
    schedule();
    return () => {
      controller.abort();
      if (frame) window.cancelAnimationFrame(frame);
      viewer.off('move', schedule);
      viewer.off('resize', schedule);
      const ctx = surface.getContext('2d');
      if (ctx) {
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, surface.width, surface.height);
      }
    };
  }, [dimCountry, assets?.regions]);

  useEffect(() => {
    if (!mapRef.current || !styleReady.current || currentLayer.current === layer?.id) return;
    cancelNotice.current();
    setTileError(false);
    setOverlayError(undefined);
    setLoading(Boolean(layer?.pmtiles));
    setRaster(mapRef.current, layer, catalogue, bounds);
    currentLayer.current = layer?.id;
  }, [layer, catalogue, bounds]);

  useEffect(() => {
    if (mapRef.current && styleReady.current) setRoads(mapRef.current, assets?.roads, roads);
  }, [assets, roads]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (selected) markerRef.current?.setLngLat([selected.lon, selected.lat]).addTo(map);
    else markerRef.current?.remove();
    if (styleReady.current) setCellOutline(map, cell);
  }, [selected?.lon, selected?.lat, cell]);

  return <>
    <div className="map-canvas" ref={element} data-tour-target="clickMap" aria-label={text.map.label} role="region" />
    {dimCountry && <canvas className="country-dim" ref={dimCanvas} aria-hidden="true" />}
    {failure ? <div className="map-notice" role="alert">{text.map.unavailable}</div> :
      (loading || tileError || overlayError) && <div className="map-notice" role="status">
        {loading && !tileError && <span className="spinner" aria-hidden="true" />}
        {tileError ? text.map.tileError : overlayError ?? text.map.loading}
      </div>}
  </>;
}
