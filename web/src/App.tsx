import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Outlet, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import type { MouseEvent } from 'react';
import { getDisplayData, isBounds, isNumber } from './api/client';
import type { DisplayData, LocatedReport, Mode, Point } from './api/client';
import { scoreClass, scoreNumber } from './format';
import { selectedLayerReading } from './layerReading';
import { MapView } from './map/MapView';
import type { MapController } from './map/MapView';
import { readRoute, routeUrl, samePoint, SOIL_LAYER, withinBounds } from './state/navigation';
import type { Camera, Route } from './state/navigation';
import { usePointReport } from './state/usePointReport';
import type { Target } from './state/usePointReport';
import { text } from './text';
import { Attribution, ExplorerToolbar, Legend, soilLayers } from './ui/MapDecor';
import { PlotReport } from './ui/PlotReport';
import { ReportPane } from './ui/ReportPane';
import type { ReportFocus } from './ui/ReportPane';
import { SearchBox } from './ui/SearchBox';
import { EmptyState, Icon, RequestError, Skeleton } from './ui/shared';
import { ChickpeaWarning, CropChips, CropMethod, ViabilityReport } from './ui/Viability';

type Candidate = { point: Point; attempt: number; move: boolean; layerId?: string };

export function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const action = useNavigationType();
  const route = readRoute(location.pathname, location.search);
  const latest = useRef({ key: location.key, route });
  if (latest.current.key !== location.key) latest.current = { key: location.key, route };
  const seen = useRef(location.key);
  const controller = useRef<MapController | null>(null);
  const [data, setData] = useState<DisplayData>();
  const [bootError, setBootError] = useState(false);
  const [retryBoot, setRetryBoot] = useState(0);
  const [pending, setPending] = useState<Candidate>();
  const current = useRef<Candidate | undefined>(undefined);
  const serial = useRef(0);
  const [readingFocus, setReadingFocus] = useState<ReportFocus>();
  const [lastCell, setLastCell] = useState<{ point: Point; cell: LocatedReport['cell'] }>();
  const [roads, setRoads] = useState(false);
  const [introDim, setIntroDim] = useState(false);
  const [hadPlot, setHadPlot] = useState(false);
  const [notice, setNotice] = useState('');
  const dismissNotice = useRef<number | undefined>(undefined);
  const rawBounds = data?.meta.bounds;
  const bounds = isBounds(rawBounds) ? rawBounds : undefined;
  const layers = data ? soilLayers(data.layers.layers) : [];
  const soilLayer = layers.find(layer => layer.id === route.layer) ?? layers.find(layer => layer.id === SOIL_LAYER);
  const crop = data?.crops.crops.find(crop => crop.id === route.crop) ?? data?.crops.crops.find(crop => crop.id === data.crops.default);
  const mode = route.mode;
  const selected = route.plot && bounds && withinBounds(route.plot, bounds) ? route.plot : undefined;
  const activeLayer = mode === 'soil' ? soilLayer : data?.layers.layers.find(layer => layer.available && layer.id === crop?.layer_id);
  const scoreRamp = data?.layers.ramps.score?.stops ?? [];
  const cutoffs = data?.meta.scoring.score_classes ?? [];

  useEffect(() => {
    const request = new AbortController();
    getDisplayData(request.signal).then(display => {
      if (!request.signal.aborted) setData(display);
    }).catch(() => {
      if (!request.signal.aborted) setBootError(true);
    });
    return () => request.abort();
  }, [retryBoot]);
  useEffect(() => () => window.clearTimeout(dismissNotice.current), []);

  function write(next: Route, replace = false) {
    const url = routeUrl(next);
    if (url === routeUrl(latest.current.route) && /^\/(explorer|viability)\/?$/i.test(location.pathname)) return;
    latest.current.route = next;
    void navigate(url, { replace });
  }

  function toast(message: string) {
    window.clearTimeout(dismissNotice.current);
    setNotice(message);
    dismissNotice.current = window.setTimeout(() => setNotice(''), 3800);
  }

  function cancelPending() {
    current.current = undefined;
    setPending(undefined);
  }

  // Only run on a new URL. Camera writes should not start another point request.
  useLayoutEffect(() => {
    if (seen.current === location.key) return;
    seen.current = location.key;
    if (action === 'POP') {
      cancelPending();
      setReadingFocus(undefined);
      const restored = latest.current.route;
      const plot = restored.plot;
      controller.current?.restore(restored.camera, plot && bounds && withinBounds(plot, bounds) ? plot : undefined);
    }
  }, [location.key, action, bounds]);

  // Reject an out-of-grid deep link before the API treats it as a bad request.
  useEffect(() => {
    const plot = latest.current.route.plot;
    if (!bounds || !plot || withinBounds(plot, bounds)) return;
    toast(text.map.outsideSearch);
    write({ ...latest.current.route, plot: undefined }, true);
  }, [location.key, bounds]);

  function inspect(point: Point, move: boolean) {
    cancelPending();
    if (!bounds) return;
    if (!withinBounds(point, bounds)) {
      toast(move ? text.map.outsideSearch : text.map.outsideMap);
      return;
    }
    setReadingFocus(undefined);
    const next = { point, move, attempt: ++serial.current, layerId: mode === 'soil' ? soilLayer?.id : undefined };
    current.current = next;
    setPending(next);
  }

  function onReport(report: LocatedReport, target: Target) {
    const active = latest.current.route;
    const attempt = current.current;
    if (target.attempt !== undefined && attempt?.attempt !== target.attempt) return;
    if (target.attempt === undefined && !samePoint(active.plot, target.point)) return;
    setLastCell(old => samePoint(old?.point, target.point) && old?.cell.id === report.cell.id ? old : { point: target.point, cell: report.cell });
    setHadPlot(true);
    if (attempt && target.attempt === attempt.attempt) {
      if (active.mode === 'soil' && attempt.layerId === soilLayer?.id) {
        const reading = selectedLayerReading(report, soilLayer);
        if (reading) setReadingFocus({ readingKey: reading.key, attempt: attempt.attempt });
      }
      cancelPending();
      write({ ...active, plot: target.point, camera: controller.current?.camera() ?? active.camera });
      if (attempt.move) controller.current?.fly(target.point);
    }
  }

  function onOutside(target: Target) {
    if (target.attempt !== undefined) {
      const attempt = current.current;
      if (attempt?.attempt !== target.attempt) return;
      cancelPending();
      toast(attempt.move ? text.map.outsideSearch : text.map.outsideMap);
    } else if (samePoint(latest.current.route.plot, target.point)) {
      write({ ...latest.current.route, plot: undefined }, true);
      toast(text.map.outsideMap);
    }
  }

  const report = usePointReport(pending ?? (selected ? { point: selected } : undefined), data ? {
    mode, crop: mode === 'viability' ? crop?.id : undefined, version: data.meta.stack_version,
  } : undefined, onReport, onOutside);

  function changeRaster(id: string) {
    const active = latest.current.route;
    if (soilLayer?.id !== id) setReadingFocus(undefined);
    write({ ...active, layer: id, camera: controller.current?.camera() ?? active.camera });
  }

  function changeCrop(id: string) {
    const active = latest.current.route;
    write({ ...active, crop: id, camera: controller.current?.camera() ?? active.camera });
  }

  function tabRoute(nextMode: Mode, active: Route, camera: Camera, nextCrop?: string): Route {
    if (nextMode === active.mode) return { ...active, camera };
    return { mode: nextMode, plot: active.plot, camera,
      layer: nextMode === 'soil' ? SOIL_LAYER : undefined,
      crop: nextMode === 'viability' ? nextCrop ?? data?.crops.default : undefined };
  }

  function switchTab(nextMode: Mode, nextCrop?: string, national?: boolean) {
    cancelPending();
    setReadingFocus(undefined);
    const active = latest.current.route;
    write(tabRoute(nextMode, active, controller.current?.camera() ?? active.camera, nextCrop));
    if (national) window.requestAnimationFrame(() => controller.current?.fit());
  }

  function tabClick(event: MouseEvent<HTMLAnchorElement>, next: Mode) {
    if (event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    if (mode !== next) switchTab(next);
  }

  const heading = mode === 'soil' ? text.plot.heading : text.viability.score;
  const empty = mode === 'soil' ? text.plot.empty : text.viability.empty;
  const state = report.state;
  const detail = state.kind === 'ready' ? state.report : state.kind === 'loading' ? state.preview : undefined;
  const reading = mode === 'soil' && detail ? selectedLayerReading(detail, soilLayer) : undefined;
  const focus = state.kind === 'ready' && reading?.key === readingFocus?.readingKey ? readingFocus : undefined;
  const score = mode === 'soil' ? detail?.soil?.overall_score : detail?.viability?.selected?.score;
  const peek = isNumber(score) ? <p className="peek-score"><b>{scoreNumber(score)}</b> <span>{scoreClass(score, cutoffs)}{mode === 'viability' ? ' viability' : ''} · {scoreNumber(score)} / 100</span></p>
    : state.kind === 'error' ? <RequestError detail={state.message} retry={report.retry} />
      : <p className="muted small">{state.kind === 'loading' ? text.states.loading : detail ?
        (mode === 'viability' && detail.viability?.status === 'excluded_land_cover' ? text.viability.excluded : text.states.noData) : empty}</p>;

  return <div className="application">
    <header className="site-header">
      <div className="brand"><img className="brand__map" src="/ethiopia.svg" alt="" /><h1>{text.title}</h1></div>
      <SearchBox bounds={bounds} onPoint={point => inspect(point, true)} onOutside={() => {
        cancelPending(); toast(text.map.outsideSearch);
      }} onWoreda={woreda => {
        cancelPending();
        if (isBounds(woreda.bbox)) controller.current?.fit(woreda.bbox, woreda.pcode ?? undefined);
      }} />
      <nav className="mode-switch" aria-label="Map view">
        {(['soil', 'viability'] as const).map(next => <a key={next} href={routeUrl(tabRoute(next, route, route.camera))}
          data-tour-target={next === 'soil' ? 'explorerSwitch' : undefined}
          aria-current={mode === next ? 'page' : undefined} onClick={event => tabClick(event, next)}>{text.tabs[next]}</a>)}
      </nav>
    </header>
    <main className={`workbench workbench--${mode}`}>
      <div className="map-shell">
        {data && bounds && <MapView bounds={bounds} assets={data.meta.display_assets} catalogue={data.layers} layer={activeLayer}
          initial={route.camera} initialPlot={selected} selected={selected} cell={samePoint(selected, lastCell?.point) ? lastCell?.cell : undefined}
          roads={roads} controller={controller} onClick={point => inspect(point, false)} dimCountry={introDim}
          onMove={camera => write({ ...latest.current.route, camera }, true)} />}
        {mode === 'soil' && <ExplorerToolbar layers={layers} active={soilLayer} onLayer={changeRaster} roads={roads}
          reading={state.kind === 'ready' ? reading : undefined}
          onRoads={() => setRoads(value => !value)} hasRoads={Boolean(data?.meta.display_assets?.roads)} hint={!hadPlot && !selected} />}
        {mode === 'viability' && crop && <CropChips crop={crop} />}
        {!data && <div className="boot-notice">{bootError
          ? <RequestError detail={text.states.bootError} retry={() => { setBootError(false); setRetryBoot(n => n + 1); }} />
          : <p className="loading-line" role="status"><span className="spinner" aria-hidden="true" />{text.states.boot}</p>}</div>}
        <div className="map-bottom">
          <Legend layer={activeLayer} stops={activeLayer?.ramp ? data?.layers.ramps[activeLayer.ramp]?.stops : undefined} />
          {data && <Attribution meta={data.meta} />}
        </div>
        {data && <div className="zoom-buttons">
          <button className="icon-button" type="button" aria-label={text.map.zoomIn} onClick={() => controller.current?.zoom(1)}><Icon name="plus" /></button>
          <button className="icon-button" type="button" aria-label={text.map.zoomOut} onClick={() => controller.current?.zoom(-1)}><Icon name="minus" /></button>
        </div>}
        <div className="map-toast" role="status" aria-live="polite">{notice && <span>{notice}</span>}</div>
      </div>
      {mode === 'viability' && data && crop && <CropMethod crop={crop} crops={data.crops.crops} disclaimer={data.meta.disclaimer} choose={changeCrop} />}
      {mode === 'viability' && crop?.id === 'chickpea' && <ChickpeaWarning />}
      <ReportPane mode={mode} heading={heading} peek={peek} focus={focus} tutorialReport={state.kind === 'ready' ? state.report : undefined}
        tutorialReady={Boolean(data && bounds)} onIntroChange={setIntroDim}
        footer={mode === 'viability' && state.kind === 'ready' &&
        <button type="button" className="primary-button" onClick={() => switchTab('soil')}>{text.viability.openExplorer}</button>}>
        {state.kind === 'loading' && <Skeleton slow={state.slow} />}
        {detail ? (mode === 'soil' ?
          <PlotReport report={detail} ramp={scoreRamp} cutoffs={cutoffs} minimum={data?.meta.scoring.best_crop_min_score}
            refresh={state.kind === 'loading'} reading={reading} showCrop={id => switchTab('viability', id, true)} /> :
          <ViabilityReport report={detail} ramp={scoreRamp} cutoffs={cutoffs} refresh={state.kind === 'loading'} />)
          : <>
            <header className="report-heading"><h2>{heading}</h2></header>
            {state.kind === 'empty' && <EmptyState>{empty}</EmptyState>}
            {state.kind === 'error' && <RequestError detail={state.message} retry={report.retry} />}
          </>}
      </ReportPane>
    </main>
    <Outlet />
  </div>;
}
