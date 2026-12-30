import { Users } from 'lucide-react';
import { insiderBuysFor, insiderBuysUnconfirmed } from '../../report/insiderBuys';
import { useInsiderBuys } from '../useInsiderBuys';
import { FinancialNote } from './FinancialNote';
import '../chips.css';

const amount = (value: number) => `US$${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;

export function InsiderBuysCard({ symbol }: { symbol: string }) {
  const report = useInsiderBuys(true, 0);
  // A missing file is not evidence of absence, including before the initial
  // complete EDGAR window is published. Keep other financial cards unchanged.
  if (!report) return null; // Missing source remains a data-status concern, not a stock-card failure.
  const row = insiderBuysFor(report, symbol);
  const unconfirmed = insiderBuysUnconfirmed(report, symbol);
  const incomplete = report.incomplete || (report.filterCoverage && report.filterCoverage.status !== 'complete');
  return <article className="card chip-card" aria-label="美股內部人買進">
    <header className="chip-head">
      <h3><Users size={16} aria-hidden="true" /> 美股內部人買進</h3>
      <span className="chip-source">SEC Form 4 · {report.asOf}</span>
    </header>
    <div className="chip-body">
      {incomplete && <p>資料涵蓋至 {report.asOf.slice(5).replace('-', '/')}
        {report.coverage && `（最近 30 天已涵蓋 ${report.coverage.coveredTradingDays}/${report.coverage.expectedTradingDays} 個交易日）`}；
        {unconfirmed ? '此公司部分申報未確認，暫不判定集體買進' : '部分申報尚未取得，資料不完整'}；未列出不代表沒有買進。</p>}
      {row ? <>
        <p>{report.coverage ? '已涵蓋申報' : '近 90 天'}：{row.insiderCount} 組申報內部人，合計 {amount(row.totalAmount)}；最近一筆 {row.lastDate}。</p>
        {row.clusterBuy && !unconfirmed && <p className="fin-chip">近 30 天內部人集體買進</p>}
        <ul>{row.insiders.map((insider, index) =>
          <li key={index}>{insider.name}（{insider.title}）：{amount(insider.amount)} · {insider.lastDate}</li>
        )}</ul>
      </> : !incomplete && <p>近 90 天未查到符合條件的買進。</p>}
      <FinancialNote className="chip-def" label="內部人買進口徑">
        <p>按申報列的股數乘以成交價；只計 SEC Form 4 交易代碼 P，不含已標記的 10b5-1 計畫交易。30 天至少三組獨立內部人即標為集體買進；聯名申報算一組，不重複計算金額。不是投資建議。</p>
      </FinancialNote>
    </div>
  </article>;
}
