// Offline reconciliation, no account or API keys. Node 22.18+:
// node scripts/audit-mexc-listings.mjs public-stock-listings.tsv
// node scripts/audit-mexc-listings.mjs --announcements saved-stock-listing.html [...]
// The second form inventories product hyperlinks in official stock announcement
// trading tables without fetching anything. It checks coverage, not the identity
// of the mapped issuer or whether a listing remains active. Use TSV for that.
// TSV columns: exact MEXC product hyperlink, independently verified underlying
// ticker (or ? if unknown). Export trading-table hrefs from MEXC Stocks listings,
// not their display labels, generic /stocks brokerage universe, or all crypto.
// Inspect UNMAPPED/MISMATCH rows using the issue currency, share class and Atlas
// directory before adding exact aliases. Do not derive a stock ticker from its suffix.
import { readFileSync } from 'node:fs';
import { mexcUnderlying } from '../src/holdings/mexcEquities.ts';

const [file, ...rest] = process.argv.slice(2);
const html = file === '--announcements';
if (!file || (html ? !rest.length : rest.length)) throw new Error('Expected a TSV file or --announcements HTML file(s)');
const officialOrigin = 'https://www.mexc.com';
// A single optional language or language-region segment (e.g. zh-TW, en-PH).
// Keep the exact HTTPS origin, product path and USDT pair; do not accept other paths,
// query strings, fragments, ports, protocol-relative hosts or encoded lookalikes.
function productHref(href, allowRelative = false) {
  const path = href.startsWith(officialOrigin + '/') ? href.slice(officialOrigin.length) : allowRelative ? href : '';
  const product = /^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(futures|exchange)\/([A-Z0-9]{1,20})_USDT\/?$/.exec(path);
  return product && product[0] === path ? { path: product[1], base: product[2] } : null;
}
function fromTradingTables(source) {
  if (!/(?:stock futures|tokenized stocks?|tokenized (?:stock )?ETFs?|股票合約)/i.test(source)) {
    throw new Error('Not a stock-listing announcement');
  }
  const products = [];
  for (const [table] of source.matchAll(/<table\b[^>]*>[\s\S]*?<\/table>/gi)) {
    if (!/(?:Trading Pair|交易對)/i.test(table.replace(/<[^>]*>/g, ' '))) continue;
    for (const match of table.matchAll(/<a\b[^>]*?\shref\s*=\s*(["'])([^"']*)\1/gi)) {
      const product = productHref(match[2], true);
      if (product) products.push(`${officialOrigin}/${product.path}/${product.base}_USDT\t?`);
    }
  }
  if (!products.length) throw new Error('No supported stock trading-table links; inspect the source format');
  return products;
}
const entries = html ? rest.flatMap(path => fromTradingTables(readFileSync(path, 'utf8')))
  : readFileSync(file, 'utf8').split(/\r?\n/);
const seen = new Map();
for (const [index, line] of entries.entries()) {
  if (!line.trim() || line.startsWith('#')) continue;
  const [url, expected, ...extra] = line.split('\t');
  const product = productHref(url);
  if (!product || !expected || !/^(?:\?|[A-Z0-9][A-Z0-9.-]{0,19})$/.test(expected) || extra.length) {
    throw new Error(`Bad product URL or underlying on line ${index + 1}`);
  }
  const { path, base } = product;
  const key = `${path}/${base}`;
  if (seen.has(key) && seen.get(key).expected !== expected) throw new Error(`Conflicting underlying for ${key}`);
  const market = path === 'futures' ? 'futures' : 'spot';
  const pair = `${base}${market === 'futures' ? '_' : '/'}USDT`;
  const actual = mexcUnderlying(market, pair);
  const status = html ? (actual ? 'COVERED' : 'UNMAPPED') : expected === '?' ? 'REVIEW' : actual === expected ? 'OK' : actual === null ? 'UNMAPPED' : 'MISMATCH';
  seen.set(key, { market, pair, expected, actual, status });
}
if (!seen.size) throw new Error('No stock products to reconcile');
let matched = 0;
for (const { market, pair, expected, actual, status } of seen.values()) {
  if (status === 'OK' || status === 'COVERED') matched++;
  else console.log([status, market, pair, expected, actual ?? '-'].join('\t'));
}
console.log(`${html ? 'covered' : 'verified'}=${matched} review=${seen.size - matched} total=${seen.size}`);
if (matched !== seen.size) process.exitCode = 1;
