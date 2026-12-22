import { useContext, type Ref } from 'react';
import { createPortal } from 'react-dom';
import { SIGNAL_LABELS, SignalOverviewSlot, signalCardId, type SignalKey } from './signalOverviewSlot';

const KEYS = Object.keys(SIGNAL_LABELS) as SignalKey[];

/** Desktop only: one row of headline numbers above the index cards. Each number opens its card further down. */
export function SignalOverview({ market, ref }: { market: 'tw' | 'us'; ref: Ref<HTMLElement> }) {
  return <nav className="signal-overview" aria-label="訊號總覽" ref={ref}>
    {KEYS.filter(signal => signal !== 'margin' || market === 'tw')
      .map(signal => <div key={signal} data-signal={signal} data-label={SIGNAL_LABELS[signal]} />)}
  </nav>;
}

function openCard(signal: SignalKey) {
  const card = document.getElementById(signalCardId(signal));
  if (!card) return;
  card.scrollIntoView({ block: 'start' });
  card.tabIndex = -1;
  card.focus({ preventScroll: true });
}

/** Rendered by a signal card from the data it already loaded, so the strip never fetches or recalculates. */
export function SignalTile({ signal, value, note, alert = false }: {
  signal: SignalKey; value: string; note?: string; alert?: boolean;
}) {
  const place = useContext(SignalOverviewSlot)?.querySelector(`[data-signal="${signal}"]`);
  return place ? createPortal(<button type="button" className="signal-tile" data-alert={alert ? '' : undefined} onClick={() => openCard(signal)}>
    <span>{SIGNAL_LABELS[signal]}</span><b>{value}</b>{note && <small>{note}</small>}
  </button>, place) : null;
}
