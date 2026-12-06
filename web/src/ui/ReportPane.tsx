import { useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Mode } from '../api/client';
import { Icon } from './shared';

export function ReportPane({ mode, heading, peek, footer, children }: { mode: Mode; heading: string; peek: ReactNode; footer?: ReactNode; children: ReactNode }) {
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const down = useRef<number | null>(null);
  const dragged = useRef(false);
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
    <div className="report-scroll" id={id} aria-live="polite">{children}</div>
    {footer && <footer className="report-footer">{footer}</footer>}
  </aside>;
}
