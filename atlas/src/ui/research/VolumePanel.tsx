import { useId, useState } from "react";
import { formatDateTime } from "../format";
import {
  volumeSchema,
  type VolumeResearch,
} from "../../report/research";
import {
  num,
  ResearchDisclosure,
  ResearchNote,
  Stat,
  Status,
  useResearch,
} from "./Common";
import { VolumeRatios } from "./VolumeRatios";

export function VolumePanel({ symbol, inline = false }: { symbol: string; inline?: boolean }) {
  if (inline) return <section className="volume-analysis-results" aria-label="價量分析結果"><VolumeData symbol={symbol} /></section>;
  return (
    <ResearchDisclosure key={symbol} title="價量分析 · 異常量與放量／縮量比例">
      <VolumeData symbol={symbol} />
    </ResearchDisclosure>
  );
}

function VolumeData({ symbol }: { symbol: string }) {
  const { data, error } = useResearch(
    `volume/${encodeURIComponent(symbol)}`,
    volumeSchema,
    symbol,
  );
  if (!data) return <Status error={error} />;
  return <VolumeAnalysis data={data} />;
}

export function VolumeAnalysis({ data }: { data: VolumeResearch }) {
  const [highInput, setHighInput] = useState("2");
  const [lowInput, setLowInput] = useState("0.5");
  const feedbackId = useId();
  const high = Number(highInput);
  const low = Number(lowInput);
  const highInvalid = !highInput || !Number.isFinite(high) || high < 1;
  const lowInvalid = !lowInput || !Number.isFinite(low) || low < 0.01 || low > 1;
  const overlap = !highInvalid && !lowInvalid && low >= high;
  const errors = [
    highInvalid && "放量門檻須為 1 以上。",
    lowInvalid && "縮量門檻須介於 0.01 與 1 之間。",
    overlap && "縮量門檻必須小於放量門檻，兩者不能相等。",
  ].filter(Boolean).join(" ");
  const abnormalState =
    data.latest.rvol === null
      ? (data.latest.valid ? "有效歷史不足" : "當日無可用價量")
      : errors
        ? "門檻設定無效，暫不判定"
        : data.latest.rvol >= high
          ? "異常放量"
          : data.latest.rvol <= low
            ? "異常縮量"
            : "門檻範圍內";
  return (
    <>
      <section className="volume-analysis-ratios" aria-label="上漲／下跌放量與縮量比例">
        <VolumeRatios features={data.features}>
          <p>
            分母為有效上漲／下跌日；無有效上漲或下跌日為
            N/A。放量／縮量只比較當日與前一個交易日的成交量；相同成交量不歸入任一類。
          </p>
          <p>
            固定使用既有已收盤日
            K；零量、缺值、停牌相鄰日、已知公司行動及未確認的大幅跳價不產生價量訊號。價格採來源拆股還原、未還原股息；成交量調整無法獨立核實，除權息／拆股仍可能影響比較。
          </p>
          {data.risks.map((risk) => (
            <p key={risk}>{risk}</p>
          ))}
        </VolumeRatios>
      </section>
      <section className="volume-analysis-anomaly" aria-label="異常量">
        <h3>異常量</h3>
        <dl className="research-stats">
          <Stat
            label="異常量 RVOL20"
            value={<>
              {num(data.latest.rvol)} · {abnormalState}<br />
              <small>日 K 資料日 <time dateTime={data.latest.date}>{data.latest.date}</time>
                {data.status === "stale" && "（沿用快照）"}
                {(data.status === "error" || data.status === "unavailable") && "（來源不可用）"}
              </small>
            </>}
          />
        </dl>
        <div className="research-controls">
          <label>
            異常放量 RVOL ≥
            <input
              aria-label="異常放量門檻"
              type="number"
              min="1"
              step="any"
              required
              aria-invalid={highInvalid || overlap}
              aria-describedby={highInvalid || overlap ? feedbackId : undefined}
              value={highInput}
              onChange={(e) => setHighInput(e.target.value)}
            />
          </label>
          <label>
            異常縮量 RVOL ≤
            <input
              aria-label="異常縮量門檻"
              type="number"
              min="0.01"
              max="1"
              step="any"
              required
              aria-invalid={lowInvalid || overlap}
              aria-describedby={lowInvalid || overlap ? feedbackId : undefined}
              value={lowInput}
              onChange={(e) => setLowInput(e.target.value)}
            />
          </label>
        </div>
        {errors && <p className="research-error" id={feedbackId} role="alert">{errors}</p>}
        <ResearchNote title="異常量計算說明">
          <p>異常量 RVOL20 比較當日前 20 個有效成交日均量，不含未來資料。</p>
        </ResearchNote>
      </section>
      <VolumeSource data={data} />
    </>
  );
}

/** Do not render internal URL/error strings from older volume snapshots as investor-facing provenance. */
export function VolumeSource({ data }: { data: Pick<VolumeResearch, 'asOf' | 'status' | 'fetchedAt' | 'publishedAt'> }) {
  const date = data.asOf;
  const stamps = volumeSourceTimestamps(data);
  return (
    <details className="source-note research-provenance research-note" data-testid="volume-kline-source">
      <summary>資料來源 · {date ?? '資料日未確認'}</summary>
      <p>
        日 K：既有已收盤資料
        {date && <> · 資料至 <time dateTime={date}>{date}</time></>}
        {data.status === 'stale' && '（沿用最近可用資料）'}
        {(data.status === 'error' || data.status === 'unavailable') && '（來源目前不可用）'}
        {stamps.length > 0 && <><br />{stamps.join(' · ')}</>}
      </p>
    </details>
  );
}

export function volumeSourceTimestamps({ fetchedAt, publishedAt }: Pick<VolumeResearch, 'fetchedAt' | 'publishedAt'>): string[] {
  // Date-only source values are labels, not midnight observations; require explicit timezone for timestamps.
  const labels: string[] = [];
  for (const [label, value] of [['擷取', fetchedAt], ['發布', publishedAt]] as const) {
    if (value && /^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))?$/.test(value) &&
        Number.isFinite(Date.parse(value))) {
      labels.push(`${label} ${formatDateTime(value)}${value.includes('T') ? ' 台北' : ''}`);
    }
  }
  return labels;
}
