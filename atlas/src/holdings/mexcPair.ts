export type MexcMarket = 'spot' | 'futures';

const SPOT_PAIR = /^([A-Z0-9]{1,20})\/(USDT)$/;
const FUTURES_PAIR = /^([A-Z0-9]{1,20})_(USDT)$/;

/** Inputs are a spot balance or a USDT perpetual position, not freeform URLs. */
export function mexcPairParts(market: MexcMarket, pair: string) {
  const parts = (market === 'spot' ? SPOT_PAIR : FUTURES_PAIR).exec(pair);
  return parts && parts[0] === pair && parts[1] !== parts[2]
    ? { base: parts[1]!, quote: parts[2]! }
    : null;
}

export function validMexcPair(market: MexcMarket, pair: string) {
  return mexcPairParts(market, pair) !== null;
}
