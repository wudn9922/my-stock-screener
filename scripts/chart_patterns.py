"""K 線型態偵測（規則由使用者逐張審圖定案；只用當日以前的資料）。

日線：box 箱型、vcp VCP、v V轉整理（小箱未成形）、vbox V轉小箱、w W底（含第二底較高的 ABC）。
週線（只用於台股）：flat 一字型。
每個偵測回傳 Hit：level 突破價（V轉整理沒有）、low 型態下緣、note 顯示文字。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import pandas as pd

PARAMS = {
    "version": "patterns-v9",
    "atr_len": 14,
    # 箱型
    "box_tol_atr": 0.1,          # 你的定義：±0.1 ATR
    "box_fractal": 3,            # 轉折點：左右各 3 根
    "box_lookback": 120,
    "box_min_bars": 10,
    "box_min_height_atr": 1.5,
    "box_max_height_pct": 0.30,
    "box_min_gap": 3,            # 同一緣兩次觸碰至少相隔幾根
    "box_min_flips": 3,          # 上下緣觸碰至少交錯 3 次
    "box_max_drift": 0.5,        # 箱內收盤回歸線總漲跌 <= 箱高的 50%
    # VCP
    "vcp_zz_atr": 1.5,           # ZigZag 轉折門檻
    "vcp_zz_pct": 0.03,
    "vcp_lookback": 130,
    "vcp_min_contractions": 3,
    "vcp_low_tol_atr": 0.3,      # 低點「不破」的容差
    "vcp_min_leg_bars": 2,       # v2：只有 1 根的小波動不算波段（3 根會刷掉你標對的 4 張，見文件）
    "vcp_exempt_last": True,     # 最後一個轉折是正在形成的收縮，不併掉
    # V 轉 + 小箱（v2）
    "vb_v_lookback": 25,         # V 底在最近 25 根內
    "vb_down_lookback": 60,
    "vb_min_drop_pct": 0.20,
    "vb_min_down_bars": 10,
    "vb_box_min": 3,             # 範例裡小箱只有 3～4 根
    "vb_box_max": 15,
    "vb_box_height_atr": 2.0,
    "vb_max_up_bars": 12,
    "vb_min_thrust_atr": 2.5,
    "vb_retrace_min": 0.15,
    "vb_retrace_max": 0.50,      # v1 錯的 30 張收復都 >=50%
    # W底 v3 / ABC v2（使用者：W 發生在下跌趨勢尾端；頂的價位差不多、底也差不多；兩個波段大小、時間差不多；要已經快突破。範例：HII 2026-10-20）
    "w_zz_scales": (1.5, 2.0, 3.0),   # 大小不同的 W 都要抓得到，所以用三種尺度找轉折
    "w_zz_pct": 0.03,
    "w_min_height_atr": 2.0,     # 頸線到底至少 2 ATR
    "w_min_width": 5,            # 每個 V 至少 5 根，兩底也至少隔 5 根
    "w_width_ratio": 2.0,        # 兩個 V 的寬度最多差 2 倍
    "w_equal_tol": 0.15,         # 第二底高出 W 高度 15% 以內叫「兩底等高」，以上叫「第二底較高（ABC）」，只是標示，不分型態
    "w_max_l2": 0.60,            # 第二底最多在底→頸線的 60% 位置
    "w_ready": 0.70,             # 現價已經從第二底漲回頸線的 70% 以上（快突破）
    "w_keep": 0.50,              # 到過 70% 之後，只要還在 50% 以上就留在清單
    "w_max_wait": 15,            # 到過 70% 後最多等 15 根
    "w_prior_bars": 120,
    "w_prior_drop": 0.15,        # 前段高點到第一底至少跌 15%
    "w_neck_retrace": 1 / 3,     # v6：頸線最多收復前段跌幅的 1/3（標對的 <=31%，說「太大」的 >=36%）
    "w_neck_below_ma60": 0.02,   # v7：頸線要比當時 60MA 低 2% 以上；貼著均線＝橫盤，不是空頭（ON 2026-12-24）
    "w_ma60_fall": 0.05,         # v8：第一底時 60MA 比 60 根前低 5% 以上才算空頭（聚和 6509 只低 2.9%，標對的都 >=7.5%）
    "w_max_to_neck": 0.10,       # v7：現價離頸線最多 10%（使用者：差 12% 還是太多）
    "w_max_span": 36,            # v6：整個 W 最多 36 根（標對的 24～30，說時間太長的 >=39）
    "w_trend_bars": 80,          # v6：下跌至少 80 根（使用者：4 個月以上才叫趨勢）
    "w_new_low_atr": 0.35,       # v6：第二底不能再創新低，容差 0.35 ATR
    "w_min_down_leg": 3,         # v6：頸線到第二底至少 3 根，一兩天不算波段
    "dow_zz_atr": 3.0,           # v6：道氏結構用 3 ATR 的大波段看頂頂低、底底低
    "trend_gap": -0.03,          # 底部當時 20MA 比 60MA 低 3% 以上才算下跌趨勢（V轉、W、ABC 共用）
    # V轉分兩階段
    "vb_below_ma60_atr": 0.7,    # v9：收盤至少低於 60MA 0.7 ATR；更近＝已反彈到均線，不在低檔（HP、GE）
    "vb_retest": 0.90,           # 反彈後回吐超過 90% = 回測 V 底，不算 V 轉
    "vb_edge_tol": 0.10,         # v6：小箱上下緣各要 2 個以上的高／低點連成水平線，誤差 ±0.1 ATR
    "vb_edge_min": 3,            #   小箱至少 3 根
    "vb_broke_keep": 3,          #   小箱剛被突破 3 天內仍認得出來（標示已突破第幾天）
    "vb_trim_atr": 0.25,         # v3：小箱左邊還在往上拉的K棒剪掉（加權指數：只算右邊 3 根）
    "vb_box_max_slope": 0.30,    # v3：小箱收盤斜率 <= 0.3 ATR/根（要是箱，不是還在漲）
    "vb_max_flat_in_drop": 17,   # v3：下跌途中不能有 >17 根的橫盤（3708：中間已經橫盤穩定）
}


def atr(df: pd.DataFrame, n: int) -> np.ndarray:
    h, l, c = df.High.values, df.Low.values, df.Close.values
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    out = np.full(len(tr), np.nan)
    if len(tr) < n:
        return out
    out[n - 1] = tr[:n].mean()
    for i in range(n, len(tr)):
        out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def fractal_pivots(df: pd.DataFrame, k: int, end: int):
    """左右各 k 根的轉折點；右側需 k 根才確認，所以只回傳 i <= end-k 的點。"""
    h, l = df.High.values, df.Low.values
    highs, lows = [], []
    for i in range(k, end - k + 1):
        win_h = h[i - k:i + k + 1]
        win_l = l[i - k:i + k + 1]
        # 平頂／平底時取視窗內第一根
        if h[i] == win_h.max() and int(np.argmax(win_h)) == k:
            highs.append(i)
        if l[i] == win_l.min() and int(np.argmin(win_l)) == k:
            lows.append(i)
    return highs, lows


def zigzag(df: pd.DataFrame, a: np.ndarray, atr_mult: float, pct: float, end: int):
    """線上 ZigZag：反向走超過門檻才確認上一個極值。回傳 [(idx, price, 'H'/'L', confirm_idx)]，全部 confirm_idx <= end。"""
    h, l = df.High.values, df.Low.values
    piv = []
    start = int(np.argmax(~np.isnan(a)))
    direction = 0  # 1 = 正在找高點, -1 = 正在找低點
    ext_i = start
    hi_i, lo_i = start, start
    for i in range(start + 1, end + 1):
        thr = lambda p, floor=atr_mult * a[i]: max(floor, pct * p)
        if direction == 0:
            if h[i] > h[hi_i]:
                hi_i = i
            if l[i] < l[lo_i]:
                lo_i = i
            if h[hi_i] - l[i] >= thr(h[hi_i]) and hi_i < i:
                piv.append((hi_i, h[hi_i], "H", i)); direction = -1; ext_i = i
                for j in range(hi_i, i + 1):
                    if l[j] <= l[ext_i]:
                        ext_i = j
            elif h[i] - l[lo_i] >= thr(l[lo_i]) and lo_i < i:
                piv.append((lo_i, l[lo_i], "L", i)); direction = 1; ext_i = i
                for j in range(lo_i, i + 1):
                    if h[j] >= h[ext_i]:
                        ext_i = j
            continue
        if direction == 1:
            if h[i] >= h[ext_i]:
                ext_i = i
            elif h[ext_i] - l[i] >= thr(h[ext_i]):
                piv.append((ext_i, h[ext_i], "H", i)); direction = -1
                ext_i = max(range(ext_i, i + 1), key=lambda j: -l[j])
        else:
            if l[i] <= l[ext_i]:
                ext_i = i
            elif h[i] - l[ext_i] >= thr(l[ext_i]):
                piv.append((ext_i, l[ext_i], "L", i)); direction = 1
                ext_i = max(range(ext_i, i + 1), key=lambda j: h[j])
    return piv


def prune_short_legs(piv, min_bars):
    """把一兩根K棒的小波段併掉（v2）。每次拿掉最短那段的兩個端點之一對，保留較極端的高低點。"""
    piv = list(piv)
    while len(piv) >= 3:
        legs = [piv[j + 1][0] - piv[j][0] for j in range(len(piv) - 1)]
        j = int(np.argmin(legs))
        if legs[j] >= min_bars:
            break
        a = piv[j]
        if j + 2 >= len(piv):
            # 最後一段太短：最後那個轉折還不算數
            piv.pop()
            continue
        c = piv[j + 2]  # 與 a 同型
        # 拿掉 (a,b) 或 (b,c)：保留 a、c 中較極端者
        keep_a = (a[1] > c[1]) if a[2] == "H" else (a[1] < c[1])
        if keep_a:
            del piv[j + 1:j + 3]
        else:
            del piv[j:j + 2]
    return piv


@dataclass
class Hit:
    pattern: str
    level: float | None
    low: float
    note: str
    broke: int = 0  # 小箱在幾根之前已被突破（0 = 沒有）


def median_price(values):
    """The midpoint of two quoted highs must not drift one binary ulp over a legal tick."""
    prices = sorted(values)
    mid = len(prices) // 2
    if len(prices) % 2:
        return float(prices[mid])
    return float((Decimal(str(prices[mid - 1])) + Decimal(str(prices[mid]))) / 2)


# ---------------------------------------------------------------- 箱型
def detect_box(df: pd.DataFrame, a: np.ndarray, T: int, P=PARAMS) -> Hit | None:
    k = P["box_fractal"]
    A = a[T]
    if np.isnan(A):
        return None
    tol = P["box_tol_atr"] * A
    lo_bound = max(0, T - P["box_lookback"])
    ph, pl = fractal_pivots(df, k, T)
    ph = [i for i in ph if i >= lo_bound]
    pl = [i for i in pl if i >= lo_bound]
    h, l, c = df.High.values, df.Low.values, df.Close.values

    def clusters(idx, vals):
        out = []
        for i in idx:
            members = [j for j in idx if abs(vals[j] - vals[i]) <= tol]
            # 同一緣觸碰要分開（中間要有回落／反彈）
            members.sort()
            sep = [members[0]]
            for j in members[1:]:
                if j - sep[-1] >= P["box_min_gap"]:
                    sep.append(j)
            if len(sep) >= 2:
                level = median_price(vals[j] for j in sep)
                out.append((level, tuple(sep)))
        return list({o[1]: o for o in out}.values())

    tops = clusters(ph, h)
    bots = clusters(pl, l)
    best = None
    for top, ti in tops:
        for bot, bi in bots:
            if top - bot < P["box_min_height_atr"] * A or (top - bot) / top > P["box_max_height_pct"]:
                continue
            s = min(ti[0], bi[0])
            if T - s + 1 < P["box_min_bars"]:
                continue
            seg_c = c[s:T + 1]
            if seg_c.max() > top + tol or seg_c.min() < bot - tol:
                continue  # 期間收盤跑出箱外 → 箱子已破
            # 期間內不能有比上緣更高的轉折高點／比下緣更低的轉折低點（觸碰點必須是邊）
            if any(h[j] > top + tol for j in ph if j >= s) or any(l[j] < bot - tol for j in pl if j >= s):
                continue
            # 上下緣觸碰要交錯：至少一次「頂 → 底 → 頂」或「底 → 頂 → 底」
            seq = sorted([(j, "T") for j in ti] + [(j, "B") for j in bi])
            flips = sum(1 for x, y in zip(seq, seq[1:], strict=False) if x[1] != y[1])
            if flips < P["box_min_flips"]:
                continue  # 至少「頂→底→頂→底」來回兩趟，排除 V 型或單邊走勢
            xs = np.arange(T - s + 1)
            drift = abs(np.polyfit(xs, c[s:T + 1], 1)[0]) * len(xs)
            if drift > P["box_max_drift"] * (top - bot):
                continue  # 箱內收盤有明顯斜率 → 是趨勢不是箱
            touches = len(ti) + len(bi)
            key = (touches, s)  # 觸碰多者優先；同分取較近期的
            if best is None or key > best[0]:
                best = (key, top, bot, s, ti, bi)
    if best is None:
        return None
    _, top, bot, s, ti, bi = best
    return Hit("box", top, bot, f"整理 {T - s + 1} 天，上緣 {len(ti)} 次、下緣 {len(bi)} 次")


# ---------------------------------------------------------------- VCP
def trend_template_ok(c, i):
    """收盤在 150／200MA 之上、150MA 在 200MA 之上、200MA 上升。"""
    ma150 = c[i - 149:i + 1].mean()
    ma200 = c[i - 199:i + 1].mean()
    return c[i] > ma150 > ma200 > c[i - 219:i - 19].mean()


def detect_vcp(df: pd.DataFrame, a: np.ndarray, T: int, P=PARAMS) -> Hit | None:
    piv = zigzag(df, a, P["vcp_zz_atr"], P["vcp_zz_pct"], T)
    if P["vcp_exempt_last"] and len(piv) >= 2:
        piv = prune_short_legs(piv[:-1], P["vcp_min_leg_bars"]) + [piv[-1]]
        # 併完之後最後兩點若同型，保留較極端者
        if len(piv) >= 2 and piv[-1][2] == piv[-2][2]:
            x, y = piv[-2], piv[-1]
            better = (y[1] >= x[1]) if y[2] == "H" else (y[1] <= x[1])
            piv = piv[:-2] + [y if better else x]
    else:
        piv = prune_short_legs(piv, P["vcp_min_leg_bars"])
    piv = [p for p in piv if p[0] >= T - P["vcp_lookback"]]
    if len(piv) < 2 * P["vcp_min_contractions"]:
        return None
    c, v = df.Close.values, df.Volume.values
    best = None
    # 起點 = 某個高點；之後高點逐次降低、低點不破
    for si, p in enumerate(piv):
        if p[2] != "H":
            continue
        seq = piv[si:]
        # 強制交錯 H L H L ...
        if any(seq[j][2] == seq[j + 1][2] for j in range(len(seq) - 1)):
            continue
        Hs = [x for x in seq if x[2] == "H"]
        Ls = [x for x in seq if x[2] == "L"]
        if len(Ls) < P["vcp_min_contractions"] or len(Hs) < P["vcp_min_contractions"]:
            continue
        if seq[-1][2] != "L":
            continue  # 最後一個確認轉折要是低點（現在正在最後一段收縮的右半邊）
        if any(Hs[j + 1][1] >= Hs[j][1] for j in range(len(Hs) - 1)):
            continue
        tolL = P["vcp_low_tol_atr"] * a[T]
        if any(Ls[j + 1][1] < Ls[j][1] - tolL for j in range(len(Ls) - 1)):
            continue
        depths = [(Hs[j][1] - Ls[j][1]) / Hs[j][1] for j in range(len(Ls))]
        if not depths[-1] < depths[0]:
            continue
        pivot = Hs[-1][1]
        if c[T] > pivot or c[T] < Ls[-1][1]:
            continue  # 已突破或已破底 → 型態不算「正在出現」
        # 量的趨勢線向下
        s0 = Hs[0][0]
        xs = np.arange(s0, T + 1); ys = v[s0:T + 1]
        slope = np.polyfit(xs - s0, ys, 1)[0] if len(xs) > 5 else 0
        if slope >= 0:
            continue
        # 起點太早、200MA 還算不出來：改在最早可算的位置檢查
        tt_pass = T >= 220 and trend_template_ok(c, max(220, s0))
        ma50_s = c[max(0, s0 - 49):s0 + 1].mean()
        if c[s0] < ma50_s:
            continue  # 起點要在上升段的高點，不是空頭途中的反彈
        if not tt_pass:
            continue
        ma150_T = c[max(0, T - 149):T + 1].mean(); ma200_T = c[max(0, T - 199):T + 1].mean()
        if T < 199 or c[T] < ma150_T or c[T] < ma200_T:
            continue  # 現在要站在 150／200MA 之上
        cand = (len(Ls), s0)
        if best is None or cand > best[0]:
            best = (cand, depths, pivot, Ls[-1][1])
    if best is None:
        return None
    _, depths, pivot, low = best
    return Hit("vcp", pivot, low, f"{len(depths)} 次收縮 " + "→".join(f"{d * 100:.0f}%" for d in depths))


# ---------------------------------------------------------------- V 轉 + 小箱（v2）
# 依使用者 2026-12-04 給的範例（加權指數、群創、台達電）：
# 急跌一段 → V 底 → 反彈到跌幅的 15%～50%（不是漲回高檔）→ 最近幾根在反彈位置橫住，還在 60MA 下方
def mini_box(h, l, c, vi, T, A, P):
    """最近幾根裡「兩個頂、兩個底」各自連成水平線（±tol·ATR）的小箱；回傳 (起點, 下緣, 上緣)，取最長的。"""
    tol = P["vb_edge_tol"] * A
    best = None
    for n in range(P["vb_edge_min"], P["vb_box_max"] + 1):
        s = T - n + 1
        if s <= vi + 1:
            break
        hs, ls = np.sort(h[s:T + 1])[::-1], np.sort(l[s:T + 1])
        if hs[0] - hs[1] <= 2 * tol and ls[1] - ls[0] <= 2 * tol:
            top, bot = (hs[0] + hs[1]) / 2, (ls[0] + ls[1]) / 2
            ti = s + np.flatnonzero(h[s:T + 1] >= hs[0] - 2 * tol)
            bi = s + np.flatnonzero(l[s:T + 1] <= ls[0] + 2 * tol)
            if bi[-1] < ti[0] or ti[-1] < bi[0]:
                continue  # 底全在左、頂全在右（或相反）= 還在漲／跌，不是箱
            if max(ti[-1] - ti[0], bi[-1] - bi[0]) < 2:
                continue  # 兩頂兩底擠在相鄰兩根，不算
            if P["vb_box_height_atr"] * A >= top - bot > 0 and c[s:T + 1].max() <= top + tol and c[s:T + 1].min() >= bot - tol:
                best = (s, bot, top)
    return best


def detect_vbox(df: pd.DataFrame, a: np.ndarray, T: int, P=PARAMS) -> Hit | None:
    h, l, c = df.High.values, df.Low.values, df.Close.values
    A = a[T]
    if np.isnan(A) or T < 80:
        return None
    # 1) V 底：最近 vb_v_lookback 根內最低點，且至少要離現在 vb_box_min+1 根（之後要有反彈＋小箱）
    lo_from = T - P["vb_v_lookback"]
    vi = lo_from + int(np.argmin(l[lo_from:T + 1]))
    if T - vi < P["vb_box_min"] + 1:
        return None
    vlow = l[vi]
    # 2) 下跌段
    d_from = max(0, vi - P["vb_down_lookback"])
    di = d_from + int(np.argmax(h[d_from:vi]))
    dhigh, down_bars = h[di], vi - di
    drop = (dhigh - vlow) / dhigh
    if drop < P["vb_min_drop_pct"] or down_bars < P["vb_min_down_bars"]:
        return None
    ma20 = pd.Series(c).rolling(20).mean().values
    ma60 = pd.Series(c).rolling(60).mean().values
    if not (ma20[vi] < ma20[vi - 5] and ma60[vi] < ma60[vi - 10] and ma20[vi] < ma60[vi] and c[vi] < ma20[vi]):
        return None  # 真的下跌趨勢
    if ma20[vi] > ma60[vi] * (1 + P["trend_gap"]):
        return None  # v5：20MA 還貼著 60MA = 區間震盪或大漲後回檔，不是下跌趨勢
    run_hi = np.maximum.accumulate(h[vi:T + 1])
    for j in range(vi + 1, T + 1):
        up = run_hi[j - vi] - vlow
        if up >= 2 * A and l[j] < vlow + (1 - P["vb_retest"]) * up:
            return None  # v5：反彈後又回測 V 底
    # 3) 現在的小箱：從 T 往回延伸，高度 <= vb_box_height_atr·ATR，至少 vb_box_min 根，不能延伸到 V 底
    box_n = None
    for n in range(P["vb_box_min"], P["vb_box_max"] + 1):
        s = T - n + 1
        if s <= vi + 1:
            break
        hi_, lo_ = h[s:T + 1].max(), l[s:T + 1].min()
        # 小箱要窄，而且整個箱都在反彈的上半段（把還在往上拉的K棒排除在箱外）
        if hi_ - lo_ <= P["vb_box_height_atr"] * A and lo_ >= vlow + 0.5 * (hi_ - vlow):
            box_n = n
        else:
            break
    if box_n is None:
        return None
    # v3：小箱要橫（用原本的箱判斷）——高低點不能每根都墊高、收盤斜率不能太陡
    bs0 = T - box_n + 1
    if all(h[i] > h[i - 1] and l[i] > l[i - 1] for i in range(bs0 + 1, T + 1)):
        return None  # 每根都墊高 = V 轉漲勢還沒結束
    if np.polyfit(np.arange(box_n), c[bs0:T + 1], 1)[0] > P["vb_box_max_slope"] * A:
        return None
    # v3：畫圖時剪掉小箱左邊還在往上拉的K棒（加權指數只畫右邊 3 根）
    while box_n > P["vb_box_min"]:
        s = T - box_n + 1
        if l[s] < l[s + 1:T + 1].min() - P["vb_trim_atr"] * A:
            box_n -= 1
        else:
            break
    bs = T - box_n + 1
    btop, bbot = h[bs:T + 1].max(), l[bs:T + 1].min()
    # v3：下跌要一路跌，中途不能已經橫盤穩定很久
    flat = 0
    for i in range(di, vi):
        for n in range(8, 45):
            if i + n > vi:
                break
            if h[i:i + n].max() - l[i:i + n].min() <= 2.5 * a[i + n - 1]:
                flat = max(flat, n)
    if flat > P["vb_max_flat_in_drop"]:
        return None
    # 4) V 型反彈：V 底到小箱起點要快，漲幅夠
    up_bars = bs - vi
    thrust_hi = h[vi:T + 1].max()  # 反彈高度量到小箱頂
    if up_bars > P["vb_max_up_bars"] or (thrust_hi - vlow) < P["vb_min_thrust_atr"] * A:
        return None
    # 5) 位置：反彈收復跌幅 15%～50%，小箱沒回測底部，還在 60MA 下方
    retrace = (c[T] - vlow) / (dhigh - vlow)
    if not (P["vb_retrace_min"] <= retrace <= P["vb_retrace_max"]):
        return None
    if bbot < vlow + 0.5 * (btop - vlow):
        return None
    if not c[T] < ma60[T] - P["vb_below_ma60_atr"] * A:
        return None
    # 小箱可能剛被突破：往前幾根找小箱，之後第一根收盤要站上上緣，而且現在沒有跌回箱內
    formed, broke, tol = False, 0, P["vb_edge_tol"] * A
    for k in range(0, P["vb_broke_keep"] + 1):
        mb = mini_box(h, l, c, vi, T - k, A, P)
        if mb and (k == 0 or (c[T - k + 1] > mb[2] + tol and c[T - k + 1:T + 1].min() >= mb[2])):
            formed, broke = True, k
            bs, bbot, btop = mb
            box_n = T - k - bs + 1
            break
    rebound = f"跌 {drop * 100:.0f}% 後反彈"
    if not formed:
        return Hit("v", None, vlow, rebound + "，小箱未成形")
    return Hit("vbox", btop, bbot, f"{rebound}，小箱 {box_n} 天", broke)


# ---------------------------------------------------------------- W底 v3 / ABC v2
def dow_down(df, a, pk, i1, T, P):
    """從前段高點到第一底，用大波段看：最後的大波段頂比起點低、最後的底是新低，中間至少有一次像樣的反彈。只用已確認的轉折。"""
    piv = [x for x in zigzag(df, a, P["dow_zz_atr"], P["w_zz_pct"], T) if pk <= x[0] <= i1]
    H = [x[1] for x in piv if x[2] == "H"]; L = [x[1] for x in piv if x[2] == "L"]
    if L and piv[-1][0] != i1:
        L.append(df.Low.values[i1])
    start = df.High.values[pk]
    return len(L) >= 2 and len(H) >= 1 and H[-1] < start and L[-1] < min(L[:-1])


def _w_find(df, a, T, P):
    h, l, c = df.High.values, df.Low.values, df.Close.values
    A = a[T]
    if np.isnan(A) or T < 90:
        return None
    ma20 = pd.Series(c).rolling(20).mean().values
    ma60 = pd.Series(c).rolling(60).mean().values
    for scale in sorted(P["w_zz_scales"], reverse=True):   # 先看大的 W
        piv = zigzag(df, a, scale, P["w_zz_pct"], T)
        if len(piv) < 3 or [x[2] for x in piv[-3:]] != ["L", "H", "L"]:
            continue
        i1, L1 = piv[-3][:2]; iN, N = piv[-2][:2]; i2, L2 = piv[-1][:2]
        if i2 - iN < P["w_min_down_leg"] or L2 < L1 - P["w_new_low_atr"] * A:
            continue  # 右邊只跌一兩天，或第二底又創新低
        if i2 - i1 < P["w_min_width"]:
            continue  # 兩底只隔幾根 = 單日尖刺，不是波段
        height = N - min(L1, L2)
        if height < P["w_min_height_atr"] * A or h[iN + 1:T + 1].max() > N:
            continue  # 太小，或已經碰過頸線之上
        # 左臂：下跌途中最後一次在頸線價位的地方（不要求左邊有轉折高點）
        above = np.flatnonzero(h[:i1] >= N)
        if len(above) == 0:
            continue
        x0 = int(above[-1])
        if T - x0 > P["w_max_span"]:
            continue  # 拖太久，不是 W
        # 右臂第一次漲到「快突破」的那天，用來量第二個 V 的寬度；之後在頸線下整理不會讓型態忽有忽無
        hit = np.flatnonzero(c[i2:T + 1] >= L2 + P["w_ready"] * (N - L2))
        if len(hit) == 0:
            continue  # 離頸線還太遠 = 型態還沒形成
        ir = i2 + int(hit[0])
        w1, w2 = iN - x0, ir - iN
        if min(w1, w2) < P["w_min_width"] or max(w1, w2) > P["w_width_ratio"] * min(w1, w2):
            continue  # 兩個 V 時間差太多
        # 前面是下跌趨勢，第一底是這段下跌的最低點
        f = max(0, i1 - P["w_prior_bars"])
        pk = f + int(np.argmax(h[f:i1]))
        drop = h[pk] - L1
        if drop / h[pk] < P["w_prior_drop"] or L1 > l[pk:i1 + 1].min() * 1.0001:
            continue
        if i1 - pk < P["w_trend_bars"] or not dow_down(df, a, pk, i1, T, P):
            continue  # 不是道氏空頭趨勢
        if height > P["w_neck_retrace"] * drop:
            continue  # 頸線太高
        if N > ma60[iN] * (1 - P["w_neck_below_ma60"]):
            continue  # 頸線貼著 60MA = 橫盤
        back = min(60, i1 - 59)   # 資料不足 120 根時用現有長度，門檻按比例縮小
        if back < 10 or ma60[i1] > ma60[i1 - back] * (1 - P["w_ma60_fall"] * back / 60):
            continue  # 60MA 沒有明顯下彎 = 不是空頭
        if N / c[T] - 1 > P["w_max_to_neck"]:
            continue  # 離突破還太遠
        if i1 < 60 or ma20[i1] > ma60[i1] * (1 + P["trend_gap"]) or ma60[i1] >= ma60[i1 - 10]:
            continue
        ready = (c[T] - L2) / (N - L2)
        if not (P["w_keep"] <= ready <= 1.0) or T - ir > P["w_max_wait"]:
            continue  # 又跌回去了，或拖太久
        return dict(N=N, L1=L1, L2=L2, pkh=h[pk], drop=drop, diff=(L2 - L1) / height)
    return None


def detect_w(df: pd.DataFrame, a: np.ndarray, T: int, P=PARAMS) -> Hit | None:
    r = _w_find(df, a, T, P)
    if not r or r["diff"] > P["w_max_l2"]:
        return None
    kind = "第二底較高（ABC）" if r["diff"] > P["w_equal_tol"] else "兩底等高"
    return Hit("w", r["N"], min(r["L1"], r["L2"]), f"{kind}，前段跌 {r['drop'] / r['pkh'] * 100:.0f}%")


DETECTORS = (detect_box, detect_vcp, detect_vbox, detect_w)


def unadjusted_split(c, T):
    """近一年有單日腰斬或翻倍以上 = 分割／合併沒還原，不判斷。"""
    r = c[max(1, T - 250):T + 1] / c[max(0, T - 251):T]
    return len(r) > 0 and (r.min() < 0.45 or r.max() > 2.2)


def scan_frame(df: pd.DataFrame, T: int | None = None, a: np.ndarray | None = None, P=PARAMS) -> dict[str, Hit]:
    """T（預設最後一根）當天成立的日線型態。df 的索引需為 0..n-1。"""
    T = len(df) - 1 if T is None else T
    if T < 90 or unadjusted_split(df.Close.values, T):
        return {}
    a = atr(df, P["atr_len"]) if a is None else a
    hits = (detect(df, a, T, P) for detect in DETECTORS)
    return {hit.pattern: hit for hit in hits if hit}



# ---------------------------------------------------------------- 一字型（台股週線）
FLAT = {
    "version": "flat-v6",
    "min_weeks": 13,             # 至少橫 3 個月
    "amp": 0.20,                 # 振幅 20% 以內
    "max_out": 2,                # 允許一兩週超出
    "pump": 2.0,                 # 過去 52 週內曾漲到 2 倍以上
    "pump_weeks": 52,
    "vol_ratio": 0.25,           # 當時的量至少是現在的 4 倍
    "vol_pct": 0.65,             # 現在的量在歷史上偏低
    "drift": 0.10,               # 整理期間總斜率
    "thickness": 0.16,           # v4：箱高 ÷ 全圖高低差；太厚就不是「一」（茂生農經 1240）
    "half_year": 0.20,           # v6：最近 26 週的收盤起伏 ÷ 全圖高低差；太大就是剛漲跌過一段，還不夠平（岱稜 3303）
    "recent_fall": 0.10,         # v4：最近 13 週還跌超過 10% = 還在緩跌，不是橫盤（愛之味 1217）
    "edge": 0.25,                # v6：一字型＝時間較久的箱型：畫出來的箱子本身要有兩頂兩底交錯，碰到最外側 1/4 才算
    "min_touches": 4,
    "trim": 0.04,                # v6：長箱子最前面跌進來的幾週可以不算
    "entry": 0.20,               # v6：箱子最前面這個比例內的下跌段不畫進箱子（勝品 6556）
    "jump": 0.115,               # 台股漲跌停 10%：隔夜跳動超過就是減資／分割，往前還原
}


def undo_tw_jumps(d: pd.DataFrame, P=FLAT) -> pd.DataFrame:
    d = d.dropna(subset=["Open", "High", "Low", "Close"])
    d = d[(d[["Open", "High", "Low", "Close"]] > 0).all(axis=1)].reset_index(drop=True)
    ratio = d.Open.values[1:] / d.Close.values[:-1]
    factor = np.ones(len(d))
    for i in np.flatnonzero(np.abs(ratio - 1) > P["jump"]):
        if i >= 10:
            factor[:i + 1] *= ratio[i]
    for column in ("Open", "High", "Low", "Close"):
        d[column] = d[column] * factor
    d["Volume"] = d.Volume / factor
    return d


def weekly(d: pd.DataFrame) -> pd.DataFrame:
    week = pd.to_datetime(d.Date).dt.to_period("W-FRI")
    return d.groupby(week).agg(Date=("Date", "last"), Open=("Open", "first"), High=("High", "max"),
                               Low=("Low", "min"), Close=("Close", "last"), Volume=("Volume", "sum")).reset_index(drop=True)


def _flat_box(h, l, c, T, P):
    """往回延伸最長的橫盤：下緣 lo、上緣 lo×1.2，最多 max_out 週跑出去。回傳 (起點, 上緣, 下緣)。"""
    best = None
    for lo in np.unique(l[max(0, T - 150):T + 1]):
        hi = lo * (1 + P["amp"])
        if not lo <= c[T] <= hi:
            continue
        out = n = 0
        for i in range(T, -1, -1):
            if h[i] > hi or l[i] < lo:
                out += 1
                if out > P["max_out"] or not lo * 0.9 <= c[i] <= hi * 1.15:
                    break
            n = T - i + 1
        if n >= P["min_weeks"] and (best is None or n > best[0]):
            best = (n, lo, hi)
    if best is None:
        return None
    n, lo, hi = best
    s = T - n + 1
    while s < T and (h[s] > hi or l[s] < lo):
        s += 1
    if T - s + 1 < P["min_weeks"]:
        return None
    inside = (h[s:T + 1] <= hi) & (l[s:T + 1] >= lo)
    return s, h[s:T + 1][inside].max(), l[s:T + 1][inside].min()


def _edge_touches(h, l, top, bot, edge):
    """依序碰上緣（+1）、下緣（-1）的交錯點 [(第幾週, 哪一邊)]；同一週兩邊都碰到不算。"""
    last, touches = 0, []
    for week, (high, low) in enumerate(zip(h, l, strict=True)):
        side = int(high >= top - edge * (top - bot)) - int(low <= bot + edge * (top - bot))
        if side and side != last:
            last = side
            touches.append((week, side))
    return touches


def _two_sided_box(h, l, c, s, T, top, bot, P):
    """畫出來的箱子本身要像箱型：不斜、兩頂兩底交錯。最前面跌進箱子的那幾週（最多 trim）可以不算。"""
    ceiling, floor = top, bot
    for start in range(s, s + int((T - s + 1) * P["trim"]) + 1):
        n = T - start + 1
        if n < P["min_weeks"]:
            return None
        part = slice(start, T + 1)
        inside = (h[part] <= ceiling) & (l[part] >= floor)
        top, bot = h[part][inside].max(), l[part][inside].min()
        tilt = np.polyfit(np.arange(n), c[part], 1)[0] * n
        touches = _edge_touches(h[part], l[part], top, bot, P["edge"])
        if abs(tilt) > PARAMS["box_max_drift"] * (top - bot) or len(touches) < P["min_touches"]:
            continue
        first_low = touches[1][0]
        if touches[0][1] == 1 and np.median(c[start - 8:start]) > top and first_low <= n * P["entry"] and n - first_low >= P["min_weeks"]:
            start += first_low  # 從上面跌進來的那一段不是箱子的頂，改從第一個底開始畫
            part = slice(start, T + 1)
            inside = (h[part] <= top) & (l[part] >= bot)
            top, bot = h[part][inside].max(), l[part][inside].min()
        return start, top, bot
    return None


def detect_flat(w: pd.DataFrame, T: int, P=FLAT) -> Hit | None:
    """w 是週線；T 是最後一根已完成的週線。"""
    h, l, c, v = w.High.values, w.Low.values, w.Close.values, w.Volume.values
    if T < 103:
        return None  # 至少兩年
    box = _flat_box(h, l, c, T, P)
    if box is None or box[0] < 20:
        return None
    s, top, bot = box
    n = T - s + 1
    # 炒作：任一高點 ÷ 之前 52 週內的低點，取最大的一段
    rise, i, j = 0, 0, 0
    for k in range(1, s):
        i0 = max(0, k - P["pump_weeks"])
        m = i0 + int(np.argmin(l[i0:k]))
        if h[k] / l[m] > rise:
            rise, i, j = h[k] / l[m], m, k
    pump_volume = np.sort(v[i:min(s, j + 5)])[-13:].mean()
    volume = np.median(v[s:T + 1])
    drift = np.polyfit(np.arange(n), c[s:T + 1], 1)[0] * n / c[s:T + 1].mean()
    recent = c[T - 12:T + 1]
    falling = np.polyfit(np.arange(13), recent, 1)[0] * 12 < -P["recent_fall"] * recent.mean()
    thickness = (top - bot) / (h[:T + 1].max() - l[:T + 1].min())
    swing = np.ptp(c[T - 25:T + 1]) / (h[:T + 1].max() - l[:T + 1].min())
    if falling or thickness > P["thickness"] or swing > P["half_year"]:
        return None
    if (rise < P["pump"] or volume > P["vol_ratio"] * pump_volume or abs(drift) > P["drift"]
            or (v[:s] < volume).mean() > P["vol_pct"] or top > h[:s].max() or top / bot - 1 <= 0.01
            or not (v[max(s, T - 3):T + 1] > 0).all()):
        return None
    box = _two_sided_box(h, l, c, s, T, top, bot, P)
    if box is None:
        return None
    s, top, bot = box
    return Hit("flat", top, bot, f"橫盤 {T - s + 1} 週，曾漲 {rise:.1f} 倍")


# 準一字型（台股週線）：使用者 2027-01-01 提供的 173 檔名單的共同點。多半是大跌後才走平一個多月，還不到一字型的 13 週。
PRE_FLAT = {
    "version": "preflat-v1",
    "min_weeks": 156,            # 至少三年，才算得出「近三年低檔」
    "pump": 2.0,                 # 以前大漲過：52 週內漲到 2 倍以上
    "pump_weeks": 52,
    "below_peak": 0.50,          # 現價不到歷史高點的一半
    "low_zone": 0.15,            # 在近三年高低區間最低的 15%
    "flat_weeks": 6,
    "flat": 0.03,                # 最近 6 週收盤起伏 ÷ 全圖高低差
}


def detect_pre_flat(w: pd.DataFrame, T: int, P=PRE_FLAT) -> Hit | None:
    """w 是週線；T 可以是還沒收完的這一週。沒有箱子，所以沒有突破價。"""
    if T + 1 < P["min_weeks"]:
        return None
    h, l, c = (w[name].values[:T + 1] for name in ("High", "Low", "Close"))
    year = pd.Series(l).shift(1).rolling(P["pump_weeks"], min_periods=1).min().values
    rise = np.nanmax(h / year)
    top, bot = h[-P["min_weeks"]:].max(), l[-P["min_weeks"]:].min()
    recent = c[-P["flat_weeks"]:]
    if (rise < P["pump"] or c[-1] > P["below_peak"] * h.max() or c[-1] - bot > P["low_zone"] * (top - bot)
            or np.ptp(recent) > P["flat"] * (h.max() - l.min())):
        return None
    return Hit("preflat", None, l[-P["flat_weeks"]:].min(),
               f"最近 {P['flat_weeks']} 週走平，現價是高點的 {c[-1] / h.max() * 100:.0f}%，曾漲 {rise:.1f} 倍")
