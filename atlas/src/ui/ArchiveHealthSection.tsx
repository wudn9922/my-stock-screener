import type { ArchiveHealth } from "../report/archiveHealth";

const entries = [
  ["splitCandidates", "疑似分割或面額變更"],
  ["badSegments", "疑似壞掉的價格片段"],
  ["missingSymbols", "有缺漏資料的代號"],
  ["noTradeFlatFraction", "無成交平線比例"],
] as const;
const reasons = {
  "archive-unavailable": "封存暫時無法讀取",
  "scope-insufficient": "有效資料不足",
  "producer-unavailable": "對應檢查尚未提供",
  "coverage-unavailable": "無法確認涵蓋範圍",
  "coverage-partial": "部分封存資料無法確認",
  "baseline-insufficient": "已知成交量資料不足，無法建立基準",
  "baseline-coverage-unavailable": "歷史封存檔案缺少或無法驗證",
} as const;

export function ArchiveHealthSection({ snapshot }: { snapshot: ArchiveHealth }) {
  return (
    <section className="console-card" aria-label="台股 K 線封存健康">
      <h3>台股 K 線封存健康</h3>
      {snapshot.window ? <p>
        {snapshot.window.start} 至 {snapshot.window.through}，共 {snapshot.window.sessions} 個已完成交易日。
      </p> : <p>目前無法確認抽查區間。</p>}
      <ul className="data-status-list">
        {entries.map(([key, label]) => {
          const metric = snapshot.metrics[key];
          const baseline = key === "noTradeFlatFraction" ? snapshot.metrics.noTradeFlatFraction.baseline : undefined;
          const format = (value: number) => key === "noTradeFlatFraction"
            ? value.toLocaleString("zh-TW", { style: "percent", maximumFractionDigits: 2 })
            : value.toLocaleString("zh-TW");
          return <li key={key} className="data-status-hold">
            <h4>{label}</h4>
            <p>
              {baseline !== undefined && "目前 "}
              <b>{metric.value === null ? "無法判定" : format(metric.value)}</b>
              {baseline !== undefined && <> / 基準 {baseline?.rate == null ? "無法判定" : format(baseline.rate)}</>}
              {metric.state === "warning" && metric.threshold !== null && <> · 超過警示門檻 {format(metric.threshold)}</>}
              {metric.reason && <> · {reasons[metric.reason]}</>}
            </p>
            {baseline && <p>基準區間：{baseline.start} 至 {baseline.through}，共 {baseline.sessions} 個已完成交易日。</p>}
            {key === "missingSymbols" && snapshot.missingIndexedFiles !== null
              && <p>索引列出但無法讀取的年度檔：{snapshot.missingIndexedFiles.toLocaleString("zh-TW")}</p>}
            {key === "noTradeFlatFraction" && snapshot.knownVolumeRows !== null && snapshot.flatZeroRows !== null
              && <p>{snapshot.flatZeroRows.toLocaleString("zh-TW")} 根平線／{snapshot.knownVolumeRows.toLocaleString("zh-TW")} 根有已知成交量的日 K</p>}
          </li>;
        })}
      </ul>
      <p>分割和壞片段是待覆核的候選；正常休市日不列入無成交比例。缺漏只計可判定的區間，不把未知上市或停牌天數當成缺值。</p>
    </section>
  );
}
