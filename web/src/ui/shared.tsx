import { useEffect, useId, useState } from 'react';
import type { CSSProperties, ReactNode, RefObject } from 'react';
import { isNumber } from '../api/client';
import type { Ramp } from '../api/client';
import { measurement, rampColour, rangeWindow, scoreClass, scoreNumber } from '../format';
import type { RangeValues } from '../format';
import { text } from '../text';

const paths = {
  search: 'm20 20-4.5-4.5m2-4.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Z',
  chevron: 'm5 9 7 7 7-7',
  pin: 'M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Zm-5 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  boundary: 'm3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Zm6-3v15M15 6v15',
  info: 'M12 11v6m0-10h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
  road: 'M8 3 2.5 21M16 3l5.5 18M12 3v2m0 4v2m0 4v2m0 3v1',
  close: 'm6 6 12 12M18 6 6 18',
  plus: 'M5 12h14m-7-7v14',
  minus: 'M5 12h14',
} as const;

export function Icon({ name, className }: { name: keyof typeof paths; className?: string }) {
  return <svg className={className ?? 'icon'} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d={paths[name]} />
  </svg>;
}

export function NoData() {
  return <span className="muted"><span aria-hidden="true">– </span>{text.states.noData}</span>;
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="empty-state"><Icon name="pin" /><p>{children}</p></div>;
}

export function RequestError({ detail, retry }: { detail: string; retry: () => void }) {
  return <div className="request-error" role="alert"><p>{detail}</p><button className="plain-button" type="button" onClick={retry}>{text.states.retry}</button></div>;
}

export function Skeleton({ slow }: { slow: boolean }) {
  return <div className="plot-loading" role="status">
    {slow ? <p className="loading-line"><span className="spinner" aria-hidden="true" />{text.states.slow}</p> : <span className="visually-hidden">{text.states.loading}</span>}
    <div className="skeleton" aria-hidden="true" /><div className="skeleton skeleton--tall" aria-hidden="true" />
  </div>;
}

export function Badge({ tier, label }: { tier?: string | null; label?: string | null }) {
  return tier && label ? <span className="quality-badge" data-tier={tier}>{label}</span> : null;
}

export function ScoreMark({ value, ramp, tinted }: { value: number; ramp: Ramp; tinted?: boolean }) {
  const style = tinted ? { '--score-colour': rampColour(ramp, value) } as CSSProperties : undefined;
  return <span className={`score-mark${tinted ? ' score-mark--tinted' : ''}`} style={style} aria-hidden="true">{scoreNumber(value)}</span>;
}

export function ScoreBar({ value, name, ramp, cutoffs }: { value?: number | null; name: string; ramp: Ramp; cutoffs: number[] }) {
  if (!isNumber(value)) return <span className="score-track" aria-hidden="true" />;
  const score = scoreNumber(value);
  return <span className="score-track" role="meter" aria-label={name} aria-valuemin={0} aria-valuemax={100}
    aria-valuenow={score} aria-valuetext={`${score} / 100 · ${scoreClass(value, cutoffs)}`}>
    <span className="score-track__fill" style={{ width: `${score}%`, background: rampColour(ramp, value) }} />
  </span>;
}

export function RangeBar({ range, name, source, ramp, labels }: { range: RangeValues; name: string; source?: string | null; ramp: Ramp; labels?: boolean }) {
  const window = rangeWindow(range);
  const value = range.value;
  if (!window || !isNumber(value)) return <span className="range-track range-track--missing" aria-hidden="true" />;
  const edge = value < window.low ? text.range.below : value > window.high ? text.range.above : null;
  const position = window.percent(value);
  const tint = (position: number) => `color-mix(in srgb, ${rampColour(ramp, position)} 48%, white)`;
  const gradient = [
    ...(window.hasLow ? [`${tint(0)} 0%`, `${tint(0.5)} ${window.idealStart * 0.52}%`] : []),
    `${tint(1)} ${window.idealStart}%`, `${tint(1)} ${window.idealEnd}%`,
    ...(window.hasHigh ? [`${tint(0.5)} ${(window.idealEnd + 100) / 2}%`, `${tint(0)} 100%`] : []),
  ];
  const status = range.status && text.range[range.status];
  const caption = [measurement(value, range.unit), status, edge, source].filter(Boolean).join(' · ');
  return <span className="range-bar" title={caption}>
    {labels && <span className="range-guide" aria-hidden="true">
      <span>{window.hasLow ? text.range.low : ''}</span><span>{text.range.optimal}</span><span>{window.hasHigh ? text.range.high : ''}</span>
    </span>}
    <span className="range-track" style={{ background: `linear-gradient(90deg, ${gradient.join(', ')})` }}
      role="meter" tabIndex={0} aria-label={name} aria-valuemin={window.low} aria-valuemax={window.high}
      aria-valuenow={Math.max(window.low, Math.min(value, window.high))} aria-valuetext={caption}>
      {edge ? <span className="range-arrow" style={{ left: `${position}%` }} aria-hidden="true">{position === 0 ? '◀' : '▶'}</span>
        : <span className="range-marker" style={{ left: `${position}%` }} aria-hidden="true" />}
    </span>
  </span>;
}

export function useDismiss(open: boolean, root: RefObject<HTMLElement | null>, dismiss: () => void) {
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) dismiss();
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && root.current?.contains(document.activeElement)) dismiss();
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', key);
    };
  }, [open, root, dismiss]);
}

export function InfoChip({ label, children }: { label: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <span className="info-chip">
    <button className="info-chip__button" aria-expanded={open} aria-controls={id} type="button" onClick={() => setOpen(!open)}
      onBlur={() => setOpen(false)} onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }}>{label}<Icon name="info" /></button>
    <span className="info-popover" id={id} hidden={!open}>{children}</span>
  </span>;
}

export function Note({ children }: { children: string }) {
  const id = useId();
  return <span className="inline-note" tabIndex={0} aria-describedby={id}>
    <Icon name="info" /><span id={id} role="tooltip">{children}</span>
  </span>;
}
