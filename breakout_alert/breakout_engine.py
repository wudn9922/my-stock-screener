from uuid import NAMESPACE_URL, uuid5
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone


# 向上突破需高於均線 1%
BREAKOUT_UP_RATIO = 0.01

# 向下跌破需低於均線 1.5%
BREAKOUT_DOWN_RATIO = 0.015

@dataclass
class BreakoutResult:
    ticker: str
    group_id: str
    ma_period: int
    previous_side: str
    current_side: str
    action: str
    direction: str | None = None
    message: str = ""

    def to_dict(self):
        return asdict(self)


def utc_now_string():
    return (
        datetime.now(timezone.utc)
        .isoformat()
    )


def safe_float(value, default=None):
    try:
        if value is None:
            return default

        result = float(value)

        if not math.isfinite(result):
            return default

        return result

    except (TypeError, ValueError):
        return default


def get_config_ratios(config):
    """
    取得該監控設定的確認門檻。

    股票沿用預設（突破 1%、跌破 1.5%）；
    設定內有有效的 breakout_up_ratio／breakout_down_ratio
    （大盤指數：0.3%／0.5%，由 supabase_store 帶入）時改用設定值。
    """
    up_ratio = safe_float(
        (config or {}).get("breakout_up_ratio")
    )
    down_ratio = safe_float(
        (config or {}).get("breakout_down_ratio")
    )

    if up_ratio is None or not 0 < up_ratio < 1:
        up_ratio = BREAKOUT_UP_RATIO

    if down_ratio is None or not 0 < down_ratio < 1:
        down_ratio = BREAKOUT_DOWN_RATIO

    return up_ratio, down_ratio


def determine_price_side(
    price,
    ma_value,
    up_ratio=BREAKOUT_UP_RATIO,
    down_ratio=BREAKOUT_DOWN_RATIO
):
    """
    使用非對稱確認門檻判斷價格狀態。

    above：
        現價至少高於均線 up_ratio（預設 1%）。

    below：
        現價至少低於均線 down_ratio（預設 1.5%）。

    equal：
        位於兩個確認門檻之間。
        此狀態代表等待確認，後續會保留原本方向。
    """
    price = safe_float(price)
    ma_value = safe_float(ma_value)

    if (
        price is None
        or ma_value is None
        or ma_value <= 0
    ):
        return "unknown"

    breakout_up_price = (
        ma_value
        * (1 + up_ratio)
    )

    breakout_down_price = (
        ma_value
        * (1 - down_ratio)
    )

    if price >= breakout_up_price:
        return "above"

    if price <= breakout_down_price:
        return "below"

    return "equal"

def determine_initial_side(
    price,
    ma_value
):
    """
    第一次建立狀態時不發提醒。

    若價格位於確認區間內，仍依價格目前在
    均線上方或下方建立原始基準，避免初始
    previous_side 被保存為 equal。
    """
    price = safe_float(price)
    ma_value = safe_float(ma_value)

    if (
        price is None
        or ma_value is None
        or ma_value <= 0
    ):
        return "unknown"

    if price >= ma_value:
        return "above"

    return "below"


def determine_breakout_direction(
    previous_side,
    current_side
):
    if (
        previous_side == "below"
        and current_side == "above"
    ):
        return "breakout_up"

    if (
        previous_side == "above"
        and current_side == "below"
    ):
        return "breakout_down"

    return None


def get_persisted_side(
    previous_side,
    current_side
):
    # 價格剛好等於均線時，保留原本方向，
    # 避免 below → equal → above 漏掉突破。
    if (
        current_side == "equal"
        and previous_side in {
            "above",
            "below"
        }
    ):
        return previous_side

    return current_side


def build_state_metadata(
    *,
    config,
    quote,
    analysis,
    decision,
    current_side
):
    metadata = {
        "stock_id": config.get(
            "stock_id"
        ),
        "raw_group_id": config.get(
            "raw_group_id"
        ),
        "group_name": config.get(
            "group_name"
        ),
        "display_name": (
            quote.display_name
            or config.get("display_name")
            or ""
        ),
        "breakout_up_ratio": (
            get_config_ratios(config)[0]
        ),
        "breakout_down_ratio": (
            get_config_ratios(config)[1]
        ),
        "quoted_at": quote.quoted_at,
        "price_source": quote.source,
        "current_side": current_side,
        "session_date": (
            decision.session_date
        ),
        "slot_key": decision.slot_key,
        "interval_minutes": (
            decision.interval_minutes
        )
    }

    if analysis is not None:
        metadata.update(
            {
                "volume_source": (
                    analysis.volume_source
                ),
                "current_session_date": (
                    analysis.current_session_date
                ),
                "previous_session_date": (
                    analysis.previous_session_date
                ),
                "volume_cutoff_minute": (
                    analysis.volume_cutoff_minute
                )
            }
        )

    return metadata


BREAKOUT_DIRECTIONS = frozenset({"breakout_up", "breakout_down"})


def session_delivery_attempts(state, session_date):
    metadata = (state or {}).get("metadata")
    prior = metadata.get("maDelivery") if isinstance(metadata, dict) else None
    if not isinstance(prior, dict) or prior.get("sessionDate") != session_date:
        return set()
    directions = prior.get("attempted")
    if not isinstance(directions, list):
        return set()
    return {key for key in directions if isinstance(key, str) and key in BREAKOUT_DIRECTIONS}


def monitor_event_id(config, period, direction, session_date):
    return str(uuid5(NAMESPACE_URL, ":".join(map(str, (
        "atlas-ma-v1", config.get("line_user_id", ""), config["market"], config["group_id"],
        config["ticker"], period, direction, session_date,
    )))))


class BreakoutEngine:
    def __init__(
        self,
        store,
        notifier
    ):
        self.store = store
        self.notifier = notifier

    def process_config(
        self,
        *,
        config,
        quote,
        analysis,
        decision
    ):
        results = []
        queued_baselines = []
        batch = getattr(type(self.store), "upsert_alert_baselines", None)

        def save_baseline(**state):
            if batch is None:
                self.store.upsert_alert_state(**state)
            else:
                queued_baselines.append(state)

        def flush_baselines():
            if queued_baselines:
                batch(self.store, queued_baselines)
                queued_baselines.clear()

        ticker = config["ticker"]
        group_id = config["group_id"]
        group_name = config["group_name"]
        market = config["market"]
        up_ratio, down_ratio = (
            get_config_ratios(config)
        )

        existing_states = (
            self.store.get_states_for_stock(
                group_id,
                ticker
            )
        )

        state_by_ma = {
            int(state["ma_period"]): state
            for state in existing_states
            if state.get("ma_period") is not None
        }

        for ma_period in config["ma_list"]:
            ma_period = int(ma_period)

            ma_value = safe_float(
                analysis.ma_values.get(
                    str(ma_period)
                )
            )

            if ma_value is None:
                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side="unknown",
                        current_side="unknown",
                        action="skipped",
                        message="均線資料不足"
                    )
                )

                print(
                    f"⚠️ {ticker} MA{ma_period}"
                    "｜均線資料不足"
                )

                continue

            current_side = (
                determine_price_side(
                    quote.price,
                    ma_value,
                    up_ratio,
                    down_ratio
                )
            )

            if current_side == "unknown":
                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side="unknown",
                        current_side="unknown",
                        action="skipped",
                        message="價格或均線無效"
                    )
                )

                continue

            state = state_by_ma.get(
                ma_period
            )

            previous_side = (
                str(
                    state.get(
                        "previous_side"
                    )
                    or "unknown"
                )
                if state
                else "unknown"
            )

            metadata = build_state_metadata(
                config=config,
                quote=quote,
                analysis=analysis,
                decision=decision,
                current_side=current_side
            )

            attempted_directions = session_delivery_attempts(state, decision.session_date)
            metadata["maDelivery"] = {"sessionDate": decision.session_date, "attempted": sorted(attempted_directions)}

            common_state_values = {
                "group_id": group_id,
                "ticker": ticker,
                "ma_period": ma_period,
                "market": market,
                "session_type": (
                    decision.session_type
                ),
                "last_price": quote.price,
                "last_ma_value": ma_value,
                "current_cumulative_volume": (
                    analysis
                    .current_cumulative_volume
                ),
                "previous_cumulative_volume": (
                    analysis
                    .previous_cumulative_volume
                ),
                "volume_ratio": (
                    analysis.volume_ratio
                ),
                "price_source": quote.source,
                "last_checked_at": (
                    utc_now_string()
                ),
                "metadata": metadata
            }

            # 第一次遇到此股票與均線：
            # 只建立基準，不發送提醒。
            if (
                state is None
                or previous_side in {
                    "unknown",
                    "equal"
                }
            ):
                baseline_side = (
                    determine_initial_side(
                        quote.price,
                        ma_value
                    )
                )

                save_baseline(
                    **common_state_values,
                    previous_side=baseline_side
                )

                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side=previous_side,
                        current_side=current_side,
                        action="initialized",
                        message="已建立基準狀態"
                    )
                )

                print(
                    f"🆕 {ticker} MA{ma_period}"
                    f"｜基準={baseline_side}"
                    f"｜現價={quote.price:,.2f}"
                    f"｜均線={ma_value:,.2f}"
                )

                continue

            direction = (
                determine_breakout_direction(
                    previous_side,
                    current_side
                )
            )

            # 沒有發生跨越，只更新檢查資料。
            if direction is None:
                persisted_side = (
                    get_persisted_side(
                        previous_side,
                        current_side
                    )
                )

                save_baseline(
                    **common_state_values,
                    previous_side=persisted_side
                )

                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side=previous_side,
                        current_side=current_side,
                        action="unchanged",
                        message="未發生突破"
                    )
                )

                print(
                    f"ℹ️ {ticker} MA{ma_period}"
                    f"｜{previous_side}"
                    f"→{current_side}"
                    "｜無提醒"
                )

                continue

            # Flush earlier baselines before claiming the delivery receipt.
            flush_baselines()
            if direction in attempted_directions:
                self.store.upsert_alert_state(**common_state_values, previous_side=current_side)
                results.append(BreakoutResult(
                    ticker=ticker, group_id=group_id, ma_period=ma_period, previous_side=previous_side,
                    current_side=current_side, action="suppressed", direction=direction,
                    message="此交易日已嘗試相同方向，不重複發送",
                ))
                continue

            # Reserve the exact owner/group/security/MA/session/direction before
            # contacting any delivery channel. A timeout can hide acceptance, so
            # never undo an attempt within the same session.
            event_id = monitor_event_id(config, ma_period, direction, decision.session_date)
            attempted_directions.add(direction)
            metadata["maDelivery"]["attempted"] = sorted(attempted_directions)
            try:
                self.store.upsert_alert_state(
                    **common_state_values, previous_side=current_side, require_persisted=True,
                )
            except Exception as exc:
                results.append(BreakoutResult(
                    ticker=ticker, group_id=group_id, ma_period=ma_period, previous_side=previous_side,
                    current_side=current_side, action="state_failed", direction=direction,
                    message="監控狀態未保存，未發送提醒",
                ))
                print(f"⚠️ 監控提醒未送出（先記錄狀態失敗：{type(exc).__name__}）")
                continue

            display_name = (
                quote.display_name
                or config.get("display_name")
                or ""
            )

            try:
                configured_ma_values = {}

                for configured_ma in config["ma_list"]:
                    configured_ma = int(
                        configured_ma
                    )

                    configured_ma_values[
                        str(configured_ma)
                    ] = (
                        analysis.ma_values.get(
                            str(configured_ma)
                        )
                    )

                sent = self.notifier.send_breakout(
                    ticker=ticker,
                    display_name=display_name,
                    group_name=group_name,
                    ma_period=ma_period,
                    ma_value=ma_value,
                    ma_values=configured_ma_values,
                    price=quote.price,
                    volume_ratio=(
                        analysis.volume_ratio
                    ),
                    direction=direction,
                    up_ratio=up_ratio,
                    down_ratio=down_ratio,
                    event_id=event_id,
                )

            except Exception as exc:
                # Retain the attempted event even if the client could not read the receipt.
                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side=previous_side,
                        current_side=current_side,
                        action="alert_failed",
                        direction=direction,
                        message=(
                            type(exc).__name__
                        )
                    )
                )

                print(
                    f"❌ {ticker} MA{ma_period}"
                    "｜提醒失敗"
                    f"｜{type(exc).__name__}"
                )

                continue

            if not sent:
                results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=group_id,
                        ma_period=ma_period,
                        previous_side=previous_side,
                        current_side=current_side,
                        action="alert_failed",
                        direction=direction,
                        message="所有已設定的提醒管道皆未送達"
                    )
                )

                continue

            try:
                self.store.upsert_alert_state(
                    **common_state_values, previous_side=current_side,
                    last_alert_at=utc_now_string(), last_alert_direction=direction,
                    last_alert_price=quote.price, last_alert_ma_value=ma_value,
                    last_alert_volume_ratio=analysis.volume_ratio,
                )
            except Exception as exc:
                # The notification already went out. The durable reservation must
                # not be released even if recording the receipt fails.
                print(f"⚠️ 提醒已獲接受但無法保存回執：{type(exc).__name__}")
                results.append(BreakoutResult(
                    ticker=ticker, group_id=group_id, ma_period=ma_period, previous_side=previous_side,
                    current_side=current_side, action="state_failed", direction=direction,
                    message="提醒已獲接受，回執尚未保存；本交易日不重發",
                ))
                continue

            results.append(
                BreakoutResult(
                    ticker=ticker,
                    group_id=group_id,
                    ma_period=ma_period,
                    previous_side=previous_side,
                    current_side=current_side,
                    action="alert_sent",
                    direction=direction,
                    message="至少一個提醒管道已送達"
                )
            )

            print(
                f"🚨 {ticker} MA{ma_period}"
                f"｜{previous_side}"
                f"→{current_side}"
                f"｜{direction}"
            )

        flush_baselines()
        # 正常盤且量比有效時，另外保存最近一次
        # 正常盤快取。盤前及盤後不會執行此區塊，
        # 因此不會把正常盤量比覆蓋成空值。
        if (
            decision.session_type == "regular"
            and analysis.volume_ratio is not None
        ):
            try:
                self.store.update_regular_volume_cache(
                    group_id=group_id,
                    ticker=ticker,
                    current_cumulative_volume=(
                        analysis
                        .current_cumulative_volume
                    ),
                    previous_cumulative_volume=(
                        analysis
                        .previous_cumulative_volume
                    ),
                    volume_ratio=(
                        analysis.volume_ratio
                    ),
                    checked_at=utc_now_string()
                )

                print(
                    f"📊 {ticker}"
                    f"｜正常盤量比快取 "
                    f"{analysis.volume_ratio:.2f}"
                )

            except Exception as exc:
                # 量比快取失敗不影響突破狀態及其他股票。
                print(
                    f"⚠️ {ticker}"
                    "｜正常盤量比快取失敗："
                    f"{type(exc).__name__}: {exc}"
                )

        return results

    def process_all(
        self,
        *,
        monitor_configs,
        quotes,
        analytics,
        due_decisions
    ):
        all_results = []

        for config in monitor_configs:
            ticker = config["ticker"]
            market = config["market"]

            decision = due_decisions.get(
                market
            )

            if decision is None:
                continue

            quote = quotes.get(ticker)
            analysis = analytics.get(ticker)

            if quote is None:
                print(
                    f"⚠️ {ticker}"
                    "｜無最新價，略過突破判斷"
                )

                continue

            if analysis is None:
                print(
                    f"⚠️ {ticker}"
                    "｜無均線分析，略過突破判斷"
                )

                continue

            try:
                config_results = (
                    self.process_config(
                        config=config,
                        quote=quote,
                        analysis=analysis,
                        decision=decision
                    )
                )

                all_results.extend(
                    config_results
                )

            except Exception as exc:
                print(
                    f"❌ {ticker}"
                    f"｜{config['group_id']}"
                    "｜突破處理失敗："
                    f"{type(exc).__name__}: {exc}"
                )

                all_results.append(
                    BreakoutResult(
                        ticker=ticker,
                        group_id=(
                            config["group_id"]
                        ),
                        ma_period=0,
                        previous_side="unknown",
                        current_side="unknown",
                        action="processing_failed",
                        message=(
                            type(exc).__name__
                        )
                    )
                )

        return all_results
