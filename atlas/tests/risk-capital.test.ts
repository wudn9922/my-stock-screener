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
        return options.length === 0 ? '手動輸入' : '帳戶';
      }
      expect(renderToStaticMarkup(createElement(Manual))).toBe('手動輸入');
      expect(opened).not.toHaveBeenCalled();
    } finally {
      opened.mockRestore();
    }
  });

  it('never treats contributed principal or a positions-only account as available net capital', () => {
    expect(accountCapitalOptions([tw, us, exchange], 'TWD')).toEqual([]);
  });

  it('offers only same-currency verified cash-ledger totals and never a partial all-accounts value', () => {
    const verified = new Map([[tw.id, {amount:'102000',cash:'2000'}], [us.id, {amount:'10050',cash:'50'}], [exchange.id, {amount:'20000',cash:'1000'}]]);
    const twOptions = accountCapitalOptions([tw, us, exchange], 'TWD', verified);
    const usOptions = accountCapitalOptions([tw, us, exchange], 'USD', verified);
    expect(twOptions.filter(o => o.amount !== null)).toEqual([
      { key:'account:local-tw', label:'台股（TWD）', amount:'102000', cash:'2000' },
    ]);
    expect(usOptions.filter(o => o.amount !== null)).toEqual([
      { key:'account:local-us', label:'美股（USD）', amount:'10050', cash:'50' },
    ]);
    expect(twOptions.filter(o => o.amount === null).every(o => o.label.includes('尚未支援'))).toBe(true);
  });

  it('offers all only for the complete roster with same-currency verified amounts', () => {
    const tw2 = { ...tw, id:'local-tw2' };
    const accounts = [tw, tw2];
    const amounts = new Map([[tw.id, { amount:'102000.38', cash:'4.60' }], [tw2.id, { amount:'1.62', cash:'1.40' }]]);
    expect(accountCapitalOptions(accounts, 'TWD', amounts)[0]).toEqual({
      key:'all', label:'全部帳戶淨值', amount:'102002', cash:'6',
    });
    amounts.delete(tw2.id);
    expect(accountCapitalOptions(accounts, 'TWD', amounts).filter(o => o.amount !== null).map(o => o.key)).toEqual(['account:local-tw']);
    expect(accountCapitalOptions([], 'TWD', amounts)).toEqual([]);
  });
});
