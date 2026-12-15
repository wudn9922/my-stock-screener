import { expect, it } from 'vitest';
import { cohortLead } from '../src/pages/SentimentPage';
import { INITIAL_ROUTE_MEMORY, navDestination, navPageOf, rememberRoute } from '../src/app/routeMemory';
import type { SentimentReport } from '../src/report/sentiment';

it('remembers sentiment inside the market section without changing other market routes', () => {
  const report = { page: 'sentiment' } as const;
  const world = { page: 'world', view: 'indices' } as const;
  const memory = rememberRoute(rememberRoute(INITIAL_ROUTE_MEMORY, world), report);
  expect(navPageOf(report.page)).toBe('markets');
  expect(navDestination(memory, 'markets')).toEqual(report);
  expect(memory.sections.world).toEqual(world);
  expect(memory.sections.sentiment).toEqual(report);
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

it('uses Taiwan retail as the largest observed cohort, not the analyst default; empty cohorts stay unknown', () => {
  const retail = { bullish_pct: 22, bearish_pct: 42.5, neutral_pct: 35.5, sample_size: 6765, wow_change_pp: null, basis_note: '含離題' };
  const analysts = { ...retail, bullish_pct: 62.5, bearish_pct: 16.7, neutral_pct: 20.8, sample_size: 24 };
  expect(cohortLead({ retail, analysts, youtube: null })).toEqual({
    key: 'retail', leaders: ['bearish'], percent: 42.5, sampleSize: 6765,
  });
  expect(cohortLead({ retail: null, analysts: { ...analysts, sample_size: 0 }, youtube: null })).toBeNull();
});
