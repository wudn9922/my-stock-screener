// Public MEXC documentation example (only required history fields retained).
// https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/get-historical-positions
// The associated order/fill/funding examples below are synthetic, NOT broker/user data.
export const historyPath = '/api/v1/private/position/list/history_positions';
export const ordersPath = '/api/v1/private/order/list/history_orders';
export const fundingPath = '/api/v1/private/position/funding_records';
export const historyRow = {
  positionId: 1027177055,
  symbol: 'BTC_USDT',
  positionType: 1,
  state: 3,
  holdVol: 0,
  closeVol: 2,
  openAvgPriceFullyScale: '112449.5',
  closeAvgPrice: 113572.3,
  holdFee: 0,
  realised: 0.2155,
  leverage: 2,
  createTime: 1757506663000,
  updateTime: 1757509217000,
  closeProfitLoss: 0.2245,
  fee: -0.009,
  totalFee: 0.009,
};
export const orderId = '739211854408619008',
  fillId = '739211854408619009';
export const dealPath = '/api/v1/private/order/deal_details/' + orderId;
export function historyFixtures() {
  return {
    [historyPath]: [historyRow],
    [ordersPath]: [{ symbol: historyRow.symbol, side: 4, orderId, positionId: historyRow.positionId }],
    [dealPath]: [
      {
        symbol: historyRow.symbol,
        side: 4,
        orderId,
        id: fillId,
        vol: 2,
        price: 113572.3,
        fee: 0.009,
        feeCurrency: 'USDT',
        profit: 0.2245,
        timestamp: 1757509216000,
      },
    ],
    [fundingPath]: {
      pageSize: 100,
      currentPage: 1,
      totalPage: 1,
      totalCount: 1,
      resultList: [{ id: 1884124797, symbol: 'BTC_USDT', positionType: 1, funding: -0.2564 }],
    },
  };
}
