import { useState } from "react";
import { institutionsSchema } from "../../report/research";
import { formatCalendarDates, formatMarketVolume, formatMarketVolumeDetail } from "../format";
import {
  HistoryPlot,
  num,
  pct,
  Provenance,
  ReadingValue,
  ResearchNote,
  Stat,
  Status,
  useResearch,
} from "./Common";
const roles = {
  foreign: "外資及陸資（含外資自營商）",
  trust: "投信",
  dealer: "自營商（自行買賣＋避險）",
};
export function InstitutionPanel({ symbol }: { symbol: string }) {
  return (
    <section key={symbol} className="card data-research" aria-label="法人買賣超">
      <h3>法人買賣超</h3>
      <div className="research-content"><InstitutionData symbol={symbol} /></div>
    </section>
  );
}
function InstitutionData({ symbol }: { symbol: string }) {
  const { data, error } = useResearch(
    `institutions/${encodeURIComponent(symbol)}`,
    institutionsSchema,
    symbol,
  );
  const [role, setRole] = useState<keyof typeof roles>("foreign"),
    [window, setWindow] = useState("20");
  if (!data) return <Status error={error} />;
  const pointReading = (shares: number) => {
    const text = formatMarketVolume(shares, symbol);
    const exact = formatMarketVolumeDetail(shares, symbol);
    return { text, detail: text !== exact ? `原始股數：${exact}` : undefined };
  };
  const amount = (shares: number | null | undefined) =>
    shares == null ? "N/A" : <ReadingValue {...pointReading(shares)} />;
  const last = data.rows.at(-1),
    summary = data.summary[role],
    cost = data.costs[role][window];
  return (
    <>
      <Provenance data={data} formatDates={formatCalendarDates} />
      <div className="research-controls">
        <label>
          法人
          <select
            aria-label="法人"
            value={role}
            onChange={(e) => setRole(e.target.value as keyof typeof roles)}
          >
            {Object.entries(roles).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <dl className="research-stats">
        <Stat label="資料日買進" value={amount(last?.[role].buy)} />
        <Stat label="資料日賣出" value={amount(last?.[role].sell)} />
        {[1, 5, 10, 20, 60].map((w) => {
          const v = summary.windows[w];
          return (
            <Stat
              key={w}
              label={`${w === 1 ? "資料日" : `近 ${w} 日`}買賣超`}
              value={amount(v?.net)}
              note={`${v?.observations ?? 0}/${w} 筆${v?.complete ? "" : " · 歷史不足"}`}
            />
          );
        })}
        <Stat
          label={summary.streak >= 0 ? "連續買超" : "連續賣超"}
          value={`${Math.abs(summary.streak)} 日`}
          note="截至實際資料日，觀測連續性依官方報表"
        />
        {role === "foreign" && (
          <Stat
            label="外資淨買超／當日成交量"
            value={pct(last?.netVolumePct)}
          />
        )}
      </dl>
      <HistoryPlot
        points={data.rows.map((r) => [r.date, r[role].net])}
        secondary={data.rows.map((r) => [r.date, r.close])}
        label={`${roles[role]}買賣超柱狀圖／收盤價`}
        pointReading={pointReading}
        bars
      />
      {data.marketPriceSource && <Provenance data={data.marketPriceSource} label="收盤價來源" formatDates={formatCalendarDates} />}
      <details>
        <summary>每日明細與法人分類</summary>
        <div className="research-table">
          <table>
            <thead>
              <tr>
                <th>日期</th>
                <th>買進</th>
                <th>賣出</th>
                <th>淨買超</th>
                <th>收盤 TWD</th>
              </tr>
            </thead>
            <tbody>
              {[...data.rows].reverse().map((r) => (
                <tr key={r.date}>
                  <td>{r.date}</td>
                  <td>{amount(r[role].buy)}</td>
                  <td>{amount(r[role].sell)}</td>
                  <td>{amount(r[role].net)}</td>
                  <td>{num(r.close)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="source-note">
          滿 1 張四捨五入至整張，不足 1 張以股顯示；估計與圖形使用原始股數。外資＝不含外資自營商之外陸資＋外資自營商；投信獨立；自營商＝自行買賣＋避險。各分項依官方股數核對合計，不由外資持股比率變動推算。淨額占量比優先使用同日官方成交股數，缺少時才採既有日K量。最新外資自營商淨額{" "}
          {amount(last?.foreignDealer.net)}
          ，自營商自行買賣 {amount(last?.dealerOwn.net)}
          、避險 {amount(last?.dealerHedge.net)}。
        </p>
      </details>
      <h4>法人買超日價格區間（估計）</h4>
      <label>
        估計窗口{" "}
        <select
          aria-label="法人估計窗口"
          value={window}
          onChange={(e) => setWindow(e.target.value)}
        >
          {[5, 20, 60].map((w) => (
            <option key={w} value={w}>
              {w} 個交易日
            </option>
          ))}
        </select>
      </label>
      {cost && (
        <>
          <dl className="research-stats">
            <Stat label="估計買超日參考價（TWD）" value={num(cost.reference)} />
            <Stat
              label="買超日收盤價區間（TWD）"
              value={`${num(cost.closeLow)}～${num(cost.closeHigh)}`}
            />
            <Stat
              label="買超日市場均價區間（TWD）"
              value={`${num(cost.low)}～${num(cost.high)}`}
            />
            <Stat
              label="最新快取收盤距參考價"
              value={pct(cost.distancePct)}
              note={`價格日 ${cost.currentAsOf ?? "未提供"} · ${num(cost.currentClose)} TWD`}
            />
            <Stat
              label="有效／正買超日"
              value={`${cost.observations}／${cost.positiveDays} 日`}
              note={`覆蓋 ${num(cost.coveragePct, 1)}%（要求 ${window} 日）`}
            />
          </dl>
          <details>
            <summary>估計使用的實際觀測日</summary>
            <div className="research-table">
              <table>
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>正向淨買超</th>
                    <th>市場日均價／收盤代理 TWD</th>
                    <th>收盤 TWD</th>
                  </tr>
                </thead>
                <tbody>
                  {cost.days.map((d) => (
                    <tr key={d.date}>
                      <td>{d.date}</td>
                      <td>{amount(d.net)}</td>
                      <td>{num(d.marketAverage)}</td>
                      <td>{num(d.close)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <ResearchNote title="估計方式與資料限制">
            <p>
              Σ（每日市場均價 × max(淨買超股數, 0)）÷ Σ max(淨買超股數,
              0)；分母為零＝N/A。
              {cost.priceBasis === "official-market-VWAP"
                ? "使用官方市場成交值÷成交股數，仍非法人逐筆成交均價。"
                : "未配對官方成交值的日期採收盤價代理；股價還原口徑相差超過 0.5% 的日期排除，不混入估計。"}
              淨買賣超無法辨識原有庫存、個別帳戶或賣出歸屬，因此不是實際持倉成本或防守價。拆股後的價格／歷史股數可能不同口徑，區間只供公開資料研究；資料不足不推估補值。
            </p>
          </ResearchNote>
        </>
      )}
    </>
  );
}
