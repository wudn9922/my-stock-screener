"""
Atlas 手機通知（標準 Web Push）。

不論 Discord 是否送達，皆可請 Supabase user-settings 函式（push.notifyStable）把同一則提醒
推播到該帳號訂閱的手機；點通知直接開啟該股票的 Atlas 圖表。

- 預設送往 SUPABASE_URL 同專案的 user-settings；WEB_PUSH_NOTIFY_URL=off 可停用。推播失敗不影響原本的 Discord 提醒。
- 驗證用 Cloud Run 已有的 SUPABASE_SERVICE_ROLE_KEY，不需要新的密鑰。
- 推播失敗只記錄類型／HTTP 狀態，不記錄金鑰、網址參數或價格，也不會中斷提醒流程。
"""
import json
import math
import os
import re
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from enum import Enum, IntEnum
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from breakout_alert.atlas_links import atlas_chart_url
from breakout_alert.volume_forecast import SUPPORTED, alert_volume_text

# Edge confirms its claim (normally well under a second, at most eight), offers to
# the inbox for three seconds and then has an eight-second device deadline. The
# owner's better volume text may only use time left over from a claim that was quick.
PUSH_TIMEOUT_SECONDS = 25
TAG_UNSAFE = re.compile(r"[^A-Za-z0-9._:^=-]")


class Delivery(IntEnum):
    FAILED = 0
    ACCEPTED = 1
    UNCONFIRMED = 2


def event_identity(owner, ticker, kind, rule, direction, session_date):
    """One opaque UUID per account, rule, direction and exchange trading day."""
    if not all(isinstance(value, str) and value for value in (owner, ticker, rule, session_date)):
        raise ValueError("Missing alert identity")
    if direction not in {"breakout_up", "breakout_down"} or date.fromisoformat(session_date).isoformat() != session_date:
        raise ValueError("Invalid alert identity")
    parts = ["atlas-mobile-alert-v1", owner, ticker.upper(), kind, rule, direction, session_date]
    return str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(parts, separators=(",", ":"), ensure_ascii=True)))


class ClaimResult(Enum):
    HELD = "held"
    # The ledger answered "no": another attempt holds (or held) this event.
    TAKEN = "taken"
    # No answer: this attempt may or may not have been recorded. Nothing has
    # been sent yet, so the same attempt may ask again.
    UNKNOWN = "unknown"
    NOT_INSTALLED = "not-installed"


# Attempts whose claim may be recorded although nothing was sent for them, by
# event. The next run asks with the same attempt instead of a new one, which the
# ledger would refuse as somebody else's. In this process only: an attempt read
# from shared storage could be used by two monitors at once and send twice.
UNRESOLVED_ATTEMPTS = {}
MAX_UNRESOLVED_ATTEMPTS = 1000


def remember_attempt(claim):
    if len(UNRESOLVED_ATTEMPTS) >= MAX_UNRESOLVED_ATTEMPTS:
        UNRESOLVED_ATTEMPTS.clear()
    UNRESOLVED_ATTEMPTS[claim.event_id] = claim.attempt


class DiscordDeliveryUnknown(RuntimeError):
    """The webhook could have accepted the request before sending its error."""


@dataclass(frozen=True)
class AlertClaim:
    event_id: str
    session_start: str
    attempt: str
    # The ledger migration is not applied yet: keep the pre-ledger behavior
    # (Discord decides; mobile is sent once, only after Discord accepted).
    legacy: bool = False


def discord_delivery(send, *args, **kwargs):
    """A reply lost after the POST cannot prove nothing was delivered."""
    try:
        result = send(*args, **kwargs)
        return result if isinstance(result, Delivery) else Delivery.ACCEPTED if result else Delivery.FAILED
    except requests.ConnectTimeout:
        print("⚠️ Discord 提醒未連線：ConnectTimeout")
        return Delivery.FAILED
    except Exception as exc:  # noqa: BLE001 - possibly sent; still try the independent mobile channel
        print(f"⚠️ Discord 提醒未確認：{type(exc).__name__}")
        return Delivery.UNCONFIRMED


def combined_delivery(discord, mobile):
    if Delivery.ACCEPTED in (discord, mobile):
        return Delivery.ACCEPTED
    if Delivery.UNCONFIRMED in (discord, mobile):
        return Delivery.UNCONFIRMED
    return Delivery.FAILED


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


def breakout_message(*, ticker, display_name, ma_period, ma_value, price, volume_ratio, direction,
                     volume_forecast=None, **_):
    up = direction == "breakout_up"
    period = int(ma_period)
    price = _number(price)
    ma_value = _number(ma_value)
    volume_text = alert_volume_text(ticker, volume_ratio, volume_forecast)
    parts = []
    if price is not None:
        text = f"現價 {price:,.2f}"
        if ma_value:
            text += f"（距 MA{period} {(price / ma_value - 1) * 100:+.2f}%）"
        parts.append(text)
    if volume_text:
        parts.append(volume_text)
    return {
        "title": _title("🚨" if up else "⚠️", ticker, display_name, f"{'向上突破' if up else '向下跌破'} MA{period}"),
        "body": "｜".join(parts) or "點開查看 Atlas 圖表",
        "url": push_chart_url(ticker),
        "tag": push_tag(ticker, f"ma{period}"),
        # 標出內文中的量能文字；通知服務確認收件人是本人時，會在推播與站內通知換成網站的富果估量
        **({"volume": {"symbol": ticker, "text": volume_text or ""}} if SUPPORTED["TW"].fullmatch(ticker) else {}),
    }


def drawing_message(*, ticker, symbol, display_name, label, level, price, direction, timeframe, cash_note=""):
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
    if cash_note:
        body.append(cash_note)
    return {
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

    def monitor_claim(self, line_user_id, claim, operation):
        # Use the same validated Supabase origin; never forward a server key across redirects.
        url = urlparse(self.notify_url)._replace(
            path="/rest/v1/rpc/atlas_stable_alert_claim", params="", query="", fragment="").geturl()
        headers = {"apikey": self.service_key}
        if self.service_key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self.service_key}"
        try:
            response = self.session.post(url, headers=headers, timeout=4, allow_redirects=False, json={
                "account": line_user_id, "event": claim.event_id, "scope": "monitor",
                "session_start": claim.session_start, "attempt": claim.attempt, "operation": operation,
            })
            if response.status_code == 200:
                answer = response.json()
                if answer is True:
                    return ClaimResult.HELD
                if answer is False:
                    return ClaimResult.TAKEN
                return ClaimResult.UNKNOWN
            if operation == "claim" and response.status_code == 404:
                error = response.json()
                if isinstance(error, dict) and error.get("code") == "PGRST202":
                    # PostgREST could not find the RPC. It did not admit this attempt.
                    print("⚠️ 通知登記尚未安裝；沿用 Discord 送達後才發手機通知")
                    return ClaimResult.NOT_INSTALLED
        except Exception as exc:  # noqa: BLE001 - an unconfirmed atomic claim cannot authorize delivery
            print(f"⚠️ 通知保留未確認：{type(exc).__name__}")
        return ClaimResult.UNKNOWN

    def hold_claim(self, line_user_id, claim, *, resumed=False):
        """Claim for this attempt, asking once more when the answer was lost.

        `resumed`: an earlier run already asked with this attempt without an answer.
        """
        outcome = self.monitor_claim(line_user_id, claim, "claim")
        if outcome is ClaimResult.UNKNOWN:
            resumed = True
            outcome = self.monitor_claim(line_user_id, claim, "claim")
        if outcome is not ClaimResult.TAKEN or not resumed:
            return outcome
        # A ledger without the idempotent-claim migration also refuses the attempt
        # that owns the row. Only the owner can release it, so a successful release
        # proves it was ours; then take it again. Another holder is never touched.
        released = self.monitor_claim(line_user_id, claim, "release")
        if released is ClaimResult.HELD:
            return self.monitor_claim(line_user_id, claim, "claim")
        return released

    def release_claim(self, line_user_id, claim):
        """HELD: this attempt gave the event back. UNKNOWN: it may still hold it."""
        outcome = self.monitor_claim(line_user_id, claim, "release")
        if outcome is ClaimResult.UNKNOWN:
            outcome = self.monitor_claim(line_user_id, claim, "release")
            if outcome is ClaimResult.TAKEN:
                return ClaimResult.HELD  # The unanswered request had already released it.
        return outcome

    def notify(self, line_user_id, message):
        """Distinguish a definite rejection from a possible delivery."""
        # Old Edge releases reject this distinct action. They used to silently
        # ignore stableDelivery on the legacy action, so never fall back to it.
        action = "push.notifyStable" if message.get("stableDelivery") is True else "push.notify"
        try:
            response = self.session.post(
                self.notify_url,
                json={**message, "action": action, "line_user_id": line_user_id},
                headers={"Authorization": f"Bearer {self.service_key}"},
                timeout=PUSH_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
            if response.status_code != 200:
                print(f"⚠️ 手機通知回覆：HTTP {response.status_code}")
                return Delivery.FAILED if response.status_code in {400, 401, 403, 404, 422, 429} else Delivery.UNCONFIRMED
            envelope = response.json() or {}
            data = envelope.get("data") or {}
            sent = data.get("sent")
            devices = data.get("devices")
            if (envelope.get("ok") is not True or type(sent) is not int or type(devices) is not int
                    or not 0 <= sent <= devices):
                print("⚠️ 手機通知未確認：通知服務回覆格式不正確")
                return Delivery.UNCONFIRMED
            line = data.get("line")
            if sent or line == "accepted":
                print(f"📱 手機通知：{sent}/{devices} 台裝置的推播服務接受"
                      + ("；LINE 已接受" if line == "accepted" else ""))
                return Delivery.ACCEPTED
            if data.get("skipped") == "storage":
                return Delivery.FAILED
            if data.get("inboxStored") is True and message.get("stableDelivery") is True:
                print("📥 站內通知已存入；不代表手機推播已送達")
                return Delivery.ACCEPTED
            # Old Edge versions omit LINE status, including already accepted LINE on 0/0.
            if (data.get("deliveryUnknown") is False
                    and line in ("not-configured", "no-target", "retryable", "failed")):
                print(f"⚠️ 手機通知失敗：{sent}/{devices} 台裝置的推播服務接受")
                return Delivery.FAILED
            print(f"⚠️ 手機通知未確認：{sent}/{devices} 台裝置的推播服務接受")
            return Delivery.UNCONFIRMED
        except requests.ConnectTimeout:
            # requests documents connect timeouts as safe to retry.
            print("⚠️ 手機通知未連線：ConnectTimeout")
            return Delivery.FAILED
        except Exception as exc:  # noqa: BLE001 - push must never break the alert loop
            print(f"⚠️ 手機通知未確認：{type(exc).__name__}")
            return Delivery.UNCONFIRMED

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

    def _identity(self, ticker, kind, rule, direction, session_date, session_market):
        event = event_identity(self._line_user_id, ticker, kind, rule, direction, session_date)
        region = {"TW": "Asia/Taipei", "US": "America/New_York"}[session_market]
        day_start = datetime.combine(date.fromisoformat(session_date), time.min, tzinfo=ZoneInfo(region))
        session_start = day_start.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return AlertClaim(event, session_start, str(uuid.uuid4()))

    def reserve(self, ticker, kind, rule, direction, session_date, session_market):
        try:
            claim = self._identity(ticker, kind, rule, direction, session_date, session_market)
        except (ValueError, KeyError) as exc:
            print(f"⚠️ 通知識別建立失敗：{type(exc).__name__}")
            return Delivery.UNCONFIRMED
        previous = UNRESOLVED_ATTEMPTS.pop(claim.event_id, None)
        if previous:
            claim = replace(claim, attempt=previous)
        outcome = self._push.hold_claim(self._line_user_id, claim, resumed=previous is not None)
        if outcome is ClaimResult.HELD:
            return claim
        if outcome is ClaimResult.NOT_INSTALLED:
            # Deploy order must not silence Discord: without the ledger, fall
            # back to the pre-ledger rule (a failed Discord send sends nothing).
            return AlertClaim(claim.event_id, claim.session_start, claim.attempt, legacy=True)
        if outcome is ClaimResult.UNKNOWN:
            # Not "already claimed": nothing was sent, so the caller keeps its old
            # state and the next run asks again with this same attempt.
            remember_attempt(claim)
            return Delivery.FAILED
        return Delivery.UNCONFIRMED

    def settle(self, claim, discord, mobile):
        if claim.legacy:
            return discord
        outcome = combined_delivery(discord, mobile)
        if outcome is not Delivery.FAILED:
            return outcome
        # Only the successful reservation token may be released, and only for definite non-delivery.
        released = self._push.release_claim(self._line_user_id, claim)
        if released is ClaimResult.UNKNOWN:
            # Both channels certainly sent nothing, so the next run may reuse this attempt.
            remember_attempt(claim)
            return Delivery.FAILED
        return Delivery.FAILED if released is ClaimResult.HELD else Delivery.UNCONFIRMED

    def send_breakout(self, *, session_date, session_market, **kwargs):
        claim = self.reserve(kwargs["ticker"], "ma", f"sma:1D:{kwargs['ma_period']}",
                             kwargs["direction"], session_date, session_market)
        if isinstance(claim, Delivery):
            return claim
        discord = discord_delivery(self._notifier.send_breakout, **kwargs)
        if claim.legacy and discord is not Delivery.ACCEPTED:
            return discord
        mobile = self._attempt_push(breakout_message, kwargs, claim)
        return self.settle(claim, discord, mobile)

    def _attempt_push(self, render, kwargs, claim):
        stable = {} if claim.legacy else {"stableDelivery": True, "sessionStartAt": claim.session_start}
        try:
            message = {**render(**kwargs), "eventId": claim.event_id, **stable}
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 手機通知內容建立失敗：{type(exc).__name__}")
            return Delivery.FAILED
        return self._push.notify(self._line_user_id, message)

    def push_drawing_alert(self, *, drawing_key, session_date, session_market, claim=None, **kwargs):
        """Drawing IDs distinguish multiple boundaries at the same price."""
        rule = f"{kwargs['timeframe']}:{drawing_key}" if drawing_key else ""
        try:
            identity = claim or self._identity(kwargs["ticker"], "drawing", rule,
                                              kwargs["direction"], session_date, session_market)
        except (ValueError, KeyError) as exc:
            print(f"⚠️ 畫線手機通知識別建立失敗：{type(exc).__name__}")
            return Delivery.FAILED
        return self._attempt_push(drawing_message, kwargs, identity)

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
