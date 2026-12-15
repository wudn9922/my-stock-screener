import { comparisonEmptyLabel } from '../pages/screenerContext';
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { chartList } from '../app/listContext';
import {
  fetchHistoryIndex,
  fetchScreenerSnapshot,
  type ScreenerSnapshot,
} from "../report/screenerHistory";
import { universeMarketOf, type UniverseMarketKey } from "../report/universe";
import type { FilterState } from "../pages/screenerFilters";
import {
  compareScreenerResults,
  groupObservationDate,
  snapshotItems,
  snapshotReferenceBars,
  snapshotDateQualifier,
  CHANGE_LABELS,
  type ChangeKind,
} from "../pages/screenerChanges";
import { useScreenerFixedMAs } from "../pages/useScreenerFixedMAs";
import type { StatusView } from "../pages/screenerItems";
import type { PageProps } from "../pages/pageProps";
import { HelpDisclosure } from "./HelpDisclosure";
import { getDailyBars } from "../app/dataSources";
import type { GroupItem } from "../report/schema";
import { formatDateTime } from "./format";
import "./analysisComparisons.css";

function snapshotLoader(items: readonly GroupItem[]) {
  const bySymbol = new Map(items.map((item) => [item.symbol, item]));
  return async (symbol: string) =>
    snapshotReferenceBars(bySymbol.get(symbol), await getDailyBars(symbol));
}

function Comparison({
  market,
  group,
  filters,
  query,
  view,
  openChart,
  selected,
  explain,
}: {
  selected?: GroupItem;
  explain: (reason: string) => ReactNode;
  market: UniverseMarketKey;
  group: string;
  filters: FilterState;
  query: string;
  view: StatusView;
} & Pick<PageProps, "openChart">) {
  const [groupDates, setGroupDates] = useState<Record<string, Record<string, string | null>>>({});
  const [dates, setDates] = useState<string[]>([]);
  const [from, setFrom] = useState(""),
    [to, setTo] = useState("");
  const [snapshots, setSnapshots] =
    useState<[ScreenerSnapshot, ScreenerSnapshot]>();
  const [error, setError] = useState(""),
    [attempt, setAttempt] = useState(0);
  const [kind, setKind] = useState<ChangeKind>("entered");
  const [limit, setLimit] = useState(50);
  const [nearLimit, setNearLimit] = useState(50);
  const [open, setOpen] = useState(false);
  const disclosure = useRef<HTMLDetailsElement>(null);
  const disclosureId = useId();
  useEffect(() => {
    const abort = new AbortController();
    setError("");
    setDates([]);
    void fetchHistoryIndex(abort.signal)
      .then((index) => {
        if (!abort.signal.aborted) {
          const list = index[market];
          setDates(list);
          setGroupDates(index.groupDates?.[market] ?? {});
          setFrom(list.at(-2) ?? "");
          setTo(list.at(-1) ?? "");
        }
      })
      .catch((caught) => {
        if (!abort.signal.aborted)
          setError(
            caught instanceof Error ? caught.message : "無法讀取歷史日期。",
          );
      });
    return () => abort.abort();
  }, [market, attempt]);
  useEffect(() => {
    setSnapshots(undefined);
    if (!from || !to || from >= to) return;
    const abort = new AbortController();
    setError("");
    void Promise.all([
      fetchScreenerSnapshot(market, from, abort.signal),
      fetchScreenerSnapshot(market, to, abort.signal),
    ])
      .then((values) => {
        if (!abort.signal.aborted) setSnapshots(values);
      })
      .catch((caught) => {
        if (!abort.signal.aborted)
          setError(caught instanceof Error ? caught.message : "快照讀取失敗。");
      });
    return () => abort.abort();
  }, [market, from, to, attempt]);
  useEffect(() => { setLimit(50); setNearLimit(50); }, [from, to, group, filters, query, view, kind]);
  const previousItems = useMemo(
    () => snapshotItems(snapshots?.[0], group, view, query),
    [snapshots, group, view, query],
  );
  const nextItems = useMemo(
    () => snapshotItems(snapshots?.[1], group, view, query),
    [snapshots, group, view, query],
  );
  const previousLoader = useMemo(
    () => snapshotLoader(previousItems),
    [previousItems],
  );
  const nextLoader = useMemo(() => snapshotLoader(nextItems), [nextItems]);
  const previousMAs = useScreenerFixedMAs(
    !!filters.ema20,
    previousItems,
    previousLoader,
    true,
  );
  const nextMAs = useScreenerFixedMAs(
    !!filters.ema20,
    nextItems,
    nextLoader,
    true,
  );
  const dateOptions = dates.map((date) => {
    const loaded = snapshots?.find((entry) => entry.dataDate === date);
    const asOf = loaded
      ? groupObservationDate(loaded.groups.find((entry) => entry.key === group) ?? null)
      : groupDates[date]?.[group];
    return <option key={date} value={date}>{date}{snapshotDateQualifier(date, group, asOf, !!(loaded || groupDates[date]))}</option>;
  });
  const result = useMemo(
    () =>
      snapshots && snapshots[0].dataDate === from && snapshots[1].dataDate === to
        ? compareScreenerResults(
            {
              items: previousItems,
              referenceItems: snapshots[0].market.items,
              group: universeMarketOf(group) ? undefined
                : snapshots[0].groups.find((entry) => entry.key === group) ?? null,
              context: {
                market,
                asOf: from,
                growth: snapshots[0].growth,
                pe: snapshots[0].pe,
                ...previousMAs,
              },
            },
            {
              items: nextItems,
              referenceItems: snapshots[1].market.items,
              group: universeMarketOf(group) ? undefined
                : snapshots[1].groups.find((entry) => entry.key === group) ?? null,
              context: {
                market,
                asOf: to,
                growth: snapshots[1].growth,
                pe: snapshots[1].pe,
                ...nextMAs,
              },
            },
            filters,
          )
        : null,
    [
      snapshots,
      group,
      previousItems,
      nextItems,
      market,
      from,
      to,
      filters,
      previousMAs.fixedMAs,
      previousMAs.maReferenceReason,
      nextMAs.fixedMAs,
      nextMAs.maReferenceReason,
    ],
  );
  const issue = error || (from && to && from >= to ? "比較日必須晚於基準日。"
    : dates.length === 1 ? "目前只有一個交易日快照。" : result?.error);
  const row = selected && result?.rows.find(entry => entry.symbol === selected.symbol);
  const enteredCount = result?.rows.filter(entry => entry.kind === 'entered').length ?? 0;
  const leftCount = result?.rows.filter(entry => entry.kind === 'left').length ?? 0;
  const period = from === dates.at(-2) && to === dates.at(-1)
    ? (formatDateTime(Date.now() / 1000, false) === formatDateTime(to, false) ? "今天" : to.slice(5).replace("-", "/"))
    : `${from.slice(5)} → ${to.slice(5)}`;
  const emptyLabel = comparisonEmptyLabel(period, result, issue);
  return <>
    {selected && explain(issue || (!result ? "讀取名單變化中…" : selected.asOf !== to
      ? `此列資料日與比較日 ${to} 不同，不套用歷史進出原因。`
      : row ? `${from} → ${to} · ${CHANGE_LABELS[row.kind]}。${row.reason}`
        : "兩日快照無法確認此列的變化。"))}
    <button type="button" className="screener-delta" aria-expanded={open} aria-controls={disclosureId}
      aria-label={result && !issue ? emptyLabel ?? `${period} 新進入 ${enteredCount} 檔、離開 ${leftCount} 檔` : undefined}
      onClick={() => {
      if (disclosure.current) disclosure.current.open = !disclosure.current.open;
    }}>
      {issue ? "名單變化暫無法比較" : !result ? "載入名單變化…" : emptyLabel ??
        <>{period} <span className="delta-entered">新進入 {enteredCount} 檔</span>、<span className="delta-left">離開 {leftCount} 檔</span></>}
    </button>
    <details id={disclosureId} ref={disclosure} className="research-disclosure screener-changes"
      onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>選股結果變化</summary>
      {open && <div className="research-disclosure-body analysis-comparison">
      {error ? (
        <p role="alert">
          {error}{" "}
          <button
            type="button"
            className="ghost-button"
            onClick={() => setAttempt((n) => n + 1)}
          >
            重試歷史資料
          </button>
        </p>
      ) : dates.length < 2 ? (
        <p role="status">
          {dates.length
            ? "目前只有一個交易日快照，累積下一個交易日後即可比較。"
            : "載入可比較日期…"}
        </p>
      ) : (
        <>
          <div className="analysis-controls">
            <label>
              基準日
              <select
                aria-label="名單基準日"
                value={from}
                onChange={(event) => setFrom(event.target.value)}
              >
                {dateOptions}
              </select>
            </label>
            <label>
              比較日
              <select
                aria-label="名單比較日"
                value={to}
                onChange={(event) => setTo(event.target.value)}
              >
                {dateOptions}
              </select>
            </label>
          </div>
          {from >= to ? (
            <p role="alert">比較日必須晚於基準日。</p>
          ) : !result ? (
            <p role="status">載入兩日快照…</p>
          ) : result.error ? (
            <p role="status">{result.error.includes("無法比較") ? result.error : `無法完整套用相同條件：${result.error}`}</p>
          ) : (
            <>
              <div
                className="analysis-controls"
                role="group"
                aria-label="名單變化類別"
              >
                {(Object.keys(CHANGE_LABELS) as ChangeKind[]).map((key) => (
                  <button
                    type="button"
                    className={`chip ${kind === key ? "active" : ""}`}
                    aria-pressed={kind === key}
                    key={key}
                    onClick={() => setKind(key)}
                  >
                    {CHANGE_LABELS[key]}{" "}
                    <span className={key === "entered" ? "delta-entered" : key === "left" ? "delta-left" : undefined}>{result.rows.filter((row) => row.kind === key).length}</span>
                  </button>
                ))}
              </div>
              {result.nearMisses.length > 0 && <details className="screener-near">
                <summary>只差一項 · 比較日 {result.nearMisses.length} 檔</summary>
                <p className="analysis-caption">僅列比較日群組內有有效觀測、恰有一項篩選未通過的股票。缺值依原篩選規則處理。</p>
                <ul className="analysis-comparison-list">
                  {result.nearMisses.slice(0, nearLimit).map(entry => <li key={entry.symbol} className="analysis-comparison-row">
                    <button type="button" onClick={() => openChart({ symbol: entry.symbol, list: chartList("只差一項", result.nearMisses) })}>
                      {entry.symbol} {entry.name}
                    </button>
                    <p>未通過：{entry.condition}</p>
                  </li>)}
                </ul>
                {result.nearMisses.length > nearLimit &&
                  <button type="button" className="ghost-button" onClick={() => setNearLimit(n => n + 50)}>顯示更多只差一項</button>}
              </details>}
              <ul className="analysis-comparison-list">
                {result.rows
                  .filter((row) => row.kind === kind)
                  .slice(0, limit)
                  .map((row) => (
                    <li className="analysis-comparison-row" key={row.symbol}>
                      <button
                        type="button"
                        onClick={() => openChart({ symbol: row.symbol, list: chartList(`名單變化 · ${CHANGE_LABELS[kind]}`, result.rows.filter((entry) => entry.kind === kind)) })}
                      >
                        {row.symbol} {row.name}
                      </button>
                      <details className="screener-reason" open>
                        <summary>{CHANGE_LABELS[row.kind]}原因</summary>
                        <p>{row.reason}</p>
                      </details>
                    </li>
                  ))}
              </ul>
              {!result.rows.some((row) => row.kind === kind) && (
                <p>此類別沒有股票。</p>
              )}
              {result.rows.filter((row) => row.kind === kind).length >
                limit && (
                <button
                  type="button"
                  className="ghost-button"
                  onClick={() => setLimit((n) => n + 50)}
                >
                  顯示更多變化
                </button>
              )}
            </>
          )}
          {snapshots && (
            <p className="analysis-caption">
              快照保存於 {formatDateTime(snapshots[0].capturedAt)}／{formatDateTime(snapshots[1].capturedAt)}（台北）
            </p>
          )}
        </>
      )}
      <HelpDisclosure label="歷史名單比較說明">
        行情快照與每日公開掃描群組各自保存；所選群組未發佈，不代表當日行情缺漏。兩日套用目前相同群組、搜尋與篩選條件，使用各日實際保存的行情及財務快照。僅提供開始保存後的日期；不是還原當日收盤時已知的所有資訊。固定均線沿用目前設定並對齊各日行情，不使用新的股價代替歷史參考。同日掃描名單中沒有出現的股票視為未入選；其他缺少觀測另列，不推定已離開。
      </HelpDisclosure>
      </div>}
    </details>
  </>;
}

export function ScreenerChanges(props: Parameters<typeof Comparison>[0]) {
  return <Comparison key={props.market} {...props} />;
}
