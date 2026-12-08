import { useEffect, useId, useState } from 'react';
import type { FormEvent, KeyboardEvent } from 'react';
import { searchPlaces } from '../api/client';
import type { Bounds, Point, SearchResult } from '../api/client';
import { readCoordinates } from '../state/navigation';
import { text } from '../text';
import { Icon } from './shared';

type SearchState = { query: string; kind: 'loading' | 'error' } | { query: string; kind: 'results'; rows: SearchResult[] };

export function SearchBox({ bounds, onPoint, onWoreda, onOutside }: {
  bounds?: Bounds;
  onPoint: (point: Point) => void;
  onWoreda: (woreda: Extract<SearchResult, { type: 'woreda' }>) => void;
  onOutside: () => void;
}) {
  const [value, setValue] = useState('');
  const [engaged, setEngaged] = useState(false);
  const [result, setResult] = useState<SearchState>();
  const [active, setActive] = useState(-1);
  const id = useId();
  const query = value.trim();
  const coordinates = readCoordinates(query, bounds);
  const show = engaged && query.length >= 2 && coordinates === null;
  const current = result?.query === query ? result : undefined;
  const rows = current?.kind === 'results' ? current.rows : [];

  useEffect(() => {
    if (!show) return;
    const run = new AbortController();
    const timer = window.setTimeout(() => {
      setResult({ query, kind: 'loading' });
      searchPlaces(query, run.signal).then(rows => {
        if (!run.signal.aborted) setResult({ query, kind: 'results', rows });
      }).catch(() => {
        if (!run.signal.aborted) setResult({ query, kind: 'error' });
      });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      run.abort();
    };
  }, [show, query]);

  function choose(row: SearchResult) {
    setValue(row.name ?? '');
    setEngaged(false);
    setActive(-1);
    if (row.type === 'woreda') onWoreda(row);
    else if (typeof row.lon === 'number' && typeof row.lat === 'number') onPoint({ lon: row.lon, lat: row.lat });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (coordinates) {
      if (!bounds) return;
      setEngaged(false);
      if (coordinates.point) onPoint(coordinates.point);
      else onOutside();
    } else if (show && rows.length) {
      choose(rows[active] ?? rows[0]);
    } else {
      setEngaged(true);
    }
  }

  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      setEngaged(false);
      setActive(-1);
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    if (!show && !coordinates && query.length >= 2) setEngaged(true);
    if (!rows.length || !show) return;
    event.preventDefault();
    const next = event.key === 'ArrowDown' ? (active + 1) % rows.length : (active <= 0 ? rows.length - 1 : active - 1);
    setActive(next);
    document.getElementById(`${id}-${next}`)?.scrollIntoView({ block: 'nearest' });
  }

  return <form className="search" role="search" onSubmit={submit} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setEngaged(false);
  }}>
    <div className="search__field">
      <button type="submit" aria-label={text.search.label}><Icon name="search" /></button>
      <input role="combobox" aria-label={text.search.label} aria-autocomplete="list" aria-expanded={show}
        aria-controls={id} aria-activedescendant={show && rows[active] ? `${id}-${active}` : undefined}
        autoComplete="off" maxLength={120} value={value} placeholder={text.search.placeholder}
        onFocus={() => setEngaged(true)} onChange={event => {
          setValue(event.target.value);
          setResult(undefined);
          setActive(-1);
          setEngaged(true);
        }} onKeyDown={keyboard} />
    </div>
    <div className="search__popup" hidden={!show}>
      <ul className="search__list" id={id} role="listbox" aria-label={text.search.label}>
        {rows.map((row, i) => <li role="option" id={`${id}-${i}`} key={row.type === 'woreda' ? row.pcode ?? i : row.source_id}
          aria-selected={i === active} onMouseDown={event => event.preventDefault()} onClick={() => choose(row)}>
          <Icon name={row.type === 'woreda' ? 'boundary' : 'pin'} />
          <span><strong>{row.name}</strong> <span className="search__type">{row.type === 'woreda' ? text.search.woreda : text.search.centre}</span>
            {Boolean(row.parents?.length) && <small>{row.parents?.join(' · ')}</small>}</span>
        </li>)}
      </ul>
      {rows.some(row => row.type === 'administrative_centre') && <p className="search__message">{text.search.hint}</p>}
      {!rows.length && <p className="search__message" role="status">
        {current?.kind === 'error' ? text.search.unavailable : current?.kind === 'results' ? text.search.empty : text.search.loading}
      </p>}
    </div>
  </form>;
}
