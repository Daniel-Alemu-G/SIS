import { useId, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { LocatedReport, Mode } from '../api/client';
import { ReportTutorial } from './ReportTutorial';
import { Icon } from './shared';

export type ReportFocus = { readingKey: string; attempt: number };

export function ReportPane({ mode, heading, peek, footer, focus, tutorialReport, tutorialReady, onIntroChange, children }: {
  mode: Mode; heading: string; peek: ReactNode; footer?: ReactNode; focus?: ReportFocus; tutorialReport?: LocatedReport;
  tutorialReady: boolean; onIntroChange?: (active: boolean) => void; children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const down = useRef<number | null>(null);
  const dragged = useRef(false);
  const reportScroll = useRef<HTMLDivElement>(null);
  const readingKey = focus?.readingKey;
  const attempt = focus?.attempt;

  useLayoutEffect(() => {
    if (!readingKey || attempt === undefined) return;
    const pane = reportScroll.current;
    const target = pane?.querySelector<HTMLElement>(`[data-layer-reading="${CSS.escape(readingKey)}"]`);
    if (!pane || !target) return;

    const details = target.closest('details');
    if (details) details.open = true;
    if (pane.clientHeight === 0) setExpanded(true);
    let timer: number | undefined;
    const clearHighlight = () => target.classList.remove('report-reading--highlight');
    const frame = window.requestAnimationFrame(() => {
      const inset = Number.parseFloat(getComputedStyle(pane).paddingTop) || 0;
      const top = pane.scrollTop + target.getBoundingClientRect().top - pane.getBoundingClientRect().top - inset;
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      pane.scrollTo({ top, behavior: reduce ? 'auto' : 'smooth' });
      target.classList.add('report-reading--highlight');
      timer = window.setTimeout(clearHighlight, 2700);
    });
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      clearHighlight();
    };
  }, [readingKey, attempt]);

  return <aside className={`report-panel ${mode === 'soil' ? 'plot-panel' : 'score-panel'}`} aria-label={heading} data-expanded={expanded}>
    <button type="button" className="sheet-toggle" aria-expanded={expanded} aria-controls={id}
      onPointerDown={event => {
        if (event.pointerType === 'mouse') return;
        down.current = event.clientY;
        event.currentTarget.setPointerCapture(event.pointerId);
      }} onPointerUp={event => {
        if (down.current === null) return;
        const delta = event.clientY - down.current;
        down.current = null;
        if (Math.abs(delta) > 24) {
          dragged.current = true;
          setExpanded(delta < 0);
          window.setTimeout(() => { dragged.current = false; }, 300);
        }
      }} onPointerCancel={() => { down.current = null; }} onClick={() => {
        if (dragged.current) { dragged.current = false; return; }
        setExpanded(value => !value);
      }}>
      <span className="sheet-grip" aria-hidden="true" />{heading}<Icon name="chevron" />
    </button>
    <div className="report-peek" aria-live="polite">{peek}</div>
    <div className="report-scroll" id={id} ref={reportScroll} aria-live="polite">{children}</div>
    {footer && <footer className="report-footer">{footer}</footer>}
    <ReportTutorial mode={mode} report={tutorialReport} ready={tutorialReady} pane={reportScroll} setExpanded={setExpanded}
      onIntroChange={onIntroChange} />
  </aside>;
}
