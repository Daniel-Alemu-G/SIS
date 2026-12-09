import type { Layer, LocatedReport, Season } from './api/client';
import { confirmed, droughtLevel, measurement, rainfallAmount } from './format';
import { text } from './text';

export type LayerReading = {
  kind: 'soil' | 'rainfall' | 'drought';
  key: string;
  label: string;
  amount: string;
  source?: string;
  resolution?: string;
};

export const rainfallReadingKey = (season: Season) => `rainfall:${season}`;
export const DROUGHT_READING_KEY = 'drought_risk';

export function selectedLayerReading(report: LocatedReport, layer?: Layer): LayerReading | undefined {
  if (!layer) return;
  const { label, band } = layer;
  const rainfall = report.rainfall;
  if (layer.category === 'rainfall' && layer.season) {
    return { kind: 'rainfall', key: rainfallReadingKey(layer.season), label,
      amount: rainfallAmount(rainfall?.[layer.season]?.mean_mm),
      source: [rainfall?.source, report.soil?.properties?.[band]?.source].find(confirmed),
      resolution: [rainfall?.resolution, report.cell.resolution].find(confirmed) };
  }
  if (layer.category === 'drought') {
    const level = droughtLevel(rainfall?.drought_risk);
    return { kind: 'drought', key: DROUGHT_READING_KEY, label,
      amount: level === undefined ? measurement(null) : `${text.droughtClasses[level - 1]} · ${level} of 5`,
      source: confirmed(rainfall?.source) ? text.plot.derivedFrom(rainfall.source) :
        [report.soil?.properties?.[band]?.source].find(confirmed),
      resolution: [rainfall?.resolution, report.cell.resolution].find(confirmed) };
  }
  if (layer.category !== 'nutrient' && layer.category !== 'soil_property') return;

  const soil = report.soil;
  const nutrient = soil?.nutrients?.find(row => row.band === band);
  const factor = soil?.quality?.factors?.find(row => row.band === band);
  const property = soil?.properties?.[band];
  // Prefer the report's formatted-unit reading, even when it is null. The raw
  // stack value is in different units for some layers, such as nitrogen.
  const value = nutrient ? nutrient.display_value : factor ? factor.value : property?.value;
  const unit = nutrient ? nutrient.display_unit : factor?.unit ?? property?.unit;
  return { kind: 'soil', key: band, label, amount: measurement(value, unit),
    source: [nutrient?.source, factor?.value_source, factor?.source, property?.source].find(confirmed),
    resolution: [nutrient?.resolution, factor?.resolution, property?.resolution, report.cell.resolution].find(confirmed) };
}
