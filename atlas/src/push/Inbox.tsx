import './inbox.css';
import { useEffect, useState, useRef } from 'react';
import { userStorage } from '../auth/storage';
import { settingsApi } from '../cloud/settingsApi';
import { currentSubscription } from './webPush';

interface Notice { eventId: string; title: string; body: string; url: string }
interface Offer extends Notice { ticket: string }
const changed = 'atlas-inbox-preference';
const call = <T,>(action: string, payload = {}, signal?: AbortSignal) =>
  settingsApi<T>('push.inbox.' + action, payload, signal);

// Web Locks serialize first-use identity creation across this installation's tabs.
async function browserIdentity() {
  if (!navigator.locks) return null;
  return navigator.locks.request('atlas-inbox-device', () => {
    let id = userStorage.getItem('inbox-device');
    if (!id) { id = crypto.randomUUID(); userStorage.setItem('inbox-device', id); }
    return id;
  });
}

function chartLink(notice: Notice) {
  const url = new URL(notice.url);
  return url.pathname + url.search + url.hash;
}

/** Mounted within one authenticated account epoch. Visibility changes invalidate in-flight offers. */
export function ForegroundInbox() {
  const reminder = useRef<HTMLElement>(null);
  const [enabled, setEnabled] = useState(false);
  const [offer, setOffer] = useState<(Offer & { endpoint: string | null; browserId: string | null }) | null>(null);
  useEffect(() => {
    let sequence = 0;
    const refresh = () => {
      const request = ++sequence;
      void call<{ enabled: boolean }>('status').then(pref => {
        if (request === sequence) setEnabled(pref?.enabled === true);
      }).catch(() => {});
    };
    refresh();
    window.addEventListener(changed, refresh);
    window.addEventListener('online', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      sequence++;
      window.removeEventListener(changed, refresh);
      window.removeEventListener('online', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, []);
  useEffect(() => {
    if (!enabled) return;
    let stop = () => {};
    const restart = () => {
      stop();
      setOffer(null);
      if (document.visibilityState !== 'visible' || !navigator.onLine) return;
      const controller = new AbortController();
      let timer: ReturnType<typeof setTimeout>;
      stop = () => { controller.abort(); clearTimeout(timer); };
      const poll = async () => {
        const started = performance.now();
        try {
          const endpoint = (await currentSubscription())?.endpoint ?? null;
          const browserId = endpoint ? null : await browserIdentity();
          const next = await call<Offer | null>('claim', { endpoint, browserId }, controller.signal);
          if (next?.ticket && !controller.signal.aborted && document.visibilityState === 'visible'
              && performance.now() - started < 3000) setOffer({ ...next, endpoint, browserId });
        } catch { /* Losing this connection leaves push delivery eligible. */ }
        if (!controller.signal.aborted) timer = setTimeout(poll, 1500);
      };
      void poll();
    };
    restart();
    document.addEventListener('visibilitychange', restart);
    window.addEventListener('online', restart);
    window.addEventListener('offline', restart);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', restart);
      window.removeEventListener('online', restart);
      window.removeEventListener('offline', restart);
    };
  }, [enabled]);
  useEffect(() => {
    if (!enabled || !offer) return;
    window.dispatchEvent(new Event('atlas-inbox-refresh'));
    const controller = new AbortController();
    // A frame between callbacks lets the committed reminder paint before acknowledging it.
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        const box = reminder.current?.getBoundingClientRect();
        const visibleContent = box && document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
        if (visibleContent && reminder.current?.contains(visibleContent) && document.visibilityState === 'visible' && navigator.onLine)
          void call('shown', { eventId: offer.eventId, ticket: offer.ticket, endpoint: offer.endpoint, browserId: offer.browserId }, controller.signal).catch(() => {});
      });
    });
    return () => { cancelAnimationFrame(frame); controller.abort(); };
  }, [offer, enabled]);
  if (!enabled || !offer) return null;
  return <aside ref={reminder} className="atlas-inbox-toast" role="status" aria-label="站內提醒">
    <a href={chartLink(offer)}>{offer.title}<small>{offer.body}</small></a>
    <button onClick={() => setOffer(null)} aria-label="關閉站內提醒">×</button>
  </aside>;
}

export function InboxSettings() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [unread, setUnread] = useState<Notice[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    const refresh = () => {
      void Promise.all([call<{ enabled: boolean }>('status', {}, controller.signal),
        call<Notice[]>('unread', {}, controller.signal)]).then(([pref, rows]) => {
        if (!controller.signal.aborted) { setEnabled(pref.enabled); setUnread(rows); setError(''); }
      }).catch(() => { if (!controller.signal.aborted) setError('無法載入站內通知。'); });
    };
    refresh();
    window.addEventListener('online', refresh);
    window.addEventListener('focus', refresh);
    const resume = () => { if (document.visibilityState === 'visible') refresh(); };
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('atlas-inbox-refresh', refresh);
    return () => {
      controller.abort();
      window.removeEventListener('online', refresh);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', resume);
      window.removeEventListener('atlas-inbox-refresh', refresh);
    };
  }, []);
  const toggle = async (value: boolean) => {
    setBusy(true);
    try {
      const pref = await call<{ enabled: boolean }>('save', { enabled: value });
      setEnabled(pref.enabled);
      window.dispatchEvent(new Event(changed));
      setError('');
    } catch { setError('無法儲存站內通知設定。'); }
    finally { setBusy(false); }
  };
  return <>
    <label className="push-toggle">使用 Atlas 時優先顯示站內通知
      <input type="checkbox" checked={enabled === true} disabled={busy || enabled === null}
        onChange={event => void toggle(event.target.checked)} />
    </label>
    {!!unread?.length && <section aria-label="未讀站內通知"><h4>未讀站內通知</h4><ul>
      {unread.map(item => <li key={item.eventId}><a href={chartLink(item)}>{item.title}</a>
        <button onClick={() => void call('read', { eventId: item.eventId }).then(() =>
          window.dispatchEvent(new Event('atlas-inbox-refresh'))).catch(() => setError('無法標為已讀。'))}>標為已讀</button>
      </li>)}
    </ul></section>}
    {error && <p role="alert">{error}</p>}
  </>;
}
