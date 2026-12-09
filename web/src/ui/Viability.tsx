import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { isNumber } from '../api/client';
import type { Crop, Factor, LocatedReport, Ramp } from '../api/client';
import { confirmed, listSeasons, measurement, numeric, scoreClass, scoreNumber } from '../format';
import { text } from '../text';
import { TerrainValues } from './PlotReport';
import { ScoreQuality } from './ScoreHelp';
import { Icon, InfoChip, NoData, Note, RangeBar, ScoreBar, ScoreMark } from './shared';

export function CropMethod({ crop, crops, disclaimer, choose }: { crop: Crop; crops: Crop[]; disclaimer: string; choose: (id: string) => void }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  return <aside className="method-panel" aria-label={text.viability.cropAndMethod}>
    <button type="button" className="method-panel__toggle plain-button" aria-controls={id} aria-expanded={open} onClick={() => setOpen(!open)}>
      {text.viability.cropAndMethod}<Icon name="chevron" />
    </button>
    <div id={id} className="method-panel__content" data-open={open}>
      <h2><label htmlFor={`${id}-crop`}>{text.viability.crop}</label></h2>
      <div className="crop-select">
        <select id={`${id}-crop`} value={crop.id} onChange={event => choose(event.target.value)}>
          {crops.map(row => <option key={row.id} value={row.id}>{row.display_name} - {row.scientific_name}</option>)}
        </select>
        <Icon name="chevron" />
      </div>
      <h2>{text.viability.methodology}</h2>
      <div className="method-copy">
        <h3>{text.viability.rainfall}</h3>
        <div><h4>{text.viability.aggregation}</h4><p>{text.viability.rainfallBody(listSeasons(crop.seasons))}</p></div>
        <h3>{text.viability.method}</h3>
        <div><h4>{text.viability.hardLimits}</h4><p>{text.viability.methodBody}</p></div>
        <p className="small">{text.viability.dataQuality}</p>
        <p className="small">{disclaimer}</p>
      </div>
    </div>
  </aside>;
}

export function CropChips({ crop }: { crop: Crop }) {
  return <div className="crop-chips">
    <InfoChip label={<>{crop.display_name}: <i>{crop.scientific_name}</i></>}>
      {text.viability.growingSeasons}: {listSeasons(crop.seasons)}.
    </InfoChip>
    <InfoChip label={text.viability.hardLimits}>{text.viability.hardLimitsInfo}</InfoChip>
  </div>;
}

export function ChickpeaWarning() {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const description = useId();
  const warning = text.viability.chickpeaWarning;

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  return <dialog className="about-dialog chickpea-warning" ref={dialog} aria-labelledby={title} aria-describedby={description}>
    <div className="about-dialog__body">
      <header><h2 id={title}>{warning.title}</h2></header>
      <p id={description}>{warning.message}</p>
      <form method="dialog"><button className="primary-button" type="submit">{warning.confirm}</button></form>
    </div>
  </dialog>;
}

export function required(factor: Factor) {
  const { ideal_min: min, ideal_max: max, unit } = factor;
  if (isNumber(min) && isNumber(max)) return `${numeric(min)} to ${measurement(max, unit)}`;
  if (isNumber(min)) return `${text.viability.atLeast} ${measurement(min, unit)}`;
  if (isNumber(max)) return `${text.viability.upTo} ${measurement(max, unit)}`;
  return measurement(null);
}

function FactorReadings({ factor }: { factor: Factor }) {
  return <p className="factor-readings small muted">
    <span>{text.viability.present} {measurement(factor.value, factor.unit)} {factor.season && <span>({text.season[factor.season]})</span>}</span>
    <span>{text.viability.required} {required(factor)}</span>
  </p>;
}

type Scaled = { ramp: Ramp; cutoffs: number[] };

function FactorRow({ factor, ramp, cutoffs, constraint }: { factor: Factor; constraint?: boolean } & Scaled) {
  const name = factor.name ?? factor.id ?? '';
  return <li className={`factor-row${factor.limiting && constraint ? ' factor-row--limiting' : ''}`}>
    <div className="factor-row__bar">
      <span className="factor-label" title={[factor.value_source, factor.resolution].filter(confirmed).join(' · ')}>
        {name}{factor.note && <Note>{factor.note}</Note>}
        {factor.limiting && constraint && <span className="visually-hidden"> · {text.viability.limitingFactor}</span>}
      </span>
      <ScoreBar value={factor.score} name={name} ramp={ramp} cutoffs={cutoffs} />
      <b>{isNumber(factor.score) ? scoreNumber(factor.score) : <NoData />}</b>
    </div>
    <FactorReadings factor={factor} />
  </li>;
}

function FactorDetail({ factor, ramp, cutoffs }: { factor: Factor } & Scaled) {
  const name = factor.name ?? factor.id ?? '';
  return <div className="factor-detail">
    <div className="factor-detail__range">
      <span>{name} {factor.note && <Note>{factor.note}</Note>}</span>
      <RangeBar name={name} source={factor.value_source} ramp={ramp} labels range={{
        value: factor.value, unit: factor.unit, a: factor.a, b: factor.b, c: factor.c, d: factor.d,
        idealMin: factor.ideal_min, idealMax: factor.ideal_max, status: factor.status,
      }} />
    </div>
    <div className="factor-detail__bar"><ScoreBar value={factor.score} name={name} ramp={ramp} cutoffs={cutoffs} />
      <b>{isNumber(factor.score) ? `${scoreNumber(factor.score)}/100` : <NoData />}</b>
    </div>
    <FactorReadings factor={factor} />
  </div>;
}

function FactorGroup({ title, initialOpen, tourTarget, children }: { title: string; initialOpen?: boolean; tourTarget?: 'terrain'; children: ReactNode }) {
  const [open, setOpen] = useState(Boolean(initialOpen));
  return <details className="factor-group" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary data-tour-target={tourTarget}>{title}<Icon name="chevron" /></summary>
    <div className="factor-group__content">{children}</div>
  </details>;
}

export function ViabilityReport({ report, ramp, cutoffs, refresh }: {
  report: LocatedReport; refresh: boolean;
} & Scaled) {
  const selected = report.viability?.selected;
  const score = selected?.score;
  const scored = selected !== undefined && isNumber(score);
  const limiting = selected?.limiting;
  const slopeZero = selected?.slope_hard_zero || limiting?.kind === 'slope_hard_zero';
  const factors = (selected?.factors ?? []).filter(row => !(selected?.tier === 'basic' && row.band?.startsWith('es_') && !isNumber(row.value)));
  const detail = factors.find(factor => factor.limiting && factor.id === limiting?.id);
  const limitName = limiting?.name && `${limiting.name}${limiting.text ? ` (${limiting.text})` : ''}`;
  const reason = slopeZero ? text.viability.zeroSlope : limitName && (limiting?.kind === 'additional'
    ? text.viability.limitedAdditional(limitName) : text.viability.limitedGate(limitName));
  const cover = report.landcover?.label ?? text.viability.unknownCover;
  return <>
    <header className="report-heading"><h2>{text.viability.score}</h2></header>
    {!scored ? <section className="card status-card">
      {report.viability?.status === 'excluded_land_cover'
        ? <><b>{cover}</b><p>{text.viability.excluded}</p></> : <p>{text.viability.missing}</p>}
    </section> : <>
      <section className="card viability-score">
        <div className="viability-score__headline">
          <ScoreMark value={score} ramp={ramp} tinted />
          <div><h3 className="score-class">{scoreClass(score, cutoffs)} viability</h3>
            <span className="visually-hidden">{scoreNumber(score)} / 100</span>
            {reason && <p className="muted">{reason}</p>}
          </div>
        </div>
        {detail && <FactorDetail factor={detail} ramp={ramp} cutoffs={cutoffs} />}
        <ScoreQuality tier={selected.tier} label={selected.tier_label} explain />
      </section>
      <div className="score-footnotes small muted">
        {confirmed(detail?.value_source) && <p>{text.viability.source} {detail.value_source}{detail.resolution && ` · ${detail.resolution}`}</p>}
        {!slopeZero && isNumber(selected.gate) && isNumber(selected.modifier) &&
          <p>{text.viability.formula(scoreNumber(selected.gate), selected.modifier.toFixed(2), scoreNumber(score))}</p>}
      </div>
      {factors.length > 0 && <div className="factor-groups">
        <FactorGroup title={text.viability.constraints} initialOpen>
          <ul>{factors.slice(0, 4).map((factor, i) => <FactorRow key={factor.id ?? i} constraint factor={factor} ramp={ramp} cutoffs={cutoffs} />)}</ul>
        </FactorGroup>
        {Object.entries(text.group).map(([group, label]) => {
          const rows = factors.filter(row => row.group === group).sort((a, b) => (a.score ?? Infinity) - (b.score ?? Infinity));
          return <FactorGroup title={label} key={group} tourTarget={group === 'terrain' ? 'terrain' : undefined}>
            {group === 'terrain' && <TerrainValues terrain={report.terrain} exactOnly refresh={refresh} />}
            {rows.length ? <ul>{rows.map((factor, i) => <FactorRow key={factor.id ?? i} factor={factor} ramp={ramp} cutoffs={cutoffs} />)}</ul> : <NoData />}
          </FactorGroup>;
        })}
      </div>}
    </>}
  </>;
}
