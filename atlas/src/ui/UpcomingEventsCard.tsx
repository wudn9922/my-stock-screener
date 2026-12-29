import { listSnapshot } from '../watchlists/listSnapshot';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { usePageActive } from '../app/pageActivity';
import { holdingsStore } from '../holdings/store';
import type { SavedWatchlist } from '../watchlists/model';
import { EVENTS_UNAVAILABLE, eventDayLabel, fetchUpcomingEvents, retainedEventsStamp, generatedDateTaipei, fomcSource, fomcTime, groupUpcomingEvents, type UpcomingEvent } from '../events/UpcomingEvents';
import { initialUpcomingEventsRefresh, refreshUpcomingEvents } from '../events/UpcomingEventsRefresh';
import './upcoming-events.css';

const labels: Record<UpcomingEvent['kind'], string> = {
  earnings: '財報公布', 'stock-dividend': '除權', 'cash-dividend': '除息',
  'disposal-start': '處置開始', 'disposal-end': '預定處置結束', notice: '注意股',
  holiday: '休市', 'early-close': '提早收盤', fomc: 'FOMC 利率決議',
};

export function UpcomingEventsCard({ lists }: { lists: readonly SavedWatchlist[] }) {
  const active = usePageActive();
  const [open, setOpen] = useState(false);
  const [{ data, status }, setRefresh] = useState(initialUpcomingEventsRefresh);
  const [retry, setRetry] = useState(0);
  const [retainedStamp, setRetainedStamp] = useState<string | null>(null);
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const holdings = holdingsStore();
  const snapshot = useSyncExternalStore(holdings.subscribe, holdings.getSnapshot);
  useEffect(() => {
    if (!open || !active || access.storageMode !== 'cloud') return;
    // Reuse the existing authorized holdings read; no symbol list is sent.
    void holdings.reload().catch(() => undefined);
  }, [open, active, holdings, access.storageMode]);
  useEffect(() => {
    if (!open || !active) return;
    const abort = new AbortController();
    void retainedEventsStamp(abort.signal).then(stamp => {
      if (!abort.signal.aborted) setRetainedStamp(stamp);
    });
    void refreshUpcomingEvents(fetchUpcomingEvents, abort.signal, setRefresh);
    return () => abort.abort();
  }, [open, active, retry]);
  // This is a projection only: never visit, evaluate, persist or sync a list.
  const symbols = [...lists.flatMap(list => list.kind === 'manual' ? list.symbols
    : listSnapshot(list)?.members.map(member => member.symbol) ?? []),
    ...snapshot.document.accounts.flatMap(account => account.holdings.map(row => row.symbol))];
  const groups = data ? groupUpcomingEvents(data.events, symbols, Date.now()) : [];
  return <details className="console-card upcoming-events" onToggle={event => { if (event.target === event.currentTarget) setOpen(event.currentTarget.open); }}>
    <summary>未來 14 天事件</summary>
    <div className="upcoming-events-body">
      {snapshot.error && <p className="muted">持股資料暫時無法取得；仍顯示可用清單。</p>}
      {status === 'failed' && <>
        <p role="status">{data ? '事件更新失敗，以下保留上次成功資料。' : `${EVENTS_UNAVAILABLE}。尚無上次成功資料。`}</p>
        <button type="button" className="ghost-button" onClick={() => setRetry(n => n + 1)}>重試更新事件</button>
      </>}
      {status === 'loading' && <p role="status">{data ? '正在更新事件，暫時顯示上次成功資料。' : '載入中…'}</p>}
      {data && <>
        {retainedStamp === data.generatedAt && <p role="status">事件來源未通過檢查，沿用上次成功的事件檔，近期公告可能尚未收錄。</p>}
        {((data.coverage.retainedAlertHistories ?? 0) > 0 && (!data.alertSourceUpdates || !!data.alertSourceUpdates['TWO:disposal'])) && <p className="muted">櫃買處置歷史暫時無法更新，{data.retainedAlertHistoryThrough
          ? <>已沿用截至 <time dateTime={data.retainedAlertHistoryThrough}>{data.retainedAlertHistoryThrough.replaceAll('-', '/')}</time> 的已驗證資料。</>
          : '已沿用先前驗證的資料；這份報告未提供驗證截止日。'}</p>}
        {data.alertSourceUpdates?.['TWO:notice'] && <p className="muted" role="status">
          {data.alertSourceUpdates['TWO:notice'].status === 'retained'
            ? `櫃買注意股歷史沿用至 ${data.alertSourceUpdates['TWO:notice'].through.replaceAll('-', '/')}；其他事件已更新。`
            : '櫃買注意股來源未核實，本次不列；其他事件已更新。'}
        </p>}
        {!groups.length && <p role="status">{status === 'ready' && retainedStamp !== data.generatedAt ? '已收錄的事件中' : '上次成功資料收錄的事件中'}，未來 14 天沒有符合的項目。</p>}
        {groups.map(group => <section key={group.date} className="upcoming-event-day" aria-label={group.date}>
          <h3><time dateTime={group.date}>{group.date}</time></h3>
          <ul>{group.rows.map((row, i) => {
            const move = row.kind === 'earnings' && row.symbol ? data.moves[row.symbol] : undefined;
            const link = fomcSource(row), time = fomcTime(row);
            return <li key={i}>
              <div className="upcoming-event-head"><b>{row.symbol ?? (row.market === 'TW' ? '台股' : '美股')} · {labels[row.kind]}</b><span>{eventDayLabel(row)}</span></div>
              {time && <p><time dateTime={row.startsAt}>{time}</time></p>}
              <p>{row.detail} · {link ? <a href={link} target="_blank" rel="noopener noreferrer">聯準會官方日程</a> : row.source === 'exchange_calendars' ? '交易所行事曆' : row.source}</p>
              {row.kind === 'earnings' && <p className="upcoming-move">{move?.samples && move.gapPct !== null && move.dayPct !== null
                ? `過去 ${move.samples} 次：開盤平均 ±${move.gapPct.toFixed(1)}% · 當日 ±${move.dayPct.toFixed(1)}%`
                : '歷史財報波動：尚無可確認樣本'}</p>}
            </li>;
          })}</ul>
        </section>)}
        <p className="muted">更新 <time dateTime={data.generatedAt}>{generatedDateTaipei(data.generatedAt)}</time></p>
        <details className="upcoming-event-help"><summary>資料說明</summary>
          <p className="muted">自選清單及可用持股 · 市場事件另列 · 有公告時刻的 FOMC 依台北日期分組；僅有日期的事件依交易所當地日期。</p>
          <p className="muted">台股財報／法說會尚無預告來源；現金股利依既有約 30 天逐檔更新，可能尚未涵蓋新公告。</p>
          <p className="muted">財報日期涵蓋 {data.coverage.earnings.toLocaleString()} 檔 · 現金股利已讀取 {data.coverage.cashDividends.toLocaleString()} 檔。</p>
          <p className="muted">波動以分割調整後前一交易日收盤為基準；只計有確定盤前／盤後時間且行情齊全的最多 8 次公布，不代表預測。</p>
        </details>
      </>}
    </div>
  </details>;
}
