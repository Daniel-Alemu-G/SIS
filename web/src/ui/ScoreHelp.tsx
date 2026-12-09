import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { text } from '../text';
import { Icon } from './shared';

export function ScoreHelp({ label, description, children }: { label: string; description: string; children: ReactNode }) {
  const [shownBy, setShownBy] = useState<'hover' | 'button' | null>(null);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const open = shownBy !== null;

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setShownBy(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (root.current?.contains(document.activeElement)) trigger.current?.focus();
      setShownBy(null);
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return <div className="score-help" ref={root}
    onPointerLeave={() => {
      if (!root.current?.contains(document.activeElement)) setShownBy(value => value === 'hover' ? null : value);
    }} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) setShownBy(null);
    }}>
    {children}
    <button ref={trigger} className="score-help__button" type="button" aria-label={label} aria-expanded={open} aria-controls={id}
      onPointerEnter={event => { if (event.pointerType === 'mouse') setShownBy(value => value ?? 'hover'); }}
      onClick={() => setShownBy(value => value === 'button' ? null : 'button')}>
      <Icon name="info" />
    </button>
    {/* This disclosure can contain links, unlike an ARIA tooltip. */}
    <div className="score-help__popover" id={id} role="region" aria-label={label} hidden={!open}>
      <p>{description}</p>
      <a href="/methodology" aria-disabled="true" onClick={event => event.preventDefault()} onAuxClick={event => event.preventDefault()}>
        {text.scoreHelp.methodologyLink}
      </a>
    </div>
  </div>;
}

export function ScoreQuality({ tier, label, explain }: { tier?: string | null; label?: string | null; explain?: boolean }) {
  if (!tier || !label) return null;
  return <div className="score-quality small muted" data-tier={tier}>
    {explain ? <ScoreHelp {...text.scoreHelp.dataQuality}><p>{label}</p></ScoreHelp> : <p>{label}</p>}
  </div>;
}
