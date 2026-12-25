import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildDirectoryDocument,
  cleanUsName,
  decodeEntities,
  normalizeUsSymbol,
  parseIsinHtml,
  parsePipeTable,
  refreshCatalog,
  sourceMinimum,
  taiwanFundsFromIsin,
  taiwanFundsFromList,
  taiwanItemsFromCatalog,
  taiwanItemsFromIsin,
  taiwanItemsFromIssuerList,
  usExclusionReason,
  usItemsFromNasdaqListed,
  usItemsFromOtherListed,
} from '../scripts/symbol-directory.ts';
import {
  clearSymbolDirectoryCache,
  getLoadedSymbolDirectory,
  isAbsentFromDirectory,
  loadSymbolDirectory,
  parseSymbolDirectoryDocument,
  resolveDirectoryInput,
  searchChartSymbols,
  searchSymbolDirectory,
  searchSymbols,
  symbolCatalogDocumentSchema,
  symbolForName,
  type SymbolCatalogDocument,
  type SymbolDirectoryEntry,
} from '../src/market-data/SymbolCatalog';

const fixture = (name: string) => readFileSync(new URL(`./fixtures/directory/${name}`, import.meta.url), 'utf8');

describe('Taiwan ISIN directory parsing', () => {
  it('parses section and data rows from the decoded ISIN page', () => {
    const rows = parseIsinHtml(fixture('isin-2.utf8.html'));
    expect(rows.find((row) => row.code === '2330')).toMatchObject({
      section: '股票',
      name: '台積電',
      isin: 'TW0002330008',
      market: '上市',
      industry: '半導體業',
      cfi: 'ESVUFR',
    });
    expect(rows.find((row) => row.code === '910322')?.section).toBe('臺灣存託憑證(TDR)');
  });

  it('keeps only 4-digit common shares (CFI ES*): no warrants, preferred, ETF, TDR, REIT', () => {
    const twse = taiwanItemsFromIsin(parseIsinHtml(fixture('isin-2.utf8.html')), 'TWSE');
    expect(twse).toEqual([
      ['1101.TW', '台泥', 'TWSE'],
      ['1256.TW', '鮮活果汁-KY', 'TWSE'],
      ['2330.TW', '台積電', 'TWSE'],
      ['2881.TW', '富邦金', 'TWSE'],
      ['2254.TW', '巨鎧精密-創', 'TWSE'],
    ]);
    const tpex = taiwanItemsFromIsin(parseIsinHtml(fixture('isin-4.utf8.html')), 'TPEx');
    expect(tpex.map((item) => item[0])).toEqual(['3105.TWO', '6488.TWO', '8069.TWO']);
    // The wrong market's page never yields rows for the other exchange.
    expect(taiwanItemsFromIsin(parseIsinHtml(fixture('isin-4.utf8.html')), 'TWSE')).toEqual([]);
  });

  it('falls back to OpenAPI issuer lists and the tracked catalog', () => {
    expect(
      taiwanItemsFromIssuerList(
        [{ 公司代號: '2330', 公司簡稱: '台積電' }, { 公司代號: '0050', 公司簡稱: 'ETF?' }, { SecuritiesCompanyCode: '6488', CompanyAbbreviation: '環球晶' }, null],
        'TWSE',
      ),
    ).toEqual([
      ['2330.TW', '台積電', 'TWSE'],
      ['0050.TW', 'ETF?', 'TWSE'],
      ['6488.TW', '環球晶', 'TWSE'],
    ]);
    const catalog = JSON.parse(readFileSync('public/symbols/taiwan.json', 'utf8'));
    const fromCatalog = taiwanItemsFromCatalog(catalog, 'TWSE');
    expect(fromCatalog.length).toBeGreaterThan(700);
    expect(fromCatalog).toContainEqual(['2330.TW', '台積電', 'TWSE']);
    expect(fromCatalog.some((item) => item[0] === '0050.TW')).toBe(false);
  });
});

describe('Taiwan ETF catalog', () => {
  const isinRow = (code: string, name: string, market: string) =>
    `<tr><td>${code}\u3000${name}</td><td></td><td></td><td>${market}</td><td></td><td></td><td></td></tr>`;
  const section = (name: string) => `<tr><td colspan=7><B> ${name} <B></td></tr>`;
  const tracked = () => JSON.parse(readFileSync('public/symbols/taiwan.json', 'utf8')) as SymbolCatalogDocument;

  it('reads bond, futures and equity ETFs of both markets from the ISIN pages', () => {
    const otc = parseIsinHtml(section('ETF') + isinRow('006201', '元大富櫃50', '上櫃') + isinRow('00679B', '元大美債20年', '上櫃')
      + isinRow('00937B', '群益ESG投等債20+', '上櫃') + section('ETN') + isinRow('020000', 'ETN', '上櫃'));
    expect(taiwanFundsFromIsin(otc, 'TPEx').map((entry) => entry.symbol)).toEqual(['006201.TWO', '00679B.TWO', '00937B.TWO']);
    expect(taiwanFundsFromIsin(otc, 'TWSE')).toEqual([]);
    const listed = parseIsinHtml(section('ETF') + isinRow('00635U', '期元大S&amp;P黃金', '上市') + section('受益證券') + isinRow('01001T', '土銀富邦R1', '上市'));
    expect(taiwanFundsFromIsin(listed, 'TWSE')).toEqual([
      { symbol: '00635U.TW', ticker: '00635U', name: '期元大S&P黃金', market: 'TWSE', kind: 'etf' },
    ]);
  });

  it('reads the fallback lists by code, whatever the published fund type is', () => {
    const quotes = JSON.parse(readFileSync('../tests/fixtures/universe/tpex_mainboard_daily_close_quotes.json', 'utf8'));
    expect(taiwanFundsFromList(quotes, 'TPEx').map((entry) => [entry.symbol, entry.name])).toEqual([['006201.TWO', '元大富櫃50']]);
    expect(taiwanFundsFromList([{ 基金代號: '00635U', 基金簡稱: '期元大S&amp;P黃金', 基金類型: '其他' }, null], 'TWSE'))
      .toMatchObject([{ symbol: '00635U.TW', name: '期元大S&P黃金' }]);
  });

  it('replaces a fresh market, keeps a failed one, and never loses earlier stock names', () => {
    const previous = tracked();
    const next = refreshCatalog(previous, [['2330.TW', '台積電', 'TWSE']], {
      TWSE: null,
      TPEx: { items: [{ symbol: '006201.TWO', ticker: '006201', name: '元大富櫃50', market: 'TPEx', kind: 'etf' }], url: 'https://example.test/otc' },
    }, '2026-12-22T00:00:00.000Z');
    expect(symbolCatalogDocumentSchema.safeParse(next).success).toBe(true);
    expect(next.entries).toHaveLength(previous.entries.length + 1);
    expect(next.sources.find((source) => source.market === 'TWSE' && source.kind === 'fund-directory')?.fetchedAt).toBe('2026-10-08T09:14:32.821Z');
    expect(next.sources.at(-1)).toMatchObject({ market: 'TPEx', kind: 'fund-directory', fetchedAt: '2026-12-22T00:00:00.000Z' });
    const again = refreshCatalog(next, [], { TWSE: null, TPEx: { items: [], url: 'https://example.test/otc' } }, next.fetchedAt);
    expect(again.entries.some((entry) => entry.symbol === '006201.TWO')).toBe(false);
  });

  it('decodes HTML entities once and has none left in the tracked file', () => {
    expect(decodeEntities('元大S&amp;P500 &#x26; &#38; &amp;lt;')).toBe('元大S&P500 & & &lt;');
    expect(tracked().entries.filter((entry) => /&(?:[a-z]+|#x?[0-9a-f]+);/i.test(entry.name))).toEqual([]);
    const old = { ...tracked(), entries: [{ symbol: '00646.TW', ticker: '00646', name: '元大S&amp;P500', market: 'TWSE' as const, kind: 'etf' as const }] };
    expect(refreshCatalog(old, [], { TWSE: null, TPEx: null }, old.fetchedAt).entries[0]!.name).toBe('元大S&P500');
  });

  it('is refreshed by the build script', () => {
    const out = mkdtempSync(join(tmpdir(), 'atlas-directory-'));
    try {
      execFileSync(process.execPath, ['scripts/build-directory.mjs', '--fixtures=tests/fixtures/directory'], {
        env: { ...process.env, ATLAS_DIRECTORY_OUT: join(out, 'directory.json'), ATLAS_CATALOG_OUT: join(out, 'taiwan.json') },
      });
      const built = symbolCatalogDocumentSchema.parse(JSON.parse(readFileSync(join(out, 'taiwan.json'), 'utf8')));
      expect(built.entries.filter((entry) => entry.kind === 'etf').map((entry) => entry.symbol)).toEqual(['0050.TW', '006201.TWO']);
    } finally {
      rmSync(out, { recursive: true, force: true });
    }
  });

  it('is seeded from the last deployment before the build script runs', () => {
    const workflow = readFileSync('../.github/workflows/atlas.yml', 'utf8');
    const seed = workflow.indexOf('cp docs/atlas/symbols/taiwan.json atlas/public/symbols/taiwan.json');
    expect(seed).toBeGreaterThan(0);
    expect(workflow.indexOf('node scripts/build-directory.mjs')).toBeGreaterThan(seed);
  });
});

describe('NasdaqTrader directory parsing', () => {
  it('parses pipe tables with the creation-time footer', () => {
    const table = parsePipeTable(fixture('nasdaqlisted.txt'));
    expect(table.fileCreationTime).toBe('1008202617:01');
    expect(table.rows[0]).toMatchObject({ Symbol: 'AAPL', ETF: 'N', 'Test Issue': 'N' });
  });

  it('keeps operating companies and ADRs; drops ETFs, warrants, rights, units, preferreds, notes, funds, SPACs, tests', () => {
    const nasdaq = usItemsFromNasdaqListed(fixture('nasdaqlisted.txt'));
    expect(nasdaq).toEqual([
      ['AAPL', 'Apple Inc.', 'NASDAQ'],
      ['ASML', 'ASML Holding N.V.', 'NASDAQ'],
      ['GOOG', 'Alphabet Inc.', 'NASDAQ'],
      ['GOOGL', 'Alphabet Inc.', 'NASDAQ'],
      ['NVDA', 'NVIDIA Corporation', 'NASDAQ'],
    ]);
    const other = usItemsFromOtherListed(fixture('otherlisted.txt'));
    expect(other).toEqual([
      ['A', 'Agilent Technologies, Inc.', 'NYSE'],
      ['BRK-B', 'Berkshire Hathaway Inc.', 'NYSE'],
      ['EPD', 'Enterprise Products Partners L.P.', 'NYSE'],
      ['FRT', 'Federal Realty Investment Trust', 'NYSE'],
      ['IMO', 'Imperial Oil Limited', 'NYSE American'],
      ['NVO', 'Novo Nordisk A/S', 'NYSE'],
      ['TSM', 'Taiwan Semiconductor Manufacturing Company Ltd.', 'NYSE'],
      ['XYZ', 'Block, Inc.', 'NYSE'],
    ]);
  });

  it('normalizes share-class spellings to Yahoo and rejects derivative suffixes', () => {
    expect(normalizeUsSymbol('BRK.B')).toBe('BRK-B');
    expect(normalizeUsSymbol('BRK/B')).toBe('BRK-B');
    expect(normalizeUsSymbol('BF.B')).toBe('BF-B');
    expect(normalizeUsSymbol('BRK$B')).toBeNull();
    expect(normalizeUsSymbol('ABR$D')).toBeNull();
    expect(normalizeUsSymbol('AAM.U')).toBeNull();
    expect(normalizeUsSymbol('AAM.WS')).toBeNull();
    expect(normalizeUsSymbol('AAM.WS.A')).toBeNull();
    expect(normalizeUsSymbol('XYZ.R')).toBeNull();
    expect(normalizeUsSymbol('AAM=')).toBeNull();
    expect(normalizeUsSymbol('nvda')).toBe('NVDA');
  });

  it('classifies security names', () => {
    expect(usExclusionReason('Energy Transfer LP Common Units representing limited partner interests')).toBeNull();
    expect(usExclusionReason('Taiwan Semiconductor Manufacturing Company Ltd. American Depositary Shares')).toBeNull();
    expect(usExclusionReason('Foo Corp. Units, each consisting of one share')).toBe('unit');
    expect(usExclusionReason('Foo Corp - Rights')).toBe('right');
    expect(usExclusionReason('Bar Inc. 8.00% Senior Notes due 2030')).toBe('fixed-income');
    expect(usExclusionReason('Eaton Vance Municipal Income Trust')).toBe('fund');
    expect(usExclusionReason('Some Capital Acquisition Corporation Class A Ordinary Shares')).toBe('spac');
    expect(cleanUsName('Microsoft Corporation - Common Stock')).toBe('Microsoft Corporation');
    expect(cleanUsName('Shopify Inc. Class A Subordinate Voting Shares')).toBe('Shopify Inc.');
  });

  it('lists Texas Stock Exchange shares, receipts and operating trusts the stock roster also keeps', () => {
    const rows = [
      ['ET', 'Energy Transfer LP Common Units', 'F'],
      ['CFR', 'Cullen/Frost Bankers, Inc. Common Stock', 'F'],
      ['CFR$B', 'Cullen/Frost Bankers, Inc. Preferred Stock', 'F'],
      ['DDT', "Dillard's Capital Trust I", 'F'],
      ['UNKNOWN', 'Ordinary Company Common Stock', '?'],
      ['AMX', 'America Movil, S.A.B. de C.V. American Depositary Shares (each representing the right to receive twenty (20) Series B Shares', 'N'],
      ['KOF', 'Coca Cola Femsa S.A.B. de C.V.  American Depositary Shares, each representing 10 Units (each Unit consists of 3 Series B Shares and 5 Series L Shares)', 'N'],
      ['CODI', 'D/B/A Compass Diversified Holdings Shares of Beneficial Interest', 'N'],
      ['NEN', 'New England Realty Associates Limited Partnership Class A Depositary Receipts Evidencing Units of Limited Partnership', 'A'],
      ['BAD', 'Example Rights to purchase American Depositary Shares, each representing the right to receive one (1) Class A ordinary share', 'N'],
      ['SUBU', 'InvestCo Subscription Units - Depositary Units representing Limited Partner Interests', 'N'],
    ];
    const text = ['ACT Symbol|Security Name|Exchange|ETF|Test Issue', ...rows.map(([symbol, name, exchange]) => `${symbol}|${name}|${exchange}|N|N`)].join('\n');
    const items = usItemsFromOtherListed(text);
    expect(items).toEqual([
      ['ET', 'Energy Transfer LP', 'TXSE'],
      ['CFR', 'Cullen/Frost Bankers, Inc.', 'TXSE'],
      ['AMX', 'America Movil, S.A.B. de C.V.', 'NYSE'],
      ['KOF', 'Coca Cola Femsa S.A.B. de C.V.', 'NYSE'],
      ['CODI', 'Compass Diversified Holdings', 'NYSE'],
      ['NEN', 'New England Realty Associates Limited Partnership', 'NYSE American'],
    ]);
    // The page must accept the new exchange too, or the rows vanish again on load.
    expect(parseSymbolDirectoryDocument({ version: 1, generatedAt: '2026-12-25T00:00:00Z', items }).map((entry) => entry.symbol))
      .toEqual(['ET', 'CFR', 'AMX', 'KOF', 'CODI', 'NEN']);
    expect(usExclusionReason('Diversified Healthcare Trust  - Common Shares of Beneficial Interest')).toBeNull();
    expect(usExclusionReason('Icahn Enterprises L.P. - Depositary Units representing Limited Partner Interests')).toBeNull();
    expect(usExclusionReason('Diversified Credit Trust  - Common Shares of Beneficial Interest')).toBe('fund');
  });

  it('assembles a compact, de-duplicated document', () => {
    const document = buildDirectoryDocument(
      {
        TWSE: { items: [['2330.TW', '台積電', 'TWSE']], source: 'isin' },
        TPEx: { items: [['6488.TWO', '環球晶', 'TPEx']], source: 'isin' },
        US: { items: [['NVDA', 'NVIDIA Corporation', 'NASDAQ'], ['NVDA', 'dup', 'NYSE'], ['AAPL', 'Apple Inc.', 'NASDAQ']], source: 'nasdaqtrader' },
      },
      '2026-10-08T00:00:00.000Z',
    );
    expect(document.items).toEqual([
      ['2330.TW', '台積電', 'TWSE'],
      ['6488.TWO', '環球晶', 'TPEx'],
      ['AAPL', 'Apple Inc.', 'NASDAQ'],
      ['NVDA', 'NVIDIA Corporation', 'NASDAQ'],
    ]);
    expect(document.counts).toEqual({ TWSE: 1, TPEx: 1, US: 3 });
  });
});

const entries: SymbolDirectoryEntry[] = parseSymbolDirectoryDocument({
  version: 1,
  generatedAt: '2026-10-08T00:00:00Z',
  items: [
    ['2330.TW', '台積電', 'TWSE'],
    ['2303.TW', '聯電', 'TWSE'],
    ['3105.TWO', '穩懋', 'TPEx'],
    ['6488.TWO', '環球晶', 'TPEx'],
    ['5347.TWO', '世界', 'TPEx'],
    ['NVDA', 'NVIDIA Corporation', 'NASDAQ'],
    ['NVO', 'Novo Nordisk A/S', 'NYSE'],
    ['NVR', 'NVR, Inc.', 'NYSE'],
    ['AAPL', 'Apple Inc.', 'NASDAQ'],
    ['APLE', 'Apple Hospitality REIT, Inc.', 'NYSE'],
    ['PNAP', 'Pineapple Energy', 'NASDAQ'],
    ['TSM', 'Taiwan Semiconductor Manufacturing Company Ltd.', 'NYSE'],
    ['BRK-B', 'Berkshire Hathaway Inc.', 'NYSE'],
    ['2330.TWO', 'wrong exchange', 'TWSE'],
    ['bad symbol', 'x', 'NYSE'],
    ['AAPL', 'duplicate', 'NYSE'],
    ['X', '', 'NYSE'],
  ],
});

describe('directory source floor', () => {
  it('raises the absolute floor to 90% of the previous market count', () => {
    expect(sourceMinimum(700, 0)).toBe(700);
    expect(sourceMinimum(700, 500)).toBe(700);
    expect(sourceMinimum(700, 1000)).toBe(900);
    expect(sourceMinimum(1500, 2501)).toBe(2251);
    expect(sourceMinimum(1, 3, 0.9)).toBe(3);
  });
});

describe('directory search (client)', () => {
  afterEach(() => {
    clearSymbolDirectoryCache();
    vi.unstubAllGlobals();
  });

  it('parses and validates the compact document', () => {
    expect(entries).toHaveLength(13);
    expect(entries[0]).toEqual({ symbol: '2330.TW', ticker: '2330', name: '台積電', exchange: 'TWSE', market: 'TW' });
    expect(entries.find((entry) => entry.symbol === 'AAPL')?.name).toBe('Apple Inc.');
  });

  it('ranks exact ticker, ticker prefix, name prefix, English word prefix, Chinese substring', () => {
    const symbols = (query: string, limit?: number) => searchSymbolDirectory(query, entries, limit).map((entry) => entry.symbol);
    expect(symbols('2330')).toEqual(['2330.TW']);
    expect(symbols('23')).toEqual(['2303.TW', '2330.TW']);
    expect(symbols('nv')).toEqual(['NVO', 'NVR', 'NVDA']);
    expect(symbols('NVDA')).toEqual(['NVDA']);
    expect(symbols('apple')).toEqual(['AAPL', 'APLE']);
    expect(symbols('semiconductor')).toEqual(['TSM']);
    expect(symbols('積電')).toEqual(['2330.TW']);
    expect(symbols('環球')).toEqual(['6488.TWO']);
    expect(symbols('brk.b')).toEqual(['BRK-B']);
    expect(symbols('6488.two')).toEqual(['6488.TWO']);
    expect(symbols('a', 2)).toHaveLength(2);
    expect(symbols('   ')).toEqual([]);
    expect(() => searchSymbolDirectory('a', entries, -1)).toThrow('non-negative');
  });

  it('resolves bare Taiwan digits and dotted US classes', () => {
    expect(resolveDirectoryInput('2330', entries)).toBe('2330.TW');
    expect(resolveDirectoryInput('6488', entries)).toBe('6488.TWO');
    expect(resolveDirectoryInput('brk.b', entries)).toBe('BRK-B');
    expect(resolveDirectoryInput('nvda', entries)).toBe('NVDA');
    expect(() => resolveDirectoryInput('9999', entries)).toThrow(/查無台股代號 9999，請加上 \.TW 或 \.TWO 後綴/);
  });

  it('loads directory.json once and searches the loaded entries', async () => {
    const fetcher = vi.fn(async () =>
      new Response(JSON.stringify({ version: 1, generatedAt: '2026-10-08T00:00:00Z', items: [['NVDA', 'NVIDIA Corporation', 'NASDAQ']] })),
    ) as unknown as typeof fetch;
    expect(searchSymbols('nvda')).toEqual([]);
    const [first, second] = await Promise.all([
      loadSymbolDirectory(undefined, { url: '/symbols/directory.json', fetcher }),
      loadSymbolDirectory(undefined, { url: '/symbols/directory.json', fetcher }),
    ]);
    expect(first).toBe(second);
    expect(first.source).toBe('directory');
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(getLoadedSymbolDirectory()?.entries).toHaveLength(1);
    expect(searchSymbols('nvidia').map((entry) => entry.symbol)).toEqual(['NVDA']);
  });

  it('returns directory matches first and retries a transient optional fund error only after its cooldown', async () => {
    const catalog = readFileSync('public/symbols/taiwan.json', 'utf8');
    const catalogFetch = vi.fn().mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(new Response(catalog));
    vi.stubGlobal('fetch', catalogFetch);
    await loadSymbolDirectory(undefined, { fetcher: async () =>
      new Response(JSON.stringify({ version: 1, generatedAt: '2026-10-08T00:00:00Z',
        items: [['NVDA', 'NVIDIA Corporation', 'NASDAQ'], ['2330.TW', '台積電', 'TWSE']] })),
    });
    expect(await searchChartSymbols('NVIDIA')).toMatchObject([{ symbol: 'NVDA' }]);
    expect(catalogFetch).not.toHaveBeenCalled();
    const preview = vi.fn();
    expect(await searchChartSymbols('台積', 20, preview)).toMatchObject([{ symbol: '2330.TW' }]);
    expect(preview).toHaveBeenCalledWith([expect.objectContaining({ symbol: '2330.TW' })]);
    expect(await searchChartSymbols('0050')).toEqual([]);
    expect(await searchChartSymbols('0056')).toEqual([]);
    expect(catalogFetch).toHaveBeenCalledTimes(1);
    const next = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 31_000);
    try {
      expect(await searchChartSymbols('0050')).toMatchObject([{ symbol: '0050.TW' }]);
      expect(catalogFetch).toHaveBeenCalledTimes(2);
    } finally {
      next.mockRestore();
    }
  });

  it('uses the official fund catalog just for chart lookup without merging distinct exchanges', async () => {
    const catalog = readFileSync('public/symbols/taiwan.json', 'utf8');
    const catalogFetch = vi.fn(async () => new Response(catalog));
    vi.stubGlobal('fetch', catalogFetch);
    // A same-code opposite-market symbol is synthetic; the listed ETF itself is the tracked official record.
    const items = [['NVDA', 'NVIDIA Corporation', 'NASDAQ'], ['0050.TWO', 'OTC fixture', 'TPEx']];
    await loadSymbolDirectory(undefined, { fetcher: async () =>
      new Response(JSON.stringify({ version: 1, generatedAt: '2026-10-08T00:00:00Z', items })),
    });
    const [bare, exact, name] = await Promise.all([
      searchChartSymbols('0050'), searchChartSymbols('0050.TWO'), searchChartSymbols('元大台灣50'),
    ]);
    expect(bare.map(entry => entry.symbol)).toEqual(['0050.TW', '0050.TWO']);
    expect(exact.map(entry => entry.symbol)).toEqual(['0050.TWO']);
    expect((await searchChartSymbols('0050.TW')).map(entry => entry.symbol)).toEqual(['0050.TW']);
    expect(name[0]).toMatchObject({ symbol: '0050.TW', name: '元大台灣50', exchange: 'TWSE' });
    expect(catalogFetch).toHaveBeenCalledTimes(1);
    expect(searchSymbols('0050').map(entry => entry.symbol)).toEqual(['0050.TWO']);
    expect(getLoadedSymbolDirectory()?.entries.map(entry => entry.symbol)).not.toContain('0050.TW');
  });

  it('finds S&P funds by name and resolves a Chinese name to its symbol', async () => {
    const catalog = readFileSync('public/symbols/taiwan.json', 'utf8');
    vi.stubGlobal('fetch', vi.fn(async () => new Response(catalog)));
    await loadSymbolDirectory(undefined, { fetcher: async () =>
      new Response(JSON.stringify({ version: 1, generatedAt: '2026-10-08T00:00:00Z',
        items: [['2330.TW', '台積電', 'TWSE'], ['5347.TWO', '世界', 'TPEx'], ['5348.TWO', '世界二', 'TPEx']] })) });
    expect((await searchChartSymbols('元大S&P500')).map((entry) => entry.symbol)).toContain('00646.TW');
    expect(await symbolForName('台積電')).toBe('2330.TW');
    expect(await symbolForName('世界')).toBe('5347.TWO');
    expect(await symbolForName('不存在的公司')).toBeNull();
    expect(await symbolForName('NVDA!')).toBeNull();
  });

  it('proves absence only where the full-market directory is complete', () => {
    const full = { source: 'directory' as const, entries };
    for (const symbol of ['ZZZZZZ', '9999.TW', '2330.TWO', '6488.TW']) expect(isAbsentFromDirectory(symbol, full), symbol).toBe(true);
    // Listed; or an ETF, OTC ticker, TDR, emerging-board stock, preferred share, warrant, index or pair the directory omits.
    for (const symbol of ['2330.TW', '6488.TWO', 'NVDA', 'SPY', 'TCEHY', '9105.TW', '7777.TWO', '2881A.TW', '0050.TW', '00679B.TWO', '030001.TW', '^TWII', 'BTC-USD', 'BRK-B'])
      expect(isAbsentFromDirectory(symbol, full), symbol).toBe(false);
    expect(isAbsentFromDirectory('ZZZZZZ', null)).toBe(false);
    expect(isAbsentFromDirectory('9999.TW', { source: 'taiwan-catalog', entries })).toBe(false);
  });

  it('falls back to the Taiwan catalog when directory.json is missing', async () => {
    const catalog = readFileSync('public/symbols/taiwan.json', 'utf8');
    vi.stubGlobal('fetch', vi.fn(async () => new Response(catalog)));
    const directory = await loadSymbolDirectory(undefined, {
      url: '/symbols/directory.json',
      fetcher: (async () => new Response('Not found', { status: 404 })) as typeof fetch,
    });
    expect(directory.source).toBe('taiwan-catalog');
    expect(directory.entries.length).toBeGreaterThan(1000);
    expect(searchSymbols('2330')[0]?.symbol).toBe('2330.TW');
    expect(searchSymbols('0050')).toEqual([]);
    expect(await searchChartSymbols('0050')).toMatchObject([{ symbol: '0050.TW' }]);
  });
});
