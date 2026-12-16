import { useId, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { isNumber } from '../api/client';
import type { Layer, Meta, Ramp } from '../api/client';
import { confirmed, gradient, measurement, numeric, seasons } from '../format';
import type { LayerReading } from '../layerReading';
import { OPENFREEMAP } from '../map/overlays';
import { SOIL_LAYER } from '../state/navigation';
import { text } from '../text';
import { Icon, useDismiss } from './shared';

export function soilLayers(layers: Layer[]) {
  return layers.filter(layer => layer.available && (
    ['overall', 'rainfall', 'drought'].includes(layer.category) ||
    (['nutrient', 'soil_property'].includes(layer.category) && confirmed(layer.display?.unit ?? layer.unit))
  ));
}

export function ExplorerToolbar({ layers, active, onLayer, roads, onRoads, hasRoads, hint, reading }: {
  layers: Layer[]; active?: Layer; onLayer: (id: string) => void; roads: boolean; onRoads: () => void; hasRoads: boolean; hint: boolean; reading?: LayerReading;
}) {
  const root = useRef<HTMLDivElement>(null);
  const nutrientButton = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const [open, setOpen] = useState(false);
  const nutrients = layers.filter(layer => layer.category === 'nutrient' || layer.category === 'soil_property');
  const isNutrient = active?.category === 'nutrient' || active?.category === 'soil_property';
  const rainLayer = layers.find(layer => layer.category === 'rainfall' && layer.season === 'kiremt');
  const rain = active?.category === 'rainfall';
  function dismiss() { setOpen(false); }
  useDismiss(open, root, dismiss);
  useEffect(() => {
    if (open) (menu.current?.querySelector<HTMLButtonElement>('[aria-pressed=true]') ?? menu.current?.querySelector('button'))?.focus();
  }, [open]);

  function arrow(event: KeyboardEvent<HTMLDivElement>) {
    const buttons = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('button[role=radio]:not(:disabled)')];
    const index = buttons.indexOf(event.target as HTMLButtonElement);
    if (index < 0) return;
    const change = ['ArrowRight', 'ArrowDown'].includes(event.key) ? 1 : ['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 0;
    if (!change && event.key !== 'Home' && event.key !== 'End') return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + change + buttons.length) % buttons.length;
    buttons[next]?.focus();
  }

  return <div className="explorer-tools">
    {reading ? <LayerReadingBox reading={reading} /> : hint && <div className="map-hint">{text.map.hint}</div>}
    <div className="layer-tools" ref={root} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) dismiss();
    }} onKeyDown={event => { if (event.key === 'Escape' && open) { nutrientButton.current?.focus(); dismiss(); } }}>
      <div className="map-toolbar" role="toolbar" aria-label={text.map.toolbar}>
        <div className="layer-radios" role="radiogroup" data-tour-target="explorerLayers" aria-label={text.map.rasterLayers} onKeyDown={arrow}>
          <button className="plain-button" type="button" role="radio" aria-checked={active?.id === SOIL_LAYER}
            disabled={!layers.some(layer => layer.id === SOIL_LAYER)} onClick={() => { dismiss(); onLayer(SOIL_LAYER); }}>{text.map.overall}</button>
          <button className="plain-button nutrient-select" type="button" role="radio" ref={nutrientButton} aria-checked={Boolean(isNutrient)}
            aria-expanded={open} aria-controls={open ? id : undefined} disabled={!nutrients.length}
            onClick={() => setOpen(!open)}>{isNutrient ? active.label : text.map.nutrient}<Icon name="chevron" /></button>
          <button className="plain-button" type="button" role="radio" aria-checked={rain} disabled={!rainLayer}
            onClick={() => { dismiss(); if (rainLayer && !rain) onLayer(rainLayer.id); }}>{text.map.rainfall}</button>
          <button className="plain-button" type="button" role="radio" aria-checked={active?.category === 'drought'}
            disabled={!layers.some(layer => layer.id === 'drought_risk')} onClick={() => { dismiss(); onLayer('drought_risk'); }}>{text.map.drought}</button>
        </div>
        <button className="plain-button roads-toggle" type="button" aria-pressed={roads} disabled={!hasRoads} onClick={onRoads}>{text.map.roads}</button>
      </div>
      {open && <div id={id} className="nutrient-menu" ref={menu} role="group" aria-label={text.map.nutrients}>
        {nutrients.map(layer => <button key={layer.id} aria-pressed={active?.id === layer.id} type="button"
          onClick={() => { onLayer(layer.id); nutrientButton.current?.focus(); dismiss(); }}>{layer.label}
          {confirmed(layer.display?.unit ?? layer.unit) && <small>{layer.display?.unit ?? layer.unit}</small>}</button>)}
      </div>}
      {rain && <div className="season-picker" role="group" aria-label={text.map.rainfallSeason}>
        {seasons.map(season => {
          const layer = layers.find(item => item.category === 'rainfall' && item.season === season);
          return layer && <button key={season} type="button" className="plain-button" aria-pressed={layer.id === active.id}
            onClick={() => onLayer(layer.id)}>{text.season[season]}</button>;
        })}
      </div>}
    </div>
  </div>;
}

function LayerReadingBox({ reading }: { reading: LayerReading }) {
  return <div className="legend layer-reading-box" role="status" aria-label={text.map.selectedReading}>
    <strong>{reading.label}</strong>
    <p className="layer-reading-box__amount">{reading.amount}</p>
    <p className="small muted">{text.map.readingSource} {reading.source ?? text.map.noReadingSource}
      {reading.resolution && <> · {reading.resolution}</>}
    </p>
  </div>;
}

export function Legend({ layer, stops }: { layer?: Layer; stops?: Ramp }) {
  if (!layer || !stops?.length) return null;
  const viability = layer.category === 'viability';
  const score = layer.category === 'overall';
  const unit = layer.display?.unit ?? layer.unit;
  const low = isNumber(layer.min) ? layer.min * (layer.display?.scale ?? 1) : undefined;
  const high = isNumber(layer.max) ? layer.max * (layer.display?.scale ?? 1) : undefined;
  const labels = layer.legend?.labels ?? [];
  const ticks = layer.legend?.ticks?.map(numeric) ?? (score ? ['0', '25', '50', '75', '100'] :
    (layer.category !== 'drought' && isNumber(low) && isNumber(high) ? [measurement(low, unit), measurement(high, unit)] : []));
  return <aside className={`legend${viability ? ' legend--viability' : ''}`} aria-label={`${text.map.layerLegend}: ${layer.label}`}>
    {!viability && <strong>{layer.label}</strong>}
    {labels.length > 0 && <div className="legend__spread legend__labels">{labels.map(label => <span key={label}>{label}</span>)}</div>}
    <div className="legend__ramp" style={{ background: gradient(stops) }} aria-hidden="true" />
    {ticks.length > 0 && <div className="legend__spread legend__ticks">{ticks.map((tick, i) => <span key={i}>{tick}</span>)}</div>}
  </aside>;
}

function sourceUrl(value?: string | null) {
  if (!value) return undefined;
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : undefined; }
  catch { return undefined; }
}

export function Attribution({ meta }: { meta: Meta }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  return <div className="attribution">
    <span>{meta.attribution.map((label, i) => {
      const source = meta.sources.find(row => row.attribution === label);
      const url = sourceUrl(source?.url);
      return <span key={label}>{i > 0 && ' · '}{source?.id === 'osm' && '© '}
        {url ? <a href={url} target="_blank" rel="noreferrer">{label}</a> : label}</span>;
    })}</span>
    {OPENFREEMAP && <> · <a href="https://www.openmaptiles.org/" target="_blank" rel="noreferrer">© OpenMapTiles</a> · <a href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a></>}
    <button className="text-button" type="button" onClick={() => dialog.current?.showModal()}>{text.map.about}</button>
    <dialog className="about-dialog" ref={dialog} aria-labelledby={title} onClick={event => {
      if (event.target === event.currentTarget) dialog.current?.close();
    }}>
      <div className="about-dialog__body">
        <header><h2 id={title}>{text.map.about}</h2>
          <button className="icon-button" type="button" aria-label={text.map.close} onClick={() => dialog.current?.close()}><Icon name="close" /></button>
        </header>
        <p>{meta.disclaimer}</p>
        <ul>
          {meta.sources.map(source => {
            const url = sourceUrl(source.url);
            return <li key={source.id ?? source.name}>
              {url ? <a href={url} target="_blank" rel="noreferrer">{source.name}</a> : <b>{source.name}</b>}
              {confirmed(source.licence) && <span>{text.map.licence}: {source.licence}</span>}
              {confirmed(source.date) && <span>{text.map.date}: {source.date}</span>}
            </li>;
          })}
        </ul>
      </div>
    </dialog>
  </div>;
}
