import { Activity, Suspense, useEffect, useId, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Calculator, X } from 'lucide-react';
import { usePageActive } from '../app/pageActivity';
import './entryWindow.css';

export const ENTRY_TITLE = '進場模擬計算器';

/**
 * The calculator's button and its small window. The form mounts on first use and is then only suspended,
 * so closing the window (button, Esc, a tap beside it or dragging the sheet down) keeps the draft.
 */
export function EntryWindow({ subject, children }: { subject: string; children: ReactNode }) {
  const [open, setOpen] = useState<boolean | null>(null);
  const active = usePageActive();
  // Leaving a kept page closes its window instead of leaving it over the next page.
  if (!active && open) setOpen(false);
  return <>
    <button type="button" className="ghost-button entry-open" aria-haspopup="dialog" onClick={() => setOpen(true)}><Calculator size={16} aria-hidden="true" />{ENTRY_TITLE}</button>
    {open !== null && <EntryDialog subject={subject} open={open && active} onClose={() => setOpen(false)}>{children}</EntryDialog>}
  </>;
}

function EntryDialog({ subject, open, onClose, children }: { subject: string; open: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null), panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  /** A press that starts on an input and ends beside the window (selecting text) is not a tap beside it. */
  const pressedBeside = useRef(false);
  useEffect(() => {
    const dialog = ref.current!;
    if (!open) return;
    dialog.showModal();
    // The phone keyboard shrinks and shifts only the visual viewport; the sheet stays above it.
    const viewport = window.visualViewport;
    const fit = () => {
      dialog.style.top = `${viewport?.offsetTop ?? 0}px`;
      dialog.style.height = `${viewport?.height ?? window.innerHeight}px`;
    };
    // The keyboard opens after the input takes focus, so the shrunken sheet has to bring that input back into view.
    const resized = () => {
      fit();
      const field = document.activeElement;
      if (field?.matches('input, select') && dialog.contains(field)) field.scrollIntoView({ block: 'nearest' });
    };
    fit();
    viewport?.addEventListener('resize', resized);
    viewport?.addEventListener('scroll', fit);
    window.addEventListener('resize', resized);
    return () => {
      viewport?.removeEventListener('resize', resized);
      viewport?.removeEventListener('scroll', fit);
      window.removeEventListener('resize', resized);
      dialog.close();
    };
  }, [open]);

  const drag = useRef<{ id: number; y: number; dy: number } | null>(null);
  const grab = (event: ReactPointerEvent<HTMLDivElement>) => {
    drag.current = { id: event.pointerId, y: event.clientY, dy: 0 };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const pull = (event: ReactPointerEvent<HTMLDivElement>) => {
    const state = drag.current;
    if (!state || state.id !== event.pointerId || !panel.current) return;
    state.dy = Math.max(0, event.clientY - state.y);
    panel.current.style.transform = `translateY(${state.dy}px)`;
  };
  const release = () => {
    const state = drag.current;
    drag.current = null;
    if (panel.current) panel.current.style.transform = '';
    if (state && state.dy > 90) onClose();
  };
  return createPortal(
    <dialog ref={ref} className="entry-window" aria-labelledby={titleId}
      onKeyDown={event => event.stopPropagation()}
      onCancel={event => { event.preventDefault(); onClose(); }}
      onPointerDown={event => { pressedBeside.current = event.target === event.currentTarget; }}
      onClick={event => { event.stopPropagation(); if (pressedBeside.current && event.target === event.currentTarget) onClose(); }}>
      <div ref={panel} className="entry-panel">
        <div className="entry-handle" aria-hidden="true" onPointerDown={grab} onPointerMove={pull} onPointerUp={release} onPointerCancel={release}><span /></div>
        <header>
          <h2 id={titleId}>{ENTRY_TITLE}<small>{subject}</small></h2>
          <button type="button" className="icon-button" aria-label="關閉計算器" onClick={onClose}><X size={18} /></button>
        </header>
        <Activity mode={open ? 'visible' : 'hidden'}>
          <Suspense fallback={<p className="entry-loading">載入進場計算器…</p>}>{children}</Suspense>
        </Activity>
      </div>
    </dialog>, document.body);
}
