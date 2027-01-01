import type { FinancialsAudit } from "../report/financialsAudit";
import { HelpDisclosure } from "./HelpDisclosure";
import { DataStatusStockLink, type DataStatusNavigate } from "./DataStatusStockLink";
import { formatCalendarDates } from "./format";

const laneNames = { us: "美國公司", foreign: "外國公司（在美上市）", tw: "台股" } as const;
const statusLabels = { ok: "補件正常", late: "需要注意", stale: "補件停擺", unchecked: "尚未檢查" } as const;
const groups = [
  ["complete", "完整"],
  ["queued", "排隊中，系統會補"],
  ["none", "來源沒有"],
  ["stuck", "卡住"],
] as const;
const shortShown = 50;
const number = (value: number) => value.toLocaleString("zh-TW");

function Lane({ lane, navigate }: { lane: FinancialsAudit["lanes"][number]; navigate: DataStatusNavigate }) {
  return (
    <li className="data-status-hold">
      <div className="financials-audit-title">
        <h4>{laneNames[lane.id]}{lane.total !== null && ` ${number(lane.total)} 檔`}</h4>
        <span className={`data-status-badge is-${lane.status === "unchecked" ? "unknown" : lane.status}`}>
          {statusLabels[lane.status]}
        </span>
      </div>
      {lane.warnings.map(({ level, text }) => <p key={text} className={`financials-audit-warning is-${level}`}>{text}</p>)}
      {!lane.groups || !lane.reasons ? <p>第一次檢查還沒完成，目前不知道有沒有缺口。</p> : <>
        <dl className="financials-audit-counts">
          {groups.map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{number(lane.groups![key])}</dd></div>)}
          {!!lane.groups.short && <div><dt>歷史太短</dt><dd>{number(lane.groups.short)}</dd></div>}
        </dl>
        {!!lane.shortHistory?.length && <HelpDisclosure label={lane.groups.short! > shortShown
          ? `歷史太短的季報公司（市值最大的 ${shortShown} 家）` : `歷史太短的季報公司（${lane.groups.short} 家）`}>
          <p>不到 12 季或不到 3 年就算太短，只計有營收和淨利的期間。系統會從公司公告慢慢補。</p>
          <ul className="financials-audit-stuck">
            {lane.shortHistory.slice(0, shortShown).map(([symbol, q, y]) => <li key={symbol}><b>{symbol}</b><span>{q} 季、{y} 年</span></li>)}
          </ul>
        </HelpDisclosure>}
        <p>
          補件紀錄 {lane.checkedOn}
          {lane.before && ` · 排隊 ${lane.before.date.slice(5).replace("-", "/")} 時 ${number(lane.before.queued)} 檔，現在 ${number(lane.groups.queued)} 檔`}
        </p>
        {lane.groups.queued + lane.groups.none + lane.groups.stuck > 0 && <HelpDisclosure label="各種原因">
          {groups.slice(1).map(([key, label]) => lane.reasons![key as "queued" | "none" | "stuck"].length > 0 && <p key={key}>
            <b>{label}</b>：{lane.reasons![key as "queued" | "none" | "stuck"].map(([text, n]) => `${text} ${number(n)} 檔`).join("；")}
          </p>)}
        </HelpDisclosure>}
        {lane.stuck.length > 0 && <HelpDisclosure label={lane.groups.stuck > lane.stuck.length
          ? `卡住的股票（市值最大的 ${lane.stuck.length} 檔）` : `卡住的股票（${lane.stuck.length} 檔）`}>
          <ul className="financials-audit-stuck">
            {lane.stuck.map(([symbol, text]) => <li key={symbol}><DataStatusStockLink symbol={symbol} page="financials" navigate={navigate} /><span>{formatCalendarDates(text)}</span></li>)}
          </ul>
        </HelpDisclosure>}
      </>}
    </li>
  );
}

export function FinancialsAuditSection({ audit, navigate }: { audit: FinancialsAudit; navigate: DataStatusNavigate }) {
  const outside = audit.unquoted;
  return (
    <section className="console-card" aria-label="財報完整度">
      <h3>財報完整度</h3>
      <p>每天自動核對全部股票的財報。每檔只算在一格；排隊中是正常的補件進度，不是錯誤。</p>
      <ul className="data-status-list">{audit.lanes.map(lane => <Lane key={lane.id} lane={lane} navigate={navigate} />)}</ul>
      {outside && outside.US + outside.TW > 0
        && <p>另有美股 {number(outside.US)} 檔、台股 {number(outside.TW)} 檔近期沒有成交或行情，不在這次核對名單內。</p>}
    </section>
  );
}
