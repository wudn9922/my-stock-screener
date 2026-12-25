import { describe, expect, it } from 'vitest';
import { mexcUnderlying } from '../src/holdings/mexcEquities';

describe('MEXC equity identity', () => {
  it.each([
    ['AAPLX/USDT', 'AAPL'],
    ['spyx/usdt', 'SPY'],
    ['NVDAON/USDT', 'NVDA'],
    ['QQQON/USDT', 'QQQ'],
    ['ATTON/USDT', 'T'],
    ['CON/USDT', 'C'],
    ['MSFTON/USDT', 'MSFT'],
    ['TSMON/USDT', 'TSM'],
    ['BILION/USDT', 'BILI'],
    ['NOKON/USDT', 'NOK'],
  ])('opens the verified stock/ETF for spot %s', (pair, underlying) => {
    expect(mexcUnderlying('spot', pair)).toBe(underlying);
  });

  it.each([
    ['AAPLSTOCK_USDT', 'AAPL'],
    ['TSTOCK_USDT', 'T'],
    ['NVIDIA_USDT', 'NVDA'],
    ['TESLA_USDT', 'TSLA'],
    ['COINBASE_USDT', 'COIN'],
    ['ROBINHOOD_USDT', 'HOOD'],
    ['QQQSTOCK_USDT', 'QQQ'],
    ['AMDLSTOCK_USDT', 'AMDL'],
    ['NOKSTOCK_USDT', 'NOK'],
    ['BRKBSTOCK_USDT', 'BRK-B'],
    ['VXXSTOCK_USDT', 'VXX'],
    ['JEPQSTOCK_USDT', 'JEPQ'],
    ['DLTRSTOCK_USDT', 'DLTR'], ['BURLSTOCK_USDT', 'BURL'], ['DKSSTOCK_USDT', 'DKS'],
    ['KYMRSTOCK_USDT', 'KYMR'], ['ANFSTOCK_USDT', 'ANF'],
    ['QBTSSTOCK_USDT', 'QBTS'],
    ['WOLFSTOCK_USDT', 'WOLF'], ['TENBSTOCK_USDT', 'TENB'], ['ATISTOCK_USDT', 'ATI'],
    ['KRE_USDT', 'KRE'], ['VXUS_USDT', 'VXUS'], ['IVV_USDT', 'IVV'],
  ])('opens the verified stock/ETF for futures %s', (pair, underlying) => {
    expect(mexcUnderlying('futures', pair)).toBe(underlying);
  });

  it.each([
    ['spot', 'BTC/USDT'], ['spot', 'ONDO/USDT'], ['spot', 'TON/USDT'], ['spot', 'STX/USDT'],
    ['spot', 'AAPL/USDT'], ['spot', 'AMDX/USDT'], ['spot', 'QQQX/USDT'],
    ['spot', 'QQQ/USDT'], ['spot', 'TESLA/USDT'], ['spot', 'AAPLX/USDC'], ['spot', 'AAPLX_USDT'],
    ['futures', 'BTC_USDT'], ['futures', 'AAPLX_USDT'], ['futures', 'NVDA_USDT'],
    ['futures', 'TSLASTOCK_USDT'], ['futures', 'FAKESTOCK_USDT'], ['futures', 'TESLA/USDT'],
    ['spot', 'NOK/USDT'], ['spot', 'NOKSTOCK/USDT'], ['spot', 'GLWSTOCK/USDT'],
    ['futures', 'NOK_USDT'], ['futures', 'NOKON_USDT'], ['futures', 'GLW_USDT'],
    ['futures', 'INFQSTOCK_USDT'], ['futures', 'BRKASTOCK_USDT'],
    ['spot', 'VXUS/USDT'], ['spot', 'IVV/USDT'], ['futures', 'WOLF_USDT'], ['futures', 'ATISTOCK/USDT'],
    ['futures', 'ARGXSTOCK_USDT'], ['futures', 'ARGX_USDT'], ['spot', 'ARGXSTOCK/USDT'],
  ] as const)('does not infer a stock from %s %s', (market, pair) => {
    expect(mexcUnderlying(market, pair)).toBeNull();
  });
});
