import { expect, it } from 'vitest';
import { relativeTo } from '../src/pages/themesView';

it('uses the same-period return ratio for US theme performance versus SPY', () => {
  expect(relativeTo(19.1, -7.2)).toBeCloseTo((1.191 / .928 - 1) * 100, 10);
  expect(relativeTo(19.1, -7.2)).not.toBeCloseTo(26.3, 1);
  expect(relativeTo(19.1, null)).toBeNull();
});
