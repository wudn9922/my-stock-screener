import { drawingLabel, drawingPrice } from './drawingLabel';
import { barDateText } from './barDateText';
import { alertPriceError, validAlertPrice } from '../alerts/alertPrice';
import { HelpDisclosure } from './HelpDisclosure';
import { formatPrice } from './format';
import { useId, useState, useSyncExternalStore, type FormEvent } from 'react';
import type { Timeframe } from '../market-data/MarketDataProvider';
import type { Drawing } from '../drawing/DrawingModel';
import type { AlertDefinition } from '../storage/schema';
import { AppStore } from '../app/AppStore';
import { accessState } from '../auth/access';
import { cloudSyncState } from '../cloud/startDrawingSync';
import { discordDrawingAvailability, priceAlertDrawing, type PriceAlertAnchor } from '../alerts/priceAlertDrawing';

type AlertKind = 'level' | 'ma' | 'drawing';
type AlertDirection = 'above' | 'below' | 'cross';

/** Stored reasons stay in English (data format); the panel shows them in Chinese. */
const invalidReasonText: Record<string, string> = {
  'Drawing reference unavailable': '參考的畫線已不存在',
  'Referenced drawing was deleted': '參考的畫線已刪除',
  'Referenced drawing is scoped to another timeframe': '參考的畫線屬於其他週期',
};

export function AlertPanel({
  store,
  symbol,
  timeframe,
  drawings,
  anchor,
  currentPrice,
  precision,
}: {
  store: AppStore;
  symbol: string;
  timeframe: Timeframe;
  drawings: Drawing[];
  anchor?: PriceAlertAnchor;
  currentPrice?: number | null;
  precision?: number;
}) {
  const dateText = (value: number | null) => value === null ? '尚未' : barDateText(value, symbol, timeframe);
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const sync = useSyncExternalStore(cloudSyncState.subscribe, cloudSyncState.get);
  const discordUnavailable = discordDrawingAvailability(access, sync, !!anchor);
  const [discordNotice, setDiscordNotice] = useState('');
  const [kind, setKind] = useState<AlertKind>('level');
  const [direction, setDirection] = useState<AlertDirection>('cross');
  const [level, setLevel] = useState('');
  const [levelEdited, setLevelEdited] = useState(false);
  const levelErrorId = useId();
  const hintId = useId();
  const listHeadingId = useId();
  const shownPrice = validAlertPrice(currentPrice ?? undefined) ? formatPrice(currentPrice, precision) : '';
  // Number inputs require an ungrouped decimal; use exactly the digits in the chart header.
  const suggestedLevel = shownPrice.replaceAll(',', '');
  const canUseSuggested = validAlertPrice(Number(suggestedLevel));
  const levelValue = Number(level);
  const invalidLevel = kind === 'level' && !validAlertPrice(levelValue);
  const showLevelError = invalidLevel && levelEdited;
  const [maType, setMaType] = useState<'SMA' | 'EMA'>('SMA');
  const [period, setPeriod] = useState('20');
  const [drawingId, setDrawingId] = useState('');
  const [error, setError] = useState('');
  const alerts = snapshot.app.alerts.filter((alert) => alert.symbol === symbol && (alert.kind === 'level' || alert.timeframe === timeframe));
  const alertDrawings = drawings.filter((drawing) => drawing.symbol === symbol && (drawing.type === 'horizontal' || drawing.type === 'ray'));

  const create = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError('');
    if (invalidLevel) { setLevelEdited(true); return; }
    try {
      const definition: AlertDefinition = {
        id: crypto.randomUUID(),
        symbol,
        ...(kind === 'level' ? {} : {timeframe}),
        kind,
        direction: kind === 'level' ? direction : 'cross',
        ...(kind === 'level' ? { level: levelValue } : {}),
        ...(kind === 'ma' ? { maType, period: Number(period) } : {}),
        ...(kind === 'drawing' ? { drawingId } : {}),
        enabled: true,
        invalidReason: null,
        lastTriggered: null,
        lastEvaluated: null,
        baseline: null,
        referencePrice: null,
      };
      store.addAlert(definition);
      setLevel('');
      setLevelEdited(false);
      setError('');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  };

  const updateAlert = (id: string, change: Partial<AlertDefinition>) => {
    const all = store.getSnapshot().app.alerts.map((alert) => alert.id === id ? { ...alert, ...change } : alert);
    store.updateAlerts(all);
  };

  const toggleAlert = (alert: AlertDefinition) => {
    const enabling = !alert.enabled;
    updateAlert(alert.id, {
      enabled: enabling,
      ...(enabling ? { lastEvaluated: null, baseline: null } : {}),
    });
  };

  const deleteAlert = (id: string) => {
    store.updateAlerts(store.getSnapshot().app.alerts.filter((alert) => alert.id !== id));
  };

  const monitorPrice = (alert: AlertDefinition) => {
    setError(''); setDiscordNotice('');
    try {
      const currentAccess = accessState.getSnapshot();
      const unavailable = discordDrawingAvailability(currentAccess, cloudSyncState.get(), !!anchor);
      if (unavailable) throw new Error(unavailable);
      if (currentAccess.userId !== access.userId || store.getSnapshot().app.activeSymbol !== symbol || store.symbol(symbol).preferences.timeframe !== timeframe) throw new Error('股票、週期或保存授權已改變，請重新開啟提醒面板。');
      const current = store.symbol(symbol).drawings;
      const next = priceAlertDrawing(symbol, timeframe, alert.level!, anchor!, current, snapshot.app.drawingDefaults.horizontal);
      if (next.created) store.commitDrawings(symbol, [...current, next.drawing], 'create price alert', timeframe);
      setDiscordNotice(next.created ? '已建立水平線；同步完成後由伺服器監控突破／跌破。' : '此價格已有水平線，由既有雲端畫線同步與伺服器監控。');
    } catch (caught) { setError(caught instanceof Error ? caught.message : '無法建立監控水平線，請稍後重試。'); }
  };

  return (
    <section className="research-panel alert-panel" aria-label={`${symbol} 價格提醒`}>
      <div className="section-heading">
        <span>價格提醒</span>
        <span>{symbol} · {timeframe}</span>
      </div>
      <p className="small muted">建立提醒：只在此圖表開啟時檢查，不會直接推播到手機</p>
      <p className="small muted">同步水平線後，伺服器依帳號設定發送 Discord 或手機通知</p>
      <HelpDisclosure label="提醒執行範圍">
        瀏覽器提醒維持現有保存方式，在網頁前景以已收盤 K 棒檢查。「同步水平線供推播」會建立一條可雲端同步的水平線，監控突破及跌破，不限瀏覽器提醒的單向設定。是否發送 Discord／手機通知，取決於清單與帳號通知設定；手機需先在「我的 → 手機通知」開啟。停用或刪除瀏覽器提醒不會刪除水平線；要停止雲端監控，請在「畫線物件」刪除或隱藏該線。
      </HelpDisclosure>
      <form className="research-form" onSubmit={create}>
        <label>
          提醒條件
          <select aria-label="提醒條件" value={kind} onChange={(event) => setKind(event.target.value as AlertKind)}>
            <option value="level">價格</option>
            <option value="ma">均線</option>
            <option value="drawing">水平畫線</option>
          </select>
        </label>
        {kind === 'level' && (
          <>
            <label>
              價格
              <input aria-label="提醒價格" type="number" step="any" min="0" value={level} required
                placeholder={canUseSuggested ? suggestedLevel : undefined}
                aria-invalid={showLevelError}
                aria-describedby={showLevelError ? levelErrorId : canUseSuggested ? hintId : undefined}
                ref={node => { node?.setCustomValidity(invalidLevel ? alertPriceError : ''); }}
                onChange={(event) => { setLevelEdited(true); setLevel(event.target.value); }}
                onBlur={() => setLevelEdited(true)} />
              {showLevelError && <small id={levelErrorId} className="research-error" role="alert">{alertPriceError}</small>}
            </label>
            {canUseSuggested && <div>
              <p id={hintId} className="small muted">請輸入提醒價格，或帶入目前價格。</p>
              <button type="button" className="ghost-button" onClick={() => { setLevel(suggestedLevel); setLevelEdited(false); }}>
                使用目前價格 {shownPrice}
              </button>
            </div>}
            <label>
              觸發方向
              <select aria-label="觸發方向" value={direction} onChange={(event) => setDirection(event.target.value as AlertDirection)}>
                <option value="above">向上穿越</option>
                <option value="below">向下穿越</option>
                <option value="cross">任一方向穿越</option>
              </select>
            </label>
          </>
        )}
        {kind === 'ma' && (
          <div className="research-field-row">
            <label>
              均線類型
              <select aria-label="均線類型" value={maType} onChange={(event) => setMaType(event.target.value as 'SMA' | 'EMA')}>
                <option value="SMA">SMA</option>
                <option value="EMA">EMA</option>
              </select>
            </label>
            <label>
              週期
              <input aria-label="均線週期" type="number" min="1" max="5000" step="1" value={period} onChange={(event) => setPeriod(event.target.value)} required />
            </label>
          </div>
        )}
        {kind === 'drawing' && (
          <label>
            水平線或水平射線
            <select aria-label="提醒參考畫線" value={drawingId} onChange={(event) => setDrawingId(event.target.value)} required disabled={!alertDrawings.length}>
              <option value="">{alertDrawings.length ? '選擇畫線' : '沒有可用的水平畫線'}</option>
              {alertDrawings.map((drawing) => (
                <option key={drawing.id} value={drawing.id}>
                  {drawingLabel(drawings, drawing)} · {drawingPrice(symbol, drawing.points[0]?.price)}
                </option>
              ))}
            </select>
            {!alertDrawings.length && <small className="small muted">請先在此股票畫一條水平線或水平射線。</small>}
          </label>
        )}
        <button className="primary-button" type="submit" disabled={invalidLevel || (kind === 'drawing' && !alertDrawings.length)} style={{ minHeight: 44 }}>建立提醒</button>
      </form>
      {error && <p className="research-error" role="alert">{error}</p>}
      {discordNotice && <p className="small" role="status">{discordNotice}</p>}
      <div className="alert-list" aria-live="polite">
        {[true, false].map(price => {
          const headingId = `${listHeadingId}-${price ? 'price' : 'scoped'}`;
          const group = alerts.filter(alert => (alert.kind === 'level') === price);
          return <section key={headingId} aria-labelledby={headingId}>
            <h3 id={headingId}>{price ? `${symbol} 的價格提醒` : `${timeframe} 的均線／畫線提醒`}</h3>
            {!group.length && <p className="small muted">{price ? '此股票尚無價格提醒。' : '此週期尚無均線或畫線提醒。'}</p>}
            {group.map((alert) => (
              <article className="alert-card" key={alert.id}>
                <div className="alert-card-heading">
                  <b>{alert.kind === 'level' ? `價格${{ above: '向上穿越', below: '向下穿越', cross: '穿越' }[alert.direction]} ${alert.level}` : alert.kind === 'ma' ? `穿越 ${alert.maType} ${alert.period}` : '穿越畫線'}</b>
                  <span>{alert.enabled ? '啟用中' : '已停用'}</span>
                </div>
                {alert.kind === 'drawing' && <p className="small muted">參考：{(() => { const ref = alertDrawings.find((drawing) => drawing.id === alert.drawingId); return ref ? drawingLabel(drawings, ref) : '已不存在'; })()} · {drawingPrice(symbol, alert.referencePrice)}</p>}
                {alert.invalidReason && <p className="research-error" role="status">已失效：{invalidReasonText[alert.invalidReason] ?? alert.invalidReason}</p>}
                <dl className="alert-state">
                  <div><dt>最近觸發</dt><dd>{dateText(alert.lastTriggered)}</dd></div>
                  <div><dt>最近檢查的 K 棒</dt><dd>{dateText(alert.lastEvaluated)}</dd></div>
                </dl>
                <div className="alert-actions">
                  {alert.kind === 'level' && <button type="button" disabled={!!discordUnavailable} title={discordUnavailable ?? '建立水平線並沿用現有雲端畫線同步'} onClick={() => monitorPrice(alert)} style={{ minHeight: 44 }}>同步水平線供推播</button>}
                  <button type="button" disabled={!!alert.invalidReason} aria-label={`${alert.enabled ? '停用' : '啟用'}提醒`} onClick={() => toggleAlert(alert)} style={{ minHeight: 44 }}>
                    {alert.enabled ? '停用' : '啟用'}
                  </button>
                  <button type="button" onClick={() => deleteAlert(alert.id)} style={{ minHeight: 44 }}>刪除</button>
                </div>
                {alert.kind === 'level' && discordUnavailable && <p className="small muted">{discordUnavailable}</p>}
              </article>
            ))}
          </section>;
        })}
      </div>
    </section>
  );
}
