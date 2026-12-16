import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import type { CSSProperties, RefObject } from 'react';
import { createPortal } from 'react-dom';
import type { LocatedReport, Mode } from '../api/client';
import { clamp } from '../format';
import { text } from '../text';

type Step = keyof typeof text.tutorial.steps;
const stepsByMode: Record<Mode, readonly Step[]> = {
  soil: ['explorerLayers', 'moreFactors', 'climate'],
  viability: ['terrain', 'explorerSwitch'],
};
const keyFor = (mode: Mode) => `crop-viability-tutorial-v3:${mode}`;
const INTRO_KEY = 'crop-viability-tutorial-v3:intro';

function hasFinished(mode: Mode) {
  try { return localStorage.getItem(keyFor(mode)) === 'done'; }
  catch { return false; }
}

function hasSeenIntro() {
  try { return localStorage.getItem(INTRO_KEY) === 'done'; }
  catch { return false; }
}

function remember(key: string) {
  try { localStorage.setItem(key, 'done'); }
  catch { /* Still remember completion in this session if storage is unavailable. */ }
}

function findTarget(pane: HTMLElement, step: Step) {
  // Some steps point at controls outside the report pane, such as the mode switch or map toolbar.
  return pane.querySelector<HTMLElement>(`[data-tour-target="${step}"]`)
    ?? document.querySelector<HTMLElement>(`[data-tour-target="${step}"]`);
}

type Rect = { left: number; top: number; width: number; height: number };
type Clip = { left: number; top: number; right: number; bottom: number };
type Side = 'left' | 'right' | 'top' | 'bottom';
type Placement = { left: number; top: number; arrow: Side | 'none'; offset: number };

function visibleSpotlight(target: DOMRect, pane: Clip, width: number, height: number): Rect | undefined {
  const padding = 5;
  const left = Math.max(0, pane.left, target.left - padding);
  const top = Math.max(0, pane.top, target.top - padding);
  const right = Math.min(width, pane.right, target.right + padding);
  const bottom = Math.min(height, pane.bottom, target.bottom + padding);
  if (right > left && bottom > top) return { left, top, width: right - left, height: bottom - top };
}

function positionCard(spotlight: Rect, card: DOMRect, width: number, height: number): Placement {
  const margin = 12;
  const gap = 14;
  const right = spotlight.left + spotlight.width;
  const bottom = spotlight.top + spotlight.height;
  const centreX = spotlight.left + spotlight.width / 2;
  const centreY = spotlight.top + spotlight.height / 2;
  const above = spotlight.top - margin - gap;
  const below = height - bottom - margin - gap;
  // Prefer the map area to the left of the desktop report, or the space
  // above the target when the report is a full-width mobile sheet.
  const side: Side = spotlight.left - margin - gap >= card.width ? 'left'
    : above >= card.height ? 'top'
    : width - right - margin - gap >= card.width ? 'right'
    : below >= card.height || below > above ? 'bottom' : 'top';
  const left = clamp(side === 'left' ? spotlight.left - card.width - gap : side === 'right' ? right + gap : centreX - card.width / 2,
    margin, Math.max(margin, width - margin - card.width));
  const top = clamp(side === 'top' ? spotlight.top - card.height - gap : side === 'bottom' ? bottom + gap : centreY - card.height / 2,
    margin, Math.max(margin, height - margin - card.height));
  if (side === 'left' || side === 'right') {
    return { left, top, arrow: side === 'left' ? 'right' : 'left', offset: clamp(centreY - top, 14, card.height - 14) };
  }
  return { left, top, arrow: side === 'top' ? 'bottom' : 'top', offset: clamp(centreX - left, 14, card.width - 14) };
}

type Session = { mode: Mode; steps: readonly Step[]; index: number; report?: LocatedReport };

export function ReportTutorial({ mode, report, ready, pane, setExpanded, onIntroChange }: {
  mode: Mode; report?: LocatedReport; ready: boolean; pane: RefObject<HTMLDivElement | null>;
  setExpanded: (expanded: boolean) => void; onIntroChange?: (active: boolean) => void;
}) {
  const [finished, setFinished] = useState(() => ({ soil: hasFinished('soil'), viability: hasFinished('viability') }));
  const [introDone, setIntroDone] = useState(hasSeenIntro);
  const [session, setSession] = useState<Session>();
  const active = session?.mode === mode ? session : undefined;
  const done = finished[mode];

  useEffect(() => {
    if (done || active || !ready) return;
    const scroller = pane.current;
    if (!scroller) return;
    const base = stepsByMode[mode];
    let steps: readonly Step[];
    if (!introDone && !report) {
      // The first step asks the user to click the map, so show it before a report exists.
      steps = ['clickMap', ...base];
      if (!findTarget(scroller, 'clickMap')) return;
    } else {
      if (!introDone) {
        remember(INTRO_KEY);
        setIntroDone(true);
      }
      if (!report || !base.every(step => findTarget(scroller, step))) return;
      steps = base;
    }
    const firstStep: Session = { mode, steps, index: 0, report };
    let frame = 0;
    function schedule() {
      window.cancelAnimationFrame(frame);
      // Let existing modals, especially the chickpea warning, open first.
      frame = window.requestAnimationFrame(() => {
        const current = pane.current;
        if (!current || document.querySelector('dialog[open]')) return;
        if (steps[0] === 'clickMap' ? !findTarget(current, 'clickMap')
          : !steps.every(step => findTarget(current, step))) return;
        setExpanded(true);
        setSession(firstStep);
      });
    }
    schedule();
    document.addEventListener('close', schedule, true);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener('close', schedule, true);
    };
  }, [active, done, introDone, mode, pane, ready, report, setExpanded]);

  useEffect(() => {
    if (!active || active.steps[active.index] !== 'clickMap' || !report) return;
    if (!introDone) {
      remember(INTRO_KEY);
      setIntroDone(true);
    }
    setSession({ ...active, index: active.index + 1, report });
  }, [active, introDone, report]);

  const introVisible = Boolean(active && active.steps[active.index] === 'clickMap');
  useEffect(() => {
    onIntroChange?.(introVisible);
    return () => onIntroChange?.(false);
  }, [introVisible, onIntroChange]);

  if (!active || done) return null;

  function finish() {
    remember(keyFor(mode));
    remember(INTRO_KEY);
    setFinished(value => ({ ...value, [mode]: true }));
    setIntroDone(true);
    setSession(undefined);
  }

  return <SpotlightTutorial key={mode} mode={mode} step={active.steps[active.index]} index={active.index}
    total={active.steps.length} pane={pane} skip={finish}
    advance={() => active.index + 1 === active.steps.length ? finish() : setSession({ ...active, index: active.index + 1 })} />;
}

function SpotlightTutorial({ mode, step, index, total, pane, advance, skip }: {
  mode: Mode; step: Step; index: number; total: number; pane: RefObject<HTMLDivElement | null>; advance: () => void; skip: () => void;
}) {
  const modal = useRef<HTMLDialogElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const description = useId();
  const [layout, setLayout] = useState<{ spotlight: Rect; placement: Placement }>();
  const positioned = Boolean(layout);
  const copy = text.tutorial.steps[step];
  const intro = step === 'clickMap';

  useLayoutEffect(() => {
    const dialog = modal.current;
    if (intro) dialog?.show();
    else dialog?.showModal();
    return () => dialog?.close();
  }, [intro]);

  useLayoutEffect(() => {
    const scroller = pane.current;
    const target = scroller && findTarget(scroller, step);
    const card = popover.current;
    if (!scroller || !target || !card) return;

    const inPane = scroller.contains(target);
    function reveal() {
      if (!scroller || !target || !inPane) return;
      const bounds = scroller.getBoundingClientRect();
      const focus = target.getBoundingClientRect();
      scroller.scrollTop += focus.top - bounds.top - Math.max(0, (bounds.height - focus.height) / 2);
    }
    function measure() {
      if (!scroller || !target || !card) return;
      const width = window.innerWidth;
      const height = window.innerHeight;
      if (intro) {
        const rect = target.getBoundingClientRect();
        const box = card.getBoundingClientRect();
        const left = clamp(rect.left + rect.width / 2 - box.width / 2, 12, Math.max(12, width - 12 - box.width));
        const top = clamp(rect.top + rect.height / 2 - box.height / 2, 12, Math.max(12, height - 12 - box.height));
        setLayout({ spotlight: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
          placement: { left, top, arrow: 'none', offset: 0 } });
        return;
      }
      const clip: Clip = inPane
        ? scroller.getBoundingClientRect()
        : { left: 0, top: 0, right: width, bottom: height };
      let spotlight = visibleSpotlight(target.getBoundingClientRect(), clip, width, height);
      if (!spotlight) {
        reveal();
        spotlight = visibleSpotlight(target.getBoundingClientRect(), clip, width, height);
      }
      if (spotlight) setLayout({ spotlight, placement: positionCard(spotlight, card.getBoundingClientRect(), width, height) });
    }

    reveal();
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(scroller);
    observer.observe(card);
    scroller.addEventListener('scroll', measure, { passive: true });
    window.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      scroller.removeEventListener('scroll', measure);
      window.removeEventListener('resize', measure);
    };
  }, [intro, pane, step]);

  useEffect(() => {
    if (positioned && !intro) next.current?.focus({ preventScroll: true });
  }, [intro, step, positioned]);

  const style = layout && { left: layout.placement.left, top: layout.placement.top,
    '--tour-arrow-offset': `${layout.placement.offset}px` } as CSSProperties;
  return createPortal(<dialog ref={modal} className={`report-tutorial${intro ? ' report-tutorial--intro' : ''}`}
    aria-label={text.tutorial.name(text.tabs[mode])}
    aria-describedby={description} onCancel={event => { event.preventDefault(); skip(); }}>
    {!intro && layout && <div className="tour-spotlight" aria-hidden="true" style={layout.spotlight} />}
    <div className="tour-card" ref={popover} data-arrow={layout?.placement.arrow} style={style}>
      <div className="tour-card__content">
        <div aria-live="polite">
          <p className="eyebrow">{text.tutorial.progress(index + 1, total)}</p>
          <h2>{copy.heading}</h2>
          <p id={description}>{copy.description}</p>
        </div>
        <div className="tour-card__actions">
          <button className="text-button" type="button" onClick={skip}>{text.tutorial.skip}</button>
          {!intro && <button className="primary-button" type="button" ref={next} onClick={advance}>
            {index + 1 === total ? text.tutorial.finish : text.tutorial.next}
          </button>}
        </div>
      </div>
    </div>
  </dialog>, document.body);
}
