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
  expect(cohortLead(cohorts)).toEqual({ key: 'retail', leaders: ['bullish', 'bearish'], percent: 40 });
  expect(cohortLead({ ...cohorts, retail: null })).toBeNull();
});
