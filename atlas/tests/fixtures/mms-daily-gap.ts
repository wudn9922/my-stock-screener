// Replays the two observed MMS sessions; no network and no quote-created candle.
export const MMS_CLOSE = Date.parse('2026-12-15T21:00:00Z') / 1000;
export const MMS_NOW = Date.parse('2026-12-16T04:22:00Z') / 1000;
export const MMS_ARCHIVE = 'Date,Open,High,Low,Close,Volume\n2026-12-11,64.3400,64.7750,62.9600,63.1900,768201\n2026-12-14,63.8200,65.1200,63.4000,65.0800,756231\n';
export const MMS_ARCHIVE_PUBLISHED = MMS_ARCHIVE + '2026-12-15,65.4600,65.4600,62.1500,62.3400,730010\n';
export function mmsQuoteOnly() {
  return { chart: { result: [{
    meta: { symbol: 'MMS', currency: 'USD', exchangeName: 'NYQ', exchangeTimezoneName: 'America/New_York',
      instrumentType: 'EQUITY', regularMarketTime: MMS_CLOSE, regularMarketPrice: 62.34 },
    timestamp: ['2026-12-11', '2026-12-14'].map(day => Date.parse(day + 'T14:30:00Z') / 1000),
    indicators: { quote: [{ open: [64.34, 63.82], high: [64.775, 65.12], low: [62.96, 63.40],
      close: [63.19, 65.08], volume: [768201, 756231] }] },
  }], error: null } };
}
