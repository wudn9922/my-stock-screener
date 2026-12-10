import { describe, expect, it, vi } from 'vitest';
import { placeForeignPane } from '../src/ui/DailyForeignFlow';

describe('restore foreign flow below price before the next paint', () => {
  it.each([
    ['foreign first', ['price', 'foreign'], ['price', 'foreign', 'pe'], 0],
    ['P/E first', ['price', 'pe', 'foreign'], ['price', 'foreign', 'pe'], 1],
    ['multiple panes before foreign', ['price', 'pe', 'other', 'foreign'], ['price', 'foreign', 'pe', 'other'], 2],
  ] as const)('%s: keeps every other pane in relative order', (_, mounted, ordered, swaps) => {
    // All panes are in the model; only the price pane has been painted.
    const panes = Array.from<string>(mounted);
    const swapPanes = vi.fn((i: number, j: number) => {
      expect(panes[i]).toBeDefined();
      expect(panes[j]).toBeDefined();
      [panes[i], panes[j]] = [panes[j]!, panes[i]!];
    });
    placeForeignPane({ swapPanes }, panes.indexOf('foreign'));
    if (!panes.includes('pe')) panes.push('pe');
    expect(panes).toEqual(ordered);
    expect(swapPanes).toHaveBeenCalledTimes(swaps);
  });
  it('does not move the price pane or a detached pane', () => {
    const swapPanes = vi.fn();
    placeForeignPane({ swapPanes }, 0);
    placeForeignPane({ swapPanes }, -1);
    expect(swapPanes).not.toHaveBeenCalled();
  });
});
