// Exact MEXC exchange identifiers, not heuristic ticker/suffix matches. The key is
// the listed base of a canonical USDT pair; spot and futures use separate catalogs.
const SPOT_UNDERLYINGS = new Map<string, string>([
  // Official MEXC xStocks guide (linked Spot pairs):
  // https://www.mexc.com/support/article/how-to-trade-tokenized-stocks-on-mexc-440562223213372416
  ['AAPLX', 'AAPL'], ['AMZNX', 'AMZN'], ['COINX', 'COIN'], ['CRCLX', 'CRCL'],
  ['DFDVX', 'DFDV'], ['GOOGLX', 'GOOGL'], ['HOODX', 'HOOD'], ['MCDX', 'MCD'],
  ['METAX', 'META'], ['MSTRX', 'MSTR'], ['NVDAX', 'NVDA'], ['SPYX', 'SPY'], ['TSLAX', 'TSLA'],

  // Official MEXC Ondo spot listing batches:
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-s-tokenized-stock-trading-pairs-on-spot-markets-2025-09-03-17827791529298
  ['AAPLON', 'AAPL'], ['AMZNON', 'AMZN'], ['COINON', 'COIN'], ['CRCLON', 'CRCL'],
  ['GOOGLON', 'GOOGL'], ['HOODON', 'HOOD'], ['MCDON', 'MCD'], ['METAON', 'META'],
  ['NVDAON', 'NVDA'], ['TSLAON', 'TSLA'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-01-15-2026-01-16-17827791532979
  ['AALON', 'AAL'], ['AMATON', 'AMAT'], ['ATTON', 'T'], ['CATON', 'CAT'],
  ['CEGON', 'CEG'], ['CON', 'C'], ['CVNAON', 'CVNA'], ['FON', 'F'],
  ['IRENON', 'IREN'], ['JNJON', 'JNJ'], ['MRKON', 'MRK'], ['OKLOON', 'OKLO'],
  ['PALLON', 'PALL'], ['PSQON', 'PSQ'], ['SGOVON', 'SGOV'], ['SOFION', 'SOFI'],
  ['SOUNON', 'SOUN'], ['TQQQON', 'TQQQ'], ['USFRON', 'USFR'], ['VZON', 'VZ'],
  // Explicit spot market identifiers in MEXC's Ondo listing / Spot DCA expansion:
  // https://www.mexc.com/announcements/article/spot-dca-now-supports-slvon-vzon-and-114-more-assets-17827791534225
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2025-09-12-17827791530047
  ['ABBVON', 'ABBV'], ['ABNBON', 'ABNB'], ['ABTON', 'ABT'], ['ACNON', 'ACN'],
  ['ADBEON', 'ADBE'], ['AGGON', 'AGG'], ['AMDON', 'AMD'], ['ANETON', 'ANET'],
  ['APPON', 'APP'], ['ARMON', 'ARM'], ['ASMLON', 'ASML'], ['AVGOON', 'AVGO'],
  ['BAON', 'BA'], ['BABAON', 'BABA'], ['BACON', 'BAC'], ['BIDUON', 'BIDU'],
  ['BILION', 'BILI'], ['BLKON', 'BLK'], ['BMNRON', 'BMNR'], ['CMGON', 'CMG'],
  ['COSTON', 'COST'], ['CRMON', 'CRM'], ['CRWDON', 'CRWD'], ['CSCOON', 'CSCO'],
  ['CVXON', 'CVX'], ['FIGON', 'FIG'], ['FUTUON', 'FUTU'], ['GEON', 'GE'],
  ['GMEON', 'GME'], ['GSON', 'GS'], ['HIMSON', 'HIMS'], ['IBMON', 'IBM'],
  ['IEMGON', 'IEMG'], ['IJHON', 'IJH'], ['INTCON', 'INTC'], ['INTUON', 'INTU'],
  ['ISRGON', 'ISRG'], ['JDON', 'JD'], ['JPMON', 'JPM'], ['KLACON', 'KLAC'],
  ['KOON', 'KO'], ['LINON', 'LIN'], ['LLYON', 'LLY'], ['LRCXON', 'LRCX'],
  ['MAON', 'MA'], ['MARAON', 'MARA'], ['MELION', 'MELI'], ['MPON', 'MP'],
  ['MRVLON', 'MRVL'], ['MSFTON', 'MSFT'], ['MSTRON', 'MSTR'], ['MUON', 'MU'],
  ['NFLXON', 'NFLX'], ['NKEON', 'NKE'], ['NOWON', 'NOW'], ['NVOON', 'NVO'],
  ['ORCLON', 'ORCL'], ['PANWON', 'PANW'], ['PBRON', 'PBR'], ['PDDON', 'PDD'],
  ['PEPON', 'PEP'], ['PLTRON', 'PLTR'], ['PYPLON', 'PYPL'], ['QCOMON', 'QCOM'],
  ['RDDTON', 'RDDT'], ['RIOTON', 'RIOT'], ['RIVNON', 'RIVN'], ['SBETON', 'SBET'],
  ['SHOPON', 'SHOP'], ['SMCION', 'SMCI'], ['SNOWON', 'SNOW'], ['SPOTON', 'SPOT'],
  ['TIPON', 'TIP'], ['TLTON', 'TLT'], ['TSMON', 'TSM'], ['UBERON', 'UBER'],
  ['UNHON', 'UNH'], ['VON', 'V'], ['VRTON', 'VRT'], ['WMTON', 'WMT'],
  ['XOMON', 'XOM'],
  // https://www.mexc.com/events/star/ondo
  ['RKLBON', 'RKLB'], ['SNDKON', 'SNDK'],
  // https://www.mexc.com/announcements/article/mexc-to-list-new-ondo-tokenized-stock-trading-pairs-on-spot-aug-6-2026-17827791537308
  ['AEHRON', 'AEHR'], ['APLDON', 'APLD'], ['AXTION', 'AXTI'], ['SAPON', 'SAP'], ['USARON', 'USAR'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-jul-23-2026-17827791537016
  ['AGON', 'AG'], ['GFSON', 'GFS'], ['MXLON', 'MXL'], ['NETON', 'NET'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-jul-16-2026-17827791536887
  ['APHON', 'APH'], ['FNON', 'FN'], ['PWRON', 'PWR'], ['STMON', 'STM'], ['TTON', 'TT'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-06-18-17827791536341
  ['AAOION', 'AAOI'], ['AMKRON', 'AMKR'], ['CBRSON', 'CBRS'], ['DELLON', 'DELL'],
  ['GLWON', 'GLW'], ['LITEON', 'LITE'], ['NOKON', 'NOK'], ['PLON', 'PL'], ['UMCON', 'UMC'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-jul-8-2026-17827791536728
  ['ALABON', 'ALAB'], ['BEON', 'BE'], ['CIENON', 'CIEN'], ['CLSON', 'CLS'], ['CRDOON', 'CRDO'],
  ['DRAMON', 'DRAM'], ['FCELON', 'FCEL'], ['INODON', 'INOD'], ['KEYSON', 'KEYS'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-04-02-17827791534593
  ['EWJON', 'EWJ'], ['EWYON', 'EWY'], ['PLUGON', 'PLUG'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-03-20-2026-03-23-17827791534339
  ['IWMON', 'IWM'],
  // Explicit USDT trading links in the official MEXC tokenized ETF directory:
  // https://www.mexc.com/price/category/tokenized-exchange-traded-funds-etfs
  ['BILON', 'BIL'], ['COPXON', 'COPX'], ['GLDON', 'GLD'], ['IAUON', 'IAU'], ['IEFAON', 'IEFA'],
  ['QQQON', 'QQQ'], ['SLVON', 'SLV'], ['SOXLON', 'SOXL'], ['SOXSON', 'SOXS'], ['SOXXON', 'SOXX'],
  ['SPYON', 'SPY'], ['URAON', 'URA'],
]);

const FUTURES_UNDERLYINGS = new Map<string, string>([
  // Contract identifiers are the URLs in MEXC's listing, NOT the marketing labels.
  // https://www.mexc.com/announcements/article/trade-40-stock-futures-with-market-leading-50-leverage-on-mexc-17827791532426
  ['AAPLSTOCK', 'AAPL'], ['ACNSTOCK', 'ACN'], ['ADBESTOCK', 'ADBE'], ['AMDSTOCK', 'AMD'],
  ['AMZNSTOCK', 'AMZN'], ['APPSTOCK', 'APP'], ['ARMSTOCK', 'ARM'], ['ASMLSTOCK', 'ASML'],
  ['AVGOSTOCK', 'AVGO'], ['BABASTOCK', 'BABA'], ['COINBASE', 'COIN'], ['CRCLSTOCK', 'CRCL'],
  ['CSCOSTOCK', 'CSCO'], ['FIGSTOCK', 'FIG'], ['FUTUSTOCK', 'FUTU'], ['GESTOCK', 'GE'],
  ['GOOGLSTOCK', 'GOOGL'], ['INTCSTOCK', 'INTC'], ['JDSTOCK', 'JD'], ['LLYSTOCK', 'LLY'],
  ['MASTOCK', 'MA'], ['MCDSTOCK', 'MCD'], ['METASTOCK', 'META'], ['MRVLSTOCK', 'MRVL'],
  ['MSFTSTOCK', 'MSFT'], ['MSTRSTOCK', 'MSTR'], ['MUSTOCK', 'MU'], ['NFLXSTOCK', 'NFLX'],
  ['NVIDIA', 'NVDA'], ['ORCLSTOCK', 'ORCL'], ['PEPSTOCK', 'PEP'], ['PLTRSTOCK', 'PLTR'],
  ['QCOMSTOCK', 'QCOM'], ['QQQSTOCK', 'QQQ'], ['RDDTSTOCK', 'RDDT'], ['ROBINHOOD', 'HOOD'],
  ['TESLA', 'TSLA'], ['UBERSTOCK', 'UBER'], ['UNHSTOCK', 'UNH'], ['VSTOCK', 'V'],
  // https://www.mexc.com/announcements/article/mexc-stock-futures-now-supports-up-to-100-leverage-17827791533573
  ['AMATSTOCK', 'AMAT'], ['BACSTOCK', 'BAC'], ['BASTOCK', 'BA'], ['COSTSTOCK', 'COST'],
  ['JPMSTOCK', 'JPM'], ['NKESTOCK', 'NKE'], ['NOWSTOCK', 'NOW'], ['WMTSTOCK', 'WMT'], ['XOMSTOCK', 'XOM'],
  // https://www.mexc.com/futures/information/contract_detail/TSMSTOCK_USDT
  ['TSMSTOCK', 'TSM'],
  // https://www.mexc.com/announcements/article/first-in-market-17827791539830
  // https://www.mexc.com/announcements/new-listings?page=258
  ['AMDLSTOCK', 'AMDL'], ['CISTOCK', 'CI'], ['MAGSSTOCK', 'MAGS'], ['MDLNSTOCK', 'MDLN'],
  ['NIOSTOCK', 'NIO'], ['SSPCSTOCK', 'SSPC'],
  // Exact contracts from the MEXC futures listings:
  // https://www.mexc.com/futures/PYPLSTOCK_USDT
  // https://www.mexc.com/futures/IWM_USDT
  // https://www.mexc.com/futures/SPY_USDT
  ['PYPLSTOCK', 'PYPL'], ['IWM', 'IWM'], ['SPY', 'SPY'],
]);

export function mexcUnderlying(market: 'spot' | 'futures', pair: string): string | null {
  const canonical = pair.trim().toUpperCase();
  const match = (market === 'spot' ? /^([A-Z0-9]{1,20})\/USDT$/ : /^([A-Z0-9]{1,20})_USDT$/).exec(canonical);
  if (!match) return null;
  return (market === 'spot' ? SPOT_UNDERLYINGS : FUTURES_UNDERLYINGS).get(match[1]) ?? null;
}
