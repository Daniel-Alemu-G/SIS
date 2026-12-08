import { useEffect, useRef, useState } from 'react';
import { ApiError, getPoint } from '../api/client';
import type { LocatedReport, Point } from '../api/client';
import { text } from '../text';
import { pointKey } from './navigation';
import type { Variant } from './pointCache';
import { PointCache, variantKey } from './pointCache';

export type Target = { point: Point; attempt?: number };
export type ReportState =
  | { kind: 'empty' }
  | { kind: 'loading'; preview?: LocatedReport; slow: boolean }
  | { kind: 'ready'; report: LocatedReport }
  | { kind: 'error'; message: string };

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 429) return text.states.throttled;
    if (error.status === 400) return text.states.invalidPoint;
  }
  return text.states.requestError;
}

export function usePointReport(
  target: Target | undefined,
  variant: Variant | undefined,
  onReport: (report: LocatedReport, target: Target) => void,
  onOutside: (target: Target) => void,
) {
  const [retryCount, setRetryCount] = useState(0);
  const [view, setView] = useState<{ key: string; state: ReportState }>();
  const [cache] = useState(() => new PointCache());
  const handlers = useRef({ onReport, onOutside });
  handlers.current = { onReport, onOutside };
  const lon = target?.point.lon, lat = target?.point.lat, attempt = target?.attempt;
  const mode = variant?.mode, crop = variant?.crop, version = variant?.version;
  const key = target && variant ? `${variantKey(variant)}:${pointKey(target.point)}:${attempt ?? ''}:${retryCount}` : undefined;

  useEffect(() => {
    if (!key || lon === undefined || lat === undefined || mode === undefined || version === undefined) return;
    const point = { lon, lat };
    const variant = { mode, crop, version };
    const current = { point, attempt };
    const run = new AbortController();
    const show = (state: ReportState) => setView({ key, state });
    const cached = cache.get(point, variant);
    const succeed = (report: LocatedReport) => {
      if (run.signal.aborted) return;
      cache.set(point, variant, report);
      show({ kind: 'ready', report });
      handlers.current.onReport(report, current);
    };
    if (cached.exact) {
      succeed(cached.exact);
      return;
    }
    show({ kind: 'loading', preview: cached.cell, slow: false });
    const timer = window.setTimeout(() => show({ kind: 'loading', preview: cached.cell, slow: true }), 1000);
    getPoint(point, mode, crop, version, run.signal).then(succeed).catch((error: unknown) => {
      if (run.signal.aborted) return;
      if (error instanceof ApiError && error.status === 404 && error.code === 'outside_ethiopia') {
        handlers.current.onOutside(current);
      } else {
        show({ kind: 'error', message: errorMessage(error) });
      }
    }).finally(() => window.clearTimeout(timer));
    return () => {
      window.clearTimeout(timer);
      run.abort();
    };
  }, [key, lon, lat, attempt, mode, crop, version, cache]);

  let state: ReportState = { kind: 'empty' };
  if (key && target && variant) {
    if (view?.key === key) state = view.state;
    else {
      const { exact } = cache.get(target.point, variant);
      state = exact ? { kind: 'ready', report: exact } : { kind: 'loading', slow: false };
    }
  }
  return { state, retry: () => setRetryCount(n => n + 1) };
}
