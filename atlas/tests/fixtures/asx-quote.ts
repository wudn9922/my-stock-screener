// Yahoo chart 5d/1d for ^AXJO: complete Dec 3 and 4 rows. In Sydney summer
// the vendor labels these at 10:00 local, which is 23:00 UTC the day before.
export const asxSymbol = '^AXJO';
export const asxQuoteFixture = (printAt = Date.parse('2026-12-04T05:00:00Z') / 1000) => ({
  chart: { result: [{
    meta: { symbol: asxSymbol, currency: 'AUD', exchangeTimezoneName: 'Australia/Sydney',
      regularMarketTime: printAt, regularMarketPrice: 9161.900390625 },
    timestamp: [1796252400, 1796338800],
    indicators: { quote: [{ open: [9066.099609375, 9121.599609375], high: [9160.5, 9194.7998046875],
      low: [9066.099609375, 9121.599609375], close: [9121.599609375, 9161.900390625], volume: [907700, 791100] }] },
  }] },
});
