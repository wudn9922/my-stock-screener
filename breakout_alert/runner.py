import sys
from time import monotonic
from datetime import datetime, timezone

import requests

from breakout_alert.breakout_engine import (
    BreakoutEngine,
)
from breakout_alert.discord_notifier import (
    DiscordNotifier,
)
from breakout_alert.market_clock import (
    completed_market_sessions,
    get_market_decisions,
)
from breakout_alert.cash_evidence_reader import PUBLIC_CASH
from breakout_alert.market_data_provider import (
    MarketDataProvider,
)
from breakout_alert.price_provider import (
    PriceProvider,
)
from breakout_alert.supabase_store import (
    SupabaseStore,
)
from breakout_alert.account_permissions import CloudStorageDenied
from breakout_alert.volume_forecast import VolumeForecastReader
from breakout_alert.web_push import with_web_push
from breakout_alert.list_notifications import (
    drawing_allowed_tickers,
    filter_drawing_watchlist,
    filter_ma_configs,
    v2_allowed_tickers,
    v2_ma_configs,
)


def print_market_decision(decision):
    status_text = (
        "執行"
        if decision.should_run
        else "略過"
    )

    print(
        f"🕒 {decision.market}"
        f"｜{decision.session_type}"
        f"｜{status_text}"
        f"｜{decision.reason}"
    )


def count_actions(results):
    counts = {}

    for result in results:
        counts[result.action] = (
            counts.get(
                result.action,
                0
            )
            + 1
        )

    return counts


def load_drawing_watchlist_safely(store):
    """
    載入 Atlas 畫線。

    畫線模組在這裡才 import，任何錯誤（含 import）
    都只會停用本次畫線提醒，不影響均線提醒。
    """
    try:
        from breakout_alert import drawing_alerts

        if not drawing_alerts.DRAWING_ALERTS_ENABLED:
            print("ℹ️ Atlas 畫線提醒已關閉")
            return None

        watchlist = (
            drawing_alerts.load_drawing_watchlist(
                store
            )
        )

        print(
            f"📐 Atlas 畫線提醒："
            f"{len(watchlist.entries)} 檔、"
            f"{watchlist.line_count} 條線"
        )

        return watchlist

    except Exception as exc:
        print(
            "⚠️ Atlas 畫線載入失敗，已略過："
            f"{type(exc).__name__}"
        )

        return None


def prune_drawing_states_safely(
    store,
    watchlist
):
    # 只在畫線讀取成功且至少一列時清理
    if (
        watchlist is None
        or watchlist.row_count <= 0
    ):
        return

    try:
        store.prune_drawing_states(
            watchlist.valid_tickers
        )

    except Exception as exc:
        print(
            "⚠️ 清理畫線狀態列失敗，已略過："
            f"{type(exc).__name__}"
        )


def get_due_drawing_configs(
    watchlist,
    due_decisions
):
    if watchlist is None:
        return []

    try:
        return [
            {
                "ticker": entry.ticker,
                "market": entry.market
            }
            for entry in watchlist.entries
            if entry.market in due_decisions
        ]

    except Exception as exc:
        print(
            "⚠️ Atlas 畫線設定異常，已略過："
            f"{type(exc).__name__}"
        )

        return []


def fetch_due_quotes(
    price_provider,
    due_configs,
    drawing_configs,
    due_decisions
):
    # 畫線股票併入同一批報價；
    # 失敗時退回只取均線監控股票（原本行為）。
    if drawing_configs:
        try:
            return price_provider.get_due_quotes(
                due_configs + drawing_configs,
                due_decisions
            )

        except Exception as exc:
            print(
                "⚠️ 含畫線股票的報價失敗，"
                "改為只取均線監控報價："
                f"{type(exc).__name__}"
            )

            if not due_configs:
                return {}

    return price_provider.get_due_quotes(
        due_configs,
        due_decisions
    )


def connect_cash_reader(component, reader):
    """Production plugins opt in; legacy/injected providers keep their constructor and no I/O."""
    setter = getattr(type(component), "set_cash_evidence", None)
    if setter is None:
        return None
    setter(component, reader)
    return reader


def run_drawing_alerts(
    store,
    notifier,
    watchlist,
    quotes,
    due_decisions,
    cash_reader=None,
    dividend_steps=None
):
    # 獨立於均線提醒：任何例外只記錄，不中斷本次執行
    try:
        from breakout_alert import drawing_alerts

        engine = drawing_alerts.DrawingAlertEngine(
            store=store,
            notifier=notifier,
            dividend_steps=dividend_steps
        )
        connect_cash_reader(engine, cash_reader)

        summary = engine.process(
            watchlist=watchlist,
            quotes=quotes,
            due_decisions=due_decisions
        )

        print("\n===== Atlas 畫線提醒結果 =====")
        print(
            "建立基準："
            f"{summary.get('baseline', 0)}"
        )
        print(
            "等待確認："
            f"{summary.get('pending', 0)}"
        )
        print(
            "提醒成功："
            f"{summary.get('alert_sent', 0)}"
        )
        print(
            "提醒失敗："
            f"{summary.get('alert_failed', 0)}"
        )
        print(
            "本日已提醒略過："
            f"{summary.get('suppressed', 0)}"
        )
        print(
            "超過上限延後："
            f"{summary.get('deferred', 0)}"
        )
        print(
            "資料略過："
            f"{summary.get('skipped', 0)}"
        )

        blocked = (
            summary.get("blocked", 0)
            + summary.get("state_failed", 0)
            + summary.get("processing_failed", 0)
        )

        if blocked:
            print(
                "狀態異常未提醒："
                f"{blocked}"
            )

        print("==============================")
        return summary

    except Exception as exc:
        print(
            "❌ Atlas 畫線提醒處理失敗"
            "（不影響均線提醒）："
            f"{type(exc).__name__}"
        )
        return {"processing_failed": 1}


def run_moving_average_alerts(
    *,
    store,
    notifier,
    market_data_provider,
    due_configs,
    quotes,
    due_decisions
):
    started = monotonic()
    analytics = (
        market_data_provider
        .build_analytics(
            due_configs,
            quotes,
            due_decisions
        )
    )

    analyzed = monotonic()
    unique_tickers = {
        config["ticker"]
        for config in due_configs
    }

    # quotes 可能另含畫線股票，只計算均線監控股票
    quoted_count = sum(
        1
        for ticker in unique_tickers
        if ticker in quotes
    )

    print(
        f"💹 成功取得最新價："
        f"{quoted_count}/"
        f"{len(unique_tickers)} 檔"
    )

    print(
        f"📊 成功建立分析資料："
        f"{len(analytics)}/"
        f"{len(unique_tickers)} 檔 analytics_s={analyzed - started:.3f}"
    )

    engine = BreakoutEngine(
        store=store,
        notifier=notifier,
        volume_reader=VolumeForecastReader(daily_lookup=getattr(market_data_provider, "get_volume_daily_totals", None))
    )

    processing = monotonic()
    results = engine.process_all(
        monitor_configs=due_configs,
        quotes=quotes,
        analytics=analytics,
        due_decisions=due_decisions
    )

    action_counts = count_actions(
        results
    )

    print(f"\n===== 突破監控執行結果 ===== process_s={monotonic() - processing:.3f}")
    print(
        "建立基準："
        f"{action_counts.get('initialized', 0)}"
    )
    print(
        "未發生突破："
        f"{action_counts.get('unchanged', 0)}"
    )
    print(
        "提醒成功："
        f"{action_counts.get('alert_sent', 0)}"
    )
    print(
        "提醒失敗："
        f"{action_counts.get('alert_failed', 0)}"
    )
    print(f"通知未確認：{action_counts.get('alert_unconfirmed', 0)}")
    print(
        "資料略過："
        f"{action_counts.get('skipped', 0)}"
    )
    print(
        "處理失敗："
        f"{action_counts.get('processing_failed', 0)}"
    )
    print("============================")

    failed_count = (
        action_counts.get(
            "alert_failed",
            0
        )
        + action_counts.get(
            "processing_failed",
            0
        )
    )

    if failed_count > 0:
        print(
            "⚠️ 部分股票處理失敗，"
            "其餘股票已繼續完成"
        )
    return action_counts


def delivery_result(*summaries):
    keys = ("alert_sent", "alert_failed", "processing_failed", "state_failed", "blocked", "alert_unconfirmed")
    totals = {key: sum((outcome or {}).get(key, 0) for outcome in summaries) for key in keys}
    totals["partial"] = any(totals[key] for key in keys if key != "alert_sent")
    return totals


def main():
    now = datetime.now(timezone.utc)
    decisions = get_market_decisions(now)

    print("===== 市場時段判斷 =====")

    for decision in decisions.values():
        print_market_decision(decision)

    print("========================")

    due_decisions = {
        market: decision
        for market, decision
        in decisions.items()
        if decision.should_run
    }

    if not due_decisions:
        print(
            "ℹ️ 目前沒有市場需要執行，"
            "程式正常結束"
        )
        return

    store = SupabaseStore()
    price_provider = PriceProvider()
    market_data_provider = MarketDataProvider()
    cash_reader = connect_cash_reader(market_data_provider, PUBLIC_CASH)
    # 手機通知（Web Push）與 Discord 並行；未設定時即為原本的 DiscordNotifier
    notifier = with_web_push(DiscordNotifier(), getattr(store, "user_id", None))

    try:
        try:
            # 清單通知設定每次執行只讀一次；暫時讀不到時本次不發任何清單提醒。
            # CloudStorageUnavailable 不在此攔截：權限讀不到是故障，/run 必須回 5xx。
            notification_settings = store.get_list_notification_settings()
            store.rule_session_dates = completed_market_sessions(now, include_rule_history=True)
            monitor_configs = store.get_monitor_configs(
                notification_settings=notification_settings
            )
        except CloudStorageDenied:
            print("ℹ️ 此帳號未啟用雲端儲存，略過私人監控與狀態寫入。")
            return

        stocks = getattr(store, "user_stocks", ())
        lists = getattr(store, "watchlist_rows", ())
        unified = getattr(store, "unified_notification_lists", None)
        if unified is not None and getattr(store, "watchlist_rows_complete", False):
            allowed = v2_allowed_tickers(
                unified, stocks, lists,
                store.rule_session_dates, owner=store.user_id,
            )
            alert_configs = v2_ma_configs(
                allowed["ma"], stocks, store.user_id, monitor_configs, notification_settings,
            )
            drawing_allowed = allowed["drawing"]
            # Rollback must retain the full V1 state; a V2 opt-out or missing daily
            # rule result is not evidence that a symbol's baseline is orphaned.
        else:
            # Preserve the existing V1 scope for orphan cleanup and alerts. Without
            # the settings, lists they enable are missing here and look like orphans.
            try:
                if not notification_settings.unavailable:
                    store.prune_orphan_states(monitor_configs)
            except Exception as exc:
                print(
                    "⚠️ 清理孤兒狀態列失敗，已略過："
                    f"{type(exc).__name__}"
                )
            alert_configs = filter_ma_configs(monitor_configs, notification_settings)
            drawing_allowed = drawing_allowed_tickers(notification_settings, stocks, lists, store.rule_session_dates)

        due_configs = [
            config
            for config in alert_configs
            if config["market"]
            in due_decisions
        ]

        print(
            "✅ 正式突破監控設定載入完成"
        )

        print(
            f"📈 本次監控設定數："
            f"{len(due_configs)}"
        )

        drawing_watchlist = (
            load_drawing_watchlist_safely(
                store
            )
        )

        prune_drawing_states_safely(
            store,
            drawing_watchlist
        )

        drawing_watchlist = filter_drawing_watchlist(
            drawing_watchlist,
            drawing_allowed
        )

        if not notification_settings.all_lists:
            print(
                "🔔 清單通知：自訂（"
                f"均線 {len(due_configs)} 筆、畫線 "
                f"{len(drawing_watchlist.entries) if drawing_watchlist else 0} 檔）"
            )

        drawing_configs = (
            get_due_drawing_configs(
                drawing_watchlist,
                due_decisions
            )
        )

        if not due_configs and not drawing_configs:
            print(
                "ℹ️ 目前到執行時間的市場，"
                "沒有設定監控股票"
            )
            return {"partial": True} if notification_settings.unavailable else None

        quotes = fetch_due_quotes(
            price_provider,
            due_configs,
            drawing_configs,
            due_decisions
        )

        ma_outcome, drawing_outcome = {}, {}
        try:
            if due_configs:
                ma_outcome = run_moving_average_alerts(
                    store=store,
                    notifier=notifier,
                    market_data_provider=(
                        market_data_provider
                    ),
                    due_configs=due_configs,
                    quotes=quotes,
                    due_decisions=due_decisions
                )
            else:
                print(
                    "ℹ️ 沒有到執行時間的均線監控設定，"
                    "只檢查 Atlas 畫線"
                )

        finally:
            # 均線流程的例外照常往外拋（原本行為），
            # 但畫線提醒仍會先執行。
            if drawing_configs:
                drawing_outcome = run_drawing_alerts(
                    store,
                    notifier,
                    drawing_watchlist,
                    quotes,
                    due_decisions,
                    cash_reader=cash_reader,
                    dividend_steps=getattr(market_data_provider, "get_dividend_steps", None)
                )

        result = delivery_result(ma_outcome, drawing_outcome)
        if notification_settings.unavailable:
            result["partial"] = True
        return result

    finally:
        notifier.close()
        price_provider.close()
        store.close()


if __name__ == "__main__":
    try:
        main()

    except requests.Timeout:
        print("❌ 外部服務連線逾時")
        sys.exit(1)

    except requests.RequestException as exc:
        print(
            "❌ 網路請求失敗："
            f"{type(exc).__name__}"
        )
        sys.exit(1)

    except RuntimeError as exc:
        print(f"❌ 監控執行失敗：{type(exc).__name__}")
        sys.exit(1)

    except Exception as exc:
        print(
            "❌ 未預期錯誤："
            f"{type(exc).__name__}"
        )
        sys.exit(1)
