import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { cohortLead, MarketTable, ReportHeader, ReportSummary } from '../src/pages/SentimentPage';
import { KEPT_PAGES, INITIAL_ROUTE_MEMORY, navDestination, navPageOf, rememberRoute } from '../src/app/routeMemory';
import { parseRoute } from '../src/app/routes';
import { parseSentiment, type SentimentReport } from '../src/report/sentiment';
import archivedSample from '../src/report/fixtures/sentiment.sample.json';

it('remembers the safe market route for an old bookmark, without caching the removed page or changing other sections', () => {
  const { route } = parseRoute('?page=sentiment');
  const world = { page: 'world', view: 'indices' } as const;
  const memory = rememberRoute(rememberRoute(INITIAL_ROUTE_MEMORY, world), route);
  expect(navPageOf(route.page)).toBe('markets');
  expect(navDestination(memory, 'markets')).toEqual({ page: 'markets', market: 'tw' });
  expect(memory.sections.world).toEqual(world);
  expect(memory.sections).not.toHaveProperty('sentiment');
  expect(memory.pages).not.toHaveProperty('sentiment');
  expect(KEPT_PAGES).not.toContain('sentiment');
});

it('keeps the archived sample dates, provenance and separate layers in the original presentation', () => {
  const result = parseSentiment(archivedSample);
  if (result.status !== 'ok') throw new Error(result.message);
  const { report } = result;
  const header = renderToStaticMarkup(createElement(ReportHeader, { report, onReload: () => undefined }));
  expect(header).toContain('試跑範例 · 非正式報告');
  expect(header).toMatch(/<time datetime="2026-12-14">2026\/12\/14<\/time>/i);
  expect(header).toContain('採樣期間 未提供');
  const summary = renderToStaticMarkup(createElement(ReportSummary, { report }));
  expect(summary).toContain('這是線上聲量占比，不代表實際部位或全體投資人，也不是投資建議。');
  expect(summary).toContain('散戶網路評論（6,765 則）：看空占比最高 42.5%');
  expect(summary).toContain('分析師評論（19 則）：看空占比最高 68.4%');
  const tw = renderToStaticMarkup(createElement(MarketTable, { market: 'tw', cohorts: report.markets.tw }));
  const us = renderToStaticMarkup(createElement(MarketTable, { market: 'us', cohorts: report.markets.us }));
  expect(tw).toContain('彙整口徑，含離題');
  expect(tw).toContain('樣本說明');
  expect(tw).toContain('6,765 則');
  expect(us).toContain('13 支');
  expect(us).toContain('未提供');
  expect(us).not.toContain('0 則');
  expect(tw).toContain('未提供與上週比較。');
  expect(us).toContain('未提供與上週比較。');
});

it('summarizes only a reported nonzero cohort and keeps tied stances', () => {
  const cohorts: SentimentReport['markets']['tw'] = {
    retail: { bullish_pct: 40, bearish_pct: 40, neutral_pct: 20, sample_size: 10, wow_change_pp: null, basis_note: null },
    youtube: null,
    analysts: null,
  };
  expect(cohortLead(cohorts)).toEqual({ key: 'retail', leaders: ['bullish', 'bearish'], percent: 40, sampleSize: 10 });
  expect(cohortLead({ ...cohorts, retail: null })).toBeNull();
});

it('selects the largest independently observed layer, not the most extreme proportion or fixed priority', () => {
  const layer = (sample_size: number, bullish_pct: number, bearish_pct: number) => ({
    sample_size, bullish_pct, bearish_pct, neutral_pct: 100 - bullish_pct - bearish_pct,
    wow_change_pp: null, basis_note: null,
  });
  const analysts = layer(24, 62.5, 20);
  const youtube = layer(13, 90, 5);
  expect(cohortLead({ retail: layer(6765, 30, 42.5), analysts, youtube }))
    .toEqual({ key: 'retail', leaders: ['bearish'], percent: 42.5, sampleSize: 6765 });
  expect(cohortLead({ retail: null, analysts, youtube })).toMatchObject({ key: 'analysts', sampleSize: 24 });
  expect(cohortLead({ retail: null, analysts: layer(0, 100, 0), youtube: null })).toBeNull();
});
