import { useEffect, useState } from "react";
import {
  DATA_STATUS_LABELS,
  HOLD_REASON_LABELS,
  STALE_US_LABELS,
  SOURCE_REVISION_LABELS,
  WORKFLOW_CADENCE_LABELS,
  workflowDeliveryEvidence,
  formatWorkflowInterval,
  dailyReportPublicationLabel,
  dataStatusSnapshotExpiresAt,
  fetchDataStatus,
  groupDataStatus,
  snapshotStatusSummary,
  sourceDeadlineText,
  missedSaturday, workflowLabel,
  type DataStatus,
  type DataStatusResult,
} from "../report/dataStatus";
import { PageState } from "./PageState";
import { formatCalendarDates } from "./format";
import { marketCalendar } from "../market-data/MarketCalendar";
import { HelpDisclosure } from "./HelpDisclosure";
import { ArchiveHealthSection } from "./ArchiveHealthSection";
import { FinancialsAuditSection } from "./FinancialsAuditSection";
import { StatementCrossCheckSection } from "./StatementCrossCheckSection";
import { DataStatusStockLink, type DataStatusNavigate } from "./DataStatusStockLink";
import "./dataStatus.css";

const taipei = (value: string | null) =>
  value
    ? /^\d{4}-\d{2}-\d{2}$/.test(value)
      ? value
      : new Intl.DateTimeFormat("zh-TW", {
          timeZone: "Asia/Taipei",
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hourCycle: "h23",
        }).format(new Date(value))
    : "未提供";

const heldLabels = {
  archiveTW: "台股 K 線封存調整暫停",
  archiveUS: "美股 K 線封存調整暫停",
  financialCurrency: "美股財報幣別變更待確認或保留",
} as const;

function ArchiveStaleUS({ audit }: { audit: NonNullable<DataStatus["archiveStaleUS"]> }) {
  const counts = audit.reasonCounts;
  return (
    <section className="console-card" aria-label="美股封存落後原因">
      <h3>美股封存落後超過 3 個交易日</h3>
      <p>收集前共 <b>{audit.count.toLocaleString("zh-TW")} 檔</b> · 檢查時間 {taipei(audit.observedAt)}（台北）</p>
      <p>現行名單 {(audit.count - audit.signalOnly).toLocaleString("zh-TW")} 檔，另有近期訊號 {audit.signalOnly} 檔不在名單內，不計入全市場分母。</p>
      {audit.count > 0 && <ul className="data-status-list">
        {(Object.keys(counts) as (keyof typeof STALE_US_LABELS)[]).map(reason =>
          <li key={reason} className="data-status-line">{STALE_US_LABELS[reason]} {counts[reason]?.toLocaleString("zh-TW")} 檔</li>)}
      </ul>}
      {audit.sourceRevision && (counts["us-source-revision"] ?? 0) > 0 && (
        <HelpDisclosure label="來源修正暫緩細分">
          <p>以下是上次拒收原因，不代表已查明是除息或拆併股。</p>
          <ul className="data-status-list">
            {(Object.entries(audit.sourceRevision.reasonCounts) as [keyof typeof SOURCE_REVISION_LABELS, number][]).map(([reason, count]) =>
              <li key={reason} className="data-status-line">{SOURCE_REVISION_LABELS[reason]} {count.toLocaleString("zh-TW")} 檔</li>)}
          </ul>
          <p>現行名單中：等待重試 {audit.sourceRevision.cooldown.toLocaleString("zh-TW")} 檔 · 已可重試 {audit.sourceRevision.due.toLocaleString("zh-TW")} 檔。
            其中等待重試的 {audit.sourceRevision.legacyEligible.toLocaleString("zh-TW")} 檔曾被舊開高低規則擋住，可優先重新核對，不代表資料已回補。</p>
        </HelpDisclosure>
      )}
      <p>依封存最後日期與已完成的紐約交易日計算，不等同本輪未更新檔數。近期訊號紀錄 {audit.scanSessions}/21 日，另有 {audit.unknownIndex} 檔無法判定封存日期。</p>
    </section>
  );
}

function HeldInputs({ holds, navigate }: { holds: DataStatus["heldInputs"]; navigate: DataStatusNavigate }) {
  return (
    <section className="console-card" aria-label="品質檢查暫停項目">
      <h3>品質檢查暫停項目</h3>
      <p>這些數字只計入已觀測到的暫停項目，不代表整個市場停更。</p>
      <p>訊號績效按市場與訊號版本檢查：有證據待查證的訊號不計入績效；占該組超過 10% 就保留舊績效。現役組樣本足夠時，扣除待查證與已知零量訊號後，原因不明的缺漏超過 5% 也會保留舊績效。</p>
      <ul className="data-status-list">
        {(Object.keys(heldLabels) as (keyof typeof heldLabels)[]).map(key => {
          const hold = holds?.[key];
          const change = hold?.change;
          return (
            <li key={key} className="data-status-hold">
              <h4>{heldLabels[key]}</h4>
              {!hold ? <p>未提供</p> : <>
                <p><b>{hold.count.toLocaleString("zh-TW")} 檔</b> · 觀測於 {taipei(hold.observedAt)}（台灣時間）</p>
                {change && <p>較上次有效快照{change.delta > 0
                  ? `增加 ${change.delta} 檔`
                  : change.delta < 0 ? `減少 ${-change.delta} 檔` : "無變動"}
                  （上次 {change.previousCount} 檔，{taipei(change.previousObservedAt)}）</p>}
                {hold.count > 0 && <p>原因：{(Object.keys(hold.reasonCounts) as (keyof typeof HOLD_REASON_LABELS)[])
                  .map(reason => `${HOLD_REASON_LABELS[reason]} ${hold.reasonCounts[reason]} 檔`).join("、")}</p>}
                {hold.samples.length > 0 && <p>例：{hold.samples.map(({ symbol, reason }, i) =>
                  <span key={symbol}>{i > 0 && "、"}<DataStatusStockLink symbol={symbol}
                    page={key === "financialCurrency" ? "financials" : "chart"} navigate={navigate} />
                    （{HOLD_REASON_LABELS[reason]}）</span>)}</p>}
              </>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

const digestOutcomeLabels = {
  updated: "已更新",
  unchanged: "驗證通過，內容未變",
  kept: "本次更新失敗，保留上次有效資料",
  refused: "本次拒絕發布，未確認有可用的舊資料",
} as const;

function DigestOutcome({ outcome }: { outcome: NonNullable<DataStatus["artifactOutcomes"]>["stockDigest"] }) {
  return (
    <section className="console-card" aria-label="個股摘要產出結果">
      <h3>個股摘要產出結果</h3>
      {!outcome ? <p>無法確認本次產出結果。</p> : <>
        <p><b>{digestOutcomeLabels[outcome.status]}</b> · 本次檢查 {taipei(outcome.checkedAt)}（台灣時間）</p>
        {outcome.artifactGeneratedAt && <p>可用資料產出於 {taipei(outcome.artifactGeneratedAt)}（台灣時間）</p>}
        {outcome.reason && <p>原因：{outcome.reason === "invalid-input" ? "資料或上游輸入未通過檢查" : "寫入失敗"}</p>}
      </>}
    </section>
  );
}

export function DataStatusPanel({ navigate }: { navigate: DataStatusNavigate }) {
  const [state, setState] = useState<DataStatusResult>();
  const [attempt, setAttempt] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [, updateCalendar] = useState(0);
  useEffect(() => {
    let active = true;
    void marketCalendar.ensure(now).then(() => { if (active) updateCalendar(tick => tick + 1); });
    return () => { active = false; };
  }, [now]);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    setState(undefined);
    void fetchDataStatus(abort.signal).then((result) => {
      if (!abort.signal.aborted) setState(result);
    });
    return () => abort.abort();
  }, [attempt]);
  if (!state) return <PageState kind="loading" title="載入資料狀態…" />;
  if (state.status !== "ok")
    return (
      <PageState
        kind="error"
        title="資料狀態暫時無法顯示"
        message={state.message}
        onRetry={() => setAttempt((n) => n + 1)}
      />
    );
  const { data } = state;
  const expiresAt = dataStatusSnapshotExpiresAt(data.generatedAt);
  const snapshotStale = expiresAt !== null && now > expiresAt;
  const { counts, inactive } = snapshotStatusSummary(data, marketCalendar);
  const total = counts.ok + counts.partial + counts.late + counts.stale + counts.missing + counts.retained;
  const allOk = counts.ok === total;
  const digestWarning = data.artifactOutcomes && !["updated", "unchanged"].includes(data.artifactOutcomes.stockDigest?.status ?? "");
  const archiveWarning = Object.values(data.archiveHealth?.metrics ?? {}).some(metric => metric.state === "warning");
  const auditWarning = data.financialsAudit?.lanes.some(lane => lane.status === "late" || lane.status === "stale");
  return (
    <section className="data-status-panel" aria-label="資料狀態">
      <div className="console-card data-status-summary">
        {snapshotStale && <p role="alert">
          <strong className="data-status-badge is-stale">狀態快照過期</strong>
          {" "}以下是上次發布時的狀態，不能代表工作目前仍在執行。
        </p>}
        <p className="data-status-summary-label" role="status">
          {total === 0 ? "目前沒有適用的即時狀態檢查" : allOk
            ? (inactive ? "其餘時效檢查正常" : (digestWarning || archiveWarning || auditWarning || Object.values(data.heldInputs ?? {}).some(hold => (hold?.count ?? 0) > 0)
              ? "新鮮度全部正常" : "全部正常"))
            : (counts.partial ? counts.partial + " 項部分缺漏・" : "") + (counts.retained ? counts.retained + " 項更新失敗但仍有效・" : "") + `${counts.late} 項延遲・${counts.stale} 項過期・${counts.missing} 項缺少`}
        </p>
        <p>
          正常 {counts.ok}／共 {total} 項 · 檢查時間{" "}
          {taipei(data.generatedAt)}（台灣時間）
          {inactive && " · 檢查時為非延長盤，該列不計入摘要"}
        </p>
        {auditWarning && <p>財報自動補件有警示，請看下方「財報完整度」。</p>}
        <button
          type="button"
          className="ghost-button"
          onClick={() => setAttempt((n) => n + 1)}
        >
          重新載入狀態
        </button>
      </div>
      {data.financialsAudit && <FinancialsAuditSection audit={data.financialsAudit} navigate={navigate} />}
      {data.statementCrossCheck && <StatementCrossCheckSection result={data.statementCrossCheck} navigate={navigate} />}
      {data.archiveHealth && <ArchiveHealthSection snapshot={data.archiveHealth} />}
      {data.archiveStaleUS && <ArchiveStaleUS audit={data.archiveStaleUS} />}
      <HeldInputs holds={data.heldInputs} navigate={navigate} />
      {data.artifactOutcomes && <DigestOutcome outcome={data.artifactOutcomes.stockDigest} />}
      {groupDataStatus(data.sources)
        .filter((group) => group.sources.length)
        .map((group) => (
          <section
            className="console-card"
            key={group.market}
            aria-label={`${group.label}資料狀態`}
          >
            <h3>{group.label}</h3>
            <ul className="data-status-list">
              {group.sources.map((source) => (
                <li key={source.id}>
                  <details className="data-status-source">
                    <summary>
                      <span className="data-status-name">{source.name}</span>
                      <span className={`data-status-badge${source === inactive ? "" : " is-" + source.status}`}>
                        {source === inactive ? "非延長盤" : source.id === "universe-us" && source.status === "ok" && source.name.includes("收盤差異警示")
                          ? "資料日期正常 · 比對注意" : DATA_STATUS_LABELS[source.status]}
                      </span>
                      <span className="data-status-dates">
                        {source.id === 'archive-holds' ? (
                          <span>查核時間 <b>{source.generatedAt ? taipei(source.generatedAt) : "未取得"}</b></span>
                        ) : <>
                          {source.id === "tw-finmind" && source.dataSeason !== undefined ? (
                            <span>資料季別 <b>{source.dataSeason ? `${source.dataSeason.slice(0, 4)} 年第 ${source.dataSeason.at(-1)} 季` : "未提供"}</b></span>
                          ) : <>
                            <span>資料日 <b>{source.id === "tw-finmind" && source.dataDate
                              ? formatCalendarDates(source.dataDate) : source.dataDate ?? "未提供"}</b></span>
                            {source.generatedAt && <span>更新 {source.id === "tw-finmind" ? formatCalendarDates(taipei(source.generatedAt)) : taipei(source.generatedAt)}</span>}
                          </>}
                        </>}
                      </span>
                    </summary>
                    <div className="data-status-reason">
                      {source === inactive && <p>僅在美股盤前或盤後計入延遲。上次檢查：{DATA_STATUS_LABELS[source.status]}。</p>}
                      <p>{source.reason}</p>
                      {source.id === 'chips-twse' && !source.reason.includes('FinMind') && (
                        <p>這是公開 TWSE 籌碼快照；個股圖表的授權 FinMind 來源另計。</p>
                      )}
                      {source.id === 'tw-finmind' && source.dataSeason !== undefined ? null
                      : source.id === 'tw-finmind' || source.id === 'tw-financials' ? (
                        <p>季度資料；此處為擷取覆蓋狀態，不是最新財報季度。</p>
                      ) : source.id === 'breakouts-tw' || source.id === 'breakouts-us' ? (
                        <p>每週六更新，平日沿用最近一次週報資料。</p>
                      ) : source.id === "archive-holds" || source.id === "upcoming-events" || source.id === "mexc-equity-catalog" || source.id.startsWith("news-shot-") ? null : source.ageCalendarDays !== undefined ? (
                        <>
                          <p>每週更新 · 最近應更新週 {source.expectedDate ?? "無法判定"}</p>
                          <p>距資料日 {source.ageCalendarDays ?? "未知"} 個日曆日（僅供參考）</p>
                        </>
                      ) : (
                        <p>{sourceDeadlineText(source)}</p>
                      )}
                    </div>
                  </details>
                </li>
              ))}
            </ul>
          </section>
        ))}
      <section className="console-card" aria-label="工作流程執行結果">
        <h3>工作流程最近一次執行</h3>
        {data.workflows.length === 0 ? (
          <p>此檔案未提供工作流程紀錄。</p>
        ) : (
          <ul className="data-status-list">
            {data.workflows.map((run) => {
              const deliveryEvidence = workflowDeliveryEvidence(run);
              return <li className="data-status-run" key={run.file}>
                <a href={run.url} target="_blank" rel="noopener noreferrer">
                  {run.name} ↗
                </a>
                <span
                  className={`data-status-badge is-${run.status === "not_due" ? "not_expected" : (run.conclusion === "success" || run.status === "self_check") ? "ok" : run.conclusion === "failure" || run.conclusion === "timed_out" ? "stale" : run.status === "in_progress" || run.status === "queued" || run.status === "late" ? "late" : "missing"}`}
                >
                  {workflowLabel(run, data.generatedAt)}
                </span>
                {run.status !== "not_due" && run.status !== "late" && run.status !== "self_check" && (
                  <small>
                    開始 {taipei(run.startedAt)} · 更新 {taipei(run.updatedAt)}
                  </small>
                )}
                {run.cadence && !missedSaturday(run) && run.cadence.status !== "not_due" && (
                  <small title={`UTC cron: ${run.cadence.cron.join("；")}`}>
                    <span className={`data-status-badge is-${run.cadence.status}`}>
                      {WORKFLOW_CADENCE_LABELS[run.cadence.status]}
                    </span>{" "}
                    預期間隔 {run.cadence.expectedIntervalMinutes === null ? "無法判定" : formatWorkflowInterval(run.cadence.expectedIntervalMinutes)}
                    {" · "}最近成功 {taipei(run.cadence.lastSuccessAt)}
                  </small>
                )}
                {missedSaturday(run) && <small>請檢查外部排程未觸發、GitHub cron 未跑或正式發布失敗。手動預覽不算交付。</small>}
                {run.delivery && deliveryEvidence && !missedSaturday(run) && (
                  <small className="data-status-delivery">
                    <span className={`data-status-badge is-${run.delivery.status}`}>
                      {deliveryEvidence.badge}
                    </span>
                    {run.delivery.status !== "not_expected" && run.delivery.status !== "not_configured" ? <>
                      {" "}最近外部觸發 {taipei(run.delivery.lastDispatchAt)}
                      {" · "}{deliveryEvidence.receiptPending ?? `最近收據時段 ${taipei(run.delivery.lastReceiptSlot)}`}
                      {run.delivery.status === "missing" && run.delivery.missingSlots.length > 0 &&
                        ` · 未抵達時段 ${run.delivery.missingSlots.map(taipei).join("、")}`}
                    </> : <>
                      {run.delivery.lastDispatchAt && ` 最近外部觸發 ${taipei(run.delivery.lastDispatchAt)}`}
                      {deliveryEvidence.receiptPending && ` · ${deliveryEvidence.receiptPending}`}
                      {run.delivery.lastReceiptSlot && ` 最近收據時段 ${taipei(run.delivery.lastReceiptSlot)}`}
                    </>}
                  </small>
                )}
                {run.reason && <p>{run.reason.replace(/(\d{4}-\d{2}-\d{2}) 08:47 UTC/, "$1 16:47 台北時間")}</p>}
                {run.file === 'schedule.yml' && dailyReportPublicationLabel(run, data.sources.find(s => s.id === 'report')) && (
                  <p>{dailyReportPublicationLabel(run, data.sources.find(s => s.id === 'report'))}</p>
                )}
              </li>;
            })}
          </ul>
        )}
      </section>
      <HelpDisclosure label="狀態判定說明">
        日更來源依交易所日曆、收盤後發布寬限及各來源正常延遲判定，週末與休市不計落後。TDCC 以每週最後營業日及已過擷取寬限的週觀測日判定，日曆天數僅供參考；籌碼整包快照時間不代表各來源更新時間。季度財報顯示擷取日期，不代表財報季度。排程以 GitHub 設定的相鄰執行間隔為準：距上次成功超過 1.5 倍為延遲，超過 3 倍為缺少。已設定外部觸發的時段超過 90 分鐘，仍沒有明確加入的外部觸發，也沒有該時段的 GitHub 排程收據，才列為外部觸發未抵達。該時段排程仍在等候或執行，或 Actions 查不到時，顯示無法判定。這是檢查時間當下的快照；重新載入不會觸發資料收集。
      </HelpDisclosure>
    </section>
  );
}
