import { useState } from 'react';
import { Users } from 'lucide-react';
import { insiderBuysFor } from '../../report/insiderBuys';
import { useInsiderBuys } from '../useInsiderBuys';
import { FinancialNote } from './FinancialNote';
import '../chips.css';

const amount = (value: number) => `US$${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;

export function InsiderBuysCard({ symbol }: { symbol: string }) {
  const [attempt, setAttempt] = useState(0);
  const report = useInsiderBuys(true, attempt);
  // A missing file is not evidence of absence, including before the initial
  // complete EDGAR window is published. Keep other financial cards unchanged.
  if (report === undefined) return null;
  if (report === null) return <article className="card chip-card" aria-label="美股內部人買進">
    <p role="status">美股內部人買進資料暫時無法取得。<button type="button" onClick={() => setAttempt(n => n + 1)}>重試</button></p>
  </article>;
  const row = insiderBuysFor(report, symbol);
  return <article className="card chip-card" aria-label="美股內部人買進">
    <header className="chip-head">
      <h3><Users size={16} aria-hidden="true" /> 美股內部人買進</h3>
      <span className="chip-source">SEC Form 4 · {report.asOf}</span>
    </header>
    <div className="chip-body">
      {row ? <>
        <p>近 90 天：{row.insiderCount} 組申報內部人，合計 {amount(row.totalAmount)}；最近一筆 {row.lastDate}。</p>
        {row.clusterBuy && <p className="fin-chip">近 30 天內部人集體買進</p>}
        <ul>{row.insiders.map((insider, index) =>
          <li key={index}>{insider.name}（{insider.title}）：{amount(insider.amount)} · {insider.lastDate}</li>
        )}</ul>
      </> : <p>近 90 天未查到符合條件的買進。</p>}
      <FinancialNote className="chip-def" label="內部人買進口徑">
        <p>按申報列的股數乘以成交價；只計 SEC Form 4 交易代碼 P，不含已標記的 10b5-1 計畫交易。30 天至少三組獨立內部人即標為集體買進；聯名申報算一組，不重複計算金額。不是投資建議。</p>
      </FinancialNote>
    </div>
  </article>;
}
