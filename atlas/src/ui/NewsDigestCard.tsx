import { useEffect, useId, useRef, useState } from 'react';
import { fetchBarronsPause, fetchNewsDigest, newsImageUrl, newsSnapshotState, type NewsDigestResult, type NewsImage } from '../report/newsDigest';
import './newsDigest.css';

function NewsThumbnail({ image, onOpen }: { image: NewsImage; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  return <button type="button" aria-label={image.source + (failed ? ' 截圖載入失敗，查看截圖' : ' 放大截圖')} onClick={onOpen}>
    {failed ? <span className="news-thumbnail-error">截圖載入失敗</span> :
      <img loading="lazy" src={newsImageUrl(image.file)} alt={image.source} onError={() => setFailed(true)} />}
  </button>;
}

function ImageViewer({ image, ageLabel, onClose }: { image: NewsImage; ageLabel: string | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const touches = useRef(new Map<number, { x: number; y: number }>());
  const pressed = useRef({ x: 0, y: 0 });
  const pinch = useRef<{ distance: number; zoom: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [failed, setFailed] = useState(false);
  const clamp = (n: number) => Math.max(1, Math.min(5, n));
  useEffect(() => { dialog.current?.showModal(); }, []);
  const reset = () => { setZoom(1); viewport.current?.scrollTo(0, 0); };
  return <dialog ref={dialog} className="news-viewer" aria-label={image.source + ' 新聞截圖'} onCancel={onClose}>
    <div className="news-viewer-toolbar">
      <button disabled={failed} onClick={() => setZoom(n => clamp(n - .5))} aria-label="縮小">－</button>
      <button disabled={failed} onClick={() => setZoom(n => clamp(n + .5))} aria-label="放大">＋</button>
      <button disabled={failed} onClick={reset}>重設</button><button onClick={onClose}>關閉</button>
      <span>{Math.round(zoom * 100)}%</span>
      {ageLabel && <strong>{ageLabel}</strong>}
    </div>
    {failed ? <p className="news-viewer-error" role="status">{image.source} 截圖載入失敗，請關閉後查看其他截圖。</p> :
    <div ref={viewport} className="news-viewer-scroll" onWheel={event => setZoom(n => clamp(n + (event.deltaY < 0 ? .25 : -.25)))}
      onClick={event => {
        // The viewport captures the pointer, so ask what is really under a tap that did not drag the picture.
        if (Math.hypot(event.clientX - pressed.current.x, event.clientY - pressed.current.y) < 10 &&
          document.elementFromPoint(event.clientX, event.clientY) === event.currentTarget) onClose();
      }}
      onPointerDown={event => {
        pressed.current = { x: event.clientX, y: event.clientY };
        const el = event.currentTarget;
        el.setPointerCapture(event.pointerId);
        touches.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (touches.current.size === 2) {
          const [a,b] = [...touches.current.values()];
          pinch.current = { distance: Math.hypot(a!.x-b!.x,a!.y-b!.y), zoom };
          drag.current = null;
        } else drag.current = { x: event.clientX, y: event.clientY, left: el.scrollLeft, top: el.scrollTop };
      }}
      onPointerMove={event => {
        if (!touches.current.has(event.pointerId)) return;
        touches.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (pinch.current && touches.current.size === 2) {
          const [a,b] = [...touches.current.values()];
          setZoom(clamp(pinch.current.zoom * Math.hypot(a!.x-b!.x,a!.y-b!.y) / Math.max(1, pinch.current.distance)));
        } else if (drag.current) {
          event.currentTarget.scrollLeft = drag.current.left + drag.current.x - event.clientX;
          event.currentTarget.scrollTop = drag.current.top + drag.current.y - event.clientY;
        }
      }}
      onPointerUp={event => { touches.current.delete(event.pointerId); drag.current = null; pinch.current = null; }}
      onPointerCancel={event => { touches.current.delete(event.pointerId); drag.current = null; pinch.current = null; }}>
      <img src={newsImageUrl(image.file)} alt={image.source} draggable={false} style={{ width: zoom * 100 + '%' }} onError={() => setFailed(true)} />
    </div>}
  </dialog>;
}

type NewsDigestState = { status: 'loading' } | NewsDigestResult | { status: 'error' };

export function NewsDigestCard() {
  const [load, setLoad] = useState<NewsDigestState>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState('');
  const [image, setImage] = useState<NewsImage | null>(null);
  // Collapsed by default so the digest does not push the market cards down; the report still loads in
  // the background, so opening it is instant.
  const [open, setOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);
  const readIndex = useRef(false);
  const [indexPause, setIndexPause] = useState<string>();
  const bodyId = useId();
  useEffect(() => {
    const controller = new AbortController();
    void fetchNewsDigest(controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if ('images' in data) {
        readIndex.current = true;
        setIndexPause(data.pause);
      }
      setLoad(data);
    }).catch(() => {
      if (!controller.signal.aborted) setLoad({ status: 'error' });
    });
    // Even if an aborted fetch resolves later, only the current attempt may update the card.
    return () => controller.abort();
  }, [attempt]);
  // A failed or slow status file must never block the independently published news.
  // The fallback already read the index; on a healthy digest read it once when first opened.
  useEffect(() => {
    if (!hasOpened || load.status !== 'ready' || readIndex.current) return;
    const controller = new AbortController();
    void fetchBarronsPause(controller.signal).then(message => {
      if (!controller.signal.aborted) {
        readIndex.current = true;
        setIndexPause(message);
      }
    }).catch(() => { /* optional capture status */ });
    return () => controller.abort();
  }, [load.status, hasOpened]);
  const retry = () => {
    setLoad({ status: 'loading' });
    setAttempt(value => value + 1);
  };
  const entries = load.status === 'ready' ? load.entries : null;
  const entry = entries?.find(row => row.generatedAt === selected) ?? entries?.[0];
  const snapshots = entry?.screenshots ?? ('images' in load ? load.images : []);
  const historical = !!entry && entry.generatedAt !== entries?.[0]?.generatedAt;
  const pause = historical ? undefined : load.status === 'ready' ? indexPause : 'pause' in load ? load.pause : undefined;
  const [, refreshClock] = useState(0);
  const now = Date.now();
  const timed = snapshots.map(item => ({ item, ...newsSnapshotState(item, now, historical) }));
  const images = timed.filter(({ display }) => display === 'image');
  const hidden = timed.filter(({ display }) => display !== 'image');
  const viewing = images.find(({ item }) => item === image);
  // An open card or viewer can cross 36h without another render. Update only at the
  // next local display boundary; this does not poll or repeat a network request.
  const nextChange = open ? Math.min(...timed.map(item => item.nextChange)) : Infinity;
  useEffect(() => {
    if (!Number.isFinite(nextChange)) return;
    const timer = window.setTimeout(() => refreshClock(n => n + 1), Math.max(0, nextChange - Date.now()));
    return () => window.clearTimeout(timer);
  }, [nextChange]);
  const latestLabel = entry ? new Date(entry.generatedAt).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }) : '';
  return <section className={`card news-digest-card${open ? ' open' : ''}`} aria-label="華爾街新聞">
    <h2><button type="button" className="news-digest-toggle" aria-expanded={open} aria-controls={bodyId} onClick={() => { setOpen(value => !value); setHasOpened(true); }}>
      <span>華爾街新聞</span>
      {latestLabel && <small>{latestLabel}</small>}
      <span className="news-digest-chevron" aria-hidden="true" />
      <span className="sr-only">{open ? '收合' : '展開'}</span>
    </button></h2>
    <div id={bodyId} className="news-digest-body" hidden={!open}>
    {entry ? <>
      <label>歷史報告 <select aria-label="歷史新聞" value={entry.generatedAt} onChange={event => { setSelected(event.target.value); setImage(null); }}>
        {entries?.map(row => <option key={row.generatedAt} value={row.generatedAt}>{new Date(row.generatedAt).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei' })}</option>)}
      </select></label>
      <p className="news-digest-text">{entry.text}</p>
    </> : load.status === 'unpublished' ? <>
      <p role="status">{images.length ? '文字摘要尚未發布，以下是可用的公開新聞截圖。' : '文字摘要尚未發布，目前沒有可用的公開截圖。'}</p>
      <button type="button" className="ghost-button" onClick={retry}>重新載入新聞</button>
    </> : load.status === 'error' || load.status === 'summary-error' ? <>
      <p role="alert">{load.status === 'summary-error' ? (images.length ? '文字摘要載入失敗，以下是可用的公開新聞截圖。' : '文字摘要載入失敗，且沒有可用的公開截圖。') : '新聞載入失敗，請稍後重試。'}</p>
      <button type="button" className="ghost-button" onClick={retry}>重新載入新聞</button>
    </> : <p role="status">{load.status === 'ready' ? '目前沒有新聞報告。' : '正在載入新聞…'}</p>}
    {(hidden.length > 0 || pause) && <ul aria-label="暫無可用的新聞截圖">
      {pause && <li>{pause}</li>}{hidden.map(({ item, label }) => <li key={item.file}>
      {item.source} · {label && item.snapshot
        ? <><strong>{label}</strong> · 快照 {new Date(item.snapshot).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei' })} · 超過 36 小時，已隱藏截圖</>
        : '快照時間未核實，已隱藏截圖'}
      {' · 上次成功發布 ' + new Date(item.sentAt).toLocaleDateString('zh-TW', { timeZone: 'Asia/Taipei' })}
    </li>)}</ul>}
    {images.length > 0 &&
      <div className="news-digest-images">{images.map(({ item, label }) => <figure key={`${entry?.generatedAt ?? 'public'}:${item.file}`}>
        <NewsThumbnail image={item} onOpen={() => setImage(item)} />
        <figcaption>{item.source} · {label
          ? <strong className="news-capture-age">{label}</strong>
          : item.snapshot ? '快照 ' + new Date(item.snapshot).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei' }) : '快照時間未提供'}</figcaption>
      </figure>)}</div>}
    </div>
    {viewing && <ImageViewer key={viewing.item.file} image={viewing.item} ageLabel={viewing.label} onClose={() => setImage(null)} />}
  </section>;
}
