"""
Atlas 選股篩選器指標（F2）：由 data/*.csv 日 K 計算報酬、均線乖離（SMA 與 EMA20）、52 週高點、相對強弱與量比（今日 ÷ 前一交易日），
供 docs/report/latest.json（groups[].items[].metrics）與 docs/report/universe.json 使用。

- RS 百分位（rsRank）＝ rsScore 在同市場名單中的百分位；rsScore 為 3／6／9／12 個月（63／126／189／252 根）
  相對報酬的加權平均（40／20／20／20%），較長期間缺資料時以可用期間重新分配權重（至少要有 63 根）。
  讀到沒有 rsScore 欄的舊 universe.json 時，改用 rs63 分布（同時以 rs63 排名，兩者不混用）。
- 波動收斂：atrPct ＝ Wilder ATR(14) ÷ 收盤 × 100；range20 ＝ 近 20 根（最高價 − 最低價）÷ 最低價 × 100。

- 不 import main；yfinance 只在下載基準指數時才延遲 import。
- 資料不足的欄位一律為 None（JSON null），絕不輸出 NaN / inf。
- 百分比單位為 %，四捨五入到小數 2 位。
"""
import bisect
import math
import os
from collections import Counter
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
from kline_integrity import usable_frame, read_csv as read_kline_csv, tw_adjusted_analysis, TW_OUTLIER_DATES
from screener_config import MAX_DAYS, UPDATE_BARS
from scripts import jsonio, us_decision_cache
from scripts.market_sessions import analysis_prices, market_prices
from scripts import indicator_liquidity as liquidity
from scripts.analytical_cash_series import metric_frame, scaled
from breakout_alert import yahoo_cash

UNIVERSE_VERSION = 1
UNIVERSE_FILE = "universe.json"

UNIVERSE_FIELDS = [
    "symbol",
    "name",
    "close",
    "changePct",
    "volume",
    "r5",
    "r21",
    "r63",
    "ma20",
    "ma50",
    "ma200",
    "ema20",
    "ma20Slope5",
    "trend",
    "hi52",
    "fromHi52",
    "hiBars",
    "rs21",
    "rs63",
    "rsRank",
    "volVsPrev",
    "turnover20",
    "asOf",
    "volumeAvg20",
    # 以下為後加欄位（前端依 fields 名稱對應；舊檔沒有這些欄時為 null）
    "rsScore",
    "atrPct",
    "range20",
    "r126",
    "ytd",
]

MARKET_BENCHMARKS = {
    "TW": "^TWII",
    "US": "SPY"
}

# 行情收集與選股資料名單不限成交股數；LINE tw_all 報告另外篩選最新日 K 至少 100 萬股且 MA20 上彎（依 RS 百分位排序）。
# 保留舊 scope=liquid 的相容格式。
UNIVERSE_LABELS = {
    "TW": "台股上市／上櫃資料名單（收集不限股數；LINE 全市場潛伏清單另需當日成交≥100萬股、MA20上彎）",
    "US": "S&P 500 成分股"
}

# scripts/build_universe_full.py 在指標欄位之後附加的公司資料欄（選填；main.py 的檔案沒有）
UNIVERSE_PROFILE_FIELDS = ["sector", "industry", "marketCap"]
UNIVERSE_QUALITY_FIELD = "dataAnomaly"
# 既有檔案中 scope=full 的市場，asOf 不早於 main.py 同市場 asOf 這麼多天就保留（不被每日掃描名單覆蓋）
FULL_FRESH_DAYS = 5
# Full-Market Universe (Taiwan) is triggered by the daily report, so at report
# time its verified cohort is the previous session. US remains same-session.
PRIOR_SESSION_RS_MARKETS = frozenset({"TW"})

RETURN_PERIODS = (5, 21, 63, 126)
MA_WINDOWS = (20, 50, 200)
EMA_SPAN = 20
SLOPE_BARS = 5
HI52_BARS = 252
VOLUME_AVERAGE_BARS = 20
TURNOVER_BARS = VOLUME_AVERAGE_BARS
ATR_BARS = 14
RANGE_BARS = 20

# RS 綜合分數：各期間（交易日）相對報酬的權重；至少要有第一個期間（63 根）
RS_SCORE_WEIGHTS = ((63, 0.4), (126, 0.2), (189, 0.2), (252, 0.2))
RS_SCORE_FIELD = "rsScore"
# 舊 universe.json 沒有 rsScore 欄時，RS 百分位改用 rs63
RS_LEGACY_FIELD = "rs63"

# 基準指數最後一根 K 比個股最後一根早超過此天數，相對強弱給 None
BENCH_STALE_DAYS = 7
# 全市場建置寫入基準快取的最少根數（scripts/build_universe_full.py）
BENCH_MIN_BARS = 64
# 每日掃描的基準快取（例如 INDEX_HISTORY_CACHE 的 ^TWII，4 年）少於此根數時改為下載：
# RS 綜合分數最長期間 252 根，加上休市與資料日差異的餘裕
BENCH_RS_BARS = max(period for period, _ in RS_SCORE_WEIGHTS) + 10
# 2 年約 500 根，涵蓋 BENCH_RS_BARS
BENCH_DOWNLOAD_PERIOD = "2y"

# universe 內最後一根 K 早於市場 asOf 超過此天數視為過期，不列入
UNIVERSE_STALE_DAYS = 7
# 有 RS 分數（rsScore，舊檔為 rs63）的股票少於此數時不計算 RS 百分位
RS_RANK_MIN_COUNT = 10

PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
# Frame-only lineage: cleaning keeps its historical zero fallback for existing consumers,
# while complete-window volume averages must distinguish missing values from genuine zeros.
UNKNOWN_VOLUME_DATES = "atlas_unknown_volume_dates"


# =========================================================================
# 共用工具
# =========================================================================
def finite_or_none(value):
    if value is None or isinstance(value, bool):
        return None

    try:
        value = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(value):
        return None

    return value


def round_or_none(value, digits=2):
    value = finite_or_none(value)

    if value is None:
        return None

    value = round(value, digits)

    # 避免 JSON 出現 -0.0
    return value + 0.0 if value != 0 else 0.0


def pct_change(current, base):
    current = finite_or_none(current)
    base = finite_or_none(base)

    if current is None or base is None or base <= 0:
        return None

    return (current / base - 1) * 100


def market_of(symbol):
    symbol = str(symbol or "").strip().upper()

    if symbol.endswith(".TW") or symbol.endswith(".TWO"):
        return "TW"

    return "US"


def clean_prices(df):
    """OHLCV 清理：數值化、去掉非有限值或收盤 <= 0 的列、日期去重排序。"""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return pd.DataFrame()

    if not all(column in df.columns for column in PRICE_COLUMNS):
        return pd.DataFrame()

    result = df[PRICE_COLUMNS].apply(pd.to_numeric, errors="coerce")
    result = result.replace([float("inf"), float("-inf")], float("nan"))
    result["_volume_unknown"] = result["Volume"].isna() | (result["Volume"] < 0)
    result = result.dropna(subset=["Open", "High", "Low", "Close"])
    result = result[result["Close"] > 0]
    result["Volume"] = result["Volume"].fillna(0).clip(lower=0)

    index = pd.to_datetime(result.index, errors="coerce")

    if getattr(index, "tz", None) is not None:
        index = index.tz_localize(None)

    result.index = index
    result = result[~result.index.isna()]
    previously_unknown = set(df.attrs.get(UNKNOWN_VOLUME_DATES, ()))
    if previously_unknown:
        result["_volume_unknown"] |= result.index.map(lambda day: day.isoformat() in previously_unknown)
    result = result[~result.index.duplicated(keep="last")].sort_index()
    result = usable_frame(result)
    unknown_dates = tuple(day.isoformat() for day in result.index[result["_volume_unknown"]])
    result = result.drop(columns=["_volume_unknown"])
    result.attrs.update(df.attrs)
    if "Dividends" in df:
        result.attrs[yahoo_cash.ATTR] = yahoo_cash.from_frame(df)
    result.attrs[UNKNOWN_VOLUME_DATES] = unknown_dates
    return result


# 本次執行下載的完整日 K（{CSV 絕對路徑: 清理後的日 K}），只供計算，不寫入 data/ 永久紀錄。
ANALYSIS_HISTORY = {}
HISTORY_BASIS_REPLACED = "atlas_history_basis_replaced"
# 連續這麼多根不一致才算還原基準不同；較短的是單日修正，保留 CSV
BASIS_RUN_BARS = 3
# 價格四捨五入誤差小於此值
BASIS_TOLERANCE = 0.0002
# 兩側一致、中間差距超過此值的區段是來源尺度錯誤的已修正紀錄，不是股利還原
BASIS_REPAIR_RATIO = 0.2


def register_history(path, frame):
    """記住同一次下載、同一還原基準的日 K；空資料清除舊紀錄。"""
    path = os.path.abspath(path)
    history = clean_prices(frame)
    if history.empty:
        ANALYSIS_HISTORY.pop(path, None)
        return
    history.index = history.index.normalize()
    history.attrs["symbol"] = os.path.basename(path).removesuffix(".csv")
    ANALYSIS_HISTORY[path] = history


def _basis_differs(retained, history):
    """重疊收盤價是否有連續區段不一致（從最舊一根開始，或中間一段的股利還原差距）。"""
    gap = (retained / history - 1).abs()
    differs = gap > BASIS_TOLERANCE
    small = differs & (gap < BASIS_REPAIR_RATIO)
    return bool(
        (len(differs) >= BASIS_RUN_BARS and differs.iloc[:BASIS_RUN_BARS].all())
        or (small.astype(int).rolling(BASIS_RUN_BARS).sum() == BASIS_RUN_BARS).any()
    )


def with_history(frame, path, *, split_adjusted=False):
    """
    以本次下載的日 K 補足計算用歷史，永久 CSV 不變。
    比對重疊的收盤價（_basis_differs）：一致時只補 CSV 之前的日期；不一致時整段改用下載資料（最近剛更新的缺日仍取 CSV）。
    split_adjusted：已套用官方分割係數的台股，不一致時保留原本的序列。
    """
    history = ANALYSIS_HISTORY.get(os.path.abspath(path))
    if history is None or frame.empty:
        return frame

    # CSV 最後一根之後的列未通過收盤檢查；隔離日期不得由下載資料帶回
    history = usable_frame(history.loc[:frame.index[-1]])
    shared = frame.index.intersection(history.index)
    if shared.empty:
        return frame

    if yahoo_cash.ATTR in history.attrs:
        frame = frame.copy()
        frame.attrs[yahoo_cash.ATTR] = history.attrs[yahoo_cash.ATTR]
    replaced = _basis_differs(frame.loc[shared, "Close"], history.loc[shared, "Close"])
    if replaced:
        if split_adjusted:
            return frame
        recent = frame.iloc[-UPDATE_BARS:]
        parts = [history, recent.loc[~recent.index.isin(history.index)]]
    else:
        older = history.loc[history.index < frame.index[0]]
        if older.empty:
            return frame
        parts = [older, frame]

    result = pd.concat(parts).sort_index().tail(max(len(frame), MAX_DAYS))
    result.attrs.update(frame.attrs)
    unknown = {day for part in parts for day in part.attrs.get(UNKNOWN_VOLUME_DATES, ())}
    result.attrs[UNKNOWN_VOLUME_DATES] = tuple(
        day.isoformat() for day in result.index if day.isoformat() in unknown
    )
    result.attrs[HISTORY_BASIS_REPLACED] = replaced
    return result


def read_price_csv(path):
    if not os.path.exists(path):
        return pd.DataFrame()

    try:
        raw = clean_prices(read_kline_csv(path, index_col=0, parse_dates=True))
        adjusted = tw_adjusted_analysis(raw, os.path.basename(path).removesuffix(".csv"))
        return with_history(liquidity.preserve_raw_volume(raw, adjusted), path, split_adjusted=adjusted is not raw)
    except Exception as exc:
        print(f"⚠️ {os.path.basename(path)} 讀取失敗：{type(exc).__name__}: {exc}")
        return pd.DataFrame()


def clean_close_series(series):
    if series is None:
        return None

    series = pd.to_numeric(pd.Series(series), errors="coerce")
    series = series.replace([float("inf"), float("-inf")], float("nan")).dropna()
    series = series[series > 0]

    index = pd.to_datetime(series.index, errors="coerce")

    if getattr(index, "tz", None) is not None:
        index = index.tz_localize(None)

    series.index = index
    series = series[~series.index.isna()]
    series = series[~series.index.duplicated(keep="last")].sort_index()

    return series.astype(float) if not series.empty else None


# =========================================================================
# 個股指標
# =========================================================================
def _bench_return(bench_close, start_date, end_date):
    """基準在 [start_date, end_date] 的報酬 %（各取當日或之前最近一根）。"""
    if bench_close is None or len(bench_close) == 0:
        return None

    end_slice = bench_close.loc[:end_date]
    start_slice = bench_close.loc[:start_date]

    if end_slice.empty or start_slice.empty:
        return None

    if (end_date - end_slice.index[-1]).days > BENCH_STALE_DAYS:
        return None

    # 基準在起點之前沒有資料（只有 start 當天之前很久的點）也視為不足
    if (start_date - start_slice.index[-1]).days > BENCH_STALE_DAYS:
        return None

    return pct_change(end_slice.iloc[-1], start_slice.iloc[-1])


def _relative_strength(stock_return, bench_return):
    if stock_return is None or bench_return is None:
        return None

    denominator = 1 + bench_return / 100

    if denominator <= 0:
        return None

    return ((1 + stock_return / 100) / denominator - 1) * 100


def rs_score_from_relatives(relatives):
    """
    relatives：{期間: 相對報酬 % 或 None}。依 RS_SCORE_WEIGHTS 加權平均；
    第一個期間（63 根）缺值時回傳 None，其餘缺值的期間不計，權重依可用期間重新分配。
    """
    first_period = RS_SCORE_WEIGHTS[0][0]

    if finite_or_none(relatives.get(first_period)) is None:
        return None

    total = 0.0
    weight_sum = 0.0

    for period, weight in RS_SCORE_WEIGHTS:
        value = finite_or_none(relatives.get(period))

        if value is None:
            continue

        total += value * weight
        weight_sum += weight

    return total / weight_sum if weight_sum > 0 else None


def ma20_slope5(close):
    """MA20 對 5 根前 MA20 的變化 %（metrics 的 ma20Slope5；LINE tw_all 的「MA20 上彎」也用這個定義）。"""
    close = np.asarray(close, dtype=float)

    if len(close) < 20 + SLOPE_BARS:
        return None

    current = float(close[-20:].mean())
    previous = float(close[-20 - SLOPE_BARS:-SLOPE_BARS].mean())
    return pct_change(current, previous)


def wilder_atr(high, low, close, bars=ATR_BARS):
    """Wilder ATR：前 bars 個真實區間取平均，之後 ATR = (前 ATR × (bars − 1) + TR) ÷ bars；需要 bars + 1 根。"""
    if len(close) < bars + 1:
        return None

    true_ranges = [
        max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1])
        )
        for i in range(1, len(close))
    ]
    atr = sum(true_ranges[:bars]) / bars

    for true_range in true_ranges[bars:]:
        atr = (atr * (bars - 1) + true_range) / bars

    return finite_or_none(atr)


def compute_stock_metrics(df, bench_close=None, bench_symbol="SPY", *, market="US", symbol=None, cash_ledger=None):
    """
    df：OHLCV 日 K（DatetimeIndex）；bench_close：基準收盤 Series 或 None。
    回傳 metrics dict（資料契約見 DESIGN 第 1 節），沒有任何有效 K 線時回傳 None。
    rsRank 由 assign_rs_rank / make_lookup 另外填入。
    """
    df = clean_prices(df)

    if df.empty:
        return None

    bench_actions = getattr(bench_close, "attrs", {}).get(yahoo_cash.ATTR)
    bench_close = clean_close_series(bench_close)

    close = df["Close"].to_numpy(dtype=float)
    analysis, cash_meta = metric_frame(df, symbol, market, cash_ledger)
    decision_close = analysis["Close"].to_numpy(dtype=float)
    high = analysis["High"].to_numpy(dtype=float)
    volume = df["Volume"].to_numpy(dtype=float)
    dates = df.index
    bars = len(close)
    last = close[-1]

    returns = {}
    return_basis = decision_close if market == "US" else close
    for period in RETURN_PERIODS:
        returns[period] = (
            pct_change(last, return_basis[-1 - period])
            if bars > period
            else None
        )

    # Taiwan retains its existing one-month-only return convention.
    if market == "TW" and bars > 21:
        returns[21] = pct_change(last, decision_close[-22])
    sma = {}

    for window in MA_WINDOWS:
        sma[window] = (
            float(decision_close[-window:].mean())
            if bars >= window
            else None
        )

    ma_deviation = {
        str(window): round_or_none(pct_change(last, sma[window]))
        for window in MA_WINDOWS
    }

    # 收盤相對 EMA20 的乖離 %（EMA：span=20, adjust=False，與 SMA 乖離同樣至少需要 20 根）
    ema20 = None

    if bars >= EMA_SPAN:
        ema_last = pd.Series(decision_close).ewm(span=EMA_SPAN, adjust=False).mean().iloc[-1]
        ema20 = pct_change(last, ema_last)

    # MA20 對 5 根前的變化
    slope = ma20_slope5(decision_close)

    # 多頭：收盤 > MA20 > MA50、MA20 上彎，有 MA200 時另需收盤 > MA200（空頭對稱）；MA200 不足 200 根時不看
    trend = None

    if sma[50] is not None and slope is not None:
        above_200 = sma[200] is None or last > sma[200]
        below_200 = sma[200] is None or last < sma[200]

        if last > sma[20] > sma[50] and slope > 0 and above_200:
            trend = "up"
        elif last < sma[20] < sma[50] and slope < 0 and below_200:
            trend = "down"
        else:
            trend = "mixed"

    hi_bars = min(bars, HI52_BARS)
    hi52 = max(float(high[-hi_bars:].max()), float(decision_close[-hi_bars:].max()))
    from_hi52 = pct_change(last, hi52)

    if from_hi52 is not None:
        from_hi52 = min(from_hi52, 0.0)

    # Use matching units for the two legs. Never compare a cash-adjusted
    # stock to a price-only SPY on an incomplete response.
    rs_close = close
    if market == "US" and cash_meta and bench_close is not None and bench_actions:
        first = max(dates[0], bench_close.index[0]).date()
        last_day = min(dates[-1], bench_close.index[-1]).date()
        factors, missing = yahoo_cash.select(bench_actions, first, last_day)
        if not missing and cash_meta["status"] == "已核實現金除息":
            rs_close = decision_close
            bench_close = scaled(bench_close.to_frame("Close"), factors, forward=True)["Close"]
            cash_meta["relativeStrength"] = "cash-vs-cash"
    relative = {}

    for period in sorted({21} | {period for period, _ in RS_SCORE_WEIGHTS}):
        bench_return = None
        stock_return = None

        if bars > period:
            stock_return = pct_change(last, rs_close[-1 - period])
            bench_return = _bench_return(
                bench_close,
                dates[-1 - period],
                dates[-1]
            )

        relative[period] = _relative_strength(stock_return, bench_return)

    rs_score = rs_score_from_relatives(relative)

    # Preserve chart/return chronology. Known flat zero-share Taiwanese rows
    # are explicit no-trade placeholders, not a session of zero volatility.
    unknown_volume_dates = set(df.attrs.get(UNKNOWN_VOLUME_DATES, ()))
    known_volume = df.index.map(lambda d: d.isoformat() not in unknown_volume_dates)
    trades = analysis if market == "US" else df
    if market == "TW":
        flat = df[["Open", "High", "Low", "Close"]].eq(df["Close"], axis="index").all(axis=1)
        trades = df.loc[~(flat & df["Volume"].eq(0) & known_volume)]
    trade_high = trades["High"].to_numpy(dtype=float)
    trade_low = trades["Low"].to_numpy(dtype=float)
    trade_close = trades["Close"].to_numpy(dtype=float)
    trade_volume = trades["Volume"].to_numpy(dtype=float)
    atr = wilder_atr(trade_high, trade_low, trade_close)
    atr_pct = atr / trade_close[-1] * 100 if atr is not None else None

    range20 = None
    if len(trades) >= RANGE_BARS:
        lowest = float(trade_low[-RANGE_BARS:].min())
        highest = float(trade_high[-RANGE_BARS:].max())
        if lowest > 0:
            range20 = (highest - lowest) / lowest * 100

    # Today's volume comparison remains literal: a no-trade date isn't a
    # trade day, so don't relabel the preceding return as today's volume ratio.
    vol_vs_prev = None
    if bars >= 2 and volume[-2] > 0 and volume[-1] > 0:
        vol_vs_prev = volume[-1] / volume[-2]

    # Unknown volume does not become zero or get silently skipped. Only
    # confirmed flat zero-share placeholders are outside the TW trade window.
    complete_volume_window = len(trades) >= VOLUME_AVERAGE_BARS and all(
        day.isoformat() not in unknown_volume_dates
        for day in trades.index[-VOLUME_AVERAGE_BARS:]
    )
    turnover = None
    if complete_volume_window:
        turnover_close = close if market == "US" else trade_close
        turnover = finite_or_none((turnover_close[-TURNOVER_BARS:] * trade_volume[-TURNOVER_BARS:]).mean())
        if turnover is not None:
            turnover = int(round(turnover))
    volume_average = (
        round_or_none(trade_volume[-VOLUME_AVERAGE_BARS:].mean()) if complete_volume_window else None
    )

    prior_year = return_basis[dates.year < dates[-1].year]
    return {
        "bars": int(bars),
        **({"cashDecision": cash_meta} if cash_meta else {}),
        "r126": round_or_none(returns[126]),
        "ytd": round_or_none((last / prior_year[-1] - 1) * 100) if len(prior_year) and prior_year[-1] > 0 else None,
        "r5": round_or_none(returns[5]),
        "r21": round_or_none(returns[21]),
        "r63": round_or_none(returns[63]),
        "ma": ma_deviation,
        "ema20": round_or_none(ema20),
        "ma20Slope5": round_or_none(slope),
        "trend": trend,
        "hi52": round_or_none(hi52),
        "fromHi52": round_or_none(from_hi52),
        "hiBars": int(hi_bars),
        "rs21": round_or_none(relative[21]),
        "rs63": round_or_none(relative[63]),
        "rsScore": round_or_none(rs_score),
        "rsBench": bench_symbol,
        "rsRank": None,
        "volVsPrev": round_or_none(vol_vs_prev),
        "turnover20": turnover,
        "volumeAvg20": volume_average,
        "atrPct": round_or_none(atr_pct),
        "range20": round_or_none(range20),
    }


# =========================================================================
# RS 百分位
# =========================================================================
def rs_rank_from_distribution(value, distribution):
    """value 在已排序的 RS 分數分布（rsScore；舊檔為 rs63）中的百分位（1–99）；分布太小回傳 None。"""
    value = finite_or_none(value)

    if value is None or len(distribution) < RS_RANK_MIN_COUNT:
        return None

    below = bisect.bisect_left(distribution, value)
    equal = bisect.bisect_right(distribution, value) - below
    percentile = (below + 0.5 * equal) / len(distribution) * 100

    return int(min(99, max(1, round(percentile))))


def rs_rank_field(rows):
    """
    排名依據：每一筆有 rs63 的資料都有 rsScore 時用 rsScore（目前的指標），否則整批改用 rs63
    （例如來自沒有 rsScore 欄的舊檔），兩種分數不混在同一個分布裡。
    """
    for row in rows:
        if finite_or_none(row.get(RS_LEGACY_FIELD)) is not None and finite_or_none(row.get(RS_SCORE_FIELD)) is None:
            return RS_LEGACY_FIELD

    return RS_SCORE_FIELD


def assign_rs_rank(rows, field=None):
    """
    rows：含 rsScore（或舊資料的 rs63）的 dict（metrics）。就地填入 rsRank，回傳排序後的分數分布，
    供不在 universe 內的自選股以二分搜尋對照。field 省略時由 rs_rank_field 決定。
    """
    field = field or rs_rank_field(rows)
    distribution = sorted(
        value
        for value in (finite_or_none(row.get(field)) for row in rows)
        if value is not None
    )

    for row in rows:
        row["rsRank"] = rs_rank_from_distribution(row.get(field), distribution)

    return distribution


# =========================================================================
# 基準指數
# =========================================================================
def _extract_close(data, symbol):
    if data is None:
        return None

    if isinstance(data, pd.Series):
        return clean_close_series(data)

    if not isinstance(data, pd.DataFrame) or data.empty:
        return None

    if isinstance(data.columns, pd.MultiIndex):
        for level in range(data.columns.nlevels):
            if "Close" in data.columns.get_level_values(level):
                close = data.xs("Close", level=level, axis=1)

                if isinstance(close, pd.DataFrame):
                    if symbol in close.columns:
                        close = close[symbol]
                    elif close.shape[1] >= 1:
                        close = close.iloc[:, 0]
                    else:
                        return None

                return clean_close_series(close)

        return None

    if "Close" not in data.columns:
        return None

    return clean_close_series(data["Close"])


def attach_benchmark(frame, record):
    # Select the Series after setting the DataFrame attrs (pandas caches columns).
    frame.attrs[yahoo_cash.ATTR] = record
    frame["Close"].attrs[yahoo_cash.ATTR] = record


def download_benchmark(symbol):
    import yfinance as yf

    return yf.download(
        symbol,
        period=BENCH_DOWNLOAD_PERIOD,
        interval="1d",
        progress=False,
        threads=False,
        auto_adjust=False,
        actions=symbol == "SPY",
        group_by="column",
        timeout=30
    )


def load_benchmark(symbol, cache_df=None, downloader=None):
    """
    回傳基準收盤 Series；cache_df（例如 INDEX_HISTORY_CACHE 的 ^TWII）涵蓋 RS 綜合分數最長期間
    （BENCH_RS_BARS 根）時直接使用，否則下載 2 年日 K。失敗回傳 None（相對強弱與 RS 百分位會是 null）。
    """
    cached = _extract_close(cache_df, symbol)

    if cached is not None and len(cached) >= BENCH_RS_BARS:
        return cached

    try:
        downloaded = (downloader or download_benchmark)(symbol)
        close = _extract_close(downloaded, symbol)
        if symbol == "SPY" and close is not None and isinstance(downloaded, pd.DataFrame):
            from market_data import _extract_yfinance_data
            close.attrs[yahoo_cash.ATTR] = yahoo_cash.from_frame(_extract_yfinance_data(downloaded, symbol))
    except Exception as exc:
        print(f"⚠️ 基準 {symbol} 下載失敗：{type(exc).__name__}: {exc}")
        return None

    if close is None:
        print(f"⚠️ 基準 {symbol} 沒有可用資料")
        return None

    return close


# =========================================================================
# 全市場 universe
# =========================================================================
def _bench_parts(bench, market):
    bench = bench or {}
    symbol = bench.get("symbol") or MARKET_BENCHMARKS.get(market, "SPY")
    return symbol, bench.get("close")


def build_stock_record(symbol, df, bench, market, name=""):
    """單一股票的 universe 紀錄；資料不足回傳 None。"""
    df = clean_prices(df)

    if df.empty:
        return None

    bench_symbol, bench_close = _bench_parts(bench, market)
    metrics = compute_stock_metrics(df, bench_close, bench_symbol, market=market, symbol=symbol)

    if metrics is None:
        return None

    close = df["Close"]
    change_pct = pct_change(close.iloc[-1], close.iloc[-2]) if len(close) >= 2 else None

    return {
        "symbol": symbol,
        "name": name or "",
        "close": round_or_none(close.iloc[-1]),
        "changePct": round_or_none(change_pct),
        "volume": int(df["Volume"].iloc[-1]),
        "asOf": df.index[-1].strftime("%Y-%m-%d"),
        "metrics": metrics
    }


def build_universe(tickers, market, data_dir, bench, name_fn=None, *, rank_listed=None, cash_cache_dir=None):
    """
    tickers 的 CSV 全部計算指標；過期（最後一根 K 早於市場眾數日期 7 天以上）與讀不到的略過。
    bench：{"symbol": "^TWII", "close": Series 或 None}。
    回傳 {"market","benchmark","asOf","universe","records","rsDistribution","rsField"}。
    """
    market = str(market).upper()
    bench_symbol, _ = _bench_parts(bench, market)
    records = []
    seen = set()
    frames = {}

    for ticker in tickers or []:
        symbol = str(ticker or "").strip().upper()

        if not symbol or symbol in seen:
            continue

        seen.add(symbol)

        try:
            df = read_price_csv(os.path.join(data_dir, f"{symbol}.csv"))

            if df.empty:
                continue

            if market == "US":
                us_decision_cache.attach(df, symbol, cash_cache_dir)
            frames[symbol] = df
            if df.attrs.get(TW_OUTLIER_DATES):
                print(f"⚠️ {symbol} 價格基準異常（單日跳動超過漲跌幅限制後又回復），不計入指標：{'、'.join(df.attrs[TW_OUTLIER_DATES])}")

        except Exception as exc:
            print(f"⚠️ {symbol} universe 指標失敗：{type(exc).__name__}: {exc}")

    frames, excluded_dates = market_prices(frames)
    for symbol, df in frames.items():
        try:
            name = name_fn(symbol) if name_fn else ""
            record = build_stock_record(symbol, df, bench, market, name)
            if record is not None:
                records.append(record)
        except Exception as exc:
            print(f"⚠️ {symbol} universe 指標失敗：{type(exc).__name__}: {exc}")

    as_of = None

    if records:
        as_of = Counter(record["asOf"] for record in records).most_common(1)[0][0]
        cutoff = pd.Timestamp(as_of) - pd.Timedelta(days=UNIVERSE_STALE_DAYS)
        records = [
            record
            for record in records
            if pd.Timestamp(record["asOf"]) >= cutoff
        ]

    rank_meta = None
    if rank_listed is not None and as_of is not None:
        dates = sorted({record["asOf"] for record in records})
        states = liquidity.membership(frames, market.lower(), dates, excluded_dates)
        rank_meta = liquidity.coverage(states.loc[pd.Timestamp(as_of)], rank_listed, market.lower(), as_of)
        for record in records:
            record["rsLiquid"] = bool(states.at[pd.Timestamp(record["asOf"]), record["symbol"]] == liquidity.QUALIFIED)
    elif market in PRIOR_SESSION_RS_MARKETS and records:
        # The daily list can only borrow the previous full-market cohort for
        # stocks that clear the same prior-sessions volume rule on their own date.
        try:
            dates = sorted({record["asOf"] for record in records})
            states = liquidity.membership(frames, market.lower(), dates, excluded_dates)
            for record in records:
                record["rsLiquid"] = bool(states.at[pd.Timestamp(record["asOf"]), record["symbol"]] == liquidity.QUALIFIED)
        except Exception as exc:
            print(f"⚠️ {market} 日均量判定失敗，RS 百分位不沿用前一交易日：{type(exc).__name__}: {exc}")
            for record in records:
                record.pop("rsLiquid", None)

    # A percentile compares securities observed on the same trading date.
    by_date = {}
    for record in records:
        by_date.setdefault(record["asOf"], []).append(record["metrics"])
    distributions = {day: assign_rs_rank(metrics, RS_SCORE_FIELD) for day, metrics in by_date.items()}
    distribution = distributions.get(as_of, [])

    print(
        f"📊 {market} universe：{len(records)} 檔"
        f"（基準 {bench_symbol}，asOf {as_of}）"
    )

    return {
        "market": market,
        "benchmark": bench_symbol,
        "asOf": as_of,
        "universe": UNIVERSE_LABELS.get(market, market),
        "records": records,
        "rsDistribution": distribution,
        "rsField": RS_SCORE_FIELD,
        **({"rsLiquidity": rank_meta} if rank_meta is not None else {}),
        "nonTradingDates": sorted(excluded_dates),
    }


def apply_liquid_ranks(records):
    """Rerank after all source/anomaly filters, leaving all stored scores intact."""
    groups = {}
    for record in records:
        record["metrics"]["rsRank"] = None
        if record.get("rsLiquid"):
            groups.setdefault(record["asOf"], []).append(record["metrics"])
    for members in groups.values():
        assign_rs_rank(members, RS_SCORE_FIELD)


def make_lookup(universe, data_dir, bench_map):
    """
    回傳 lookup(symbol) → metrics 或 None。
    universe 內的股票直接取用；不在 universe 的自選股即時讀 CSV 計算，
    rsRank 以二分搜尋對照同市場 universe 的 RS 分數分布（rsField：rsScore，改用舊全市場檔時為 rs63）。
    """
    universe = universe or {}
    bench_map = bench_map or {}
    known = {}

    for market_universe in universe.values():
        for record in (market_universe or {}).get("records") or []:
            known[record["symbol"]] = record["metrics"]

    cache = {}

    def lookup(symbol):
        symbol = str(symbol or "").strip().upper()

        if not symbol:
            return None

        if symbol in known:
            return known[symbol]

        if symbol in cache:
            return cache[symbol]

        market = market_of(symbol)
        bench_symbol, bench_close = _bench_parts(bench_map.get(market), market)
        metrics = None

        try:
            df = read_price_csv(os.path.join(data_dir, f"{symbol}.csv"))
            df = analysis_prices(df, (universe.get(market) or {}).get("nonTradingDates", ()))
            metrics = compute_stock_metrics(df, bench_close, bench_symbol, market=market, symbol=symbol)

            if metrics is not None:
                market_universe = universe.get(market) or {}
                cohort = market_universe.get("publishedRsCohort")
                if cohort is not None:
                    day = df.index[-1].date().isoformat()
                    metrics["rsRank"] = _cohort_rank(
                        cohort, symbol, day, metrics.get(RS_SCORE_FIELD),
                        lambda: _qualified_on(df, market, day, market_universe.get("nonTradingDates", ())),
                    )
                else:
                    distribution = market_universe.get("rsDistribution") or []
                    field = market_universe.get("rsField") or RS_SCORE_FIELD
                    metrics["rsRank"] = rs_rank_from_distribution(metrics.get(field), distribution)

        except Exception as exc:
            print(f"⚠️ {symbol} 指標計算失敗：{type(exc).__name__}: {exc}")
            metrics = None

        cache[symbol] = metrics
        return metrics

    return lookup


def record_to_row(record):
    metrics = record["metrics"]
    values = {
        "symbol": record["symbol"],
        "name": record["name"],
        "close": record["close"],
        "changePct": record["changePct"],
        "volume": record["volume"],
        "asOf": record.get("asOf"),
        "ma20": metrics["ma"]["20"],
        "ma50": metrics["ma"]["50"],
        "ma200": metrics["ma"]["200"],
    }

    return [
        values[field] if field in values else metrics.get(field)
        for field in UNIVERSE_FIELDS
    ]


def cash_statuses(universe):
    """Sparse metadata; the stable rows/field order and price indices never change."""
    info = {r["symbol"]: r["metrics"]["cashDecision"] for r in universe.get("records", ())
            if (r.get("metrics") or {}).get("cashDecision")}
    return {"cashDecisions": info} if info else {}


def build_universe_payload(universes, generated_at=None, report_date=None):
    generated_at = generated_at or (
        datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )
    markets = {}

    for market, bench_symbol in MARKET_BENCHMARKS.items():
        market_universe = (universes or {}).get(market) or {}
        markets[market] = {
            "benchmark": market_universe.get("benchmark") or bench_symbol,
            "asOf": market_universe.get("asOf"),
            "universe": UNIVERSE_LABELS[market],
            "scope": "liquid",
            **cash_statuses(market_universe or {}),
            "rows": [
                record_to_row(record)
                for record in market_universe.get("records") or []
            ]
        }

    return {
        "version": UNIVERSE_VERSION,
        "generatedAt": generated_at,
        "reportDate": report_date,
        "fields": list(UNIVERSE_FIELDS),
        "markets": markets
    }


def _clean_json(value):
    if isinstance(value, dict):
        return {key: _clean_json(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [_clean_json(item) for item in value]

    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value

    if isinstance(value, int):
        return value

    if hasattr(value, "item"):
        value = value.item()

    if isinstance(value, float):
        return value if math.isfinite(value) else None

    return value


def write_universe_json(payload, report_dir):
    """原子寫入 <report_dir>/universe.json（嚴格 JSON：NaN / inf 轉為 null）。"""
    os.makedirs(report_dir, exist_ok=True)
    path = os.path.join(report_dir, UNIVERSE_FILE)
    jsonio.write_json_atomic(path, _clean_json(payload), compact=True, create_dirs=False)

    print(
        f"✅ 全市場 universe JSON 已產生：{path}"
        f"（{os.path.getsize(path) / 1024:,.1f} KB）"
    )

    return path


# =========================================================================
# 與全市場（scope=full）檔案共存：main.py 與 scripts/build_universe_full.py 都寫 universe.json
# =========================================================================
def read_universe_json(report_dir):
    """讀既有 <report_dir>/universe.json；不存在或格式不對回傳 None（絕不丟例外）。"""
    path = os.path.join(report_dir, UNIVERSE_FILE)

    document = jsonio.read_json(path, None)
    return document if isinstance(document, dict) else None


def _day(value):
    try:
        return pd.Timestamp(str(value)[:10]).normalize()
    except (TypeError, ValueError):
        return None


def fresh_full_market(document, market, reference_as_of=None, today=None):
    """
    document 中該市場是 scope=full 且夠新時回傳該市場 dict，否則 None。
    夠新：asOf 不早於 reference_as_of（main.py 同市場的資料日）FULL_FRESH_DAYS 天；
    reference_as_of 為 None 時改以 today（預設今天）為準。
    """
    markets = (document or {}).get("markets") if isinstance(document, dict) else None
    entry = (markets or {}).get(market) if isinstance(markets, dict) else None

    if not isinstance(entry, dict) or entry.get("scope") != "full":
        return None

    if not isinstance(entry.get("rows"), list) or not entry["rows"]:
        return None

    as_of = _day(entry.get("asOf"))
    reference = _day(reference_as_of) if reference_as_of else None

    if reference is None:
        reference = _day(today) if today else pd.Timestamp.now().normalize()

    if as_of is None or reference is None:
        return None

    if as_of < reference - pd.Timedelta(days=FULL_FRESH_DAYS):
        return None

    return entry


def fields_of(document):
    fields = document.get("fields") if isinstance(document, dict) else None

    if isinstance(fields, list) and all(isinstance(field, str) for field in fields):
        return list(fields)

    return list(UNIVERSE_FIELDS)


def _remap_rows(rows, source_fields, target_fields):
    """依欄位名稱把 rows 從 source_fields 的順序轉成 target_fields（缺的欄位補 None）。"""
    position = {}

    for index, field in enumerate(source_fields):
        position.setdefault(field, index)

    if list(source_fields) == list(target_fields):
        return [list(row) + [None] * (len(target_fields) - len(row)) for row in rows if isinstance(row, list)]

    result = []

    for row in rows or []:
        if not isinstance(row, list):
            continue

        result.append([
            row[position[field]] if field in position and position[field] < len(row) else None
            for field in target_fields
        ])

    return result


def combine_universe_markets(parts, generated_at=None, report_date=None):
    """
    parts：{market: (market dict, 該 market rows 的 fields)}。組成一份 universe 文件：
    任一市場帶公司資料欄（sector / industry / marketCap）時 fields 為完整欄位，其他市場的列補 None；
    否則 fields 與 main.py 原本相同。
    """
    has_profile = any(
        any(field in UNIVERSE_PROFILE_FIELDS for field in fields)
        for _, fields in parts.values()
    )
    target = list(UNIVERSE_FIELDS)
    if any(UNIVERSE_QUALITY_FIELD in fields for _, fields in parts.values()):
        target.append(UNIVERSE_QUALITY_FIELD)
    if has_profile:
        target.extend(UNIVERSE_PROFILE_FIELDS)
    markets = {}

    for market in MARKET_BENCHMARKS:
        if market not in parts:
            continue

        entry, fields = parts[market]
        entry = dict(entry)
        entry["rows"] = _remap_rows(entry.get("rows") or [], fields, target)
        markets[market] = entry

    return {
        "version": UNIVERSE_VERSION,
        "generatedAt": generated_at or (
            datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ),
        "reportDate": report_date,
        "fields": target,
        "markets": markets
    }


def keep_fresh_full_markets(payload, existing, today=None):
    """
    main.py 寫檔前呼叫：既有檔案中夠新的 scope=full 市場原樣保留，其餘市場用 main.py 的每日掃描名單。
    回傳 (新文件, 保留的市場清單)。
    """
    payload_fields = fields_of(payload)
    parts = {}
    kept = []

    for market, entry in (payload.get("markets") or {}).items():
        full = fresh_full_market(existing, market, entry.get("asOf"), today=today)

        if full is not None:
            parts[market] = (full, fields_of(existing))
            kept.append(market)
        else:
            parts[market] = (entry, payload_fields)

    combined = combine_universe_markets(
        parts,
        generated_at=payload.get("generatedAt"),
        report_date=payload.get("reportDate")
    )

    return combined, kept


def full_rs_field(document, market):
    """
    全市場檔該市場的 RS 百分位依據：欄位有 rsScore 且該市場每一列有 rs63 的都有 rsScore 時用 rsScore，
    否則用 rs63（沒有 rsScore 欄的舊檔，或單獨重建另一個市場後 rsScore 欄為補進的 null 的舊列）；
    兩個欄位都沒有時回傳 None。依市場判斷，兩種分數不混在同一個分布裡。
    """
    fields = fields_of(document)
    entry = ((document or {}).get("markets") or {}).get(market) if isinstance(document, dict) else None
    rows = [row for row in (entry or {}).get("rows") or [] if isinstance(row, list)]

    def column(field):
        return fields.index(field) if field in fields else None

    def value(row, index):
        return finite_or_none(row[index]) if index is not None and len(row) > index else None

    score, legacy = column(RS_SCORE_FIELD), column(RS_LEGACY_FIELD)

    if score is None:
        return RS_LEGACY_FIELD if legacy is not None else None

    if legacy is not None and any(value(row, legacy) is not None and value(row, score) is None for row in rows):
        return RS_LEGACY_FIELD

    return RS_SCORE_FIELD


def _canonical_day(value):
    if not isinstance(value, str):
        return None
    try:
        day = date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except ValueError:
        return None


def _rs_market_entry(document, market):
    markets = document.get("markets") if isinstance(document, dict) else None
    entry = markets.get(market) if isinstance(markets, dict) else None
    return entry if isinstance(entry, dict) else {}


def sufficient_rs_coverage(evaluated, denominator):
    """Same 90% production floor, still counting unknown liquidity in the denominator."""
    return RS_RANK_MIN_COUNT <= evaluated <= denominator and 10 * evaluated >= 9 * denominator


def _prior_session_allowed(market, as_of, session):
    """Taiwan's full-market build always finishes after the daily report starts."""
    return (market in PRIOR_SESSION_RS_MARKETS and as_of < session
            and (session - as_of).days <= FULL_FRESH_DAYS)


def _verified_liquid_rs_cohort(document, market, entry, reference_as_of, today):
    """Use the published rank only for a verified, adequately covered session.

    US stays same-session. Taiwan may use the previous verified session within
    FULL_FRESH_DAYS; callers then rank only locally liquid stocks against it.
    """
    as_of = _canonical_day(entry.get("asOf"))
    session = _canonical_day(reference_as_of) if reference_as_of is not None else as_of
    if (as_of is None or session is None or entry.get("benchmark") != MARKET_BENCHMARKS.get(market)
            or (as_of != session and not _prior_session_allowed(market, as_of, session))):
        return None
    if reference_as_of is None and as_of > (_canonical_day(today) or date.today()):
        return None

    fields = document.get("fields") if isinstance(document, dict) else None
    required = ("symbol", "asOf", "rsRank", RS_SCORE_FIELD)
    if not isinstance(fields, list) or any(fields.count(field) != 1 for field in required):
        return None
    symbol_col, day_col, rank_col, score_col = (fields.index(field) for field in required)
    width = max(symbol_col, day_col, rank_col, score_col)
    scores, ranks, seen = [], {}, set()
    for row in entry["rows"]:
        if not isinstance(row, list) or len(row) <= width:
            return None
        symbol, raw_day, rank, score = (row[i] for i in (symbol_col, day_col, rank_col, score_col))
        row_day = _canonical_day(raw_day)
        if (not isinstance(symbol, str) or not symbol or symbol != symbol.strip().upper()
                or market_of(symbol) != market or symbol in seen or row_day is None):
            return None
        seen.add(symbol)
        if rank is None or row_day < as_of:
            continue
        if row_day > as_of or type(rank) is not int or not 1 <= rank <= 99 or type(score) not in (float, int):
            return None
        try:
            value = finite_or_none(score)
        except OverflowError:
            return None
        if value is None:
            return None
        ranks[symbol] = rank
        scores.append(value)

    meta = entry.get("rsLiquidity")
    counts = entry.get("counts")
    if not isinstance(meta, dict) or "evaluated" not in meta or not isinstance(counts, dict):
        return None
    try:
        denominator = liquidity.validate_coverage(
            meta, counts.get("listed"), market.lower(), as_of.isoformat(), len(scores),
        )
    except (TypeError, ValueError):
        return None
    if not sufficient_rs_coverage(len(scores), denominator):
        return None
    return {"asOf": as_of.isoformat(), "sessionAsOf": session.isoformat(),
            "ranks": ranks, "distribution": sorted(scores)}


def _qualified_on(frame, market, day, closed=()):
    """Same prior-sessions liquidity rule as the full-market cohort, for one local stock."""
    try:
        states = liquidity.membership({"stock": frame}, market.lower(), [day], closed)
        return bool(states.at[pd.Timestamp(day), "stock"] == liquidity.QUALIFIED)
    except Exception as exc:
        print(f"⚠️ {market} 日均量判定失敗：{type(exc).__name__}: {exc}")
        return False


def _cohort_rank(cohort, symbol, as_of, score, eligible):
    """
    Same session: the published rank (members only). Taiwan previous session:
    rank the local score in that cohort's distribution only when this stock is
    liquidity-qualified for its own (local) session; otherwise None.
    """
    if cohort.get("asOf") is None or as_of != cohort.get("sessionAsOf"):
        return None
    if as_of == cohort["asOf"]:
        return cohort["ranks"].get(symbol)
    if not (eligible() if callable(eligible) else eligible is True):
        return None
    return rs_rank_from_distribution(score, cohort["distribution"])


def full_rs_distribution(document, market, reference_as_of=None, today=None):
    """Return verified full-market RS scores, or the legacy distribution if no rule is present."""
    entry = fresh_full_market(document, market, reference_as_of, today=today)
    if entry is None:
        return None
    if "rsLiquidity" in entry:
        cohort = _verified_liquid_rs_cohort(document, market, entry, reference_as_of, today)
        return cohort["distribution"] if cohort is not None else None

    fields = fields_of(document)
    field = full_rs_field(document, market)
    if field is None:
        return None

    column = fields.index(field)
    values = sorted(
        value
        for value in (
            finite_or_none(row[column]) if isinstance(row, list) and len(row) > column else None
            for row in entry["rows"]
        )
        if value is not None
    )
    return values if len(values) >= RS_RANK_MIN_COUNT else None

def adopt_full_rs_distribution(universes, existing, today=None):
    """
    main.py 的每日掃描名單算完後呼叫：該市場若有夠新的全市場檔，RS 百分位改用全市場的 RS 分數分布
    （報告群組與自選股的 RS 百分位與選股頁全市場一致）。全市場檔是沒有 rsScore 欄的舊檔時，
    該市場的分布與個股分數都改用 rs63（universe["rsField"] 記錄依據，make_lookup 沿用）。就地修改，回傳改用的市場清單。
    """
    adopted = []

    for market, universe in (universes or {}).items():
        if not isinstance(universe, dict):
            continue

        as_of = universe.get("asOf")
        entry = _rs_market_entry(existing, market)
        if "rsLiquidity" in entry:
            active = fresh_full_market(existing, market, as_of, today=today)
            cohort = _verified_liquid_rs_cohort(existing, market, active, as_of, today) if active else None
            # Fail closed on a bad or out-of-date modern cohort. A local subset
            # does not prove volume eligibility or market-wide rank membership.
            cohort = cohort or {"asOf": None, "sessionAsOf": None, "ranks": {}, "distribution": []}
            for record in universe.get("records") or []:
                metrics = record.get("metrics")
                if isinstance(metrics, dict):
                    metrics["rsRank"] = _cohort_rank(cohort, record.get("symbol"), record.get("asOf"),
                                                     metrics.get(RS_SCORE_FIELD), record.get("rsLiquid") is True)
            universe["publishedRsCohort"] = cohort
            universe["rsDistribution"] = cohort["distribution"]
            universe["rsField"] = RS_SCORE_FIELD
            if cohort["asOf"] is not None:
                adopted.append(market)
            else:
                print(f"ℹ️ {market} RS 百分位未採用：未核實同日排名或覆蓋門檻")
            continue

        distribution = full_rs_distribution(existing, market, as_of, today=today)
        if distribution is None:
            continue

        field = full_rs_field(existing, market)

        for record in universe.get("records") or []:
            metrics = record.get("metrics") or {}
            metrics["rsRank"] = rs_rank_from_distribution(metrics.get(field), distribution)

        universe["rsDistribution"] = distribution
        universe["rsField"] = field
        adopted.append(market)

    return adopted
