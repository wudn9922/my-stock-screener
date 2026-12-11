/** Stable source labels, shared by the two Yahoo transports and their cache. */
export const YAHOO_SOURCE = 'Yahoo unofficial prototype · delayed / as-of data';
export const EDGE_YAHOO_SOURCE = 'Yahoo 延遲行情（Supabase 代理，非即時）';
export function yahooOrigin(source: string) {
  return [YAHOO_SOURCE, EDGE_YAHOO_SOURCE].find(s => source === s || source.startsWith(s + ' · '));
}
