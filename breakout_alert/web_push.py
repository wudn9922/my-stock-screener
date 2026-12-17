"""
Atlas 手機通知（標準 Web Push）。

不論 Discord 是否送達，皆可請 Supabase user-settings 函式（push.notify）把同一則提醒
推播到該帳號訂閱的手機；點通知直接開啟該股票的 Atlas 圖表。

- 預設送往 SUPABASE_URL 同專案的 user-settings；WEB_PUSH_NOTIFY_URL=off 可停用。推播失敗不影響原本的 Discord 提醒。
- 驗證用 Cloud Run 已有的 SUPABASE_SERVICE_ROLE_KEY，不需要新的密鑰。
- 推播失敗只記錄類型／HTTP 狀態，不記錄金鑰、網址參數或價格，也不會中斷提醒流程。
"""
import math
import os
import re
import uuid
from urllib.parse import urlparse

import requests
from breakout_alert.atlas_links import atlas_chart_url

PUSH_TIMEOUT_SECONDS = 5
TAG_UNSAFE = re.compile(r"[^A-Za-z0-9._:^=-]")


def push_chart_url(symbol, timeframe="1D"):
    """Atlas 圖表網址（與 Discord 連結相同格式）；symbol 會 URL 編碼。"""
    return atlas_chart_url(symbol, timeframe or "1D")


def push_tag(*parts):
    """同一檔、同一種提醒用同一個 tag，手機上新的通知會取代舊的。"""
    return TAG_UNSAFE.sub("_", ":".join(str(part) for part in parts if part))[:64] or "atlas"


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _title(icon, ticker, display_name, action):
    name = f" {display_name}" if display_name else ""
    return f"{icon} {ticker}{name} {action}"


def breakout_message(*, ticker, display_name, ma_period, ma_value, price, volume_ratio, direction, event_id=None, **_):
    up = direction == "breakout_up"
    period = int(ma_period)
    price = _number(price)
    ma_value = _number(ma_value)
    volume_ratio = _number(volume_ratio)
    parts = []
    if price is not None:
        text = f"現價 {price:,.2f}"
        if ma_value:
            text += f"（距 MA{period} {(price / ma_value - 1) * 100:+.2f}%）"
        parts.append(text)
    if volume_ratio is not None and volume_ratio > 0:
        parts.append(f"量比 {volume_ratio:.2f}")
    return {
        "eventId": event_id or str(uuid.uuid4()),
        "title": _title("🚨" if up else "⚠️", ticker, display_name, f"{'向上突破' if up else '向下跌破'} MA{period}"),
        "body": "｜".join(parts) or "點開查看 Atlas 圖表",
        "url": push_chart_url(ticker),
        "tag": push_tag(ticker, f"ma{period}"),
    }


def drawing_message(*, ticker, symbol, display_name, label, level, price, direction, timeframe, event_id=None):
    up = direction == "breakout_up"
    price = _number(price)
    level = _number(level)
    action = f"{'向上突破' if up else '向下跌破'} {label}"
    if level is not None:
        action += f" {level:,.2f}"
    body = []
    if price is not None:
        text = f"現價 {price:,.2f}"
        if level:
            text += f"（{(price / level - 1) * 100:+.2f}%）"
        body.append(text)
    body.append(f"週期 {timeframe}")
    return {
        "eventId": event_id or str(uuid.uuid4()),
        "title": _title("🚨" if up else "⚠️", ticker, display_name, action),
        "body": "｜".join(body),
        "url": push_chart_url(symbol or ticker, timeframe),
        "tag": push_tag(ticker, "line"),
    }


class WebPushClient:
    def __init__(self, notify_url, service_key, session=None):
        self.notify_url = notify_url
        self.service_key = service_key
        self.session = session or requests.Session()

    @classmethod
    def from_env(cls, session=None, environ=None):
        """未設定或設定不安全時回傳 None（略過推播）。"""
        environ = os.environ if environ is None else environ
        notify_url = environ.get("WEB_PUSH_NOTIFY_URL", "").strip()
        service_key = environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if notify_url.lower() == "off" or not service_key:
            return None
        if not notify_url:
            # 預設用同一個 Supabase 專案的 user-settings，部署時不必另外設定 Cloud Run
            base = urlparse(environ.get("SUPABASE_URL", "").strip())
            if base.scheme != "https" or not base.hostname:
                return None
            notify_url = f"https://{base.hostname}/functions/v1/user-settings"
        parsed = urlparse(notify_url)
        supabase_host = urlparse(environ.get("SUPABASE_URL", "").strip()).hostname
        # 金鑰只送往同一個 Supabase 專案的 HTTPS 網址
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or (supabase_host and parsed.hostname != supabase_host)
            or (not supabase_host and not parsed.hostname.endswith(".supabase.co"))
        ):
            print("⚠️ WEB_PUSH_NOTIFY_URL 必須是同一個 Supabase 專案的 HTTPS 網址，已停用手機通知")
            return None
        return cls(notify_url, service_key, session=session)

    def notify(self, line_user_id, message):
        """送出一則推播；任何錯誤都只記錄並回傳 False。"""
        try:
            response = self.session.post(
                self.notify_url,
                json={**message, "action": "push.notify", "line_user_id": line_user_id},
                headers={"Authorization": f"Bearer {self.service_key}"},
                timeout=PUSH_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
            if response.status_code != 200:
                print(f"⚠️ 手機通知失敗，HTTP {response.status_code}")
                return False
            envelope = response.json() or {}
            data = envelope.get("data") or {}
            sent = data.get("sent", 0)
            devices = data.get("devices", 0)
            if type(sent) is not int or type(devices) is not int or not 0 <= sent <= devices:
                print("⚠️ 手機通知失敗：通知服務回覆格式不正確")
                return False
            line_accepted = data.get("lineAccepted") is True
            if envelope.get("ok") is True and line_accepted and not sent:
                print("📱 LINE 突破通知已獲接受")
                return True
            if not envelope.get("ok") or not sent:
                print(f"⚠️ 手機通知失敗：{sent}/{devices} 台裝置的推播服務接受")
                return False
            print(f"📱 手機通知：{sent}/{devices} 台裝置的推播服務接受")
            return True
        except Exception as exc:  # noqa: BLE001 - push must never break the alert loop
            print(f"⚠️ 手機通知失敗：{type(exc).__name__}")
            return False

    def close(self):
        try:
            self.session.close()
        except Exception:  # noqa: BLE001
            pass


class PushingNotifier:
    """Discord 和手機分別嘗試；一個管道送達仍算成功，不重送已送達的通知。"""

    def __init__(self, notifier, push_client, line_user_id):
        self._notifier = notifier
        self._push = push_client
        self._line_user_id = line_user_id

    def __getattr__(self, name):
        return getattr(self._notifier, name)

    def send_breakout(self, **kwargs):
        try:
            sent = bool(self._notifier.send_breakout(**kwargs))
        except Exception as exc:  # noqa: BLE001 - never block the independent push path
            print(f"⚠️ Discord 提醒失敗：{type(exc).__name__}")
            sent = False
        push_sent = self._attempt_push(breakout_message, kwargs)
        return sent or push_sent

    def _attempt_push(self, render, kwargs):
        try:
            return bool(self._push.notify(self._line_user_id, render(**kwargs)))
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 手機通知內容建立失敗：{type(exc).__name__}")
            return False

    def push_drawing_alert(self, **kwargs):
        """Each drawing attempts its authorized mobile channel independently."""
        line_key = kwargs.pop("line_key", None)
        session_date = kwargs.pop("session_date", None)
        if line_key and session_date:
            key = ":".join(str(part) for part in ("atlas-drawing-v1", self._line_user_id, kwargs.get("ticker"),
                                                line_key, session_date, kwargs.get("direction")))
            kwargs["event_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
        return self._attempt_push(drawing_message, kwargs)

    def close(self):
        try:
            self._push.close()
        finally:
            self._notifier.close()


def with_web_push(notifier, line_user_id, session=None, environ=None):
    """有設定推播時回傳包裝後的 notifier，否則原樣回傳。"""
    client = WebPushClient.from_env(session=session, environ=environ)
    settings = os.environ if environ is None else environ
    configured_owner = settings.get("SUPABASE_USER_ID", "").strip()
    if (client is None or not isinstance(line_user_id, str) or not line_user_id.strip()
            or (configured_owner and configured_owner != line_user_id)):
        return notifier
    print("📱 手機通知已啟用")
    return PushingNotifier(notifier, client, line_user_id)
