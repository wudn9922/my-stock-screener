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
import { useStockMaSyncState } from '../app/useStockMaSync';
import { canAddParameterSma, isForeignLockedSma } from '../app/stockMaSync';
import { MAX_PARAMETER_PERIOD, PARAMETER_LIMIT_MESSAGE } from '../cloud/stockTimeframeParameters';
import { DEFAULT_MA_PERIOD, showsDefaultMovingAverage } from '../app/defaultMovingAverage';

const PARAMETER_RANGE_MESSAGE = `個股均線週期需為 1～${MAX_PARAMETER_PERIOD}`;

export function IndicatorPanel({
  store,
  symbol,
  timeframe,
  indicators,
  maReturnOverlay,
}: {
  store: AppStore;
  symbol: string;
  timeframe: Timeframe;
  indicators: IndicatorInstance[];
  maReturnOverlay?: { enabled: boolean; onToggle: () => void };
}) {
  const periodId = useId();
  const typeId = useId();
  const maReturnHelpId = useId();
  const [period, setPeriod] = useState('24');
  const [indicatorType, setIndicatorType] = useState<IndicatorType>('SMA');
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState('');
  const symbolState = store.symbol(symbol);
  const indicatorHome = symbolState.preferences.ownershipMigration?.indicatorHome;
  const isVolume = indicatorType === 'Volume';
  // 1D/1W/1M stock charts: the SMA list is the stock's shared parameter set (null when not synced).
  const parameters = useStockMaSyncState(symbol, timeframe).parameters;
  const showsDefault = showsDefaultMovingAverage(symbolState, timeframe);

  const add = () => {
    setError('');
    try {
      const p = isVolume ? 1 : Number(period);
      if (!isVolume && (!Number.isInteger(p) || p < 1 || p > 5000)) return;
      if (parameters && indicatorType === 'SMA') {
        if (p > MAX_PARAMETER_PERIOD) { setError(PARAMETER_RANGE_MESSAGE); return; }
        if (!canAddParameterSma(indicators, timeframe, parameters, p)) { setError(PARAMETER_LIMIT_MESSAGE); return; }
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
      if (parameters && indicator.type === 'SMA' && nextPeriod > MAX_PARAMETER_PERIOD) { setError(PARAMETER_RANGE_MESSAGE); return; }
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
        <span>{indicators.length}</span>
      </div>
      <p className="muted small" data-testid="indicator-scope">
        {worldAssetFor(symbol)?.ticker ?? symbol} · {timeframe} 股票＋週期專屬
      </p>
      {parameters && (
        <p className="muted small" data-testid="parameter-sync-note">
          {timeframe} 的 SMA 即個股均線（所有清單共用），變更後自動同步，最多 4 條。
        </p>
      )}
      <TimeframeStudyLock store={store} symbol={symbol} timeframe={timeframe} />
      <HelpDisclosure label="指標儲存說明">
        指標按目前個股與 K 線週期分開保留；啟用儲存時，新增與修改會自動儲存，不需要另存組合。儲存狀態顯示於圖表下方。
      </HelpDisclosure>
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
      {maReturnOverlay && (
        <div className="ma-return-panel-control">
          <button type="button" className="ghost-button ma-return-toggle"
            data-testid="ma-return-toggle" aria-pressed={maReturnOverlay.enabled}
            aria-describedby={maReturnHelpId} onClick={maReturnOverlay.onToggle}>
            穿越後收回距離
          </button>
          <p id={maReturnHelpId} className="muted small ma-return-help">
            已收盤 K 棒回原側才標記；非交易訊號。
          </p>
        </div>
      )}
      {showsDefault && (
        <div className="ma-card default-ma-card" data-testid="default-ma">
          <div className="ma-card-title">
            <span className="color-dot" style={{ background: indicatorColors[0] }} />
            <b>SMA {DEFAULT_MA_PERIOD}</b>
            <span className="muted small">預設顯示，未儲存</span>
          </div>
          <div className="ma-actions">
            <IconButton label={`移除預設 SMA ${DEFAULT_MA_PERIOD}`}
              onClick={() => store.setMovingAveragePreference(symbol, 'empty', timeframe, true)}>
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
                <span className="ma-foreign-note" data-testid="ma-foreign-locked">已鎖定、不屬於個股參數</span>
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
                onClick={() => store.removeIndicator(symbol, indicator.id)}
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
      <HelpDisclosure label="指標鎖定與線寬說明">
        鎖定後仍可隱藏／顯示，解鎖後才能修改或刪除。
        <br />
        ATR 線寬＝0.02 × 14 根 K 棒 ATR 換算成像素（1–4 px）；像素模式固定 1–4 px。新增的 SMA／EMA 預設為 2px，已儲存的指標保留原設定。
      </HelpDisclosure>
    </section>
  );
}
