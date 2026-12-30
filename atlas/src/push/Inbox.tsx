import './inbox.css';
import { useCallback, useEffect, useState, useRef, type MouseEvent } from 'react';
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

/** A link click is read; painting/dismissing a toast is only display acknowledgment. */
function openNotice(event: MouseEvent<HTMLAnchorElement>, eventId: string, action: (id: string) => Promise<void>) {
  if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const href = event.currentTarget.href;
  event.preventDefault();
  // Never strand the chart link if the network is unavailable.
  let timer: ReturnType<typeof setTimeout> | undefined;
  void Promise.race([action(eventId), new Promise<void>(resolve => { timer = setTimeout(resolve, 2500); })])
    .catch(() => { /* Failing to mark read must not block the chart. */ })
    .finally(() => { clearTimeout(timer); window.location.assign(href); });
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
        try {
          const endpoint = (await currentSubscription())?.endpoint ?? null;
          const browserId = endpoint ? null : await browserIdentity();
          const next = await call<Offer | null>('claim', { endpoint, browserId }, controller.signal);
          if (next?.ticket && !controller.signal.aborted && document.visibilityState === 'visible') setOffer({ ...next, endpoint, browserId });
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
    <a href={chartLink(offer)} onClick={event => openNotice(event, offer.eventId, async id => {
      const result = await call<boolean>('read', { eventId: id });
      if (result === true) window.dispatchEvent(new Event('atlas-inbox-refresh'));
    })}>{offer.title}<small>{offer.body}</small></a>
    <button onClick={() => setOffer(null)} aria-label="關閉站內提醒">×</button>
  </aside>;
}

export function InboxSettings() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [unread, setUnread] = useState<Notice[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusFailed, setStatusFailed] = useState(false);
  const [unreadFailed, setUnreadFailed] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [readFailed, setReadFailed] = useState(false);
  const [reading, setReading] = useState(false);
  const session = useRef<AbortSignal | null>(null);
  const statusVersion = useRef(0);
  const unreadVersion = useRef(0);

  const loadStatus = useCallback(async () => {
    const signal = session.current;
    if (!signal || signal.aborted) return;
    const version = ++statusVersion.current;
    try {
      const pref = await call<{ enabled: boolean }>('status', {}, signal);
      if (signal.aborted || version !== statusVersion.current) return;
      if (typeof pref?.enabled !== 'boolean') throw new Error('Invalid inbox preference');
      setEnabled(pref.enabled);
      setStatusFailed(false);
    } catch {
      if (!signal.aborted && version === statusVersion.current) setStatusFailed(true);
    }
  }, []);
  const loadUnread = useCallback(async () => {
    const signal = session.current;
    if (!signal || signal.aborted) return;
    const version = ++unreadVersion.current;
    try {
      const rows = await call<Notice[]>('unread', {}, signal);
      if (signal.aborted || version !== unreadVersion.current) return;
      if (!Array.isArray(rows)) throw new Error('Invalid unread list');
      setUnread(rows);
      setUnreadFailed(false);
    } catch {
      if (!signal.aborted && version === unreadVersion.current) setUnreadFailed(true);
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    session.current = controller.signal;
    const refresh = () => { void loadStatus(); void loadUnread(); };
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
  }, [loadStatus, loadUnread]);
  const toggle = async (value: boolean) => {
    const signal = session.current;
    if (!signal || signal.aborted) return;
    setBusy(true);
    setSaveFailed(false);
    try {
      const pref = await call<{ enabled: boolean }>('save', { enabled: value }, signal);
      if (signal.aborted) return;
      if (typeof pref?.enabled !== 'boolean') throw new Error('Invalid inbox preference');
      // Invalidate every status read started before this write completed, including focus refreshes.
      statusVersion.current++;
      setEnabled(pref.enabled);
      setStatusFailed(false);
      window.dispatchEvent(new Event(changed));
    } catch {
      if (!signal.aborted) setSaveFailed(true);
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  };
  const markRead = async (eventId?: string) => {
    const signal = session.current;
    if (!signal || signal.aborted) return;
    try {
      setReading(true);
      const result = await (eventId ? call<boolean>('read', { eventId }, signal) : call<boolean>('readAll', {}, signal));
      if (result !== true) throw new Error('Inbox read was not confirmed');
      if (signal.aborted) return;
      setReadFailed(false);
      window.dispatchEvent(new Event('atlas-inbox-refresh'));
    } catch {
      if (!signal.aborted) setReadFailed(true);
    } finally {
      if (!signal.aborted) setReading(false);
    }
  };
  return <>
    <label className="push-toggle">使用 Atlas 時優先顯示站內通知
      <input type="checkbox" checked={enabled === true} disabled={busy || enabled === null || statusFailed}
        onChange={event => void toggle(event.target.checked)} />
    </label>
    {statusFailed && <>
      <p role="alert" className="push-error">無法載入站內通知設定。</p>
      <button type="button" onClick={loadStatus}>重試載入站內通知設定</button>
    </>}
    {saveFailed && <p role="alert" className="push-error">無法儲存站內通知設定。</p>}
    {(unreadFailed || readFailed || unread.length > 0) && <section className="atlas-inbox-unread" aria-label="未讀站內通知">
      <h4>未讀站內通知</h4>
      {unreadFailed && <>
        <p role="alert" className="push-error">無法載入未讀站內通知。</p>
        <button type="button" onClick={loadUnread}>重試載入未讀通知</button>
      </>}
      {unread.length > 0 && <>
        <button type="button" disabled={reading} onClick={() => void markRead()}>全部標為已讀</button>
        <ul>{unread.map(item => <li key={item.eventId}>
          <a href={chartLink(item)} onClick={event => openNotice(event, item.eventId, markRead)}>{item.title}<small>{item.body}</small></a>
          <button type="button" disabled={reading} onClick={() => void markRead(item.eventId)}>標為已讀</button>
        </li>)}</ul>
      </>}
      {readFailed && <p role="alert" className="push-error">無法標為已讀。</p>}
    </section>}
  </>;
}
