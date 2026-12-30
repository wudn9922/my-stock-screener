import { Users } from 'lucide-react';
import { useState } from 'react';
import { insiderBuysFor, insiderBuysUnconfirmed } from '../../report/insiderBuys';
import { formatDateTime } from '../format';
import { monthDay } from '../../report/twChips';
import { useInsiderBuys } from '../useInsiderBuys';
import { FinancialNote } from './FinancialNote';
import '../figures.css';
import '../chips.css';

const amount = (value: number) => `US$${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;

/** 籌碼 of a US stock. Always says what was checked: a missing file or an unread filing is not evidence of no purchases. */
export function InsiderBuysCard({ symbol }: { symbol: string }) {
  const [attempt, setAttempt] = useState(0);
  const report = useInsiderBuys(true, attempt);
  const row = report ? insiderBuysFor(report, symbol) : null;
  const unconfirmed = !!report && insiderBuysUnconfirmed(report, symbol);
  const incomplete = !!report && (report.incomplete || (report.filterCoverage && report.filterCoverage.status !== 'complete'));
  const period = report?.coverage ? `${monthDay(report.coverage.from)}–${monthDay(report.coverage.through)}` : '近 90 天';
  return <article className="card chip-card" aria-label="美股內部人買進">
    <header className="chip-head">
      <h3><Users size={16} aria-hidden="true" /> 內部人買進</h3>
      <span className="chip-source">SEC Form 4{report && ` · ${report.asOf}`}</span>
    </header>
    {!report ? <p className="chip-empty" role="status">{report === undefined ? '載入內部人資料中…' : <>美股內部人買進資料暫時無法取得。
      <button type="button" className="chip-retry" onClick={() => setAttempt(n => n + 1)}>重試</button></>}</p>
      : <div className="chip-body">
        {row ? <>
          <div className="fin-headline">
            <b className="fin-big">{amount(row.totalAmount)}</b>
            <span className="fin-period">{period}</span>
          </div>
          <div className="fin-chips">
            <span className="fin-chip">{row.insiderCount} 人買進</span>
            <span className="fin-chip">最近一筆 {formatDateTime(row.lastDate, false)}</span>
            {row.clusterBuy && !unconfirmed && <span className="fin-chip up">近 30 天內部人集體買進</span>}
          </div>
          <ul className="insider-list">{row.insiders.map((insider, index) => <li key={index}>
            <time dateTime={insider.lastDate}>{formatDateTime(insider.lastDate, false)}</time>
            <span>{insider.name}<small>{insider.title}</small></span>
            <span className="insider-amount">{amount(insider.amount)}</span>
          </li>)}</ul>
        </> : <p className="insider-none">{period}沒有查到內部人用自己的錢買進。</p>}
        {incomplete && <p className="chip-warn">{unconfirmed ? '這家公司有申報還沒確認，' : '部分申報還沒讀到，'}可能有漏。</p>}
        <FinancialNote className="chip-def" label="計算方式">
          <p>只算內部人在市場上買進的金額，不含賣出、配股和預先排定的 10b5-1 計畫。30 天內至少三組獨立內部人買進，就標為集體買進；聯名申報算一組。
            {report.coverage && `最近 30 天已讀到 ${report.coverage.coveredTradingDays}/${report.coverage.expectedTradingDays} 個交易日。`}不是投資建議。</p>
        </FinancialNote>
      </div>}
  </article>;
}
