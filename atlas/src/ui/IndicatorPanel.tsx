import { DEFAULT_MA_RETURN_MIN_PERCENT } from '../chart/MaReturnExcursions';
import { HelpDisclosure } from './HelpDisclosure';
import { TimeframeStudyLock } from './TimeframeStudyLock';
import { worldAssetFor } from '../market-data/worldAssets';
import { useId, useState, type FormEvent } from 'react';
import { Eye, EyeOff, LockKeyhole, UnlockKeyhole, Settings2, Trash2, Plus } from 'lucide-react';
import { IconButton } from './IconButton';
import type { AppStore } from '../app/AppStore';
import { reportError } from '../errors/UserErrors';
import {
  indicatorColors,
  type IndicatorInstance,
  type IndicatorType,
  type PriceSource,
} from '../indicators/IndicatorRegistry';
import type { Timeframe } from '../market-data/MarketDataProvider';
import { stockMaSync, useStockMaSyncState } from '../app/useStockMaSync';
import { FLOW_UNIT, flowPaneTimeframe } from '../chart/ForeignFlowPeriods';
import { canAddParameterSma, isForeignLockedSma, parameterChartPeriods } from '../app/stockMaSync';
import {
  INDEX_DAILY_REQUIRED_MESSAGE, INDEX_READ_ONLY_MESSAGE, MA_PARAMETER_LABEL, MAX_PARAMETER_PERIOD, parameterLimitMessage, parameterRangeMessage,
} from '../cloud/stockTimeframeParameters';
import { DEFAULT_MA_PERIOD, DEFAULT_MA_TYPE, showsDefaultMovingAverage } from '../app/defaultMovingAverage';
import { useIndexMaReadOnly } from '../app/useIndexMaSync';

export function IndicatorPanel({
  store,
  symbol,
  timeframe,
  indicators,
  foreignFlow,
  peHistory,
  dividends,
  maReturnOverlay,
}: {
  store: AppStore;
  symbol: string;
  timeframe: Timeframe;
  indicators: IndicatorInstance[];
  peHistory?: { enabled: boolean; supportedTimeframe: boolean; onToggle: () => void };
  foreignFlow?: { enabled: boolean; onToggle: () => void };
  /** `count` is undefined while loading and null when the source has no answer. */
  dividends?: { enabled: boolean; count?: number | null; login?: boolean; onToggle: () => void };
  maReturnOverlay?: { excursionEnabled: boolean; wickEnabled: boolean; onToggle: (kind: 'close' | 'wick') => void; min: number; onMin: (value: number) => void };
}) {
  const periodId = useId();
  const typeId = useId();
  const maReturnHelpId = useId();
  const dividendHelpId = useId();
  const [period, setPeriod] = useState('24');
  const [indicatorType, setIndicatorType] = useState<IndicatorType>('SMA');
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [confirmReset, setConfirmReset] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);
  const symbolState = store.symbol(symbol);
  const indicatorHome = symbolState.preferences.ownershipMigration?.indicatorHome;
  const isVolume = indicatorType === 'Volume';
  // 1D/1W/1M stock and index charts: the SMA list is the shared MA set (null when not synced).
  const { parameters, info } = useStockMaSyncState(symbol, timeframe);
  const kind = info?.kind ?? 'stock';
  // Index MAs are set by the administrator: everyone else cannot add, remove or re-period an SMA here.
  const indexReadOnly = useIndexMaReadOnly(symbol, timeframe) && store.getSnapshot().app.provider !== 'demo';
  const showsDefault = showsDefaultMovingAverage(symbolState, timeframe);
  const canReset = !symbol.startsWith('^') && !worldAssetFor(symbol) && !indexReadOnly
    && stockMaSync.info(symbol, '1D')?.kind === 'stock'
    && (symbolState.indicators.some(i => i.type !== 'Volume')
      || (['1D', '1W', '1M'] as const).some(tf => (stockMaSync.parameters(symbol, tf)?.length ?? 0) > 0)
      || !!symbolState.preferences.maEmpty?.length);
  const reset = async () => {
    setError('');
    setResetting(true);
    try {
      await stockMaSync.resetStock(symbol);
      setConfirmReset(null);
      setEditing(null);
    } catch (caught) {
      setError(reportError('ui', caught));
    } finally {
      setResetting(false);
    }
  };
  const removeSma = (indicator: IndicatorInstance) => {
    setError('');
    if (indicator.type === 'SMA' && indexReadOnly) { setError(INDEX_READ_ONLY_MESSAGE); return; }
    // The administrator's index daily set keeps at least one MA (index_configs.ma1–ma4 feed the report and alerts).
    if (indicator.type === 'SMA' && parameters && info?.minimum && !info.readOnly
      && parameterChartPeriods(indicators.filter(other => other.id !== indicator.id), timeframe, parameters).length < info.minimum) {
      setError(INDEX_DAILY_REQUIRED_MESSAGE);
      return;
    }
    store.removeIndicator(symbol, indicator.id);
  };

  const add = () => {
    setError('');
    try {
      const p = isVolume ? 1 : Number(period);
      if (!isVolume && (!Number.isInteger(p) || p < 1 || p > 5000)) return;
      if (indexReadOnly && indicatorType === 'SMA') { setError(INDEX_READ_ONLY_MESSAGE); return; }
      if (parameters && indicatorType === 'SMA') {
        if (p > MAX_PARAMETER_PERIOD) { setError(parameterRangeMessage(kind)); return; }
        if (!canAddParameterSma(indicators, timeframe, parameters, p)) { setError(parameterLimitMessage(kind)); return; }
      }
      store.addIndicator({
        id: crypto.randomUUID(),
        symbol,
        type: indicatorType,
        period: p,
        // Volume reads bar.volume in the registry; close is retained for the shared model contract.
        source: 'close',
        visible: true,
        locked: false,
        lineWidth: 2,
        widthMode: 'pixels',
        color: indicatorColors[indicators.length % indicatorColors.length],
        scope: { timeframe },
      });
    } catch (caught) {
      setError(reportError('ui', caught));
    }
  };

  const saveSettings = (event: FormEvent<HTMLFormElement>, indicator: IndicatorInstance) => {
    event.preventDefault();
    setError('');
    try {
      const data = new FormData(event.currentTarget);
      if (indicator.type === 'Volume') {
        store.updateIndicator(symbol, indicator.id, { color: String(data.get('color')) });
        setEditing(null);
        return;
      }

      const nextPeriod = Number(data.get('period'));
      if (indexReadOnly && indicator.type === 'SMA' && nextPeriod !== indicator.period) { setError(INDEX_READ_ONLY_MESSAGE); return; }
      if (parameters && indicator.type === 'SMA' && nextPeriod > MAX_PARAMETER_PERIOD) { setError(parameterRangeMessage(kind)); return; }
      if (Number.isInteger(nextPeriod) && nextPeriod >= 1 && nextPeriod <= 5000) {
        const selectedWidth = String(data.get('width'));
        const widthMode = selectedWidth === 'atr' ? 'atr' : 'pixels';
        const lineWidth = selectedWidth === 'atr' ? 1 : Number(selectedWidth);
        if (selectedWidth !== 'atr' && ![1, 2, 3, 4].includes(lineWidth)) return;
        store.updateIndicator(symbol, indicator.id, {
          period: nextPeriod,
          source: data.get('source') as PriceSource,
          color: String(data.get('color')),
          lineWidth: lineWidth as 1 | 2 | 3 | 4,
          widthMode,
        });
        setEditing(null);
      }
    } catch (caught) {
      setError(reportError('ui', caught));
    }
  };

  return (
    <section className="indicator-panel">
      <div className="section-heading">
        <span>均線與成交量</span>
        <span>{indicators.length}{indicators.length === 0 && showsDefault ? `（預設 ${DEFAULT_MA_TYPE} ${DEFAULT_MA_PERIOD} 顯示中）` : ''}</span>
      </div>
      <p className="muted small" data-testid="indicator-scope">
        {worldAssetFor(symbol)?.ticker ?? symbol} · {timeframe} 股票＋週期專屬
      </p>
      {parameters && kind === 'stock' && (
        <p className="muted small" data-testid="parameter-sync-note">
          {timeframe} 的 SMA 所有清單共用，最多 4 條。
        </p>
      )}
      {parameters && kind === 'index' && (
        <p className="muted small" data-testid="parameter-sync-note">
          {indexReadOnly || info?.readOnly
            ? `${timeframe} 的 SMA 為指數均線（所有人共用），${INDEX_READ_ONLY_MESSAGE}。`
            : `${timeframe} 的 SMA 為指數均線（所有人共用），最多 4 條${info?.minimum ? '，日線至少 1 條' : ''}。`}
        </p>
      )}
      {!parameters && indexReadOnly && (
        <p className="muted small" data-testid="parameter-sync-note">
          {timeframe} 的 SMA 為指數均線（所有人共用），{INDEX_READ_ONLY_MESSAGE}。
        </p>
      )}
      <TimeframeStudyLock store={store} symbol={symbol} timeframe={timeframe} />
      {indicatorHome && (
        <p className="muted small" role="note">
          舊均線已歸入 {indicatorHome}；各週期現在獨立。
        </p>
      )}
      {error && (
        <p className="research-error" role="alert">
          {error}
        </p>
      )}
      <form
        className="add-ma"
        onSubmit={(event) => {
          event.preventDefault();
          add();
        }}
      >
        <label className="sr-only" htmlFor={typeId}>
          指標類型
        </label>
        <select
          id={typeId}
          aria-label="指標類型"
          value={indicatorType}
          onChange={(event) => setIndicatorType(event.target.value as IndicatorType)}
        >
          <option value="SMA">SMA</option>
          <option value="EMA">EMA</option>
          <option value="Volume">成交量</option>
        </select>
        {isVolume ? (
          <span>紅綠量柱 · 均量 MA 20</span>
        ) : (
          <>
            <label className="sr-only" htmlFor={periodId}>
              {indicatorType} 週期
            </label>
            <input
              id={periodId}
              aria-label={`${indicatorType} 週期`}
              type="number"
              min="1"
              max="5000"
              required
              value={period}
              onChange={(event) => setPeriod(event.target.value)}
            />
          </>
        )}
        <button className="primary-button" type="submit" aria-label={`新增 ${indicatorType}`}>
          <Plus size={16} />
          新增
        </button>
      </form>
      {foreignFlow && (
        <label className="foreign-flow-control">
          <input type="checkbox" checked={foreignFlow.enabled} disabled={!flowPaneTimeframe(timeframe)} onChange={foreignFlow.onToggle} />
          外資買賣超（{flowPaneTimeframe(timeframe) ? `${FLOW_UNIT[timeframe]}線副圖` : '僅日、週、月線'}）
        </label>
      )}
      {peHistory && (
        <div>
          <label className="foreign-flow-control">
            <input type="checkbox" checked={peHistory.enabled} disabled={!peHistory.supportedTimeframe} onChange={peHistory.onToggle} />
            歷史本益比（副圖）
          </label>
          {!peHistory.supportedTimeframe && <p className="muted small">歷史本益比請切至日 K、週 K 或月 K 查看。</p>}
        </div>
      )}
      {dividends && (
        <div>
          <label className="foreign-flow-control">
            <input type="checkbox" checked={dividends.enabled} disabled={!dividends.enabled && !dividends.count}
              aria-describedby={dividendHelpId} onChange={dividends.onToggle} />
            還原股利（K 線與均線）
          </label>
          <p id={dividendHelpId} className="muted small">
            {dividends.count ? '除息前的價格依股利比例調整，和富途的前復權相同，美股預設開啟。畫線會跟著 K 棒走；水平線與損益仍用實際價格。'
              : dividends.count === 0 ? '這檔沒有配息紀錄。'
              : dividends.login ? '登入後可用。'
              : dividends.count === null ? '目前無法取得配息資料。' : '讀取配息資料…'}
          </p>
        </div>
      )}
      {maReturnOverlay && (
        <div className="ma-return-panel-control">
          <button type="button" className="ghost-button ma-return-toggle"
            data-testid="ma-return-excursion-toggle" aria-pressed={maReturnOverlay.excursionEnabled}
            aria-describedby={maReturnHelpId} onClick={() => maReturnOverlay.onToggle('close')}>
            突破／跌破後的區段極值 <span className="ma-return-state" aria-hidden="true">{maReturnOverlay.excursionEnabled ? '開啟' : '關閉'}</span>
          </button>
          <button type="button" className="ghost-button ma-return-toggle"
            data-testid="ma-return-wick-toggle" aria-pressed={maReturnOverlay.wickEnabled}
            aria-describedby={maReturnHelpId} onClick={() => maReturnOverlay.onToggle('wick')}>
            當根影線假突破／假跌破 <span className="ma-return-state" aria-hidden="true">{maReturnOverlay.wickEnabled ? '開啟' : '關閉'}</span>
          </button>
          {(maReturnOverlay.excursionEnabled || maReturnOverlay.wickEnabled) && <label className="small">
            最小穿插幅度（%）
            <input type="number" min="0" step="any" defaultValue={maReturnOverlay.min} inputMode="decimal"
              onChange={e => {
                const n = e.currentTarget.valueAsNumber;
                if (e.currentTarget.value === '') maReturnOverlay.onMin(DEFAULT_MA_RETURN_MIN_PERCENT);
                else if (Number.isFinite(n) && n >= 0) maReturnOverlay.onMin(n);
              }} onBlur={e => { e.currentTarget.value = String(maReturnOverlay.min); }} />
          </label>}
          <p id={maReturnHelpId} className="muted small ma-return-help">菱形是區段極值，圓點是假突破／假跌破；點 K 棒看明細，不影響提醒。</p>
        </div>
      )}
      {canReset && (
        confirmReset === symbol ? (
          <div className="ma-reset-confirm" role="group" aria-label="確認重設個股均線">
            <p className="muted small">清除 {symbol} 各週期的均線，恢復預設 EMA20 並停止均線提醒。畫線和清單不變。</p>
            <button type="button" className="primary-button" disabled={resetting} onClick={() => void reset()}>確認重設</button>
            <button type="button" className="ghost-button" disabled={resetting} onClick={() => setConfirmReset(null)}>取消</button>
          </div>
        ) : <button type="button" className="ghost-button" onClick={() => setConfirmReset(symbol)}>重設為預設 EMA20</button>
      )}
      {showsDefault && (
        <div className="ma-card default-ma-card" data-testid="default-ma">
          <div className="ma-card-title">
            <span className="color-dot" style={{ background: indicatorColors[0] }} />
            <b>{DEFAULT_MA_TYPE} {DEFAULT_MA_PERIOD}</b>
            <span className="muted small">預設顯示，未儲存</span>
          </div>
          <div className="ma-actions">
            <IconButton label={`移除預設 ${DEFAULT_MA_TYPE} ${DEFAULT_MA_PERIOD}`}
              onClick={() => {
                setError('');
                if (indexReadOnly) { setError(INDEX_READ_ONLY_MESSAGE); return; }
                if (info?.minimum && !info.readOnly) { setError(INDEX_DAILY_REQUIRED_MESSAGE); return; }
                store.setMovingAveragePreference(symbol, 'empty', timeframe, true);
              }}>
              <Trash2 size={16} />
            </IconButton>
          </div>
        </div>
      )}
      {indicators.length === 0 && !showsDefault && (
        <div className="empty-state">
          加入第一條 SMA
          <br />
          <span>每檔股票獨立儲存</span>
        </div>
      )}
      {indicators.map((indicator) => {
        const isIndicatorVolume = indicator.type === 'Volume';
        const title = isIndicatorVolume ? '成交量' : `${indicator.type} ${indicator.period}`;
        const displaySource = isIndicatorVolume ? '量' : { open: '開盤價', high: '最高價', low: '最低價', close: '收盤價' }[indicator.source];
        return (
          <div
            className="ma-card"
            key={indicator.id}
            data-testid={
              isIndicatorVolume ? `indicator-volume-${indicator.id}` : `ma-${indicator.period}`
            }
          >
            <div className="ma-card-title">
              <span className="color-dot" style={{ background: indicator.color }} />
              <b>{title}</b>
              <span className="muted small">{displaySource}</span>
              {parameters && isForeignLockedSma(indicator, parameters) && (
                <span className="ma-foreign-note" data-testid="ma-foreign-locked">已鎖定、不屬於{kind === 'stock' ? '個股參數' : MA_PARAMETER_LABEL[kind]}</span>
              )}
            </div>
            <div className="ma-actions">
              <IconButton
                label={`${indicator.visible ? '隱藏' : '顯示'} ${title}`}
                onClick={() =>
                  store.updateIndicator(symbol, indicator.id, { visible: !indicator.visible })
                }
              >
                {indicator.visible ? <Eye size={16} /> : <EyeOff size={16} />}
              </IconButton>
              <IconButton
                label={`${indicator.locked ? '解鎖' : '鎖定'} ${title}`}
                active={indicator.locked}
                onClick={() =>
                  store.updateIndicator(symbol, indicator.id, { locked: !indicator.locked })
                }
              >
                {indicator.locked ? <LockKeyhole size={16} /> : <UnlockKeyhole size={16} />}
              </IconButton>
              <IconButton
                label={`設定 ${title}`}
                disabled={indicator.locked}
                active={editing === indicator.id}
                onClick={() => setEditing(editing === indicator.id ? null : indicator.id)}
              >
                <Settings2 size={16} />
              </IconButton>
              <IconButton
                label={`移除 ${title}`}
                disabled={indicator.locked}
                onClick={() => removeSma(indicator)}
              >
                <Trash2 size={16} />
              </IconButton>
            </div>
            {editing === indicator.id && !indicator.locked && (
              <form className="ma-settings" onSubmit={(event) => saveSettings(event, indicator)}>
                {isIndicatorVolume ? null : (
                  <>
                    <label>
                      週期
                      <input
                        type="number"
                        name="period"
                        min="1"
                        max="5000"
                        required
                        defaultValue={indicator.period}
                      />
                    </label>
                    <label>
                      價格來源
                      <select name="source" defaultValue={indicator.source}>
                        {(['open', 'high', 'low', 'close'] as const).map((source) => (
                          <option key={source} value={source}>
                            {{ open: '開盤價', high: '最高價', low: '最低價', close: '收盤價' }[source]}
                          </option>
                        ))}
                      </select>
                    </label>
                  </>
                )}
                <label>
                  顏色
                  <input type="color" name="color" defaultValue={indicator.color} />
                </label>
                {isIndicatorVolume && (
                  <HelpDisclosure label="成交量顏色說明">顏色套用於 MA 20 均量線；量柱依 K 線漲跌顯示紅綠。</HelpDisclosure>
                )}
                {!isIndicatorVolume && (
                  <label>
                    線寬
                    <select name="width" aria-label={`${title} 線寬`} defaultValue={indicator.widthMode === 'atr' ? 'atr' : String(indicator.lineWidth)}>
                      <option value="atr">0.02 ATR (14)</option>
                      {[1, 2, 3, 4].map((width) => (
                        <option key={width} value={width}>
                          {width}px
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <button className="primary-button">儲存</button>
              </form>
            )}
          </div>
        );
      })}
      <HelpDisclosure label="保存、固定與線寬說明">
        每檔股票的每個 K 線週期各自保留均線、畫線與鎖定狀態；啟用儲存時，新增與修改會自動儲存，狀態顯示於圖表下方。日 K 監控參數維持獨立。
        <br />
        固定或鎖定後仍可隱藏／顯示，解除後才能修改或刪除。畫線請用圖表的繪圖工具新增，或點線編輯。
        <br />
        {maReturnOverlay && <>菱形：收盤突破後的最高價或跌破後的最低價，收盤反向穿回才標記。圓點：當根影線越過均線、實體留在原側。幅度依極值當根均線計算；預設 1%，輸入 0 顯示全部，不影響提醒。<br /></>}
        ATR 線寬＝0.02 × 14 根 K 棒 ATR 換算成像素（1–4 px）；像素模式固定 1–4 px。新增的 SMA／EMA 預設為 2px，已儲存的指標保留原設定。
      </HelpDisclosure>
    </section>
  );
}
