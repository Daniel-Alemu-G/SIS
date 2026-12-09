import { isNumber } from '../api/client';
import type { LocatedReport, Nutrient, Ramp, Road } from '../api/client';
import { confirmed, coordinates, distance, droughtLevel, measurement, rainfallAmount, scoreClass, scoreNumber, seasons } from '../format';
import { DROUGHT_READING_KEY, rainfallReadingKey } from '../layerReading';
import type { LayerReading } from '../layerReading';
import { text } from '../text';
import { ScoreHelp, ScoreQuality } from './ScoreHelp';
import { Icon, NoData, RangeBar, ScoreBar, ScoreMark } from './shared';

function SoilQuality({ soil, ramp, cutoffs }: { soil: LocatedReport['soil']; ramp: Ramp; cutoffs: number[] }) {
  if (!soil || !isNumber(soil.overall_score)) return null;
  const score = soil.overall_score;
  const quality = soil.quality;
  const reasons = quality?.limiting_factors?.map(item => item?.text).filter(confirmed) ?? [];
  const reason = reasons.length ? text.plot.limiting(reasons.join(' and ')) : text.plot.noLimit;
  return <section className="card soil-score">
    <ScoreMark value={score} ramp={ramp} />
    <div>
      <ScoreHelp {...text.scoreHelp.overall}><h3 className="eyebrow">{text.plot.score}</h3></ScoreHelp>
      <p className="score-class">{scoreClass(score, cutoffs)} · {scoreNumber(score)} / 100</p>
      <p className="muted">{reason}</p>
      {isNumber(soil.drought_penalty) && soil.drought_penalty > 0 &&
        <p className="muted small">{text.plot.variability(scoreNumber(soil.drought_penalty))}</p>}
    </div>
    <ScoreQuality tier={quality?.tier} label={quality?.tier_label} />
  </section>;
}

function NutrientRow({ row, ramp }: { row: Nutrient; ramp: Ramp }) {
  const name = text.plot.nutrientNames[row.id as keyof typeof text.plot.nutrientNames] ?? row.name ?? row.id ?? '';
  const source = [row.source, row.resolution].filter(confirmed).join(' · ');
  return <div className="nutrient-row" data-layer-reading={row.band ?? undefined}>
    <span title={source}>{name}</span>
    <RangeBar name={name} source={source} ramp={ramp} range={{
      value: row.display_value, unit: row.display_unit, a: row.display_a, b: row.display_b, c: row.display_c, d: row.display_d,
      idealMin: row.display_ideal_min, idealMax: row.display_ideal_max, status: row.status,
    }} />
    <span className="reading" title={source}>{isNumber(row.display_value) ? measurement(row.display_value, row.display_unit) : <NoData />}</span>
  </div>;
}

export function TerrainValues({ terrain, exactOnly, refresh }: { terrain: LocatedReport['terrain']; exactOnly?: boolean; refresh?: boolean }) {
  const slope = terrain?.slope;
  const elevation = terrain?.elevation;
  if (!slope && !elevation) return null;
  const rows = [
    { name: text.measurements.exactSlope, value: slope?.value_deg, unit: '°', source: slope?.source, exact: true },
    { name: text.measurements.meanSlope, value: slope?.cell_mean_1km_deg, unit: '°', source: slope?.source },
    { name: text.measurements.exactElevation, value: elevation?.value_m, unit: 'm', source: elevation?.source, exact: true },
    { name: text.measurements.meanElevation, value: elevation?.cell_mean_1km_m, unit: 'm', source: elevation?.source },
  ].filter(row => (!exactOnly || row.exact) && !(refresh && row.exact));
  return <dl className="detail-readings">{rows.map(row => <div key={row.name} title={row.source}>
    <dt>{row.name}</dt><dd>{measurement(row.value, row.unit)}</dd>
  </div>)}</dl>;
}

function Nutrients({ report, ramp, refresh, reading }: { report: LocatedReport; ramp: Ramp; refresh: boolean; reading?: LayerReading }) {
  const soil = report.soil;
  const rows = soil?.nutrients ?? [];
  const regular = new Set(rows.map(row => row.id));
  const extra = soil?.quality?.factors?.filter(row => !regular.has(row.id) && confirmed(row.unit) &&
    (row.band === reading?.key || row.tier !== 'detailed' || isNumber(row.value)) && row.id !== 'slope') ?? [];
  const texture = ([['sg_sand', 'Sand'], ['sg_silt', 'Silt']] as const).filter(([key]) => confirmed(soil?.properties?.[key]?.unit));
  const fallback = reading && ![...rows, ...extra].some(row => row.band === reading.key) &&
    !texture.some(([key]) => key === reading.key);
  if (!reading && !rows.some(row => isNumber(row.display_value)) && !extra.some(row => isNumber(row.value)) &&
      !texture.some(([key]) => isNumber(soil?.properties?.[key]?.value))) return null;
  const hasHigh = rows.some(row => isNumber(row.display_ideal_max));
  return <section className="card nutrients-card">
    <h3 className="eyebrow">{text.plot.nutrients}</h3>
    <div className="nutrient-row" aria-hidden="true"><span /><span className="range-guide">
      <span>{text.range.low}</span><span>{text.range.optimal}</span><span>{hasHigh && text.range.high}</span>
    </span><span /></div>
    {rows.map((row, i) => <NutrientRow row={row} ramp={ramp} key={row.id ?? i} />)}
    <details className="more-factors">
      <summary data-tour-target="moreFactors">{text.plot.allFactors}<Icon name="chevron" /></summary>
      {extra.map((row, i) => <NutrientRow ramp={ramp} key={row.id ?? i} row={{
        ...row, display_value: row.value, display_unit: row.unit ?? '', display_a: row.a, display_b: row.b,
        display_c: row.c, display_d: row.d, display_ideal_min: row.ideal_min, display_ideal_max: row.ideal_max,
      }} />)}
      <dl className="detail-readings">
        {texture.map(([key, label]) => {
          const property = soil?.properties?.[key];
          return <div key={key} data-layer-reading={key} title={[property?.source, property?.resolution].filter(confirmed).join(' · ')}>
            <dt>{label}</dt><dd>{measurement(property?.value, property?.unit)}</dd>
          </div>;
        })}
        {fallback && <div data-layer-reading={reading.key} title={[reading.source, reading.resolution].filter(confirmed).join(' · ')}>
          <dt>{reading.label}</dt><dd>{reading.amount}</dd>
        </div>}
      </dl>
      <TerrainValues terrain={report.terrain} refresh={refresh} />
    </details>
  </section>;
}

function RainfallBars({ rainfall }: { rainfall: LocatedReport['rainfall'] }) {
  const values = seasons.map(season => rainfall?.[season]?.mean_mm);
  const max = Math.max(...values.filter(isNumber), 1);
  return <section className="rainfall-card">
    <h3 className="eyebrow">{text.plot.rain}</h3>
    <div className="rain-chart" title={[rainfall?.source, rainfall?.resolution].filter(confirmed).join(' · ')}>
      {seasons.map((season, i) => {
        const value = values[i];
        return <div className="rain-chart__item" key={season} data-layer-reading={rainfallReadingKey(season)}>
          <div className="rain-chart__column" aria-hidden="true"><span data-season={season} data-main={rainfall?.main_season === season}
            style={isNumber(value) ? { height: `${100 * value / max}%` } : undefined} /></div>
          <b>{text.season[season]}</b><span>{isNumber(value) ? rainfallAmount(value) : <NoData />}</span>
        </div>;
      })}
    </div>
  </section>;
}

function DroughtMeter({ rainfall }: { rainfall: LocatedReport['rainfall'] }) {
  const level = droughtLevel(rainfall?.drought_risk);
  const className = level === undefined ? null : text.droughtClasses[level - 1];
  return <section className="drought-card" data-layer-reading={DROUGHT_READING_KEY} title={rainfall?.drought_basis}>
    <h3 className="eyebrow">{text.plot.drought}</h3>
    {level === undefined ? <NoData /> : <>
      <p className="score-class">{className}</p>
      <div className="drought-meter" role="meter" aria-label={text.plot.drought} aria-valuemin={1} aria-valuemax={5}
        aria-valuenow={level} aria-valuetext={`${className} · ${level} of 5`}>
        {Array.from({ length: 5 }, (_, i) => <span key={i} data-filled={i < level} />)}
      </div>
      <p className="small muted">{level} of 5{rainfall?.main_season ? ` · ${text.plot.rainVariability(text.season[rainfall.main_season])}` : ''}</p>
    </>}
  </section>;
}

export function roadLabel(road: Road) {
  const surface = road.surface?.trim();
  const readable = surface?.includes(';') ? text.plot.mixedSurface : surface?.replaceAll('_', ' ');
  return [readable, road.class_label ?? road.class].filter(Boolean).join(' ');
}

function RoadName({ road }: { road?: Road | null }) {
  if (!road) return null;
  const name = road.name || Object.values(road.source_names ?? {}).find(confirmed);
  if (name || road.ref) return <span>{name || road.ref}{name && road.ref ? ` (${road.ref})` : ''}</span>;
  return <span>{text.plot.unnamedRoad(road.class_label ?? 'road')}
    {road.derived_context && road.context_provenance ? ` · ${road.derived_context} ${text.plot.derived}` : ''}</span>;
}

function RoadAccess({ access }: { access: LocatedReport['access'] }) {
  const nearest = access?.nearest_road;
  const main = access?.nearest_main_road;
  const centre = access?.nearest_town;
  if (!nearest && !main && !centre) return null;
  return <section className="card road-card">
    <h3 className="eyebrow">{text.plot.road}</h3><Icon name="road" className="road-card__icon" />
    <p className="score-class" title={[nearest?.surface, nearest?.source].filter(confirmed).join(' · ')}>
      {nearest && isNumber(nearest.distance_km) ? text.plot.roadHeadline(distance(nearest.distance_km), roadLabel(nearest)) : <>{text.plot.nearestRoad} <NoData /></>}
    </p>
    {nearest && <p className="small muted"><RoadName road={nearest} /></p>}
    <p className="small muted" title={main?.source}>{text.plot.mainRoad} {isNumber(main?.distance_km) ? distance(main.distance_km) : <NoData />}
      {main && <> · <RoadName road={main} /></>}</p>
    <div className="centre-result">
      <b>{text.plot.centre}</b>{centre?.name ? <> · {centre.name}{isNumber(centre.distance_km) && ` · ${distance(centre.distance_km)}`}</> : <> <NoData /></>}
      {centre && <p className="small muted">{centre.source === 'administrative_capitals' ? text.plot.adminCapitalSource : centre.source}
        {isNumber(centre.admin_level) && ` · ${text.plot.administrativeLevel(centre.admin_level)}`}
        {centre.coverage && <><br />{centre.coverage}</>}</p>}
    </div>
  </section>;
}

function BestCrops({ viability, ramp, cutoffs, minimum }: {
  viability: LocatedReport['viability']; ramp: Ramp; cutoffs: number[]; minimum?: number;
}) {
  const best = viability?.best;
  const top = viability?.all?.filter(crop => isNumber(crop.score)).slice(0, 3) ?? [];
  if (!best || best.status === 'no_data') return null;
  const bothPass = isNumber(minimum) && isNumber(top[1]?.score) && top[1].score >= minimum;
  return <div className="paired-row">
    {/* The left slot is reserved for a future fertilizer card, never filled with sample rates. */}
    <section className="card best-crops">
      <h3 className="eyebrow">{text.plot.best}</h3>
      {best.status === 'none_reach_minimum' && <p className="small muted">{text.plot.noSuitable}</p>}
      {top.map((crop, i) => isNumber(crop.score) && <div className="crop-rank" key={crop.crop ?? i}>
        <span>{crop.display_name}</span><ScoreBar value={crop.score} name={crop.display_name ?? ''} ramp={ramp} cutoffs={cutoffs} />
        <span>{scoreNumber(crop.score)}</span>
      </div>)}
      {best.status === 'ok' && best.multiple_suited && <p className="small muted">{bothPass ? text.plot.severalSuited : text.plot.closeScores}</p>}
    </section>
  </div>;
}

export function PlotReport({ report, ramp, cutoffs, minimum, refresh, reading, showCrop }: {
  report: LocatedReport; ramp: Ramp; cutoffs: number[]; minimum?: number; refresh: boolean; reading?: LayerReading; showCrop: (crop: string) => void;
}) {
  const where = report.location;
  const place = [where?.woreda?.name, where?.region?.name].filter(confirmed).join(', ');
  const rainfall = report.rainfall;
  const hasRain = reading?.kind === 'rainfall' || seasons.some(season => isNumber(rainfall?.[season]?.mean_mm));
  const hasDrought = reading?.kind === 'drought' || isNumber(rainfall?.drought_risk);
  const best = report.viability?.best;
  return <>
    <header className="report-heading">
      <h2>{text.plot.heading}</h2>
      <p className="muted">{coordinates(report.query)}{place && <> · <span title={where?.method === 'cell_centre' ? text.plot.approxLocation : undefined}>{place}</span></>}</p>
    </header>
    <div className="plot-sections">
      <SoilQuality soil={report.soil} ramp={ramp} cutoffs={cutoffs} />
      <Nutrients report={report} ramp={ramp} refresh={refresh} reading={reading?.kind === 'soil' ? reading : undefined} />
      {(hasRain || hasDrought) && <div className="card paired-row climate-card" data-tour-target="climate">
        {hasRain && <RainfallBars rainfall={rainfall} />}{hasDrought && <DroughtMeter rainfall={rainfall} />}
      </div>}
      {!refresh && <RoadAccess access={report.access} />}
      <BestCrops viability={report.viability} ramp={ramp} cutoffs={cutoffs} minimum={minimum} />
      {best?.status === 'ok' && best.crop && best.display_name &&
        <button className="primary-button" type="button" onClick={() => showCrop(best.crop!)}>{text.plot.acrossRegions(best.display_name)}</button>}
    </div>
  </>;
}
