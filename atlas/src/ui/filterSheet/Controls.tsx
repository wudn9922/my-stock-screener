import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { formatRange, type FilterRange } from '../../pages/screenerFilters';
import type { TermEditor } from './types';

export function Hint({ children, title = '說明' }: { children: ReactNode; title?: string }) {
  return <details className="fs-details fs-help"><summary>{title}</summary><div className="fs-hint">{children}</div></details>;
}

export function Section({ title, hint, unavailable, notice, children }: { title: string; hint?: ReactNode; unavailable?: string | null; notice?: string | null; children: ReactNode }) {
  return (
    <section className={`fs-section ${unavailable ? 'is-unavailable' : ''}`} aria-label={title}>
      <h3 className="fs-section-title">{title}</h3>
      {notice && <p className="fs-hint fs-coverage">{notice}</p>}
      {unavailable ? <p className="fs-unavailable">{unavailable}</p> : children}
      {hint && !unavailable && <Hint title={`${title}說明`}>{hint}</Hint>}
    </section>
  );
}

export interface ChoiceOption<T extends number> {
  value: T | null;
  label: string;
  /** Not offered: no row of this group has the data (the applied option stays clickable). */
  disabled?: boolean;
  title?: string;
}

/** Single-choice toggle chips; `null` is the 「不限」 option. */
export function Choice<T extends number>({
  label,
  options,
  value,
  onChange,
  compact = false,
}: {
  label: string;
  options: readonly ChoiceOption<T>[];
  value: T | null;
  onChange: (value: T | null) => void;
  /** Tighter chips so a row of six short options fits one line on a phone. */
  compact?: boolean;
}) {
  return (
    <div className={compact ? 'fs-chips compact' : 'fs-chips'} role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          className={`fs-chip ${option.value === value ? 'active' : ''}`}
          aria-pressed={option.value === value}
          disabled={option.disabled}
          title={option.title}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

const MA_SLIDER_LIMIT = 20;

/** Two overlaid range inputs; an end at the slider limit means 「不限」. */
export function RangeSlider({ label, value, onChange }: { label: string; value: FilterRange | undefined; onChange: (value: FilterRange | undefined) => void }) {
  const limit = MA_SLIDER_LIMIT;
  const low = Math.max(-limit, Math.min(limit, value?.min ?? -limit));
  const high = Math.max(-limit, Math.min(limit, value?.max ?? limit));
  const set = (min: number, max: number) => {
    const next = { min: min <= -limit ? null : min, max: max >= limit ? null : max };
    onChange(next.min === null && next.max === null ? undefined : next);
  };
  const percent = (n: number) => ((n + limit) / (2 * limit)) * 100;
  const text = value ? formatRange(value) : '不限';
  return (
    <div className="fs-range">
      <div className="fs-range-head">
        <span>{label}</span>
        <b className={value ? 'set' : ''}>{text}</b>
      </div>
      <div className="fs-range-track">
        <span className="fs-range-zero" style={{ left: `${percent(0)}%` }} aria-hidden="true" />
        <span
          className={`fs-range-fill ${value ? 'set' : ''}`}
          style={{ left: `${percent(low)}%`, right: `${100 - percent(high)}%` }}
          aria-hidden="true"
        />
        <input
          type="range"
          min={-limit}
          max={limit}
          step={1}
          value={low}
          // Overlapping thumbs on the right half: the lower bound must stay reachable.
          style={low >= high && low > 0 ? { zIndex: 2 } : undefined}
          aria-label={`${label} 下限`}
          aria-valuetext={low <= -limit ? '不限' : `${low}%`}
          onChange={(event) => set(Math.min(Number(event.target.value), high), high)}
        />
        <input
          type="range"
          min={-limit}
          max={limit}
          step={1}
          value={high}
          aria-label={`${label} 上限`}
          aria-valuetext={high >= limit ? '不限' : `${high}%`}
          onChange={(event) => set(low, Math.max(Number(event.target.value), low))}
        />
      </div>
      <div className="fs-range-scale" aria-hidden="true">
        <span>≤−{limit}%</span>
        <span>0</span>
        <span>≥+{limit}%</span>
      </div>
    </div>
  );
}

/**
 * A typed number of a growth term (periods, threshold or share). Only a valid value is committed; partial input such
 * as `-` stays on screen with the hint. An empty threshold is 「不限」 (`allowEmpty`).
 */
export function TermInput({
  label,
  value,
  unit,
  min,
  max,
  integer = false,
  allowEmpty = false,
  hint,
  editor,
  onCommit,
}: {
  label: string;
  value: number | null;
  unit: string;
  min: number;
  max: number;
  integer?: boolean;
  allowEmpty?: boolean;
  hint: string;
  editor: TermEditor;
  onCommit: (value: number | null) => void;
}) {
  const errorId = useId();
  const text = editor.value?.text ?? (value === null ? '' : String(value));
  const invalid = editor.value?.invalid ?? false;
  const parse = (raw: string): { ok: true; value: number | null } | { ok: false } => {
    const trimmed = raw.trim();
    if (trimmed === '') return allowEmpty ? { ok: true, value: null } : { ok: false };
    const number = Number(trimmed);
    if (!Number.isFinite(number) || (integer && !Number.isInteger(number)) || number < min || number > max) return { ok: false };
    return { ok: true, value: number };
  };
  return (
    <label className={`fs-term-input ${invalid ? 'is-invalid' : ''}`}>
      <input
        type="text"
        inputMode="decimal"
        enterKeyHint="done"
        placeholder={allowEmpty ? '不限' : undefined}
        value={text}
        aria-label={label}
        aria-invalid={invalid}
        aria-describedby={invalid ? errorId : undefined}
        onChange={(event) => {
          const next = event.target.value.replace(/[^\d.+-]/g, '').slice(0, 7);
          const parsed = parse(next);
          editor.change({ text: next, invalid: !parsed.ok });
          if (parsed.ok && parsed.value !== value) onCommit(parsed.value);
        }}
      />
      <span className="fs-unit">{unit}</span>
      {invalid && <span id={errorId} className="fs-term-error">{hint}</span>}
    </label>
  );
}

/** A block that opens with a button (aria-expanded). Closed by default; its applied conditions stay visible in the head. */
export function Disclosure({
  id,
  title,
  count,
  summary,
  children,
}: {
  id: string;
  title: string;
  /** Applied conditions in the block (shown as a count in the head). */
  count: number;
  summary: string | null;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="fs-disclosure">
      <button type="button" className="fs-disclosure-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen((value) => !value)}>
        <span className="fs-disclosure-title">{title}</span>
        <span className="fs-disclosure-end">
          {count > 0 && <span className="fs-disclosure-count">已啟用 {count} 項</span>}
          <ChevronDown size={18} aria-hidden="true" className={`fs-chevron ${open ? 'open' : ''}`} />
        </span>
      </button>
      {!open && count > 0 && summary && <p className="fs-hint fs-disclosure-summary">{summary}</p>}
      <div id={id} className="fs-disclosure-body" hidden={!open}>
        {children}
      </div>
    </div>
  );
}
