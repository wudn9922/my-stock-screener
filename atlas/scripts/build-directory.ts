/**
 * Builds public/symbols/directory.json (git-ignored; built in GitHub Actions) — every tradable common stock
 * on TWSE, TPEx and the US exchanges. See scripts/symbol-directory.ts for inclusion rules.
 *
 *   node scripts/build-directory.mjs                         # network
 *   node scripts/build-directory.mjs --fixtures=tests/fixtures/directory   # offline fixtures
 *   ATLAS_DIRECTORY_OUT=/tmp/directory.json node scripts/build-directory.mjs
 *
 * Per market the first source that passes a size sanity check wins:
 *   Taiwan: TWSE ISIN page (strMode=2 上市 / 4 上櫃, Big5) → TWSE/TPEx OpenAPI issuer list →
 *           previous directory (seeded from the last deployment) → tracked public/symbols/taiwan.json.
 *   US:     NasdaqTrader nasdaqlisted.txt → previous Nasdaq rows, and otherlisted.txt → previous
 *           NYSE/other rows, each checked separately; if either half is missing the build fails.
 * It also refreshes the ETFs in public/symbols/taiwan.json (chart search): the ETF sections of the same two
 * ISIN pages → TWSE t187ap47_L / TPEx daily quotes → the previous ETFs of that market.
 * The file is written atomically; if no market has any data the previous file is left untouched.
 */
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { createSourceFetcher, fixtureDirFromEnv, type SourceFetcher } from './lib/source-fetcher';
import { symbolCatalogDocumentSchema } from '../src/market-data/SymbolCatalog';
import {
  buildDirectoryDocument,
  directoryItemsFromDocument,
  parseIsinHtml,
  refreshCatalog,
  sourceMinimum,
  taiwanFundsFromIsin,
  taiwanFundsFromList,
  taiwanItemsFromCatalog,
  taiwanItemsFromIsin,
  taiwanItemsFromIssuerList,
  usItemsFromNasdaqListed,
  usItemsFromOtherListed,
  type DirectoryItem,
  type IsinRow,
} from './symbol-directory';

const OUT = process.env.ATLAS_DIRECTORY_OUT || 'public/symbols/directory.json';
const CATALOG = 'public/symbols/taiwan.json';
const CATALOG_OUT = process.env.ATLAS_CATALOG_OUT || CATALOG;
/** Minimum plausible counts; a smaller result means a broken/partial source. Fixture runs use 1. */
const MINIMUM = { TWSE: 700, TPEx: 500, US: 3000, NASDAQ: 2000, OTHER: 1500 } as const;
const FUND_MINIMUM = { TWSE: 100, TPEx: 50 } as const;

async function readJson(path: string): Promise<unknown> {
  try {
    return JSON.parse(await readFile(path, 'utf8'));
  } catch {
    return undefined;
  }
}

type Market = 'TWSE' | 'TPEx' | 'US' | 'US Nasdaq' | 'US NYSE/other' | 'TWSE ETF' | 'TPEx ETF';
interface Attempt<T = DirectoryItem> {
  source: string;
  load: () => Promise<T[]>;
  /** The previous directory itself: only the absolute floor applies. */
  previous?: true;
}

async function firstGood<T = DirectoryItem>(market: Market, attempts: Attempt<T>[], minimum: number, warnings: string[], previousCount = 0) {
  for (const attempt of attempts) {
    const required = attempt.previous ? minimum : sourceMinimum(minimum, previousCount);
    try {
      const items = await attempt.load();
      if (items.length >= required) return { items, source: attempt.source };
      warnings.push(`${market}: ${attempt.source} returned only ${items.length} rows (needs ${required})`);
    } catch (error) {
      warnings.push(`${market}: ${attempt.source} failed: ${error instanceof Error ? error.message : String(error)}`);
    }
  }
  return { items: [] as T[], source: 'unavailable' };
}

async function buildDirectory(fetcher: SourceFetcher, previous: unknown, catalog: unknown) {
  const minimum = fetcher.offline ? { TWSE: 1, TPEx: 1, US: 1, NASDAQ: 1, OTHER: 1 } : MINIMUM;
  const warnings: string[] = [];
  const previousItems = directoryItemsFromDocument(previous);
  const fromPrevious = (filter: (item: DirectoryItem) => boolean) => async () => previousItems.filter(filter);
  const previousCount = (filter: (item: DirectoryItem) => boolean) => previousItems.filter(filter).length;
  // Both the stock list and the ETF list read these pages; request each of them once.
  const isinUrl = (mode: 2 | 4) => `https://isin.twse.com.tw/isin/C_public.jsp?strMode=${mode}`;
  const isinPages = new Map<2 | 4, Promise<IsinRow[]>>();
  const isinRows = (mode: 2 | 4) => {
    let page = isinPages.get(mode);
    if (!page) {
      page = fetcher.text(isinUrl(mode), {
        fixture: `isin-${mode}.utf8.html`,
        encoding: 'big5',
      }).then((html) => parseIsinHtml(html ?? ''));
      isinPages.set(mode, page);
    }
    return page;
  };
  const isin = (mode: 2 | 4, exchange: 'TWSE' | 'TPEx'): Attempt => ({
    source: isinUrl(mode),
    load: async () => taiwanItemsFromIsin(await isinRows(mode), exchange),
  });
  const issuers = (url: string, fixture: string, exchange: 'TWSE' | 'TPEx'): Attempt => ({
    source: url,
    load: async () => {
      const rows = await fetcher.json(url, { fixture });
      if (!Array.isArray(rows)) throw new Error('unexpected payload');
      return taiwanItemsFromIssuerList(rows, exchange);
    },
  });
  const twse = await firstGood('TWSE', [
    isin(2, 'TWSE'),
    issuers('https://openapi.twse.com.tw/v1/opendata/t187ap03_L', 't187ap03_L.json', 'TWSE'),
    { source: 'previous directory', load: fromPrevious((item) => item[2] === 'TWSE'), previous: true },
    { source: 'public/symbols/taiwan.json', load: async () => taiwanItemsFromCatalog(catalog, 'TWSE') },
  ], minimum.TWSE, warnings, previousCount((item) => item[2] === 'TWSE'));
  const tpex = await firstGood('TPEx', [
    isin(4, 'TPEx'),
    issuers('https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O', 'mopsfin_t187ap03_O.json', 'TPEx'),
    { source: 'previous directory', load: fromPrevious((item) => item[2] === 'TPEx'), previous: true },
    { source: 'public/symbols/taiwan.json', load: async () => taiwanItemsFromCatalog(catalog, 'TPEx') },
  ], minimum.TPEx, warnings, previousCount((item) => item[2] === 'TPEx'));
  // Written before the US files are read: their failure must not hold back the Taiwan ETFs.
  await refreshTaiwanCatalog();
  // Each NasdaqTrader file is checked on its own: Nasdaq alone exceeds the US total, so a missing
  // otherlisted.txt once published a directory without any NYSE / NYSE American / Arca listing.
  const usFile = (name: 'nasdaqlisted' | 'otherlisted', parse: (text: string) => DirectoryItem[]): Attempt => ({
    source: `https://www.nasdaqtrader.com/dynamic/SymDir/${name}.txt`,
    load: async () => parse(await fetcher.text(`https://www.nasdaqtrader.com/dynamic/SymDir/${name}.txt`, { fixture: `${name}.txt` }) ?? ''),
  });
  const isUs = (item: DirectoryItem) => item[2] !== 'TWSE' && item[2] !== 'TPEx';
  const nasdaq = await firstGood('US Nasdaq', [
    usFile('nasdaqlisted', usItemsFromNasdaqListed),
    { source: 'previous directory', load: fromPrevious((item) => item[2] === 'NASDAQ'), previous: true },
  ], minimum.NASDAQ, warnings, previousCount((item) => item[2] === 'NASDAQ'));
  const other = await firstGood('US NYSE/other', [
    usFile('otherlisted', usItemsFromOtherListed),
    { source: 'previous directory', load: fromPrevious((item) => isUs(item) && item[2] !== 'NASDAQ'), previous: true },
  ], minimum.OTHER, warnings, previousCount((item) => isUs(item) && item[2] !== 'NASDAQ'));
  const usItems = [...nasdaq.items, ...other.items];
  // Never publish half of the US market: the step fails and the deployed directory stays.
  if (!nasdaq.items.length || !other.items.length || usItems.length < minimum.US)
    throw new Error(`US directory incomplete (Nasdaq ${nasdaq.items.length}, NYSE/other ${other.items.length}): ${warnings.join('; ')}`);
  const us = { items: usItems, source: nasdaq.source === other.source ? nasdaq.source : `${nasdaq.source} + ${other.source}` };
  const document = buildDirectoryDocument(
    { TWSE: twse, TPEx: tpex, US: us },
    new Date(Number(process.env.ATLAS_NOW_MS) || Date.now()).toISOString(),
  );
  return { document, warnings };

  /** Refreshes the ETFs (and stock names) of taiwan.json; every failure keeps the previous rows. */
  async function refreshTaiwanCatalog() {
    const parsed = symbolCatalogDocumentSchema.safeParse(catalog);
    if (!parsed.success) {
      warnings.push('taiwan.json: the previous file is invalid; left untouched');
      return;
    }
    // Offline fixture runs hold a handful of rows; they never replace the tracked file.
    if (fetcher.offline && CATALOG_OUT === CATALOG) return;
    const funds = async (market: 'TWSE' | 'TPEx', mode: 2 | 4, url: string, fixture: string) => {
      const count = parsed.data.entries.filter((entry) => entry.kind === 'etf' && entry.market === market).length;
      const result = await firstGood(`${market} ETF`, [
        { source: isinUrl(mode), load: async () => taiwanFundsFromIsin(await isinRows(mode), market) },
        { source: url, load: async () => {
          const rows = await fetcher.json(url, { fixture });
          if (!Array.isArray(rows)) throw new Error('unexpected payload');
          return taiwanFundsFromList(rows, market);
        } },
      ], fetcher.offline ? 1 : FUND_MINIMUM[market], warnings, fetcher.offline ? 0 : count);
      return result.items.length ? { items: result.items, url: result.source } : null;
    };
    const next = symbolCatalogDocumentSchema.safeParse(refreshCatalog(parsed.data, [...twse.items, ...tpex.items], {
      TWSE: await funds('TWSE', 2, 'https://openapi.twse.com.tw/v1/opendata/t187ap47_L', 't187ap47_L.json'),
      TPEx: await funds('TPEx', 4, 'https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes', 'tpex_mainboard_daily_close_quotes.json'),
    }, new Date(Number(process.env.ATLAS_NOW_MS) || Date.now()).toISOString()));
    if (!next.success) {
      warnings.push('taiwan.json: the refreshed file is invalid; the previous one is kept');
      return;
    }
    await writeAtomic(CATALOG_OUT, next.data);
    const etfs = (market: string) => next.data.entries.filter((entry) => entry.kind === 'etf' && entry.market === market).length;
    console.log(JSON.stringify({ path: CATALOG_OUT, etf: { TWSE: etfs('TWSE'), TPEx: etfs('TPEx') } }));
  }
}

async function writeAtomic(path: string, value: unknown) {
  const body = `${JSON.stringify(value)}\n`;
  await mkdir(dirname(path), { recursive: true });
  await writeFile(`${path}.tmp`, body, 'utf8');
  await rename(`${path}.tmp`, path);
  return Buffer.byteLength(body);
}

async function main() {
  const fixtureDir = fixtureDirFromEnv();
  const fetcher = createSourceFetcher({ fixtureDir });
  try {
    const previous = await readJson(OUT);
    const catalog = await readJson(CATALOG);
    const { document, warnings } = await buildDirectory(fetcher, previous, catalog);
    for (const warning of warnings) console.log(`::warning::symbol directory: ${warning}`);
    if (!document.items.length) throw new Error('No market produced any symbol; keeping the previous directory');
    const bytes = await writeAtomic(OUT, document);
    console.log(JSON.stringify({ path: OUT, bytes, counts: document.counts, sources: document.sources }));
  } finally {
    await fetcher.close();
  }
}

await main();
