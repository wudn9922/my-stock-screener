/** Identifies transient source availability failures eligible for stale-cache fallback. */
export class MarketDataUnavailableError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = 'MarketDataUnavailableError';
  }
}

/** Authoritative daily-history negative, not a network error or unknown intraday series. */
export class MarketSymbolNotFoundError extends Error {
  constructor(readonly symbol: string) {
    super(`找不到 ${symbol} 的行情資料，代號可能有誤或已下市`);
    this.name = 'MarketSymbolNotFoundError';
  }
}
