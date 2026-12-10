import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import * as stores from '../src/holdings/store';
import { accountCapitalOptions, useRiskCapital } from '../src/risk/useRiskCapital';

describe('risk capital provenance', () => {
  const tw = { id: 'local-tw', name: '台股', currency: 'TWD' as const, principal: '100000' };
  const us = { id: 'local-us', name: '美股', currency: 'USD' as const, principal: '10000' };
  const exchange = { id: 'local-exchange', name: '交易所', currency: 'USDT' as const };

  it('does not even open the holdings store when only manual input is requested', () => {
    const opened = vi.spyOn(stores, 'holdingsStore');
    try {
      function Manual() {
        const { options } = useRiskCapital('USD', false);
        return options[0]?.reason ?? null;
      }
      expect(renderToStaticMarkup(createElement(Manual))).toContain('選擇帳戶來源後載入');
      expect(opened).not.toHaveBeenCalled();
    } finally {
      opened.mockRestore();
    }
  });

  it('never treats contributed principal or a positions-only account as available net capital', () => {
    const options = accountCapitalOptions([tw, us, exchange], 'TWD');
    expect(options.map((o) => o.key)).toEqual(['all', 'account:local-tw', 'account:local-us', 'account:local-exchange']);
    expect(options.every((o) => o.amount === null)).toBe(true);
    expect(options[0]?.reason).toContain('3 個帳戶');
    expect(options[0]?.reason).toContain('完整帳戶淨值');
    expect(options[1]?.reason).not.toContain('匯率');
    expect(options[2]?.reason).toContain('USD／TWD');
    expect(options[3]?.reason).toContain('USDT／TWD');
  });

  it('does not peg USDT to USD or reuse the total in the wrong quote currency', () => {
    const options = accountCapitalOptions([tw, us, exchange], 'USD');
    expect(options[1]?.reason).toContain('TWD／USD');
    expect(options[2]?.reason).not.toContain('匯率');
    expect(options[3]?.reason).toContain('USDT／USD');
    expect(options.every((o) => o.amount === null)).toBe(true);
  });

  it('hides an earlier roster on load failure; no accounts does not mean zero capital', () => {
    expect(accountCapitalOptions([tw], 'TWD', '無法取得')).toEqual([
      { key: 'all', label: '全部帳戶淨值', amount: null, reason: '無法取得' },
    ]);
    expect(accountCapitalOptions([], 'USD')).toMatchObject([{ key: 'all', amount: null }]);
  });
});
