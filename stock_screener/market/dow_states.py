"""Causal Dow swing and trend states shared by index reports."""

DOW_SWING_PIVOT_BARS = 5
DOW_TREND_PIVOT_BARS = 30
DOW_TREND_NEW_HIGH_BARS = 756


def compute_dow_states(
    highs,
    lows,
    closes,
    pivot_bars,
    new_high_bars=0
):
    """
    道氏狀態機，回傳每一天的狀態：1 為多頭，-1 為空頭。

    波峰（波谷）是前後各 pivot_bars 根 K 棒中的最高（最低）點，
    要等後面 pivot_bars 根走完才算確認，所以不會用到未來資料。

    多轉空：最近一個波谷之後的反彈高點，低於該波谷之前的波峰，
            且收盤跌破該波谷。
    空轉多：最近一個波峰之後的回檔低點，高於該波峰之前的波谷，
            且收盤突破該波峰。
    其餘時間維持原狀態。

    new_high_bars 大於 0 時，空頭期間只要收盤高於
    前 new_high_bars 根的最高價，就直接轉為多頭。
    """
    count = len(closes)
    states = []
    state = 1

    # 交替排列的波峰波谷：[種類, 位置, 價格]
    swings = []

    for today in range(count):
        pivot = today - pivot_bars

        if pivot - pivot_bars >= 0:
            is_peak = (
                highs[pivot]
                > max(highs[pivot - pivot_bars:pivot])
                and highs[pivot]
                >= max(highs[pivot + 1:today + 1])
            )

            if is_peak:
                # 連續兩個波峰時，補上中間的最低點當波谷
                if swings and swings[-1][0] == "H":
                    start = swings[-1][1] + 1

                    if pivot > start:
                        between = min(
                            range(start, pivot),
                            key=lows.__getitem__
                        )

                        swings.append(
                            ["L", between, lows[between]]
                        )

                        swings.append(
                            ["H", pivot, highs[pivot]]
                        )

                else:
                    swings.append(
                        ["H", pivot, highs[pivot]]
                    )

            is_trough = (
                lows[pivot]
                < min(lows[pivot - pivot_bars:pivot])
                and lows[pivot]
                <= min(lows[pivot + 1:today + 1])
            )

            if is_trough:
                # 連續兩個波谷時，補上中間的最高點當波峰
                if swings and swings[-1][0] == "L":
                    start = swings[-1][1] + 1

                    if pivot > start:
                        between = max(
                            range(start, pivot),
                            key=highs.__getitem__
                        )

                        swings.append(
                            ["H", between, highs[between]]
                        )

                        swings.append(
                            ["L", pivot, lows[pivot]]
                        )

                else:
                    swings.append(
                        ["L", pivot, lows[pivot]]
                    )

        if len(swings) >= 2:
            if state == 1:
                # 多轉空：先有較低的高點，再收盤跌破前一個波谷
                position = (
                    len(swings) - 1
                    if swings[-1][0] == "L"
                    else len(swings) - 2
                )

                if position >= 1:
                    trough_index = swings[position][1]
                    trough_price = swings[position][2]
                    prior_peak = swings[position - 1][2]

                    if (
                        closes[today] < trough_price
                        and today > trough_index
                        and max(
                            highs[trough_index + 1:today + 1]
                        ) < prior_peak
                    ):
                        state = -1

            else:
                # 空轉多：先有較高的低點，再收盤突破前一個波峰
                position = (
                    len(swings) - 1
                    if swings[-1][0] == "H"
                    else len(swings) - 2
                )

                if position >= 1:
                    peak_index = swings[position][1]
                    peak_price = swings[position][2]
                    prior_trough = swings[position - 1][2]

                    if (
                        closes[today] > peak_price
                        and today > peak_index
                        and min(
                            lows[peak_index + 1:today + 1]
                        ) > prior_trough
                    ):
                        state = 1

        if (
            new_high_bars
            and state == -1
            and today >= new_high_bars
            and closes[today] > max(
                highs[today - new_high_bars + 1:today]
            )
        ):
            state = 1

        states.append(state)

    return states
