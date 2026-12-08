import { isBounds } from '../api/client';
import type { LocatedReport, Mode, Point } from '../api/client';
import { pointKey, withinBounds } from './navigation';

export type Variant = { mode: Mode; crop?: string; version: number };
export const variantKey = ({ mode, crop, version }: Variant) => `${version}:${mode}:${crop ?? ''}`;

type Entry = { variant: string; recent: LocatedReport; exact: Map<string, LocatedReport> };

// Session cache. A 1 km score may be reused within the cell, but a road distance,
// administrative boundary lookup or 90 m measurement is specific to the click.
export class PointCache {
  private entries = new Map<string, Entry>();

  get(point: Point, variant: Variant) {
    for (const entry of this.entries.values()) {
      const box = entry.recent.cell.bbox;
      if (entry.variant !== variantKey(variant) || !isBounds(box) || !withinBounds(point, box)) continue;
      const exact = entry.exact.get(pointKey(point));
      if (exact) return { exact };
      const recent = entry.recent;
      const cell: LocatedReport = {
        ...recent,
        query: { ...recent.query, ...point },
        access: undefined,
        location: recent.location?.method === 'cell_centre' ? recent.location : undefined,
        soil: recent.soil && { ...recent.soil, nearest_sample: undefined },
        terrain: recent.terrain && {
          elevation: recent.terrain.elevation && { ...recent.terrain.elevation, value_m: undefined },
          slope: recent.terrain.slope && { ...recent.terrain.slope, value_deg: undefined, native_value: undefined },
        },
      };
      return { cell };
    }
    return {};
  }

  set(point: Point, variant: Variant, report: LocatedReport) {
    const variantId = variantKey(variant);
    const key = `${variantId}:${report.cell.id}`;
    const exact = this.entries.get(key)?.exact ?? new Map();
    exact.delete(pointKey(point));
    exact.set(pointKey(point), report);
    if (exact.size > 6) exact.delete(exact.keys().next().value!);
    this.entries.delete(key);
    this.entries.set(key, { variant: variantId, recent: report, exact });
    if (this.entries.size > 96) this.entries.delete(this.entries.keys().next().value!);
  }
}
