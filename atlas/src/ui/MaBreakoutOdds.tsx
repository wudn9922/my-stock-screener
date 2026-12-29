import { MA_ODDS_MAIN, MA_ODDS_MORE, maOddsCell, type MaOddsRow } from '../report/maBreakoutOdds';
import { MA_RANGE_LABELS, type MaRecommendationRange } from '../report/maRecommendation';
import { HelpDisclosure } from './HelpDisclosure';

/** 突破後機率 for every candidate MA, one table per range: the pick first, then 全體 for comparison, then the others. */
export function MaBreakoutOdds({ ranges }: { ranges: readonly MaRecommendationRange[] }) {
  const shown = ranges.filter((range) => range.candidates.some((candidate) => candidate.odds));
  if (!shown.length) return null;
  return (
    <section className="ws-ma-odds" data-testid="ma-breakout-odds" aria-label="突破後機率">
      <h4>突破後機率（近 2 年）</h4>
      {shown.map((range) => {
        const lines = range.candidates.filter((candidate) => candidate.odds);
        const pick = lines.find((candidate) => candidate.period === range.final);
        const columns = [
          ...(pick ? [{ label: `★MA${pick.period}`, odds: pick.odds }] : []),
          ...(range.oddsAll ? [{ label: '全體', odds: range.oddsAll }] : []),
          ...lines.filter((candidate) => candidate !== pick).map((candidate) => ({ label: `MA${candidate.period}`, odds: candidate.odds })),
        ];
        const row = (item: MaOddsRow) => (
          <tr key={item.key}>
            <th scope="row">{item.label}</th>
            {columns.map((column) => <td key={column.label}>{maOddsCell(column.odds, item)}</td>)}
          </tr>
        );
        return (
          <details className="help-disclosure" key={range.key}>
            <summary>{MA_RANGE_LABELS[range.key]}{pick ? ` MA${pick.period}：隔天成立 ${maOddsCell(pick.odds, MA_ODDS_MAIN[0]!)}` : ''}</summary>
            <div className="ws-ma-odds-scroll" role="region" aria-label={`${MA_RANGE_LABELS[range.key]}突破後機率`} tabIndex={0}>
              <table className="ws-ma-reco-table">
                <thead><tr><th scope="col">突破後</th>{columns.map((column) => <th scope="col" key={column.label}>{column.label}</th>)}</tr></thead>
                <tbody>{MA_ODDS_MAIN.map(row)}</tbody>
                <tbody>{MA_ODDS_MORE.map(row)}</tbody>
              </table>
            </div>
          </details>
        );
      })}
      <HelpDisclosure label="突破後機率的定義">
        <p>括號＝已有結果的次數，向上突破和向下跌破都算；次數少時，差 10 個百分點多半是運氣。只供參考，不影響分數與選線。</p>
        <p>突破＝收盤從均線一側站到另一側。收回＝之後某天收盤回到當天均線的原側。全體＝ma-selector 同類標的（台股、美股，或指數與商品）各自建議均線的合計。</p>
        <dl>{[...MA_ODDS_MAIN, ...MA_ODDS_MORE].map((item) => <div key={item.key}><dt>{item.label}</dt><dd>{item.help}</dd></div>)}</dl>
      </HelpDisclosure>
    </section>
  );
}
