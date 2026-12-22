import { expect, it } from 'vitest';
import { INITIAL_ROUTE_MEMORY, navDestination, navPageOf, rememberRoute } from '../src/app/routeMemory';

it('remembers sentiment inside the market section without changing other market routes', () => {
  const report = { page: 'sentiment' } as const;
  const world = { page: 'world', view: 'indices' } as const;
  const memory = rememberRoute(rememberRoute(INITIAL_ROUTE_MEMORY, world), report);
  expect(navPageOf(report.page)).toBe('markets');
  expect(navDestination(memory, 'markets')).toEqual(report);
  expect(memory.sections.world).toEqual(world);
  expect(memory.sections.sentiment).toEqual(report);
});
