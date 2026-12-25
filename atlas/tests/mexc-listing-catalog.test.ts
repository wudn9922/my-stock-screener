import { describe, expect, it } from 'vitest';
import { holdingChartTarget, mexcChartTarget, targetLabel } from '../src/holdings/chartTarget';
import { parseMexcCatalog } from '../src/holdings/mexcCatalog';
import { worldAssetFor } from '../src/market-data/worldAssets';

// Trading Pair href identifiers independently checked in MEXC's May/November/December
// listing announcements and the BRKB contract page. Keep the underlying explicit.
const verifiedNewFutures = [
  ['NOKSTOCK_USDT', 'NOK'],
  ['AAOISTOCK_USDT', 'AAOI'],
  ['GLWSTOCK_USDT', 'GLW'],
  ['BRKBSTOCK_USDT', 'BRK-B'],
  ['TTSTOCK_USDT', 'TT'],
  ['VXXSTOCK_USDT', 'VXX'],
  ['SMTCSTOCK_USDT', 'SMTC'],
  ['DLTRSTOCK_USDT', 'DLTR'],
  ['BURLSTOCK_USDT', 'BURL'],
  ['DKSSTOCK_USDT', 'DKS'],
  ['KYMRSTOCK_USDT', 'KYMR'],
  ['ANFSTOCK_USDT', 'ANF'],
  ['ORLYSTOCK_USDT', 'ORLY'],
  ['JEPQSTOCK_USDT', 'JEPQ'],
  ['CSXSTOCK_USDT', 'CSX'],
  ['SMMTSTOCK_USDT', 'SMMT'],
  ['WULFSTOCK_USDT', 'WULF'],
  ['DECKSTOCK_USDT', 'DECK'],
  ['MSISTOCK_USDT', 'MSI'],
  ['SOSTOCK_USDT', 'SO'],
  ['LAESSTOCK_USDT', 'LAES'],
  ['QBTSSTOCK_USDT', 'QBTS'],
] as const;

describe('charts opened from the MEXC holdings catalog', () => {
  it.each(verifiedNewFutures)('opens the exact underlying for newly verified futures %s', (pair, symbol) => {
    expect(mexcChartTarget('futures', pair)).toEqual({ kind: 'chart', symbol });
    expect(mexcChartTarget('spot', pair.replace('_USDT', '/USDT'))).toEqual({
      kind: 'mexc', market: 'spot', pair: pair.replace('_USDT', '/USDT'),
    });
  });
  it('keeps Nokia spot and the pre-existing FLNC mapping independent of futures additions', () => {
    expect(holdingChartTarget({ market: 'CRYPTO', symbol: 'NOKON/USDT' }, 'mexc')).toEqual({ kind: 'chart', symbol: 'NOK' });
    expect(mexcChartTarget('futures', 'FLNCSTOCK_USDT')).toEqual({ kind: 'chart', symbol: 'FLNC' });
  });
  it.each([
    ['BBSTOCK_USDT', 'BB'], ['LUNRSTOCK_USDT', 'LUNR'], ['AALSTOCK_USDT', 'AAL'],
    ['KLACSTOCK_USDT', 'KLAC'], ['RTXSTOCK_USDT', 'RTX'], ['SMRSTOCK_USDT', 'SMR'],
    ['AEHRSTOCK_USDT', 'AEHR'],
    ['TUCSTOCK_USDT', '6274.TWO'], ['KINSUSSTOCK_USDT', '3189.TW'],
    ['INNOLUXSTOCK_USDT', '3481.TW'], ['EOGSTOCK_USDT', 'EOG'], ['DIASTOCK_USDT', '^DJI'],
    ['PAYCSTOCK_USDT', 'PAYC'], ['HTZSTOCK_USDT', 'HTZ'], ['CLSTOCK_USDT', 'CL'],
    ['XLF_USDT', 'XLF'], ['AON_USDT', 'AON'], ['USDESTOCK_USDT', 'USDE'],
    ['DASHSTOCK_USDT', 'DASH'], ['ARTYSTOCK_USDT', 'ARTY'], ['QQQSTOCK_USDT', 'QQQ'],
    ['IWM_USDT', '^RUT'], ['PYPLSTOCK_USDT', 'PYPL'],
  ])('resolves listed futures identifier %s, not its marketing symbol', (pair, symbol) => {
    expect(mexcChartTarget('futures', pair)).toEqual({ kind: 'chart', symbol });
  });
  it.each(['SPCXX/USDT', 'SPCXON/USDT'])('resolves the exact listed spot wrapper %s', symbol => {
    expect(holdingChartTarget({ market: 'CRYPTO', symbol }, 'mexc')).toEqual({ kind: 'chart', symbol: 'SPCX' });
  });
  it.each([
    ['IVVON/USDT', '^GSPC'], ['STXON/USDT', 'STX'], ['IWNON/USDT', 'IWN'],
    ['ITAON/USDT', 'ITA'], ['UNGON/USDT', 'UNG'], ['COHRON/USDT', 'COHR'],
  ])('keeps issuer-specific ETF and stock targets for %s', (pair, symbol) => {
    expect(mexcChartTarget('spot', pair)).toEqual({ kind: 'chart', symbol });
  });
  it.each([
    ['futures', 'BB_USDT'], ['spot', 'BB/USDT'], ['spot', 'BBSTOCK/USDT'],
    ['futures', 'LUNR_USDT'], ['spot', 'LUNRSTOCK/USDT'],
    ['futures', 'BABAHKSTOCK_USDT'], ['futures', 'USDE_USDT'], ['spot', 'STX/USDT'],
    ['futures', 'EOG_USDT'], ['futures', 'PAYC_USDT'], ['futures', 'NOTREALSTOCK_USDT'],
    ['spot', 'EOGSTOCK/USDT'], ['spot', 'CVX/USDT'], ['spot', 'SOON/USDT'], ['spot', 'SATS/USDT'],
    ['futures', 'SOL_USDT'], ['spot', 'XAU/USDT'], ['futures', 'NOK_USDT'], ['spot', 'NOK/USDT'],
    ['futures', 'NOKON_USDT'], ['futures', 'INFQSTOCK_USDT'], ['futures', 'VXX_USDT'], ['futures', 'JEPQ_USDT'],
    ['futures', 'ARGXSTOCK_USDT'], ['futures', 'ARGX_USDT'], ['spot', 'ARGXSTOCK/USDT'],
  ] as const)('keeps %s %s on its own exchange chart', (market, pair) => {
    expect(mexcChartTarget(market, pair)).toEqual({ kind: 'mexc', market, pair });
  });
});

describe('contracts resolved without a reviewed row', () => {
  const stocks = new Set(['ALKS', 'BB', 'BF-B', 'ARGX', 'SO', 'NOK', 'PCVX', 'BABA']);
  const open = (pair: string, catalog?: Parameters<typeof mexcChartTarget>[2]) => mexcChartTarget('futures', pair, catalog, stocks);
  it('opens a stock perpetual listed after the last catalogue from the US stock directory', () => {
    expect(mexcChartTarget('futures', 'ALKSSTOCK_USDT')?.kind).toBe('mexc');
    expect(open('ALKSSTOCK_USDT')).toEqual({ kind: 'chart', symbol: 'ALKS' });
    expect(open('BFBSTOCK_USDT')).toEqual({ kind: 'chart', symbol: 'BF-B' });
    // A reviewed underlying outranks the directory: BBSTOCK and the Taiwan names keep their own rows.
    expect(mexcChartTarget('futures', 'AVCSTOCK_USDT', null, new Set(['AVC']))).toEqual({ kind: 'chart', symbol: '3017.TW' });
  });
  it.each(['BB_USDT', 'NOK_USDT', 'SO_USDT', 'ARGXSTOCK_USDT', 'NOTREALSTOCK_USDT', 'BABAHKSTOCK_USDT', 'STOCK_USDT'])(
    'never guesses a stock for %s', pair => expect(open(pair)).toEqual({ kind: 'mexc', market: 'futures', pair }));
  it('applies the designator to perpetuals only', () => {
    expect(mexcChartTarget('spot', 'ALKSSTOCK/USDT', null, stocks)?.kind).toBe('mexc');
    expect(holdingChartTarget({ market: 'CRYPTO', symbol: 'SOON/USDT' }, 'mexc', null, stocks)?.kind).toBe('mexc');
  });
  it('lets the published catalogue decide first', () => {
    const catalog = parseMexcCatalog({ version: 1, asOf: '2026-12-19', rows: [
      { market: 'futures', pair: 'ARGXSTOCK_USDT', symbol: 'ARGX' }, { market: 'futures', pair: 'PCVXSTOCK_USDT', symbol: null },
    ], unlinked: [{ pair: 'SOSTOCK_USDT' }, { pair: 'BABASTOCK_USDT' }, { pair: 'ALKSSTOCK_USDT', name: 'X', tags: [] }, null, { pair: 7 }] });
    expect(open('ARGXSTOCK_USDT', catalog)).toEqual({ kind: 'chart', symbol: 'ARGX' });
    expect(open('PCVXSTOCK_USDT', catalog)).toBeNull(); // a recycled instrument
    expect(open('ALKSSTOCK_USDT', catalog)?.kind).toBe('mexc'); // the job read it and it is not this US stock
    expect(open('BABASTOCK_USDT', catalog)).toEqual({ kind: 'chart', symbol: 'BABA' }); // a reviewed row still wins
    expect(open('NOKSTOCK_USDT', catalog)).toEqual({ kind: 'chart', symbol: 'NOK' });
  });
  it.each([
    ['futures', 'XAU_USDT', 'CMD-GOLD', '黃金'], ['futures', 'XAUT_USDT', 'CMD-GOLD', '黃金'], ['spot', 'XAUT/USDT', 'CMD-GOLD', '黃金'],
    ['futures', 'SILVER_USDT', 'CMD-SILVER', '白銀'], ['futures', 'COPPER_USDT', 'CMD-COPPER', '銅'],
    ['futures', 'USOIL_USDT', 'CMD-WTI', 'WTI 原油'], ['futures', 'UKOIL_USDT', 'CMD-BRENT', '布蘭特原油'],
    ['futures', 'BTC_USDT', 'CRYPTO-BTCUSDT', 'BTC/USDT'], ['spot', 'BTC/USDT', 'CRYPTO-BTCUSDT', 'BTC/USDT'],
  ] as const)('opens the existing Atlas chart for %s %s', (market, pair, source, name) => {
    const target = mexcChartTarget(market, pair);
    expect(target?.kind === 'chart' && worldAssetFor(target.symbol)?.sourceSymbol).toBe(source);
    expect(targetLabel(target)).toBe(`開啟 ${name} 圖表`);
  });
});

describe('offline catalog reconciliation', () => {
  it('uses the exact product href, ignores unrelated navigation and flags unreviewed rows', async () => {
    const { mkdtemp, rm, writeFile } = await import('node:fs/promises');
    const { tmpdir } = await import('node:os');
    const { join } = await import('node:path');
    const { spawnSync } = await import('node:child_process');
    const directory = await mkdtemp(join(tmpdir(), 'atlas-mexc-catalog-'));
    try {
      const html = join(directory, 'stocks.html');
      await writeFile(html, [
        '<h1>Stock Futures</h1><table><tr><th>Trading Pair</th>',
        '<td><a href="/futures/EOGSTOCK_USDT">EOGUSDT</a></td>',
        '<td><a href="https://www.mexc.com/futures/UNCHECKED_USDT">FOOUSDT</a></td>',
        '</tr></table><a href="/futures/BTC_USDT">Elsewhere</a>',
      ].join(''));
      const check = spawnSync(process.execPath, ['scripts/audit-mexc-listings.mjs', '--announcements', html], { encoding: 'utf8' });
      expect(check.status).toBe(1);
      expect(check.stdout).toContain('UNMAPPED\tfutures\tUNCHECKED_USDT');
      expect(check.stdout).toContain('covered=1 review=1 total=2');
      expect(check.stdout).not.toContain('BTC');
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  });
});

// The localized NOK URL is from the official zh-TW contract page. Other locale
// variants exercise the same strict parsing rules without relying on the network.
describe('localized official MEXC product URLs', () => {
  it('reconciles all 22 reviewed contracts and deduplicates locale variants', async () => {
    const { mkdtemp, rm, writeFile } = await import('node:fs/promises');
    const { tmpdir } = await import('node:os');
    const { join } = await import('node:path');
    const { spawnSync } = await import('node:child_process');
    const directory = await mkdtemp(join(tmpdir(), 'atlas-mexc-locale-'));
    try {
      const tsv = join(directory, 'products.tsv');
      await writeFile(tsv, [
        ...verifiedNewFutures.map(([pair, symbol], index) =>
          `https://www.mexc.com/${index === 0 ? 'zh-TW/' : index === 1 ? 'en-PH/' : ''}futures/${pair}\t${symbol}`),
        'https://www.mexc.com/futures/NOKSTOCK_USDT\tNOK',
        'https://www.mexc.com/zh-TW/exchange/NOKON_USDT\tNOK',
        'https://www.mexc.com/futures/IWM_USDT\tIWM',
      ].join('\n'));
      const audit = (...args: string[]) =>
        spawnSync(process.execPath, ['scripts/audit-mexc-listings.mjs', ...args], { encoding: 'utf8' });
      const check = audit(tsv);
      expect(check.status).toBe(0);
      expect(check.stdout).toContain('verified=24 review=0 total=24');

      const html = join(directory, 'products.html');
      await writeFile(html, [
        '<h1>Stock Futures</h1><table><tr><th>Trading Pair</th>',
        '<td><a href="https://www.mexc.com/zh-TW/futures/NOKSTOCK_USDT">NOKUSDT</a></td>',
        '<td><a href="/en-PH/futures/NOKSTOCK_USDT">duplicate</a></td>',
        '<td><a href="/en/futures/BRKBSTOCK_USDT">BRKBUSDT</a></td>',
        '<td><a href="/zh-TW/exchange/NOKON_USDT">spot</a></td>',
        '<td><a href="https://www.mexc.com.evil.test/zh-TW/futures/FAKE_USDT">wrong host</a></td>',
        '<td><a href="//www.mexc.com/futures/FAKE_USDT">protocol relative</a></td>',
        '<td><a href="/arbitrary/futures/FAKE_USDT">wrong path</a></td>',
        '<td><a data-href="/zh-TW/futures/FAKE_USDT">not an href</a></td>',
        '</tr></table>',
      ].join(''));
      const inventory = audit('--announcements', html);
      expect(inventory.status).toBe(0);
      expect(inventory.stdout).toContain('covered=3 review=0 total=3');

      // Minimal fixture shaped like the official zh-TW Dec 3 announcement:
      // https://www.mexc.com/zh-TW/announcements/article/first-in-market-17827791540092
      const chinese = join(directory, 'stocks-zh-TW.html');
      const article = [
        '<h1>MEXC 將於 12月3日 上線 LAES 和 QBTS 股票合約</h1>',
        '<h2>合約交易詳情</h2><figure><table><tbody>',
        '<tr><td><strong>功能</strong></td><td>詳情</td><td>詳情</td></tr>',
        '<tr><td><div>交易對</div></td>',
        '<td><p><strong><a href="https://www.mexc.com/zh-TW/futures/LAESSTOCK_USDT">LAESUSDT</a></strong></p></td>',
        '<td><p><strong><a href="https://www.mexc.com/zh-TW/futures/QBTSSTOCK_USDT">QBTSUSDT</a></strong></p></td></tr>',
        '<tr><td>上線時間</td><td>2026年12月3日 19:30</td><td>2026年12月3日 19:30</td></tr>',
        '</tbody></table></figure>',
        '<table><tr><td>其他資訊</td><td><a href="/zh-TW/futures/BTC_USDT">unrelated</a></td></tr></table>',
      ].join('');
      await writeFile(chinese, article);
      const zhInventory = audit('--announcements', chinese);
      expect(zhInventory.status).toBe(0);
      expect(zhInventory.stdout).toContain('covered=2 review=0 total=2');

      // The other Dec 3 announcement names ARGX without proving its reference market.
      // A listed product can therefore be UNMAPPED even though the localized URL is valid.
      await writeFile(chinese, article.replace('</tbody>', [
        '<tr><td>交易對</td><td><a href="/zh-TW/futures/ARGXSTOCK_USDT">ARGXUSDT</a></td></tr>',
        '<tr><td>交易對</td><td><a href="http://www.mexc.com/zh-TW/futures/FAKE_USDT">wrong protocol</a></td></tr>',
        '<tr><td>交易對</td><td><a href="https://www.mexc.com.evil.test/zh-TW/futures/FAKE_USDT">wrong host</a></td></tr>',
        '<tr><td>交易對</td><td><a href="/zh-TW/extra/futures/FAKE_USDT">wrong path</a></td></tr>',
        '<tr><td>交易對</td><td><a href="/zh-TW/futures/FAKE_USDC">wrong quote</a></td></tr>',
        '</tbody>',
      ].join('')));
      const zhUnknown = audit('--announcements', chinese);
      expect(zhUnknown.status).toBe(1);
      expect(zhUnknown.stdout).toContain('UNMAPPED\tfutures\tARGXSTOCK_USDT\t?\t-');
      expect(zhUnknown.stdout).toContain('covered=2 review=1 total=3');
      expect(zhUnknown.stdout).not.toContain('FAKE');
      expect(zhUnknown.stdout).not.toContain('BTC');

      for (const [invalidArticle, message] of [
        [article.replace('股票合約', '其他合約'), 'Not a stock-listing announcement'],
        [article.replace('交易對', '其他資料'), 'No supported stock trading-table links'],
      ] as const) {
        await writeFile(chinese, invalidArticle);
        const invalid = audit('--announcements', chinese);
        expect(invalid.status).not.toBe(0);
        expect(invalid.stderr).toContain(message);
      }

      for (const url of [
        'https://www.mexc.com.evil.test/zh-TW/futures/NOKSTOCK_USDT',
        'https://www.mexc.com@evil.test/futures/NOKSTOCK_USDT',
        'http://www.mexc.com/zh-TW/futures/NOKSTOCK_USDT',
        'https://www.mexc.com:443/futures/NOKSTOCK_USDT',
        'https://www.mexc.com/arbitrary/futures/NOKSTOCK_USDT',
        'https://www.mexc.com/zh-TW/extra/futures/NOKSTOCK_USDT',
        'https://www.mexc.com/zh-TW/futures/NOKSTOCK_USDT?redirect=elsewhere',
        'https://www.mexc.com/zh-TW/futures/NOKSTOCK_USDT#fragment',
        'https://www.mexc.com/zh-TW/futures/NOKSTOCK_USDC',
        '/zh-TW/futures/NOKSTOCK_USDT',
      ]) {
        await writeFile(tsv, `${url}\tNOK`);
        const invalid = audit(tsv);
        expect(invalid.status, url).not.toBe(0);
        expect(invalid.stderr).toContain('Bad product URL or underlying');
      }
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  });
});
