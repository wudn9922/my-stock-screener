import { holdingsObject } from './holdings.ts';
import { FUTURES_SYMBOL } from './mexcFuturesContract.ts';
import { mexcFuturesReader, sourceDecimal, roundedFuturesRatio } from './mexcFutures.ts';
import type { MexcClosedPosition } from './mexcHistoryContract.ts';
type Read = ReturnType<typeof mexcFuturesReader>;
const SCALE = 10n ** 18n;
const id = (v: unknown) => {
  if (typeof v !== 'string' || !/^[1-9]\d{0,23}$/.test(v)) throw new Error('Invalid exchange id');
  return v;
};
const time = (v: unknown) => {
  if (typeof v !== 'string' || !/^\d{13}$/.test(v)) throw new Error('Invalid exchange timestamp');
  return new Date(Number(v)).toISOString();
};
const units = (v: string) => {
  const [i, d = ''] = v.replace(/^-/, '').split('.');
  return (v.startsWith('-') ? -1n : 1n) * (BigInt(i!) * SCALE + BigInt(d.padEnd(18, '0')));
};
function pageData(v: unknown, page: number, size: number) {
  if (Array.isArray(v)) {
    if (v.length > size) throw new Error('Invalid page size');
    return { rows: v.map(holdingsObject), more: v.length === size };
  }
  const r = holdingsObject(v);
  const pages = Number(r.totalPage);
  if (
    Number(r.currentPage) !== page ||
    !Number.isSafeInteger(pages) ||
    pages < 0 ||
    !Array.isArray(r.resultList) ||
    r.resultList.length > size ||
    (pages > page && !r.resultList.length)
  )
    throw new Error('Invalid history page');
  return { rows: r.resultList.map(holdingsObject), more: pages > page };
}
export function historyPosition(p: Record<string, unknown>): MexcClosedPosition | null {
  // No cryptocurrency cross-currency summation: this ledger is USDT settled only.
  if (typeof p.symbol !== 'string' || !FUTURES_SYMBOL.test(p.symbol)) return null;
  const quantity = sourceDecimal(p.closeVol);
  if (quantity === '0') return null;
  if (!['1', '2', '3'].includes(String(p.state)) || !['1', '2'].includes(String(p.positionType)))
    throw new Error('Invalid history position');
  const partial = p.state !== '3';
  if (partial === (sourceDecimal(p.holdVol) === '0')) throw new Error('Inconsistent closed volume');
  const openedAt = time(p.createTime),
    updatedAt = time(p.updateTime);
  if (updatedAt < openedAt) throw new Error('Invalid history timestamps');
  return {
    id: id(p.positionId),
    symbol: p.symbol,
    side: p.positionType === '1' ? 'long' : 'short',
    leverage: sourceDecimal(p.leverage, false, true),
    quantity,
    entryPrice: sourceDecimal(p.openAvgPriceFullyScale || p.openAvgPrice, false, true),
    exitPrice: sourceDecimal(p.closeAvgPrice, false, true),
    realized: sourceDecimal(p.realised, true),
    fees: p.totalFee == null ? null : sourceDecimal(p.totalFee, true),
    funding: p.holdFee == null ? null : sourceDecimal(p.holdFee, true),
    openedAt,
    updatedAt,
    closedAt: null,
    partial,
  };
}
/** Read up to one exchange page per sync; the database owns the continuation. */
export async function readHistoryPage(
  read: Read,
  page: number,
  end: number,
  withOpen: boolean,
  pending?: {
    row: MexcClosedPosition;
    page: number;
    offset: number;
    fillOffset?: number;
    windowEnd?: number | null;
  } | null,
) {
  if (!Number.isSafeInteger(page) || page < 1 || !Number.isSafeInteger(end) || !end)
    throw new Error('Invalid history cursor');
  // No time filter: MEXC refuses an end_time without a start_time (6003, at most 90 days). Pages are
  // newest first, so a position closed during the scan only repeats a row; it never skips one.
  const data = await read('/api/v1/private/position/list/history_positions', 'futures-history', {
    query: { page_num: String(page), page_size: '20' },
  });
  const history = pageData(data.data, page, 20);
  const byId = new Map<string, MexcClosedPosition>();
  const put = (p: Record<string, unknown>) => {
    const r = historyPosition(p);
    if (!r) return;
    const old = byId.get(r.id);
    if (
      !old ||
      (!old.partial && r.partial ? false : old.updatedAt < r.updatedAt || (old.partial && !r.partial))
    )
      byId.set(r.id, r);
  };
  history.rows.forEach(put);
  // A long-lived position may have been OPENED years before it closed. The
  // documentation does not say which timestamp filters history; never filter by a recent start_time.
  // While backfilling later pages, also refresh the latest page so new closes do not wait for a full cycle.
  if (page > 1) {
    const latest = await read('/api/v1/private/position/list/history_positions', 'futures-history', {
      query: { page_num: '1', page_size: '20' },
    });
    pageData(latest.data, 1, 20).rows.forEach(put);
  }
  let openCovered = withOpen;
  if (withOpen)
    try {
      const open = await read('/api/v1/private/position/open_positions', 'futures-history');
      if (!Array.isArray(open.data) || open.data.length > 200) throw new Error('Invalid open positions');
      for (const raw of open.data) {
        const p = holdingsObject(raw);
        if (typeof p.symbol === 'string' && FUTURES_SYMBOL.test(p.symbol) && p.closeVol == null) {
          openCovered = false;
          continue;
        }
        put(p);
      }
    } catch {
      openCovered = false;
    }
  // A missing optional fee/fill source does not erase verified position PnL. Never infer
  // close time from position.updateTime or join records by symbol/date alone.
  const pendingRow = pending && (byId.get(pending.row.id) ?? pending.row);
  if (pendingRow) {
    if (
      !FUTURES_SYMBOL.test(pendingRow.symbol) ||
      !Number.isSafeInteger(pending!.page) ||
      pending!.page < 1 ||
      !Number.isSafeInteger(pending!.offset) ||
      pending!.offset < 0 ||
      pending!.offset > 100
    )
      throw new Error('Invalid detail cursor');
    id(pendingRow.id);
    byId.delete(pendingRow.id);
  }
  // A durable per-position detail cursor makes old verified rows revisitable after
  // they leave the incremental history window. Optional slow sources never block the ledger.
  const verifiedRows = [...(pendingRow ? [pendingRow] : []), ...byId.values()];
  let progress: {
    id: string;
    page: number;
    offset: number;
    fillOffset: number;
    windowEnd: number;
    again: boolean;
  } | null = null;
  const deals: {
    id: string;
    positionId: string;
    orderId: string;
    qty: string;
    price: string;
    fee: string | null;
    profit: string | null;
    at: string;
  }[] = [];
  let remaining = 11;
  for (const row of verifiedRows) {
    if (row.funding === null && remaining > 1) {
      try {
        const values = new Map<string, bigint>();
        // Keep at least one request for closing trades. Incomplete funding is
        // unknown; never publish the first page as if it were all funding.
        for (let fundingPage = 1; remaining > 1 && fundingPage <= 5; fundingPage++) {
          remaining--;
          const got = await read('/api/v1/private/position/funding_records', 'futures-history', {
            query: {
              page_num: String(fundingPage),
              page_size: '100',
              position_id: row.id,
              symbol: row.symbol,
            },
          });
          const { rows, more } = pageData(got.data, fundingPage, 100);
          for (const f of rows) {
            if (f.symbol !== row.symbol || f.positionType !== (row.side === 'long' ? '1' : '2'))
              throw new Error('Unmatched funding');
            const value = units(sourceDecimal(f.funding, true)),
              key = id(f.id);
            if (values.has(key) && values.get(key) !== value) throw new Error('Ambiguous funding');
            values.set(key, value);
          }
          if (!more) {
            row.funding = roundedFuturesRatio(
              [...values.values()].reduce((a, b) => a + b, 0n),
              SCALE,
              18,
            );
            break;
          }
        }
      } catch {
        /* Missing optional evidence is not a zero. */
      }
    }
    if (!remaining) continue;
    // Only the reserved row advances its durable cursor. Other rows can still be
    // fully reconciled immediately when the budget is available.
    const reserved = pendingRow?.id === row.id;
    const resume =
      reserved && pending!.row.quantity === row.quantity && pending!.row.updatedAt === row.updatedAt;
    const orderPage = resume ? pending!.page : 1,
      offset = resume ? pending!.offset : 0;
    const from = Date.parse(row.openedAt),
      endAt = Date.parse(row.updatedAt);
    const windowEnd =
      resume && pending!.windowEnd != null ? Math.min(endAt, Math.max(from, pending!.windowEnd)) : endAt;
    // Conservative request windows are a local throughput bound, not a claim
    // about undocumented data retention. Walk backwards in disjoint 7-day intervals.
    const windowStart = Math.max(from, windowEnd - 7 * 86400000 + 1);
    let fillOffset = resume ? (pending!.fillOffset ?? 0) : 0;
    if (reserved)
      progress = {
        id: row.id,
        page: orderPage,
        offset,
        fillOffset,
        windowEnd,
        again: true,
      };
    try {
      remaining--;
      const result = await read('/api/v1/private/order/list/history_orders', 'futures-history', {
        query: {
          page_num: String(orderPage),
          page_size: '100',
          symbol: row.symbol,
          states: '3,4,5',
          start_time: String(windowStart),
          end_time: String(windowEnd),
        },
      });
      const batches = pageData(result.data, orderPage, 100),
        side = row.side === 'long' ? '4' : '2';
      const ids = [
        ...new Set(
          batches.rows
            .filter((o) => o.symbol === row.symbol && o.positionId === row.id && o.side === side)
            .map((o) => id(o.orderId)),
        ),
      ];
      const fills = new Map<
        string,
        {
          qty: bigint;
          at: string;
          orderId: string;
          price: string;
          fee: string | null;
          profit: string | null;
        }
      >();
      let next = offset;
      let deferred = false;
      for (const order of ids.slice(offset)) {
        if (remaining === 0 || deals.length + fills.size >= 1000) break;
        remaining--;
        const d = await read(`/api/v1/private/order/deal_details/${order}`, 'futures-history');
        if (!Array.isArray(d.data)) throw new Error('Invalid fills');
        // When one order spans more than an RPC payload, resume inside that
        // order. Sort by the immutable exchange fill id; never silently truncate.
        const trades = d.data.map(holdingsObject).sort((a, b) => id(a.id).localeCompare(id(b.id)));
        for (const f of trades.slice(fillOffset)) {
          if (deals.length + fills.size >= 1000) {
            deferred = true;
            break;
          }
          if (f.orderId !== order || f.symbol !== row.symbol || f.side !== side)
            throw new Error('Unmatched fill');
          const key = id(f.id),
            qty = units(sourceDecimal(f.vol, false, true)),
            at = time(f.timestamp);
          if (at < row.openedAt || at > row.updatedAt) throw new Error('Unmatched fill time');
          fillOffset++;
          const prior = fills.get(key);
          if (prior && (prior.qty !== qty || prior.at !== at)) throw new Error('Ambiguous fill');
          fills.set(key, {
            qty,
            at,
            orderId: order,
            price: sourceDecimal(f.price, false, true),
            fee: f.feeCurrency === 'USDT' && f.fee != null ? sourceDecimal(f.fee, true) : null,
            profit: f.profit == null ? null : sourceDecimal(f.profit, true),
          });
        }
        if (deferred) break;
        fillOffset = 0;
        next++;
      }
      for (const [dealId, f] of fills)
        if (deals.length < 1000)
          deals.push({
            id: dealId,
            positionId: row.id,
            orderId: f.orderId,
            qty: roundedFuturesRatio(f.qty, SCALE, 18),
            price: f.price,
            at: f.at,
            fee: f.fee,
            profit: f.profit,
          });
      if (!row.partial && [...fills.values()].reduce((a, b) => a + b.qty, 0n) === units(row.quantity))
        row.closedAt = [...fills.values()].reduce((a, b) => (a > b.at ? a : b.at), '');
      if (reserved)
        progress =
          next < ids.length
            ? {
                id: row.id,
                page: orderPage,
                offset: next,
                fillOffset,
                windowEnd,
                again: true,
              }
            : batches.more
              ? {
                  id: row.id,
                  page: orderPage + 1,
                  offset: 0,
                  fillOffset: 0,
                  windowEnd,
                  again: true,
                }
              : windowStart > from
                ? {
                    id: row.id,
                    page: 1,
                    offset: 0,
                    fillOffset: 0,
                    windowEnd: windowStart - 1,
                    again: true,
                  }
                : {
                    id: row.id,
                    page: 1,
                    offset: 0,
                    fillOffset: 0,
                    windowEnd: endAt,
                    again: false,
                  };
    } catch {
      /* Never substitute a latest update for a trade timestamp. */
    }
  }
  return {
    rows: verifiedRows,
    deals,
    progress,
    openCovered,
    more: history.more,
  };
}
