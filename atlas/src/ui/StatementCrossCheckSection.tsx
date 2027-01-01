import type { StatementCrossCheck } from "../report/statementCrossCheck";
import { HelpDisclosure } from "./HelpDisclosure";
import { DataStatusStockLink, type DataStatusNavigate } from "./DataStatusStockLink";
import { formatCalendarDates } from "./format";

const number = (value: number) => value.toLocaleString("zh-TW");

export function StatementCrossCheckSection({ result, navigate }: { result: StatementCrossCheck; navigate: DataStatusNavigate }) {
  return (
    <section className="console-card" aria-label="數字核對">
      <h3>數字核對</h3>
      <p>每天比對應該一致的數字。少數不同有正常原因（公司重編、雙重股權等）；突然變多才會標示並通知。</p>
      {!result.checks ? <p>這次核對沒有做完，目前不知道有沒有不一致。</p> : <ul className="data-status-list">
        {result.checks.map(check => (
          <li key={check.id} className="data-status-hold">
            <div className="financials-audit-title">
              <h4>{check.label}</h4>
              {check.alert && <span className="data-status-badge is-late">突然變多</span>}
            </div>
            <p>
              {check.compared === 0 ? "目前沒有可以比對的資料" : `${number(check.off)} 檔不同／比對 ${number(check.compared)} 檔`}
              {check.alert && ` · ${check.alert.since.slice(5).replace("-", "/")} 起從 ${number(check.alert.from)} 檔增加`}
            </p>
            {check.largest.length > 0 && <HelpDisclosure label={check.off > check.largest.length
              ? `市值最大的 ${check.largest.length} 檔` : `不同的股票（${check.off} 檔）`}>
              <ul className="financials-audit-stuck">
                {check.largest.map(([symbol, text]) => <li key={symbol}><DataStatusStockLink symbol={symbol} page="financials" navigate={navigate} /><span>{formatCalendarDates(text)}</span></li>)}
              </ul>
            </HelpDisclosure>}
          </li>
        ))}
      </ul>}
    </section>
  );
}
