import math
import time

import requests

from breakout_alert.atlas_links import append_atlas_link
from breakout_alert.breakout_engine import (
    BREAKOUT_DOWN_RATIO,
    BREAKOUT_UP_RATIO,
)
from breakout_alert.web_push import DiscordDeliveryUnknown
from breakout_alert.config import (
    get_discord_webhook_url,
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


def format_ratio_percent(ratio):
    # 0.01 → "1%"、0.015 → "1.5%"、0.003 → "0.3%"
    text = f"{float(ratio) * 100:.2f}".rstrip("0").rstrip(".")

    return f"{text}%"


def format_number(value):
    number_value = safe_float(value)

    if number_value is None:
        return "--"

    return f"{number_value:,.2f}"


def format_volume_ratio(volume_ratio):
    volume_ratio = safe_float(
        volume_ratio
    )

    if (
        volume_ratio is None
        or volume_ratio <= 0
    ):
        return "無資料"

    return (
        f"昨日同時段 "
        f"{volume_ratio:.2f} 倍"
    )


def build_distance_text(
    price,
    ma_value
):
    price = safe_float(price)
    ma_value = safe_float(ma_value)

    if (
        price is None
        or ma_value is None
        or ma_value == 0
    ):
        return "價差 --｜距離 --"

    price_difference = (
        price - ma_value
    )

    percentage_difference = (
        price_difference
        / ma_value
        * 100
    )

    return (
        f"價差 {price_difference:+,.2f}"
        f"｜距離 {percentage_difference:+.2f}%"
    )


def build_other_ma_text(
    ma_period,
    ma_values
):
    if not isinstance(ma_values, dict):
        return "無"

    other_ma_items = []

    for raw_period, raw_value in (
        ma_values.items()
    ):
        try:
            current_period = int(
                raw_period
            )
        except (TypeError, ValueError):
            continue

        if current_period == int(ma_period):
            continue

        ma_value = safe_float(
            raw_value
        )

        if ma_value is None:
            continue

        other_ma_items.append(
            (
                current_period,
                ma_value
            )
        )

    other_ma_items.sort(
        key=lambda item: item[0]
    )

    if not other_ma_items:
        return "無"

    return "｜".join(
        f"MA{period} {value:,.2f}"
        for period, value
        in other_ma_items
    )


class DiscordNotifier:
    def __init__(self):
        try:
            self.webhook_url = get_discord_webhook_url()
        except RuntimeError:
            # A disabled/unconfigured channel is not a monitor startup error.
            # Other independently configured destinations can still receive.
            self.webhook_url = None
            print("ℹ️ Discord 提醒未設定")

        self.session = requests.Session()

    def send_breakout(
        self,
        *,
        ticker,
        display_name,
        group_name,
        ma_period,
        ma_value,
        ma_values,
        price,
        volume_ratio,
        direction,
        up_ratio=BREAKOUT_UP_RATIO,
        down_ratio=BREAKOUT_DOWN_RATIO
    ):
        if not self.webhook_url:
            return False

        if direction == "breakout_up":
            icon = "🚨"
            direction_text = (
                "向上突破 "
                f"{format_ratio_percent(up_ratio)}"
            )
        elif direction == "breakout_down":
            icon = "⚠️"
            direction_text = (
                "向下跌破 "
                f"{format_ratio_percent(down_ratio)}"
            )
        else:
            raise ValueError(
                f"不支援的提醒方向：{direction}"
            )

        title_parts = [ticker]

        if display_name:
            title_parts.append(
                display_name
            )

        title = " ".join(title_parts)

        distance_text = build_distance_text(
            price,
            ma_value
        )

        other_ma_text = build_other_ma_text(
            ma_period,
            ma_values
        )

        content = (
            f"{icon} {title}｜{group_name}\n"
            f"{direction_text}｜"
            f"MA{int(ma_period)} "
            f"{format_number(ma_value)}｜"
            f"現價 {format_number(price)}\n"
            f"{distance_text}\n"
            f"其他均線｜{other_ma_text}\n"
            f"量能｜"
            f"{format_volume_ratio(volume_ratio)}"
        )

        payload = {
            "content": append_atlas_link(
                content,
                ticker,
                1950,
                with_line=True,
            ),
            "allowed_mentions": {
                "parse": []
            }
        }

        for _attempt in range(3):
            response = self._post(payload)

            if response.status_code == 204:
                print(
                    f"✅ Discord 提醒成功："
                    f"{ticker} MA{ma_period}"
                )

                return True

            if response.status_code == 429:
                retry_after = 1.0

                try:
                    response_data = (
                        response.json()
                    )

                    retry_after = float(
                        response_data.get(
                            "retry_after",
                            1.0
                        )
                    )

                except (
                    ValueError,
                    TypeError
                ):
                    retry_after = 1.0

                time.sleep(
                    min(
                        max(retry_after, 1.0),
                        10.0
                    )
                )

                continue

            return self._rejected(response.status_code)

        return False  # All attempts received an explicit rate-limit rejection.

    def send_drawing_breakout(self, content):
        """
        發送 Atlas 畫線警示。

        content 由 drawing_alerts 組好（單則或合併多則）；
        確定被拒絕才允許呼叫端回復狀態。
        """
        if not self.webhook_url:
            return False

        payload = {
            "content": str(content)[:1990],
            "allowed_mentions": {
                "parse": []
            }
        }

        for _attempt in range(3):
            response = self._post(payload)

            if response.status_code in {200, 204}:
                print("✅ Discord 畫線提醒成功")

                return True

            if response.status_code == 429:
                retry_after = 1.0

                try:
                    response_data = (
                        response.json()
                    )

                    retry_after = float(
                        response_data.get(
                            "retry_after",
                            1.0
                        )
                    )

                except (
                    ValueError,
                    TypeError,
                    AttributeError
                ):
                    retry_after = 1.0

                time.sleep(
                    min(
                        max(retry_after, 1.0),
                        10.0
                    )
                )

                continue

            return self._rejected(response.status_code)

        return False  # All attempts received an explicit rate-limit rejection.

    def _post(self, payload):
        try:
            return self.session.post(self.webhook_url, json=payload, timeout=15, allow_redirects=False)
        except requests.ConnectTimeout:
            raise  # No webhook connection; Cloud Run can safely try this event again.
        except requests.RequestException:
            # Other network exceptions can be raised after Discord has accepted the request.
            raise DiscordDeliveryUnknown("Discord delivery unconfirmed") from None

    @staticmethod
    def _rejected(status):
        print(f"⚠️ Discord 提醒回覆：HTTP {status}")
        # 5xx, gateway timeouts, and unexpected statuses can follow an accepted POST.
        if status in {400, 401, 403, 404, 405, 413, 415, 422, 429}:
            return False
        raise DiscordDeliveryUnknown("Discord delivery unconfirmed")

    def close(self):
        self.session.close()
