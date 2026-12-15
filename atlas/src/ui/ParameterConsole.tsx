import { HelpDisclosure } from './HelpDisclosure';
import { useEffect, useState, useSyncExternalStore, type FormEvent } from 'react';
import {
  FIXED_PARAMETER_GROUPS,
  FIXED_STOCK_GROUP,
  parameterMAs,
  parseMovingAverages,
  settingsApi,
  parameterStorageMessage,
  type IndexParameter,
  type ParameterGroup,
  type ParameterStock,
} from '../cloud/settingsApi';
import { DEFAULT_LIFF_ID } from '../cloud/lineIdentity';
import { ConsoleDialog } from './ConsoleDialog';
import { accessState, currentIdentity } from '../auth/access';
import { isVisibleStockParameterRow, stockParameterConsoleRows, stockParameterRows } from '../cloud/stockParameters';
import { saveStockParameters, retryStockParameterCleanup, StockParameterCleanupError } from '../cloud/saveStockParameters';
import { stockParametersChanged, type useStockParameters } from '../cloud/useStockParameters';
import { getStorageContextKey } from '../auth/storage';
import { indexMaParameters, indexMaRow } from '../cloud/indexMaParameters';

/** The original control panel's authenticated API, rendered inside the Atlas shell. */
export function ParameterConsole({ part = 'all', stockParameters }: {
  part?: 'all' | 'stocks'; stockParameters: ReturnType<typeof useStockParameters>;
}) {
  // Groups are created, renamed and deleted in 我的 › 清單 (ListManager); this keeps per-stock MA and group editing.
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const [groups, setGroups] = useState<ParameterGroup[]>([]);
  const { stocks, ready, error: stockError } = stockParameters;
  const [indices, setIndices] = useState<IndexParameter[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [ticker, setTicker] = useState('');
  const [groupId, setGroupId] = useState('tw_g1');
  const [mas, setMas] = useState('20, 50, 200');
  const [search, setSearch] = useState('');
  const [filterGroup, setFilterGroup] = useState('all');
  const [dialog, setDialog] = useState<{
    stock: ParameterStock;
    mode: 'edit' | 'delete' | 'remove';
  } | null>(null);
  const [editMas, setEditMas] = useState('');
  const [editGroup, setEditGroup] = useState('');
  const [cleanupFailure, setCleanupFailure] = useState<StockParameterCleanupError | null>(null);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setMessage('');
    setCleanupFailure(null);
    try {
      await action();
    } catch (error) {
      if (error instanceof StockParameterCleanupError) setCleanupFailure(error);
      setMessage(error instanceof Error ? error.message : '設定讀寫失敗');
    } finally {
      setBusy(false);
    }
  };
  const reloadGroups = async () => setGroups(await settingsApi<ParameterGroup[]>('groups.list'));
  const reload = async () => {
    await Promise.all([reloadGroups(), stockParameters.reload()]);
  };
  useEffect(() => {
    void run(reloadGroups);
  }, [stockParameters.context]);
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!ticker.trim()) return;
    void run(async () => {
      if (existingForTicker) {
        setEditGroup(stockParameterRows(stocks, ticker).find(row => row.group_id !== FIXED_STOCK_GROUP)?.group_id ?? groupId);
        setEditMas(parameterMAs(existingForTicker).join(', '));
        setDialog({ stock: existingForTicker, mode: 'edit' });
        return;
      }
      await saveStockParameters(ticker.trim().toUpperCase(), parseMovingAverages(mas), rowsForTicker[0], groupId, rowsForTicker);
      await reload();
      setTicker('');
      setMessage(parameterStorageMessage('股票與均線參數'));
    });
  };
  const names: Record<string, string> = {
    ...FIXED_PARAMETER_GROUPS,
    [FIXED_STOCK_GROUP]: '無分組（保留個股均線）',
    ...Object.fromEntries(groups.map((group) => [`custom_${group.id}`, group.name])),
  };
  const rowsForTicker = stockParameterRows(stocks, ticker);
  const existingForTicker = rowsForTicker.some(isVisibleStockParameterRow) ? rowsForTicker[0] : undefined;
  const uniqueStocks = stockParameterConsoleRows(stocks);
  const filteredStocks = uniqueStocks.filter(
    stock => (filterGroup === 'all' || stock.group_id === filterGroup) &&
      `${stock.ticker} ${names[stock.group_id] ?? stock.group_id}`.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
  );
  return (
    <section className="parameter-console" aria-label="個股均線參數">
      {part === 'all' && <h2>個股均線（所有清單共用）</h2>}
      <HelpDisclosure label="參數使用說明">各自設定股票、分組及均線；新增或改名分組請到「清單」。只有允許雲端保存的帳號，才會交由既有每日掃描與突破提醒服務使用。</HelpDisclosure>
      {(message || stockError) && (
        <p role="status" className="console-message">
          {message || stockError}
        </p>
      )}
      <div className="console-actions">
        <button type="button" className="ghost-button" disabled={busy} onClick={() => void run(reload)}>
          重新載入參數
        </button>
        {(access.emailAccount ? access.emailAccount.needsLink === false && !!access.emailAccount.lineUserId
          : !!currentIdentity()) &&
          <a href={`https://liff.line.me/${DEFAULT_LIFF_ID}?page=console`} className="text-button">在 LINE 開啟 Atlas</a>}
        {access.emailAccount?.needsLink === false && !access.emailAccount.lineUserId &&
          <span className="muted">尚未連結 LINE。可到「我的」的帳號卡片連結。</span>}
      </div>
      <>
      <form className="console-form" onSubmit={save}>
        <label>
          股票代號
          <input
            aria-label="參數股票代號"
            value={ticker}
            onChange={(event) => setTicker(event.target.value)}
            required
            maxLength={30}
            placeholder="2330.TW 或 NVDA"
          />
        </label>
        <label>
          分組
          <select aria-label="參數股票分組" value={groupId} onChange={(event) => setGroupId(event.target.value)}>
            {Object.entries(names).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          均線參數
          <input
            aria-label="股票均線參數"
            value={mas}
            onChange={(event) => setMas(event.target.value)}
            required
            placeholder="20, 50, 200"
          />
        </label>
        <button type="submit" className="primary-button" disabled={busy || !ready || !ticker.trim()}>
          {existingForTicker ? '編輯已有參數' : '新增股票參數'}
        </button>
      </form>
      {existingForTicker && (
        <p className="muted">
          此股票已有共用個股均線 {parameterMAs(existingForTicker).join(' / ')}，請確認原有參數後再編輯，不會新增第二筆。
        </p>
      )}
      <div className="console-actions parameter-filters">
        <label>
          搜尋已有參數股票
          <input
            type="search"
            aria-label="搜尋已有參數股票"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="輸入股票代號或分組名稱"
          />
        </label>
        <label>
          篩選組別
          <select aria-label="已有參數股票組別" value={filterGroup} onChange={(event) => setFilterGroup(event.target.value)}>
            <option value="all">全部組別</option>
            {Object.entries(names).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <span className="muted" aria-busy={!ready && !stockError}>{ready ? `${filteredStocks.length} 筆` : stockError ? "無法讀取" : "…"}</span>
      </div>
      <HelpDisclosure label="個股均線（所有清單共用）保存說明">
        每個正規化代號只用一筆均線：有分組用該分組列，沒有分組則保留無分組列。舊資料若有重複，以最後固定的無分組均線為準。所有清單及圖表共用；無分組本身不會觸發每日報告或監控。
      </HelpDisclosure>
      <div className="research-table-scroll parameter-stock-scroll" role="region" aria-label="已有參數股票清單" tabIndex={0}>
        <table className="research-table" aria-label="個人股票參數">
          <thead>
            <tr>
              <th>股票</th>
              <th>分組</th>
              <th>均線</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {filteredStocks.map((stock) => (
              <tr key={stock.id}>
                <th>{stock.ticker}</th>
                <td>{names[stock.group_id] ?? stock.group_id}</td>
                <td>{parameterMAs(stock).join(' / ') || '預設'}</td>
                <td>
                  <button
                    type="button"
                    className="text-button"
                    disabled={busy}
                    onClick={() => {
                      const rows = stockParameterRows(stocks, stock.ticker);
                      const editable = rows[0];
                      setMessage('');
                      setEditGroup(rows.find(row => row.group_id !== FIXED_STOCK_GROUP)?.group_id ?? FIXED_STOCK_GROUP);
                      setEditMas(parameterMAs(editable).join(', '));
                      setDialog({ stock: editable, mode: 'edit' });
                    }}
                  >
                    編輯
                  </button>
                  {stock.group_id !== FIXED_STOCK_GROUP && <button type="button" className="text-button" disabled={busy}
                    onClick={() => { setMessage(''); setDialog({ stock: stocks.find(row => row.id === stock.id)!, mode: 'remove' }); }}>
                    移出分組
                  </button>}
                  <button
                    type="button"
                    className="text-button"
                    disabled={busy}
                    onClick={() => {
                      setMessage('');
                      setDialog({ stock: stocks.find(row => row.id === stock.id)!, mode: 'delete' });
                    }}
                  >
                    刪除個股均線
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {ready && !filteredStocks.length && <p className="muted">{uniqueStocks.length ? '沒有符合搜尋與組別的股票。' : '還沒有個股均線參數。'}</p>}
      </div>
      {dialog && (
        <ConsoleDialog
          title={dialog.mode === 'edit' ? `編輯 ${dialog.stock.ticker} 均線參數` : dialog.mode === 'remove' ? '移出分組（保留均線）？' : '確定刪除個股均線？'}
          busy={busy}
          onClose={() => setDialog(null)}
        >
          {message && (
            <p role="alert" className="console-message">
              {message}
            </p>
          )}
          {cleanupFailure && <button type="button" className="ghost-button" disabled={busy}
            onClick={() => {
              setBusy(true);
              setMessage('');
              void retryStockParameterCleanup(cleanupFailure)
                .then(async () => {
                  await reload();
                  setCleanupFailure(null);
                  setDialog(null);
                  setMessage('個股均線已覆蓋，重複資料也已清除。');
                })
                .catch(error => setMessage(error instanceof Error ? error.message : '重複資料清除失敗'))
                .finally(() => setBusy(false));
            }}>重試清除重複資料</button>}
          {dialog.mode === 'edit' ? (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                void run(async () => {
                  await saveStockParameters(dialog.stock.ticker, parseMovingAverages(editMas), dialog.stock, editGroup, stockParameterRows(stocks, dialog.stock.ticker));
                  await reload();
                  setDialog(null);
                  setMessage(parameterStorageMessage('股票均線參數'));
                });
              }}
            >
              <label>
                組別
                <select
                  aria-label="編輯股票組別"
                  value={editGroup}
                  disabled={busy}
                  onChange={(event) => setEditGroup(event.target.value)}
                >
                  {Object.entries(names).map(([key, name]) => (
                    <option key={key} value={key}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                均線參數
                <textarea
                  aria-label="編輯股票均線參數"
                  value={editMas}
                  onChange={(event) => setEditMas(event.target.value)}
                  required
                  disabled={busy}
                />
              </label>
              <p>
                填入 1～4 個不重複的整數（1～1000），用逗號分隔。
                {stockParameterRows(stocks, dialog.stock.ticker).some(stock => stock.group_id !== FIXED_STOCK_GROUP) &&
                  stockParameterRows(stocks, dialog.stock.ticker).some(stock => stock.group_id === FIXED_STOCK_GROUP) &&
                  '此股票另有舊的無分組重複參數；確認儲存會覆蓋分組列的均線，並清除無分組重複筆。'}
              </p>
              <div className="console-actions">
                <button type="submit" className="primary-button" disabled={busy}>
                  確認編輯
                </button>
                <button type="button" className="ghost-button" disabled={busy} onClick={() => setDialog(null)}>
                  取消編輯
                </button>
              </div>
            </form>
          ) : dialog.mode === 'remove' ? (
            <>
              <p>將 {dialog.stock.ticker} 移出「{names[dialog.stock.group_id] ?? dialog.stock.group_id}」，並保留個股均線（所有清單共用）。移出後不再以這個分組取得報告或提醒資格。</p>
              <div className="console-actions">
                <button type="button" className="primary-button" disabled={busy} onClick={() => void run(async () => {
                  await saveStockParameters(dialog.stock.ticker, parameterMAs(dialog.stock), dialog.stock, FIXED_STOCK_GROUP, stockParameterRows(stocks, dialog.stock.ticker));
                  await reload();
                  setDialog(null);
                  setMessage('已移出分組；個股均線仍保留，所有清單共用。');
                })}>確認移出分組</button>
                <button type="button" className="ghost-button" disabled={busy} onClick={() => setDialog(null)}>取消移出</button>
              </div>
            </>
          ) : (
            <>
              <p>確定刪除 {dialog.stock.ticker} 的所有個股均線參數（包含舊重複列）？
                此操作也移除分組資格；仍在自選清單內的股票將改用清單預設均線。</p>
              <div className="console-actions">
                <button type="button" className="primary-button" disabled={busy} onClick={() => void run(async () => {
                  const context = getStorageContextKey();
                  const expected = stockParameterRows(stocks, dialog.stock.ticker);
                  const latest = stockParameterRows(await settingsApi<ParameterStock[]>('stocks.list'), dialog.stock.ticker);
                  if (context !== getStorageContextKey()) throw new Error('帳號或儲存權限已變更，請重新操作。');
                  if (JSON.stringify(latest) !== JSON.stringify(expected)) throw new Error('原有參數已變更，請重新載入後再操作。');
                  for (const row of latest) {
                    if (context !== getStorageContextKey()) throw new Error('帳號或儲存權限已變更，請重新操作。');
                    await settingsApi('stocks.delete', { id: row.id });
                    stockParametersChanged();
                  }
                  await reload();
                  setDialog(null);
                  setMessage('此股票的個股均線參數已刪除。');
                })}>確認刪除個股均線</button>
                <button type="button" className="ghost-button" disabled={busy} onClick={() => setDialog(null)}>取消刪除</button>
              </div>
            </>
          )}
        </ConsoleDialog>
      )}
      </>
      {access.isAdmin && access.storageMode === 'cloud' && (
        <details className="research-disclosure">
          <summary>大盤指數均線參數（管理員）</summary>
          <div className="research-disclosure-body">
            <button
              type="button"
              className="ghost-button"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  setIndices(await settingsApi<IndexParameter[]>('admin.index.list'));
                })
              }
            >
              載入大盤參數
            </button>
            {indices?.map((index) => (
              <IndexEditor
                key={index.ticker}
                index={index}
                busy={busy}
                onSave={(values) =>
                  void run(async () => {
                    const mas = parseMovingAverages(values);
                    // Daily only: timeframeMas is omitted, so the weekly/monthly sets stored from the chart stay.
                    await settingsApi('admin.index.save', {
                      ticker: index.ticker,
                      name: index.name,
                      mas,
                    });
                    // Index charts and the Markets page follow the same index_configs set at once.
                    const shared = indexMaRow(indexMaParameters.getSnapshot().rows, index.ticker);
                    const [ma1 = 0, ma2 = 0, ma3 = 0, ma4 = 0] = mas;
                    indexMaParameters.replace({ ticker: index.ticker, name: index.name, ma1, ma2, ma3, ma4,
                      timeframe_mas: shared?.timeframe_mas ?? index.timeframe_mas ?? null });
                    void indexMaParameters.refresh();
                    setMessage(`${index.ticker} 大盤參數已儲存`);
                  })
                }
              />
            ))}
          </div>
        </details>
      )}
    </section>
  );
}

function IndexEditor({ index, busy, onSave }: { index: IndexParameter; busy: boolean; onSave: (mas: string) => void }) {
  const [mas, setMas] = useState([index.ma1, index.ma2, index.ma3, index.ma4].filter((n) => n > 0).join(', '));
  return (
    <form
      className="console-actions"
      onSubmit={(event) => {
        event.preventDefault();
        onSave(mas);
      }}
    >
      <label>
        {index.name || index.ticker}
        <input aria-label={`${index.ticker} 均線參數`} value={mas} onChange={(event) => setMas(event.target.value)} required />
      </label>
      <button type="submit" className="ghost-button" disabled={busy}>
        儲存大盤參數
      </button>
    </form>
  );
}
