export const MONTH_RETURN = '近 1 月報酬';
export const MONTH_RETURN_PERIOD = '近 21 個交易日';
export const LT_VOLUME = { TW: 1_000_000, US: 500_000 } as const;
export const latentCriteria = (market: 'TW' | 'US') =>
  `收盤距簡單 MA20 −2%～+1%、MA20 較 5 個交易日前上升、最新已收盤日 K 成交量至少 ${market === 'TW' ? '100 萬' : '50 萬'}股；依同日 RS 百分位由高到低，缺 RS 排在後面。`;
