import { useEffect, useRef, useState } from 'react';
import { fetchNewsDigest, newsImageUrl, staleSnapshot, type NewsDigestResult, type NewsImage } from '../report/newsDigest';
import './newsDigest.css';

function NewsThumbnail({ image, onOpen }: { image: NewsImage; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  return <button type="button" aria-label={image.source + (failed ? ' 截圖載入失敗，查看截圖' : ' 放大截圖')} onClick={onOpen}>
    {failed ? <span className="news-thumbnail-error">截圖載入失敗</span> :
      <img loading="lazy" src={newsImageUrl(image.file)} alt={image.source} onError={() => setFailed(true)} />}
  </button>;
}

function ImageViewer({ image, onClose }: { image: NewsImage; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const touches = useRef(new Map<number, { x: number; y: number }>());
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
    </div>
    {failed ? <p className="news-viewer-error" role="status">{image.source} 截圖載入失敗，請關閉後查看其他截圖。</p> :
    <div ref={viewport} className="news-viewer-scroll" onWheel={event => setZoom(n => clamp(n + (event.deltaY < 0 ? .25 : -.25)))}
      onPointerDown={event => {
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
  useEffect(() => {
    const controller = new AbortController();
    void fetchNewsDigest(controller.signal).then(data => {
      if (!controller.signal.aborted) setLoad(data);
    }).catch(() => {
      if (!controller.signal.aborted) setLoad({ status: 'error' });
    });
    // Even if an aborted fetch resolves later, only the current attempt may update the card.
    return () => controller.abort();
  }, [attempt]);
  const retry = () => {
    setLoad({ status: 'loading' });
    setAttempt(value => value + 1);
  };
  const entries = load.status === 'ready' ? load.entries : null;
  const entry = entries?.find(row => row.generatedAt === selected) ?? entries?.[0];
  const images = entry?.screenshots ?? ('images' in load ? load.images : []);
  return <section className="card news-digest-card" aria-label="華爾街新聞">
    <h2>華爾街新聞</h2>
    {entry ? <>
      <label>歷史報告 <select aria-label="歷史新聞" value={entry.generatedAt} onChange={event => { setSelected(event.target.value); setImage(null); }}>
        {entries?.map(row => <option key={row.generatedAt} value={row.generatedAt}>{new Date(row.generatedAt).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei' })}</option>)}
      </select></label>
      <p className="news-digest-text">{entry.text}</p>
    </> : load.status === 'unpublished' ? <>
      <p role="status">{load.images.length ? '文字摘要尚未發布，以下是最近已公開的新聞截圖。' : '文字摘要尚未發布，目前沒有可用的公開截圖。'}</p>
      <button type="button" className="ghost-button" onClick={retry}>重新載入新聞</button>
    </> : load.status === 'error' || load.status === 'summary-error' ? <>
      <p role="alert">{load.status === 'summary-error' ? '文字摘要載入失敗，以下是最近已公開的新聞截圖。' : '新聞載入失敗，請稍後重試。'}</p>
      <button type="button" className="ghost-button" onClick={retry}>重新載入新聞</button>
    </> : <p role="status">{load.status === 'ready' ? '目前沒有新聞報告。' : '正在載入新聞…'}</p>}
    {images.length > 0 &&
      <div className="news-digest-images">{images.map(item => <figure key={`${entry?.generatedAt ?? 'public'}:${item.file}`}>
        <NewsThumbnail image={item} onOpen={() => setImage(item)} />
        <figcaption>{item.source} · {item.snapshot ? '快照 ' + new Date(item.snapshot).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei' }) : '快照時間未提供'} {staleSnapshot(item) ? '（舊）· 截圖已過期，超過 36 小時' : ''}
          {!entry && staleSnapshot(item) && <> · 上次成功發布 {new Date(item.sentAt).toLocaleDateString('zh-TW', { timeZone: 'Asia/Taipei' })}</>}</figcaption>
      </figure>)}</div>}
    {image && <ImageViewer key={image.file} image={image} onClose={() => setImage(null)} />}
  </section>;
}
