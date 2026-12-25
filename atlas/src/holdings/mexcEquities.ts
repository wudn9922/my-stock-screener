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
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-04-15-17827791534837
  ['ITAON', 'ITA'], ['IWFON', 'IWF'], ['IWNON', 'IWN'], ['WFCON', 'WFC'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-jun-25-2026-17827791536451
  ['CCJON', 'CCJ'], ['KEELON', 'KEEL'], ['RMBSON', 'RMBS'], ['SYMON', 'SYM'],
  ['TTMION', 'TTMI'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-04-08-17827791534700
  ['EEMON', 'EEM'], ['EFAON', 'EFA'], ['ETNON', 'ETN'], ['INDAON', 'INDA'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-03-04-17827791534012
  ['ACHRON', 'ACHR'], ['BBAION', 'BBAI'], ['COPON', 'COP'], ['LMTON', 'LMT'],
  ['ONDSON', 'ONDS'], ['OXYON', 'OXY'], ['RTXON', 'RTX'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-04-24-17827791535058
  ['QBTSON', 'QBTS'], ['UNGON', 'UNG'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-03-20-2026-03-23-17827791534339
  ['COHRON', 'COHR'], ['CPNGON', 'CPNG'], ['CRWVON', 'CRWV'], ['DISON', 'DIS'],
  ['ENPHON', 'ENPH'], ['EQIXON', 'EQIX'], ['GEVON', 'GEV'], ['ITOTON', 'ITOT'],
  ['IVVON', 'IVV'], ['NBISON', 'NBIS'], ['PFEON', 'PFE'], ['PGON', 'PG'],
  ['SPGION', 'SPGI'], ['TMOON', 'TMO'], ['TMUSON', 'TMUS'], ['WDCON', 'WDC'],
  // https://www.mexc.com/announcements/article/mexc-to-launch-ondo-tokenized-stock-trading-pairs-on-spot-markets-2026-03-27-2026-03-30-17827791534481
  ['ADION', 'ADI'], ['ALBON', 'ALB'], ['AMGNON', 'AMGN'], ['ASTSON', 'ASTS'],
  ['AXPON', 'AXP'], ['COFON', 'COF'], ['FCXON', 'FCX'], ['LUNRON', 'LUNR'],
  ['NEMON', 'NEM'], ['NOCON', 'NOC'], ['RDWON', 'RDW'], ['REGNON', 'REGN'],
  ['SBUXON', 'SBUX'], ['SCCOON', 'SCCO'], ['STXON', 'STX'], ['TXNON', 'TXN'],
  ['UNPON', 'UNP'], ['VRTXON', 'VRTX'], ['VSTON', 'VST'], ['WMON', 'WM'],
  // https://www.mexc.com/exchange/SPCXX_USDT and https://www.mexc.com/exchange/SPCXON_USDT
  ['SPCXON', 'SPCX'], ['SPCXX', 'SPCX'],
]);

const FUTURES_UNDERLYINGS = new Map<string, string>([
  // Chart alias only; conversion did not rename the canonical API pair.
  // https://www.mexc.com/futures/ANTHROPIC_USDT
  // https://www.mexc.com/announcements/article/mexc-to-convert-antusdt-pre-ipo-futures-into-standard-futures-17827791539790
  // https://www.anthropic.com/news/ipo-close
  ['ANTHROPIC', 'ANT'],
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
  // AT&T: the base asset of this contract is AT&T Inc. (NYSE:T).
  // https://defillama.com/rwa/perps/contract/mexc:tstock_usdt
  ['TSTOCK', 'T'],
  // Exact contracts from the MEXC futures listings:
  // https://www.mexc.com/futures/PYPLSTOCK_USDT
  // https://www.mexc.com/futures/IWM_USDT
  // https://www.mexc.com/futures/SPY_USDT
  ['PYPLSTOCK', 'PYPL'], ['IWM', 'IWM'], ['SPY', 'SPY'],
  // Trading Pair hyperlinks in the official Stocks listings (not ticker guesses).
  // https://www.mexc.com/announcements/new-listings/stocks-52 and
  // https://www.mexc.com/announcements/article/first-in-market-17827791539220
  ['AASTOCK', 'AA'], ['AJGSTOCK', 'AJG'], ['ALLSTOCK', 'ALL'], ['ALNYSTOCK', 'ALNY'],
  ['AMGNSTOCK', 'AMGN'], ['AON', 'AON'], ['APOSTOCK', 'APO'], ['ARTYSTOCK', 'ARTY'],
  ['AUSTOCK', 'AU'], ['BMYSTOCK', 'BMY'], ['CAVASTOCK', 'CAVA'], ['CCJSTOCK', 'CCJ'],
  ['CDESTOCK', 'CDE'], ['CHTRSTOCK', 'CHTR'], ['CHYMSTOCK', 'CHYM'], ['CLSTOCK', 'CL'],
  ['CLXSTOCK', 'CLX'], ['CMISTOCK', 'CMI'], ['CRWDSTOCK', 'CRWD'], ['CTSHSTOCK', 'CTSH'],
  ['CVNASTOCK', 'CVNA'], ['CVSSTOCK', 'CVS'], ['CVXSTOCK', 'CVX'], ['DASHSTOCK', 'DASH'],
  ['DHISTOCK', 'DHI'], ['DIASTOCK', 'DIA'], ['DLRSTOCK', 'DLR'], ['DOCUSTOCK', 'DOCU'],
  ['ENTGSTOCK', 'ENTG'], ['EOGSTOCK', 'EOG'], ['EQIXSTOCK', 'EQIX'], ['EWZS', 'EWZS'],
  ['EXPESTOCK', 'EXPE'], ['FANGSTOCK', 'FANG'], ['FISVSTOCK', 'FISV'], ['FLNCSTOCK', 'FLNC'],
  ['FNSTOCK', 'FN'], ['FRHCSTOCK', 'FRHC'], ['FSLRSTOCK', 'FSLR'], ['GDX', 'GDX'],
  ['GFSSTOCK', 'GFS'], ['GLD', 'GLD'], ['GPNSTOCK', 'GPN'], ['HCASTOCK', 'HCA'],
  ['HIMSSTOCK', 'HIMS'], ['HLTSTOCK', 'HLT'], ['HPESTOCK', 'HPE'], ['HTZSTOCK', 'HTZ'],
  ['HUMSTOCK', 'HUM'], ['IBIT', 'IBIT'], ['ILMNSTOCK', 'ILMN'], ['INTUSTOCK', 'INTU'],
  ['JBLSTOCK', 'JBL'], ['JMKESTOCK', 'JMKE'], ['JNJSTOCK', 'JNJ'], ['KKRSTOCK', 'KKR'],
  ['KODSTOCK', 'KOD'], ['KORUSTOCK', 'KORU'], ['LHXSTOCK', 'LHX'], ['LSCCSTOCK', 'LSCC'],
  ['MCHPSTOCK', 'MCHP'], ['MELISTOCK', 'MELI'], ['MTSISTOCK', 'MTSI'], ['NEESTOCK', 'NEE'],
  ['NETSTOCK', 'NET'], ['NTRASTOCK', 'NTRA'], ['NVOSTOCK', 'NVO'], ['NXPISTOCK', 'NXPI'],
  ['PANWSTOCK', 'PANW'], ['PAYCSTOCK', 'PAYC'], ['PCVXSTOCK', 'PCVX'], ['PFESTOCK', 'PFE'],
  ['PGRSTOCK', 'PGR'], ['PSTOCK', 'P'], ['RBLXSTOCK', 'RBLX'], ['REGNSTOCK', 'REGN'],
  ['RKTSTOCK', 'RKT'], ['ROSTSTOCK', 'ROST'], ['SCHWSTOCK', 'SCHW'], ['SLSSTOCK', 'SLS'],
  ['SNOWSTOCK', 'SNOW'], ['SPCXSTOCK', 'SPCX'], ['SPGISTOCK', 'SPGI'], ['TJXSTOCK', 'TJX'],
  ['TLNSTOCK', 'TLN'], ['TLT', 'TLT'], ['TMOSTOCK', 'TMO'], ['UALSTOCK', 'UAL'],
  ['USDESTOCK', 'USDE'], ['VICRSTOCK', 'VICR'], ['VIKSTOCK', 'VIK'], ['VKTXSTOCK', 'VKTX'],
  ['VRSKSTOCK', 'VRSK'], ['VRTSTOCK', 'VRT'], ['WATSTOCK', 'WAT'], ['WENSTOCK', 'WEN'],
  ['WPMSTOCK', 'WPM'], ['XLF', 'XLF'], ['XPSTOCK', 'XP'], ['XYZSTOCK', 'XYZ'],
  // Official trading-pair hrefs, not the short labels shown in MEXC's stocks UI.
  // https://www.mexc.com/announcements/article/new-stock-futures-listings-17827791535827
  // Bare BB_USDT is BounceBit; only BBSTOCK_USDT tracks BlackBerry.
  ['BBSTOCK', 'BB'], ['LUNRSTOCK', 'LUNR'],
  // https://www.mexc.com/announcements/article/new-stock-futures-listings-17827791536357
  ['AALSTOCK', 'AAL'], ['KLACSTOCK', 'KLAC'],
  // https://www.mexc.com/announcements/article/new-stock-futures-listings-17827791536542
  ['RTXSTOCK', 'RTX'], ['SMRSTOCK', 'SMR'], ['AEHRSTOCK', 'AEHR'],
  // May 27, 2026: NOK is the US-listed Nokia ADR; INFQ was delisted Nov 13 (do not add).
  // https://www.mexc.com/announcements/article/new-stock-futures-listings-17827791535710
  ['NOKSTOCK', 'NOK'], ['AAOISTOCK', 'AAOI'],
  // https://www.mexc.com/announcements/article/new-stock-futures-listings-17827791535528
  // https://www.mexc.com/futures/BRKBSTOCK_USDT (NYSE Class B, not Class A)
  ['GLWSTOCK', 'GLW'], ['BRKBSTOCK', 'BRK-B'],
  // Nov 24: the later listing supersedes SMTC's Sep 16 delisting. VXX is an ETN, not ^VIX.
  // https://www.mexc.com/announcements/article/first-in-market-17827791539926
  ['TTSTOCK', 'TT'], ['VXXSTOCK', 'VXX'], ['SMTCSTOCK', 'SMTC'],
  // Nov 25: exact futures trading-pair identifiers. The DLTR product page identifies
  // Dollar Tree, despite the incorrect issuer description in the listing article.
  // https://www.mexc.com/announcements/article/first-in-market-17827791539943
  // https://www.mexc.com/futures/DLTRSTOCK_USDT
  ['DLTRSTOCK', 'DLTR'], ['BURLSTOCK', 'BURL'], ['DKSSTOCK', 'DKS'],
  ['KYMRSTOCK', 'KYMR'], ['ANFSTOCK', 'ANF'],
  // Nov 27: JEPQ is the ETF itself, not a cash index.
  // https://www.mexc.com/announcements/article/first-in-market-17827791539989
  ['ORLYSTOCK', 'ORLY'], ['JEPQSTOCK', 'JEPQ'], ['CSXSTOCK', 'CSX'],
  // Dec 1 stock futures.
  // https://www.mexc.com/announcements/article/mexc-to-list-smmtusdt-stock-futures-on-dec-1-17827791540042
  // https://www.mexc.com/announcements/article/mexc-to-list-wulf-and-deck-stock-futures-on-dec-1-17827791540041
  ['SMMTSTOCK', 'SMMT'], ['WULFSTOCK', 'WULF'], ['DECKSTOCK', 'DECK'],
  // Dec 3: the later QBTS listing supersedes its Nov 13 delisting.
  // https://www.mexc.com/announcements/article/first-in-market-17827791540098
  // https://www.mexc.com/announcements/article/first-in-market-17827791540092
  ['MSISTOCK', 'MSI'], ['SOSTOCK', 'SO'],
  // ARGXSTOCK deliberately remains unmapped: both Nasdaq ADSs and Brussels ordinary
  // shares use ARGX; the MEXC listing has not established which market is referenced.
  ['LAESSTOCK', 'LAES'], ['QBTSSTOCK', 'QBTS'],
  // Confirmed ordinary shares: exact MEXC href, company and US listing agree.
  // https://www.mexc.com/announcements/article/first-in-market-17827791540446 (Wolfspeed, NYSE:WOLF)
  // https://www.mexc.com/announcements/article/first-in-market-17827791540466 (Tenable, Nasdaq:TENB)
  // https://www.mexc.com/announcements/article/first-in-market-17827791540341 (ATI Inc., NYSE:ATI)
  ['WOLFSTOCK', 'WOLF'], ['TENBSTOCK', 'TENB'], ['ATISTOCK', 'ATI'],
  // Dec 14–16 ETF trading-table hrefs. These are the exact bare futures IDs,
  // not the same-named spot coins; IVV keeps Atlas's existing S&P 500 view.
  // https://www.mexc.com/announcements/article/first-in-market-17827791540341 (KRE)
  // https://www.mexc.com/announcements/article/mexc-to-list-vxus-stock-futures-on-dec-15-17827791540379
  // https://www.mexc.com/announcements/article/mexc-to-list-ivv-stock-futures-on-dec-16-17827791540392
  ['KRE', 'KRE'], ['VXUS', 'VXUS'], ['IVV', 'IVV'],
  // TWSE/TPEx primary shares named in the MEXC listings (not US ADR substitutes).
  // https://www.mexc.com/announcements/article/first-in-market-17827791538885
  // https://www.mexc.com/announcements/article/first-in-market-17827791538949
  // TWSE company profiles https://www.twse.com.tw/pdf/en/{code}_en.pdf;
  // Taiwan Union Technology (6274) is a TPEx listing, not TWSE.
  ['KINSUSSTOCK', '3189.TW'], ['YAGEOSTOCK', '2327.TW'], ['NANYAPLSTSTOCK', '1303.TW'],
  ['NANYAPCBSTOCK', '8046.TW'], ['ZHENDINGSTOCK', '4958.TW'], ['AVCSTOCK', '3017.TW'],
  ['INNOLUXSTOCK', '3481.TW'], ['GOLDCIRSTOCK', '2368.TW'], ['TUCSTOCK', '6274.TWO'],
  // MEXC tags each as a Taiwan stock, and its price matched that day's close at the USD/TWD rate within 2%
  // (2026-12-25; e.g. TSMC 64.25 × 32.984 = 2,119 against 2,120, so not the US ADR).
  ['TSMCSTOCK', '2330.TW'], ['MEDIATEKSTOCK', '2454.TW'], ['FOXCONNSTOCK', '2317.TW'],
  ['DELTAELECSTOCK', '2308.TW'], ['ASESTOCK', '3711.TW'], ['NANYATECHSTOCK', '2408.TW'],
  ['WINBONDSTOCK', '2344.TW'], ['ALCHIPSTOCK', '3661.TW'], ['GUCSTOCK', '3443.TW'],
  ['BIZLINKSTOCK', '3665.TW'], ['ELITEMATSTOCK', '2383.TW'],
]);

export function mexcUnderlying(market: 'spot' | 'futures', pair: string): string | null {
  const canonical = pair.trim().toUpperCase();
  const match = (market === 'spot' ? /^([A-Z0-9]{1,20})\/USDT$/ : /^([A-Z0-9]{1,20})_USDT$/).exec(canonical);
  if (!match) return null;
  return (market === 'spot' ? SPOT_UNDERLYINGS : FUTURES_UNDERLYINGS).get(match[1]) ?? null;
}
