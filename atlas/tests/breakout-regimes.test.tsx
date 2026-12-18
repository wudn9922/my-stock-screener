import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { parseBreakouts, OUTCOME_KEYS, SUCCESS_MODEL, type OutcomeKey, type BreakoutOutcome, type RegimeStats } from '../src/report/breakouts';
import { RegimeSummary } from '../src/ui/BreakoutRegimeSummary';

function bucket(n: number, wins: number) {
  const rules = Object.fromEntries(OUTCOME_KEYS.map(k => [k,
    { wins, failures: n - wins, evaluatedN: n, winRate: n ? +(100 * wins / n).toFixed(1) : null }])) as Record<OutcomeKey, BreakoutOutcome>;
  return { comparison: { model: SUCCESS_MODEL, n, completeN: n, pendingN: 0, missingN: 0,
    commonFailedN: 0, sameBarFailedN: 0, rules }, medianReturn: n ? 4.25 : null, returnN: n };
}

describe('breakout regimes', () => {
  it('does not render any figures for a small group and does not guess a missing current market', () => {
    const stats: RegimeStats = { strong: bucket(20, 12), medium: bucket(19, 3), weak: bucket(0, 0), unclassifiedN: 0 };
    const html = renderToStaticMarkup(<RegimeSummary stats={stats} current={null} rule="hold5" minSample={20} days={5} />);
    expect(html).toContain('目前市場：寬度資料不足');
    expect(html).toContain('強勢：5 日觀察成功率 60.0%（樣本 20）');
    expect(html).toContain('中性：樣本不足');
    expect(html).toContain('弱勢：樣本不足');
    expect(html).not.toContain('15.8%');
  });
  it('groups four-digit regime sample sizes without changing the decision count', () => {
    const stats: RegimeStats = { strong: bucket(2430, 1215), medium: bucket(0, 0), weak: bucket(2300, 1150), unclassifiedN: 0 };
    const html = renderToStaticMarkup(<RegimeSummary stats={stats} current="weak" rule="hold5" minSample={20} days={5} />);
    expect(html).toContain('強勢：5 日觀察成功率 50.0%（樣本 2,430）');
    expect(html).toContain('弱勢：5 日觀察成功率 50.0%（樣本 2,300）');
    expect(html).toContain('至資料日中位報酬 4.25%（樣本 2,300）');
  });

  it('keeps historical snapshots readable and ignores a regime report that double-counts signals', () => {
    const raw = JSON.parse(readFileSync(new URL('./fixtures/breakouts/breakouts.sample.json', import.meta.url), 'utf8'));
    const parse = () => {
      const parsed = parseBreakouts(raw);
      if (parsed.status !== 'ok') throw Error('old market invalid');
      return parsed.data.markets.tw!;
    };
    expect(parse().currentRegime).toBeUndefined();
    const stat = raw.markets.tw.windows['1m'].strategies.box20;
    const n: number = stat.n;
    raw.markets.tw.currentRegime = 'weak';
    stat.byRegime = {strong:bucket(n, 0), medium:bucket(0, 0), weak:bucket(0, 0), unclassifiedN:0};
    expect(parse().windows['1m']!.strategies.box20!.byRegime?.strong.comparison.completeN).toBe(n);
    stat.byRegime.unclassifiedN++;
    expect(parse().windows['1m']!.strategies.box20!.byRegime).toBeUndefined();
    expect(parse().currentRegime).toBe('weak');
  });
});
