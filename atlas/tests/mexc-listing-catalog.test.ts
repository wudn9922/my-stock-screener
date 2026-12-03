import { describe, expect, it } from 'vitest';
import { holdingChartTarget, mexcChartTarget } from '../src/holdings/chartTarget';

describe('charts opened from the MEXC holdings catalog', () => {
  it.each([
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
    ['futures', 'BABAHKSTOCK_USDT'], ['futures', 'USDE_USDT'], ['spot', 'STX/USDT'],
    ['futures', 'EOG_USDT'], ['futures', 'PAYC_USDT'], ['futures', 'NOTREALSTOCK_USDT'],
    ['spot', 'EOGSTOCK/USDT'], ['spot', 'CVX/USDT'], ['spot', 'SOON/USDT'], ['spot', 'SATS/USDT'],
  ] as const)('keeps %s %s on its own exchange chart', (market, pair) => {
    expect(mexcChartTarget(market, pair)).toEqual({ kind: 'mexc', market, pair });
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
