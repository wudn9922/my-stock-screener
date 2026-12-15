import { describe, expect, it } from 'vitest';
import { backupAvailability } from '../src/watchlists/backupDomains';

describe('actual v2 backup contents', () => {
  it('enables export even when lists are empty if another domain contains data', () => {
    expect(backupAvailability([0, 8, 0, 0])).toBe('available');
    expect(backupAvailability([0, 0, 1, 0])).toBe('available');
    expect(backupAvailability([0, 0, 0, 1])).toBe('available');
  });
  it('does not report unresolved reads as an empty backup', () => {
    expect(backupAvailability([0, undefined, 0, 0])).toBe('unknown');
    expect(backupAvailability([0, 0, 0, 0])).toBe('empty');
  });
});
