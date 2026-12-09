import { isNumber } from './api/client';
import type { Point, Ramp, Season } from './api/client';
import { text } from './text';

export const clamp = (value: number, low = 0, high = 1) => Math.min(high, Math.max(low, value));
export const scoreNumber = (score: number) => Math.round(clamp(score) * 100);

export function scoreClass(score: number, cutoffs: number[]) {
  const display = scoreNumber(score);
  return text.classes[cutoffs.filter(cutoff => display >= cutoff).length] ?? text.classes[0];
}

const numbers = new Intl.NumberFormat('en', { maximumFractionDigits: 2 });
export const numeric = (value: number) => numbers.format(value);
export const measurement = (value: number | null | undefined, unit?: string | null) =>
  isNumber(value) ? [numeric(value), unit].filter(Boolean).join(' ') : `– ${text.states.noData}`;

export const rainfallAmount = (millimetres?: number | null) =>
  isNumber(millimetres) ? `${Math.round(millimetres / 10) * 10} mm` : measurement(null);

export const droughtLevel = (risk?: number | null) =>
  isNumber(risk) ? Math.max(1, Math.min(5, Math.ceil(risk * 5))) : undefined;

export function coordinates({ lon, lat }: Point) {
  return `${Math.abs(lat).toFixed(2)}°${lat < 0 ? 'S' : 'N'}, ${Math.abs(lon).toFixed(2)}°${lon < 0 ? 'W' : 'E'}`;
}

export function distance(km: number) {
  return `${km < 10 ? km.toFixed(1) : Math.round(km)} km`;
}

export function confirmed(value?: string | null): value is string {
  const label = value?.trim().toUpperCase();
  return Boolean(label && label !== 'TBD' && label !== 'PROVISIONAL');
}

export const seasons: readonly Season[] = ['belg', 'kiremt', 'bega'];
export const listSeasons = (values: readonly Season[]) =>
  new Intl.ListFormat('en', { type: 'conjunction' }).format(values.map(value => text.season[value]));

export function rampColour(stops: Ramp, value: number) {
  const t = clamp(value);
  let lower = stops[0];
  if (!lower) return 'var(--muted)';
  for (const upper of stops.slice(1)) {
    const [a, start] = lower;
    const [b, end] = upper;
    if (typeof a !== 'number' || typeof b !== 'number' || typeof start !== 'string' || typeof end !== 'string') break;
    if (t <= b && b > a) {
      const fraction = clamp((t - a) / (b - a));
      const channels = [1, 3, 5].map(i => {
        const from = parseInt(start.slice(i, i + 2), 16);
        const to = parseInt(end.slice(i, i + 2), 16);
        return Math.round(from + (to - from) * fraction);
      });
      return `rgb(${channels.join(', ')})`;
    }
    lower = upper;
  }
  return typeof lower[1] === 'string' ? lower[1] : 'var(--muted)';
}

export function gradient(stops: Ramp) {
  return `linear-gradient(90deg in srgb, ${stops.map(([position, colour]) => `${colour} ${Number(position) * 100}%`).join(', ')})`;
}

export type RangeValues = {
  value?: number | null; unit?: string | null; a?: number | null; b?: number | null; c?: number | null; d?: number | null;
  idealMin?: number | null; idealMax?: number | null; status?: 'low' | 'optimal' | 'high' | null;
};

export function rangeWindow({ a, b, c, d, idealMin, idealMax }: RangeValues) {
  const hasLow = isNumber(idealMin);
  const hasHigh = isNumber(idealMax);
  // For an open end, give the ideal zone a display span as wide as
  // the supplied transition. This is a drawing bound, never a threshold.
  const low = hasLow ? a : hasHigh && isNumber(b) ? idealMax - (b - idealMax) : undefined;
  const high = hasHigh && hasLow ? d : hasHigh ? b : hasLow && isNumber(a) ? idealMin + (idealMin - a) : undefined;
  if (!isNumber(low) || !isNumber(high) || high <= low) return null;
  const percent = (v: number) => clamp((v - low) / (high - low)) * 100;
  return { low, high, hasLow, hasHigh, idealStart: hasLow ? percent(idealMin) : 0,
    idealEnd: hasHigh ? percent(c ?? idealMax) : 100, percent };
}
