import { useEffect, useState } from 'react';
import { FinancialNote } from './FinancialNote';
import { loadFinancials, type FinancialHistory, type FinancialsLoadResult, type PeriodKind } from '../../fundamentals/FinancialHistory';
import { MAX_PEERS, industryPeers, peerFigures, peerExclusion, metricExclusion, PEER_COLUMNS, selectedPeerMedians } from '../../fundamentals/peerComparison';
import { loadThemes } from '../../report/themes';
import { loadUniverse } from '../../report/universe';
import type { PageProps } from '../../pages/pageProps';
import { SymbolSearch } from '../SymbolSearch';
import { displayTicker, formatPercent } from '../format';

/** Kept below the existing statement cards and loaded only when expanded. */
export function PeerComparison({
  history,
  kind,
  navigate,
}: {
  history: FinancialHistory;
  kind: PeriodKind;
  navigate: PageProps['navigate'];
}) {
  const [open, setOpen] = useState(false);
  const [symbols, setSymbols] = useState<string[]>([]);
  const [results, setResults] = useState<Record<string, FinancialsLoadResult>>({});
  const [discovered, setDiscovered] = useState(false);
  const [limitHit, setLimitHit] = useState(false);
  const [note, setNote] = useState('展開後依全市場產業分類尋找同業，也可自行加入股票。');
  useEffect(() => {
    if (!open) return;
    let active = true;
    void Promise.all([loadUniverse(), loadThemes(false, history.market === 'TW' ? 'tw' : 'us')]).then(([result, themes]) => {
      if (!active) return;
      const { peers, basis } = industryPeers(history.symbol,
        result.status === 'ok' ? result.universe.markets[history.market]?.items ?? [] : [],
        themes.status === 'ok' ? themes.data.themes : []);
      setSymbols((previous) => (previous.length ? previous : peers.map((item) => item.symbol)));
      setDiscovered(true);
      setNote(
        peers.length ? `預設同業${basis}，可自行更換。` : '沒有可用的同產業分類，請自行選擇比較對象。',
      );
    });
    return () => {
      active = false;
    };
  }, [open, history.symbol, history.market]);
  useEffect(() => {
    if (!open) return;
    let active = true;
    void Promise.all(
      symbols.map(async (symbol) => {
        const result = await loadFinancials(symbol);
        if (active) setResults((previous) => ({ ...previous, [symbol]: result }));
      }),
    );
    return () => {
      active = false;
    };
  }, [open, symbols]);
  const target = open ? peerFigures(history, kind) : null;
  const rows = open ? [history.symbol, ...symbols.filter((symbol) => symbol !== history.symbol)].map((symbol) => {
    const result = results[symbol];
    const data = symbol === history.symbol ? history : result?.status === 'ok' ? result.data : null;
    const figures = symbol === history.symbol ? target : data ? peerFigures(data, kind, target?.comparisonEnd) : null;
    const rowReason = target && figures && symbol !== history.symbol ? peerExclusion(target, figures) : null;
    return { symbol, result, data, figures, rowReason };
  }) : [];
  const pending = !discovered || symbols.some((symbol) => !results[symbol]);
  const excluded = rows.slice(1).filter(({ rowReason, result }) => rowReason || (result && result.status !== 'ok'));
  const medians = target ? selectedPeerMedians(target, rows.slice(1).flatMap(({ figures }) => figures ? [figures] : [])) : [];
  return (
    <details className="fin-peers research-disclosure" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        同業比較 <span>展開比較成長、獲利與現金流</span>
      </summary>
      {open && (
        <div className="research-disclosure-body">
          <p className="muted">{note}</p>
          <SymbolSearch
            mode="dropdown"
            localSymbols={[]}
            onSelect={({ symbol }) => {
              if (symbol === history.symbol || symbols.includes(symbol)) return;
              if (symbols.length >= MAX_PEERS) { setLimitHit(true); return; }
              setLimitHit(false);
              setSymbols(previous => [...previous, symbol]);
            }}
          />
          {limitHit && <p role="status">已選滿 {MAX_PEERS} 家，請先在表格右側移除一家，再搜尋加入其他同業。</p>}
          {excluded.length > 0 && <p className="muted">目前未納入中位數：{excluded.map(({ symbol }) => displayTicker(symbol)).join('、')}。</p>}
          <div className="research-table-scroll">
            <table className="research-table" aria-label="同業財報比較">
              <thead>
                <tr>
                  <th>股票／期末日</th>
                  {PEER_COLUMNS.map((column) => (
                    <th key={column.id}>{column.label}</th>
                  ))}
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ symbol, result, data, figures, rowReason }) => (
                  <tr key={symbol}>
                    <th>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => navigate({ page: 'financials', symbol, p: kind === 'quarterly' ? 'q' : 'a' })}
                      >
                        {displayTicker(symbol)}
                      </button>
                      <small>
                        {figures ? figures.comparisonEnd ?? '無期末資料' : result && result.status !== 'ok' ? `不納入：${result.message}` : '載入中…'}
                        {figures?.date && figures.date !== figures.comparisonEnd && `（報表日期 ${figures.date}）`}
                        {data ? ` · ${data.currency}` : ''}
                      </small>
                      {rowReason && <small>不納入：{rowReason}</small>}
                    </th>
                    {PEER_COLUMNS.map((column, index) => {
                      const figure = figures?.figures[index];
                      const cellReason = symbol !== history.symbol && !rowReason && figure ? metricExclusion(figure) : null;
                      const prior = figure && 'baseEnd' in figure && figure.baseEnd;
                      const help = [rowReason || cellReason ? `不納入：${rowReason ?? cellReason}` : figure?.reason,
                        prior ? `同期比較：${prior} 至 ${figures?.comparisonEnd}` : null].filter(Boolean).join('；');
                      return (
                        <td key={column.id} className={rowReason || cellReason ? 'muted' : undefined} title={help || undefined}>
                          {formatPercent(figure?.value ?? null)}
                          {cellReason && <small>（不納入：{cellReason}）</small>}
                        </td>
                      );
                    })}
                    <td>
                      {symbol !== history.symbol && (
                        <button
                          type="button"
                          className="text-button"
                          aria-label={`移除比較 ${symbol}`}
                          onClick={() => { setLimitHit(false); setSymbols(previous => previous.filter(entry => entry !== symbol)); }}
                        >
                          移除
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th scope="row">所選同業中位數 <small>（至少 3 家）</small></th>
                  {!target?.comparisonEnd ? <td colSpan={PEER_COLUMNS.length}>這檔股票沒有可對齊的期間</td>
                    : pending ? <td colSpan={PEER_COLUMNS.length}><span role="status">計算中</span></td>
                    : medians.map(({ n, value }, index) => (
                    <td key={PEER_COLUMNS[index]!.id}>
                      {formatPercent(value)} <small>（{n} 家）</small>
                    </td>
                  ))}
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
          <FinancialNote label="同業比較說明"><p>
            目前比較{kind === 'quarterly' ? '季度' : '年度'}
            資料；以本股期末尋找各同業最接近的同期財報。缺值或金融業不適用欄位顯示「—」，滑過數值可查看原因。ROE
            沿用既有財報計算口徑。中位數只計目前選定的比較對象，不含這檔股票，也不是全產業統計。
            各欄須有至少 3 家有效資料，限同市場、實際期末相差不超過 14 天；成長率以各公司自身幣別計算，可跨幣別比較，不納入近似值。
          </p></FinancialNote>
        </div>
      )}
    </details>
  );
}
