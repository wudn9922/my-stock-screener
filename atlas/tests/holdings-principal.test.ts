import { describe, expect, it } from 'vitest';
import { accountPrincipal, principalByCurrency, sharedCapital } from '../src/holdings/principal';
import { emptyHoldings, replaceAccount, replaceWithSales, validateHoldingAccount, valueHolding, type Holding, type HoldingAccount } from '../src/holdings/model';
import { emptyVisibility, hiddenReason } from '../src/holdings/visibility';

const account: HoldingAccount = { id: '11111111-1111-4111-8111-111111111111', name: 'TW', kind: 'tw-broker', currency: 'TWD', broker: 'kgi', principal: '2000' };
const position: Holding = { id: '22222222-2222-4222-8222-222222222222', accountId: account.id, symbol: '2330.TW', market: 'TW', quantity: '10', averageCost: '100', costCurrency: 'TWD', source: 'manual', updatedAt: '2026-11-28T00:00:00Z' };
const quote = (price: string) => ({ price, previous: null, asOf: '2026-11-28T00:00:00Z', source: 'test' });
const row = (holding = position, price = '200') => ({ holding, result: valueHolding(holding, quote(price)) });
const empty: HoldingAccount = { ...account, id: '33333333-3333-4333-8333-333333333333', principal: '1000' };

describe('principal on evaluated visible holdings', () => {
  it('computes cash, account value, return and weight, including negative cash', () => {
    expect(accountPrincipal(account, [row()])).toMatchObject({ principal: '2000', cost: '1000', cash: '1000', value: '2000', profit: '1000', total: '3000', percent: '50', weight: '66.666666666666666667', belowCost: false });
    expect(accountPrincipal({ ...account, principal: '500' }, [row()])).toMatchObject({ cash: '-500', total: '1500', percent: '200', weight: '133.333333333333333333', belowCost: true });
    expect(accountPrincipal({ ...account, principal: undefined }, [row()])).toBeNull();
    expect(accountPrincipal({ ...account, principal: '500' }, [row(position, '50')])?.weight).toBeNull();
  });
  it('uses the same visible rows for costs and market values', () => {
    const dust = row({ ...position, symbol: '0050.TW', quantity: '0.1', averageCost: '900' }, '100');
    expect(hiddenReason(dust.holding, account, dust.result.value, emptyVisibility())).toBe('dust');
    const rows = [row(), dust].filter((r) => !hiddenReason(r.holding, account, r.result.value, emptyVisibility()));
    expect(accountPrincipal(account, rows)).toEqual(accountPrincipal(account, [row()]));
    expect(principalByCurrency([account], rows).get('TWD')?.cost).toBe('1000');
  });
  it('groups same-currency accounts including empty accounts, but never mixes currencies', () => {
    const usd: HoldingAccount = { ...empty, id: '44444444-4444-4444-8444-444444444444', kind: 'us-broker', currency: 'USD' };
    const groups = principalByCurrency([account, empty, usd], [row()]);
    expect(groups.get('TWD')).toMatchObject({ principal: '3000', cash: '2000', total: '4000', percent: '33.333333333333333333' });
    expect(groups.get('USD')).toMatchObject({ principal: '1000', cash: '1000', total: '1000', percent: '0' });
    expect(principalByCurrency([usd, { ...usd, id: empty.id, principal: undefined }], []).get('USD')).toMatchObject({ principal: null, percent: null, missingPrincipal: true, sharing: 0 });
  });
  it('counts one Taiwan amount for every Taiwan account', () => {
    const other: HoldingAccount = { ...empty, principal: undefined };
    const theirs = row({ ...position, accountId: other.id, quantity: '5' });
    // 2,000 in total: 1,000 and 500 of it became stock now worth twice as much.
    expect(principalByCurrency([account, other], [row(), theirs]).get('TWD'))
      .toMatchObject({ principal: '2000', cash: '500', total: '3500', percent: '75', missingPrincipal: false, sharing: 1 });
    expect(principalByCurrency([other], [theirs]).get('TWD')).toMatchObject({ principal: null, percent: null, costPercent: '100', missingPrincipal: true });
    const entries = [account, other].map(a => ({ account: a, holdings: [], revision: 1 }));
    expect(sharedCapital(entries)).toEqual({ owner: entries[0], sharing: [entries[1]] });
    expect(sharedCapital([entries[0]!])).toBeNull();
    expect(sharedCapital([entries[0]!, { ...entries[1]!, account: empty }])).toBeNull();
  });
  it('does not invent returns from missing quotes or pending broker review', () => {
    expect(accountPrincipal(account, [{ holding: position, result: valueHolding(position, undefined) }])).toMatchObject({ cash: '1000', total: null, percent: null, incomplete: true });
    expect(accountPrincipal(account, [row()], new Set([account.id]))).toMatchObject({ cash: null, total: null, percent: null, incomplete: true });
  });
  it('validates decimal principal and preserves it when replacing an account without the field', () => {
    for (const principal of [null, 1, '0', '0.000', '-1', '+1', '1e3', '01', '1000000000000000', '0.1234567890123456789', '']) {
      expect(() => validateHoldingAccount({ ...account, principal })).toThrow();
    }
    expect(validateHoldingAccount({ ...account, principal: '0.000000000000000001' }).principal).toBe('0.000000000000000001');
    const original = replaceAccount(emptyHoldings(), account, [position]);
    const replacement = replaceAccount(original, { ...account, principal: undefined }, [{ ...position, quantity: '20' }]);
    expect(replacement.accounts[0]!.account.principal).toBe('2000');
    expect(replacement.accounts[0]!.holdings[0]!.quantity).toBe('20');
  });
});

describe('atomic manual import sale receipts', () => {
  const funded = {...account, principal:'3000000',principalSetAt:'2026-12-28T00:00:00.000Z'};
  const tsm = {...position,quantity:'1000',averageCost:'1900'};
  const fox = {...position,id:'55555555-5555-4555-8555-555555555555',symbol:'2317.TW',quantity:'2000',averageCost:'210'};
  const before = replaceAccount(emptyHoldings(),funded,[tsm,fox]);
  // replaceAccount preserves the existing start; use the fixture's persisted start.
  before.accounts[0]!.account.principalSetAt=funded.principalSetAt;
  const at='2026-12-29T00:00:00.000Z';
  const sale = {symbol:'2317.TW',price:'229',id:'66666666-6666-4666-8666-666666666666',basisId:'77777777-7777-4777-8777-777777777777'};
  it.each([['229','1138000','3278000','38000','9.266666666666666667'],['200','1080000','3220000','-20000','7.333333333333333333']])
    ('balances sale at %s without releasing the same cost twice',(price,cash,total,realized,percent)=>{
      const after=replaceWithSales(before,funded,[tsm],[{...sale,price}],1,at);
      const entry=after.accounts[0]!;
      expect(entry.account.cashAdjustments?.map(a=>a.amount)).toEqual([price==='229'?'458000':'400000','-420000']);
      expect(accountPrincipal(entry.account,[row(tsm,'2140')])).toMatchObject({cash,total,realized,percent,principal:'3000000'});
      expect(()=>replaceWithSales(after,funded,[tsm],[sale],1,at)).toThrow();
      expect(()=>replaceWithSales(after,funded,[tsm],[sale],2,at)).toThrow();
      expect(replaceAccount(after,funded,[tsm]).accounts[0]!.account.cashAdjustments).toEqual(entry.account.cashAdjustments);
    });
  it('data correction does not record proceeds or gains',()=>{
    const changed=replaceAccount(before,funded,[tsm]).accounts[0]!;
    expect(accountPrincipal(changed.account,[row(tsm,'2140')])).toMatchObject({cash:'1100000',total:'3240000',realized:null,percent:'8'});
  });
  it('invalid sale, duplicate receipt or exhausted limit cannot alter the prior document',()=>{
    const initial=JSON.stringify(before);
    expect(()=>replaceWithSales(before,funded,[tsm,fox],[sale],1,at)).toThrow();
    expect(()=>replaceWithSales(before,funded,[tsm],[sale,{...sale}],1,at)).toThrow();
    const full=structuredClone(before);
    full.accounts[0]!.account.cashAdjustments=Array.from({length:19},(_,i)=>({id:'80000000-0000-4000-8000-'+String(i).padStart(12,'0'),amount:'1',note:'原調整',at}));
    expect(()=>replaceWithSales(full,funded,[tsm],[sale],1,at)).toThrow();
    expect(JSON.stringify(before)).toBe(initial);
    expect(full.accounts[0]!.holdings).toHaveLength(2);
  });
});
