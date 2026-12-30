import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { describe, expect, it, vi } from 'vitest';
import { accountPrincipal, principalByCurrency, reconcileCashLedger } from '../src/holdings/principal';
import { valueHolding, type CashLedgerSource, type CashLedgerTrade, type Holding, type HoldingAccount } from '../src/holdings/model';
import * as holdingsAdapter from '../../supabase/functions/user-settings/holdings';

const { handleHoldings, validateHoldingAccount } = holdingsAdapter;

function loadStatementCashLedger() {
  // Same isolation as statement-handler.test.ts: use the actual Edge source,
  // with its runtime-only Deno/Supabase imports kept out of the Atlas TS graph.
  type Handle = (db: unknown, owner: string, admin: string | null, body: Record<string, unknown>) =>
    Promise<{ accounts: CashLedgerSource[] }>;
  const module = { exports: {} as { handleStatement: Handle } };
  const source = readFileSync(new URL('../../supabase/functions/user-settings/statement.ts', import.meta.url), 'utf8');
  runInNewContext(transformSync(source, { loader: 'ts', format: 'cjs' }).code, {
    module, exports: module.exports,
    require: (name: string) => {
      if (name !== './holdings.ts') throw new Error('Unexpected Edge module: ' + name);
      return holdingsAdapter;
    },
  });
  return module.exports.handleStatement;
}

const id='c6729953-265c-477b-a250-8a3fadeaab5d';
const other='04662a80-ad8f-45cf-86c1-aec6167e24ee';
const entry='f38e3460-127d-444d-a029-a33b6a40952d';
const noteId='b80b690c-f130-4c6f-9c7b-fd7b1f5a8b73';
const owner='U'+'1'.repeat(32);
const when='2026-12-17T03:00:00.000Z';
const account: HoldingAccount={id,name:'F4 fixture',kind:'tw-broker',currency:'TWD',broker:'sinopac',
  principal:'1000000',principalSetAt:when,principalOpening:[]};
const trade=(patch:Partial<CashLedgerTrade>={}):CashLedgerTrade=>({
  id:'broker:TW:buy',accountId:id,symbol:'2330.TW',tradeDate:'2026-12-18',appliedAt:'2026-12-18T06:00:00Z',
  quantity:'1000',amount:'100000',side:'buy',currency:'TWD',before:null,after:null,...patch,
});
const sell=(patch:Partial<CashLedgerTrade>={})=>trade({id:'broker:TW:sell',tradeDate:'2026-12-21',
  appliedAt:'2026-12-21T06:00:00Z',side:'sell',amount:'120000',...patch});
const source=(...trades:CashLedgerTrade[]):CashLedgerSource=>({accountId:id,revision:7,status:'ready',trades});
const holding=(quantity:string,avg='100'):Holding=>({id:entry,accountId:id,symbol:'2330.TW',quantity,
  averageCost:avg,market:'TW',costCurrency:'TWD',updatedAt:when,source:'manual'});
const price={price:'120',previous:'100',source:'Fixture',asOf:when};
const rows=(...holdings:Holding[])=>holdings.map(item=>({holding:item,result:valueHolding(item,price)}));

describe('F4 accounting, no market-value-only fallback',()=>{
  it('posts the buy outflow, sell net proceeds and realized profit exactly once',()=>{
    const result=accountPrincipal(account,[],new Set(),source(trade(),sell(),sell()));
    expect(result).toMatchObject({cash:'1020000',realized:'20000',total:'1020000',percent:'2',verifiedAccountTotal:'1020000'});
  });
  it('does not count a manually imported sale again when a linked broker proves the trade',()=>{
    const manual:HoldingAccount={...account,cashAdjustments:[
      {id:noteId,amount:'120000',note:'【匯入成交】匯入時賣出 2330.TW 1 張 @ 120',at:'2026-12-21T06:00:00.000Z'},
      {id:other,amount:'-100000',note:'【匯入成本】已釋出持股成本 2330.TW',at:'2026-12-21T06:00:00.000Z'},
    ]};
    expect(accountPrincipal(manual,[],new Set(),source(trade(),sell()))).toMatchObject({
      cash:'1020000',realized:'20000',total:'1020000',principal:'1000000',percent:'2'});
  });
  it('preserves opening equity and realizes average cost on the partial sale',()=>{
    const opened:HoldingAccount={...account,principalOpening:[['2330.TW','1000','100']]};
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source()))
      .toMatchObject({cash:'900000',total:'1020000',verifiedAccountTotal:null});
    expect(accountPrincipal(opened,rows(holding('500')),new Set(),source(sell({quantity:'500',amount:'60000'}))))
      .toMatchObject({cash:'960000',realized:'10000',total:'1020000',percent:'2',verifiedAccountTotal:'1020000'});
  });
  it('only counts booked post-cutoff trading dates and refuses an ambiguous same-date import',()=>{
    const late=sell({tradeDate:'2026-12-16'});
    expect(reconcileCashLedger(account,[],source(late))).toMatchObject({status:'waiting-trades',cash:'1000000'});
    expect(reconcileCashLedger(account,[],source(sell({tradeDate:'2026-12-17'}))))
      .toMatchObject({status:'unreconciled',cash:null});
    const reset={...account,principalSetAt:'2026-12-22T03:00:00.000Z'};
    expect(reconcileCashLedger(reset,[],source(trade(),sell()))).toMatchObject({status:'waiting-trades',cash:'1000000'});
  });
  it('does not derive a prior cash basis, a sale without inventory, or a capital amount after a manual position edit',()=>{
    const old={...account};
    delete old.principalSetAt;
    delete old.principalOpening;
    expect(accountPrincipal(old,[],new Set(),source(sell()))).toMatchObject({ledgerStatus:'basis',cash:null,verifiedAccountTotal:null});
    expect(accountPrincipal(account,[],new Set(),source(sell()))).toMatchObject({ledgerStatus:'unreconciled',realized:null,verifiedAccountTotal:null});
    const previous=accountPrincipal(account,rows(holding('1000')),new Set(),source(trade()));
    const edited=accountPrincipal(account,rows(holding('500')),new Set(),source(trade()));
    expect(previous?.cash).toBe('900000');
    expect(edited).toMatchObject({cash:'900000',ledgerStatus:'unreconciled',verifiedAccountTotal:null});
  });
  it('starts at confirmed broker cash without treating old profits or corrections as realized income',()=>{
    const legacy={...account,principalSetAt:undefined,principalOpening:undefined};
    expect(reconcileCashLedger(legacy,[],source())).toMatchObject({status:'basis',since:null,cash:null});
    const opened={...account,cashAdjustments:[
      {id:other,at:'2026-12-10T03:00:00.000Z',amount:'88',note:'old'},
      {id:noteId,at:when,amount:'3500',note:'券商起始現金',opening:true as const}
    ]};
    expect(accountPrincipal(opened,[],new Set(),source())).toMatchObject({principal:'1003500',cash:'1003500',total:'1003500',realized:'0',percent:'0'});
    const buy=trade({id:'b',before:'0',after:'1000'});
    const partial=sell({id:'a',quantity:'250',amount:'29900',before:'1000',after:'750',tradeDate:buy.tradeDate});
    const final=sell({id:'c',quantity:'750',amount:'89400',before:'750',after:'0'});
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source(buy))).toMatchObject({cash:'903500',realized:'0'});
    expect(accountPrincipal(opened,rows(holding('750')),new Set(),source(partial,buy))).toMatchObject({cash:'933400',realized:'4900'});
    expect(accountPrincipal(opened,[],new Set(),source(final,buy,partial))).toMatchObject({cash:'1022800',total:'1022800',realized:'19300',percent:'1.923268560039860488'});
  });
  it('counts confirmed cash and held cost together as capital, so positions are not profit',()=>{
    // Typed principal 100,000; the broker then shows 150,000 cash next to stock that cost 100,000.
    const opened:HoldingAccount={...account,principal:'100000',principalOpening:[['2330.TW','1000','100']],
      cashAdjustments:[{id:noteId,at:when,amount:'150000',note:'券商起始現金',opening:true,openingCash:'150000'}]};
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source()))
      .toMatchObject({principal:'250000',cash:'150000',value:'120000',profit:'20000',total:'270000',percent:'8'});
    expect(principalByCurrency([opened],rows(holding('1000')),new Set(),new Map([[id,source()]])).get('TWD'))
      .toMatchObject({principal:'250000',percent:'8'});
    // A sale moves value into cash without touching the capital.
    expect(accountPrincipal(opened,[],new Set(),source(sell())))
      .toMatchObject({principal:'250000',cash:'270000',realized:'20000',percent:'8'});
    // Money moved in afterwards raises cash and capital alike; the gain stays 20,000.
    const deposit={...opened,cashAdjustments:[...opened.cashAdjustments!,{id:other,at:'2026-12-21T03:00:00.000Z',amount:'150000',note:'存入'}]};
    expect(accountPrincipal(deposit,rows(holding('1000')),new Set(),source()))
      .toMatchObject({principal:'400000',cash:'300000',total:'420000',percent:'5'});
    // A dividend is income: cash rises, capital does not.
    const dividend={...opened,cashAdjustments:[...opened.cashAdjustments!,{id:other,at:'2026-12-21T03:00:00.000Z',amount:'5000',note:'損益：台積電股息'}]};
    expect(accountPrincipal(dividend,rows(holding('1000')),new Set(),source()))
      .toMatchObject({principal:'250000',cash:'155000',total:'275000',percent:'10'});
    const emptied={...opened,cashAdjustments:[...opened.cashAdjustments!,{id:other,at:'2026-12-21T03:00:00.000Z',amount:'-250000',note:'提出'}]};
    expect(accountPrincipal(emptied,rows(holding('1000')),new Set(),source())).toMatchObject({principal:'0',percent:null});
  });
  it('restarts from the typed total when cash was entered with the stock already in it',()=>{
    // 250,000 of total funds was typed as cash, on top of stock that cost 100,000.
    const wrong:HoldingAccount={...account,principal:'100000',principalOpening:[['2330.TW','1000','100']],
      cashAdjustments:[{id:noteId,at:when,amount:'250000',note:'券商起始現金',opening:true,openingCash:'250000'}]};
    expect(accountPrincipal(wrong,rows(holding('1000')),new Set(),source())).toMatchObject({principal:'350000',cash:'250000'});
    // Saving that total as the principal starts over; the earlier cash entry no longer counts.
    const later='2026-12-23T04:30:00.000Z', fixed:HoldingAccount={...wrong,principal:'250000',principalSetAt:later};
    expect(accountPrincipal(fixed,rows(holding('1000')),new Set(),source()))
      .toMatchObject({principal:'250000',cash:'150000',total:'270000',percent:'8',realized:'0'}); // Nothing sold since.
  });
  it('keeps a fill booked after the start but made before it out of the profit',()=>{
    const opened:HoldingAccount={...account,principal:'100000',principalOpening:[],
      cashAdjustments:[{id:noteId,at:when,amount:'50000',note:'券商起始現金',opening:true,openingCash:'150000'}]};
    const sameDay=trade({tradeDate:'2026-12-17',appliedAt:'2026-12-18T06:00:00Z',before:'0',after:'1000'});
    const expected={principal:'250000',cash:'150000',total:'270000',percent:'8'};
    // Bought earlier on the starting day; the owner confirms the cash already shows it.
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source({...sameDay,openingCashIncluded:true})))
      .toMatchObject({...expected,ledgerStatus:'verified',realized:'0'});
    // Not in that cash yet: it is an ordinary purchase out of it.
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source({...sameDay,openingCashIncluded:false})))
      .toMatchObject({principal:'150000',cash:'50000',total:'170000'});
    // Bought on an earlier day, booked late.
    expect(accountPrincipal(opened,rows(holding('1000')),new Set(),source({...sameDay,tradeDate:'2026-12-16'})))
      .toMatchObject({...expected,ledgerStatus:'waiting-trades'});
    // The same for a sale: the stock and its cost had already left.
    const sold={...opened,principalOpening:[['2330.TW','1000','100']] as [string,string,string][]};
    expect(accountPrincipal(sold,rows(holding('500')),new Set(),source(sell({tradeDate:'2026-12-16',quantity:'500',amount:'60000'}))))
      .toMatchObject({principal:'200000',cash:'150000',total:'210000',percent:'5'});
    // With only a typed principal the purchase came out of it.
    expect(accountPrincipal({...account,principal:'250000'},rows(holding('1000')),new Set(),source({...sameDay,tradeDate:'2026-12-16'})))
      .toMatchObject(expected);
  });
  it('resolves date-only opening-day ambiguity once without double-counting broker cash or realized profit',()=>{
    const a={...account,principalOpening:[['2330.TW','1000','100']] as [string,string,string][],
      cashAdjustments:[{id:noteId,at:when,amount:'0',note:'券商起始現金',opening:true as const,openingCash:'900000'}]};
    const s=sell({tradeDate:'2026-12-17',appliedAt:'2026-12-17T08:00:00Z',before:'1000',after:'0'});
    expect(reconcileCashLedger(a,[],source(s))).toMatchObject({cash:null,pendingOpening:[{id:s.id}]});
    expect(reconcileCashLedger(a,[],source({...s,openingCashIncluded:true}))).toMatchObject({status:'verified',cash:'900000',realized:'0'});
    expect(reconcileCashLedger(a,[],source({...s,openingCashIncluded:false}))).toMatchObject({status:'verified',cash:'1020000',realized:'20000'});
  });
  it('recognizes disjoint flat-to-flat fills without assuming which same-day round trip happened first',()=>{
    const a={...account,principal:'1000'};
    const day='2026-12-18';
    const buyOne=trade({id:'b1',tradeDate:day,quantity:'1',amount:'10',before:'0',after:'1'});
    const sellOne=sell({id:'s1',tradeDate:day,quantity:'1',amount:'12',before:'1',after:'0'});
    const buyTwo=trade({id:'b2',tradeDate:day,quantity:'2',amount:'20',before:'0',after:'2'});
    const sellTwo=sell({id:'s2',tradeDate:day,quantity:'2',amount:'25',before:'2',after:'0'});
    expect(reconcileCashLedger(a,[],source(sellOne,buyTwo,sellTwo,buyOne)))
      .toMatchObject({status:'verified',cash:'1007',realized:'7'});
    // Same total quantity and money, but a cycle starting at five cannot be
    // reached from the actual opening book. Do not assume an inventory change.
    expect(reconcileCashLedger(a,[],source(buyOne,sellOne,
      {...buyTwo,before:'5',after:'7'},{...sellTwo,before:'7',after:'5'})))
      .toMatchObject({status:'unreconciled',cash:'1007',realized:null});
  });
  it('keeps unlinked behavior plus signed corrections and rejects cross-account money',()=>{
    const adjusted={...account,cashAdjustments:[{id:noteId,at:'2026-12-21T08:00:00.000Z',amount:'-500',note:'匯出更正'}]};
    expect(accountPrincipal(adjusted,rows(holding('1000')))).toMatchObject({cash:'899500',verifiedAccountTotal:null,percent:'1.95'});
    const ledger=source(trade(),sell({accountId:other}));
    expect(accountPrincipal(adjusted,[],new Set(),ledger)).toMatchObject({ledgerStatus:'unavailable',cash:null});
    expect(accountPrincipal(adjusted,[],new Set(),source(trade(),sell()))).toMatchObject({cash:'1019500',verifiedAccountTotal:'1019500'});
  });
  it('never treats a conflicting duplicate key or ambiguous mixed-day order as proven cost',()=>{
    expect(reconcileCashLedger(account,[],source(trade(),trade({amount:'80000'})))).toMatchObject({status:'unavailable'});
    expect(reconcileCashLedger(account,[],source(trade(),sell({tradeDate:'2026-12-18'}))))
      .toMatchObject({status:'verified',cash:'1020000',realized:'20000'}); // flat-to-flat is order invariant
    expect(reconcileCashLedger(account,[holding('500')],source(trade(),sell({tradeDate:'2026-12-18',quantity:'500',amount:'60000'}))))
      .toMatchObject({status:'unreconciled',cash:'960000',realized:null});
  });
});

describe('F4 offline Edge gates',()=>{
  it('normalizes a signed adjustment and sends only session owner and revision to the existing RPC',async()=>{
    const adjustment={id:noteId,amount:'-500.25',note:' 測試更正 '};
    const rpc=vi.fn().mockResolvedValue({data:{status:'ok',document:{version:1,accounts:[]}},error:null});
    const req={action:'holdings.adjustCash',accountId:id,expectedRevision:2,adjustment,line_user_id:'U'+'2'.repeat(32)};
    await handleHoldings({rpc},owner,req);
    expect(rpc).toHaveBeenCalledWith('atlas_holdings_action',{operation:'adjustCash',owner_id:owner,
      expected_revision:2,payload:{accountId:id,adjustment:{...adjustment,note:'測試更正'}}});
    await expect(handleHoldings({rpc},owner,{...req,adjustment:{...adjustment,amount:'-0'}})).rejects.toMatchObject({status:400});
    await expect(handleHoldings({rpc},owner,{...req,adjustment:{...adjustment,note:'\ninvalid'}})).rejects.toMatchObject({status:400});
    expect(rpc).toHaveBeenCalledTimes(1);
    expect(()=>validateHoldingAccount({...account,cashAdjustments:[
      {...adjustment,at:when},{...adjustment,at:when},
    ]})).toThrow();
  });
  it('reads only the verified owner and disposition=applied, binds the matching account and revision',async()=>{
    const chain={ or:vi.fn(),eq:vi.fn(), in:vi.fn(), not:vi.fn(), gte:vi.fn(), order:vi.fn(), select:vi.fn(),
      limit:vi.fn().mockResolvedValue({error:null,count:1,data:[{
        account_id:id,broker:'sinopac',market:'TW',trade_key:'one',trade_date:'2026-12-18',
        applied_at:'2026-12-18T09:00:00Z',symbol:'2330.TW',side:'buy',quantity:'1',amount:'100',
        currency:'TWD',disposition:'applied',book_before:'0',book_after:'1',
      }]})};
    for(const name of ['or','eq','in','not','gte','order','select'] as const) chain[name].mockReturnValue(chain);
    const links = { select: vi.fn().mockReturnValue({eq:vi.fn().mockResolvedValue({
      data:[{account_id:id,broker:'sinopac',market:'TW'}],error:null})}) };
    const db={from:vi.fn().mockImplementation((name:string)=>name==='atlas_statement_links'?links:chain),
      rpc:vi.fn().mockResolvedValue({data:{status:'ok',document:{version:1,accounts:[{account,holdings:[],revision:7}]}},error:null})};
    const handleStatement = loadStatementCashLedger();
    await expect(handleStatement(db,owner,'U'+'2'.repeat(32),{action:'holdings.statement.cashLedger'})).rejects.toMatchObject({status:403});
    expect(db.from).not.toHaveBeenCalled();
    const result=await handleStatement(db,owner,owner,{action:'holdings.statement.cashLedger',accountId:other});
    expect(chain.eq).toHaveBeenCalledWith('line_user_id',owner);
    expect(chain.or).toHaveBeenCalledWith('disposition.eq.applied,disposition.is.null');
    expect(chain.not).toHaveBeenCalledWith('applied_at','is',null);
    expect(chain.in).toHaveBeenCalledWith('account_id',[id]);
    expect(result).toMatchObject({accounts:[{accountId:id,revision:7,status:'ready',trades:[{id:'sinopac:TW:one',accountId:id}]}]});
  });
});
