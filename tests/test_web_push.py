"""breakout_alert 手機通知（Web Push）：驗證 Discord 與手機獨立送出、帳號不能被改寫。"""
import io
import uuid
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from contextlib import redirect_stdout
from types import SimpleNamespace

import requests

from breakout_alert import drawing_alerts
from breakout_alert.volume_forecast import VolumeForecast
from breakout_alert.web_push import (
    PUSH_TIMEOUT_SECONDS,
    Delivery,
    event_identity,
    PushingNotifier,
    UNRESOLVED_ATTEMPTS,
    WebPushClient,
    breakout_message,
    drawing_message,
    push_chart_url,
    with_web_push,
)

USER = "U" + "1" * 32
SECRET = "eyJhbGciOiJIUzI1NiJ9.offline-service-role.signature"
ENV = {
    "WEB_PUSH_NOTIFY_URL": "https://abc.supabase.co/functions/v1/user-settings",
    "SUPABASE_URL": "https://abc.supabase.co",
    "SUPABASE_SERVICE_ROLE_KEY": SECRET,
}
BREAKOUT = dict(
    ticker="2330.TW", display_name="台積電", group_name="台股權值", ma_period=20, ma_value=1000,
    ma_values={"20": 1000}, price=1050, volume_ratio=1.35, direction="breakout_up",
    volume_forecast=VolumeForecast(rvol20=1.35, valid_days=20, market="TW", continuous_only=True), session_date="2026-12-17", session_market="TW",
)


class FakeResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data if data is not None else {"ok": True, "data": {"devices": 1, "sent": 1}}

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, response=None, error=None, *, claims=None, missing_ledger=False, claim_reply_lost=None,
                 idempotent=False, lost_replies=None, lost_operation=None):
        self.calls = []
        self.claim_calls = []
        self.ledger, self.ledger_lock = ({}, Lock()) if claims is None else claims
        self.missing_ledger = missing_ledger
        # None: normal reply. "before": the claim never reached the ledger.
        # "after": the ledger recorded the claim but the reply was lost.
        self.claim_reply_lost = claim_reply_lost
        # None: every reply of this kind is lost; a number: only the first few.
        self.lost_replies = lost_replies
        self.lost_operation = lost_operation
        # True: the ledger function after the idempotent-claim migration.
        self.idempotent = idempotent
        self.response = response or FakeResponse()
        self.error = error
        self.closed = False

    def post(self, url, **kwargs):
        if url.endswith('/rest/v1/rpc/atlas_stable_alert_claim'):
            self.claim_calls.append((url, kwargs))
            if self.missing_ledger:
                return FakeResponse(404, {"code": "PGRST202"})
            body = kwargs["json"]
            lost = self.claim_reply_lost if self.lost_operation in (None, body["operation"]) else None
            if lost and self.lost_replies is not None:
                lost = lost if self.lost_replies > 0 else None
                self.lost_replies -= 1
            if lost == "before":
                raise requests.ConnectionError("private ledger fixture")
            key = (body["account"], body["event"], body["scope"])
            with self.ledger_lock:
                if body["operation"] == "claim":
                    won = key not in self.ledger
                    if won:
                        self.ledger[key] = body["attempt"]
                    elif self.idempotent:
                        won = self.ledger[key] == body["attempt"]
                else:
                    won = self.ledger.get(key) == body["attempt"]
                    if won:
                        del self.ledger[key]
            if lost == "after":
                raise requests.ReadTimeout("private ledger fixture")
            return FakeResponse(data=won)
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response

    def close(self):
        self.closed = True


class FakeDiscord:
    def __init__(self, sent=True, error=None):
        self.sent = sent
        self.error = error
        self.closed = False
        self.calls = 0

    def send_breakout(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.sent

    def send_drawing_breakout(self, content):
        if self.error:
            raise self.error
        return self.sent

    def close(self):
        self.closed = True


class WebPushTests(unittest.TestCase):
    def setUp(self):
        UNRESOLVED_ATTEMPTS.clear()
        self.addCleanup(UNRESOLVED_ATTEMPTS.clear)

    def quiet(self, function, *args, **kwargs):
        output = io.StringIO()
        with redirect_stdout(output):
            result = function(*args, **kwargs)
        return result, output.getvalue()

    def test_skips_silently_without_configuration_or_with_unsafe_url(self):
        discord = FakeDiscord()
        self.assertIs(with_web_push(discord, USER, environ={}), discord)
        self.assertIs(with_web_push(discord, USER, environ={**ENV, "WEB_PUSH_NOTIFY_URL": "off"}), discord)
        derived = WebPushClient.from_env(environ={**ENV, "WEB_PUSH_NOTIFY_URL": "", "SUPABASE_URL": "https://abc.supabase.co/rest/v1"})
        self.assertEqual(derived.notify_url, "https://abc.supabase.co/functions/v1/user-settings")
        for url in ("http://abc.supabase.co/functions/v1/user-settings", "https://evil.example/functions/v1/user-settings",
                    "https://other.supabase.co/functions/v1/user-settings"):
            result, output = self.quiet(with_web_push, discord, USER, environ={**ENV, "WEB_PUSH_NOTIFY_URL": url})
            self.assertIs(result, discord)
            self.assertNotIn(SECRET, output)

    def test_breakout_alert_pushes_chart_link_after_discord_success(self):
        session = FakeSession()
        notifier, _ = self.quiet(with_web_push, FakeDiscord(), USER, session=session, environ=ENV)
        self.assertIsInstance(notifier, PushingNotifier)
        sent, _ = self.quiet(notifier.send_breakout, **BREAKOUT)
        self.assertTrue(sent)
        url, kwargs = session.calls[0]
        self.assertEqual(url, ENV["WEB_PUSH_NOTIFY_URL"])
        self.assertEqual(kwargs["headers"], {"Authorization": f"Bearer {SECRET}"})
        self.assertGreaterEqual(kwargs["timeout"], 15)
        self.assertEqual(kwargs["timeout"], PUSH_TIMEOUT_SECONDS)
        event_id = kwargs["json"]["eventId"]
        self.assertEqual(uuid.UUID(event_id).version, 5)
        for date, expected in (("2026-12-17", "2026-12-17T05:00:00.000Z"), ("2026-07-17", "2026-07-17T04:00:00.000Z")):
            self.quiet(notifier.send_breakout, **{**BREAKOUT, "ticker": "NVDA", "session_market": "US", "session_date": date})
            self.assertEqual(session.calls[-1][1]["json"]["sessionStartAt"], expected)
        self.assertEqual(kwargs["json"], {
            "eventId": event_id,
            "stableDelivery": True,
            "sessionStartAt": "2026-12-16T16:00:00.000Z",
            "action": "push.notifyStable",
            "line_user_id": USER,
            "title": "🚨 2330.TW 台積電 向上突破 MA20",
            "body": "現價 1,050.00（距 MA20 +5.00%）｜20日同期 1.35 倍（不含集合競價）",
            "url": "https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&tf=1D&symbol=2330.TW",
            "tag": "2330.TW:ma20",
            "volume": {"symbol": "2330.TW", "text": "20日同期 1.35 倍（不含集合競價）"},
        })

    def test_only_taiwan_stocks_mark_the_volume_text_the_owner_may_get_replaced(self):
        for forecast in (BREAKOUT["volume_forecast"], None):
            message = breakout_message(**{**BREAKOUT, "volume_forecast": forecast})
            self.assertTrue(message["body"].endswith(message["volume"]["text"]))
            self.assertEqual(bool(message["volume"]["text"]), forecast is not None)
        for ticker in ("NVDA", "^TWII", "0050.TW"):
            self.assertNotIn("volume", breakout_message(**{**BREAKOUT, "ticker": ticker, "volume_forecast": None}))

    def test_push_survives_discord_false_or_exception_without_exposing_error(self):
        for discord in (FakeDiscord(sent=False), FakeDiscord(error=RuntimeError("fixture-private-error"))):
            session = FakeSession()
            client = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session)
            sent, output = self.quiet(PushingNotifier(discord, client, USER).send_breakout, **BREAKOUT)
            self.assertTrue(sent)
            self.assertEqual(len(session.calls), 1)
            self.assertNotIn("fixture-private-error", output)

    def test_wrong_configured_owner_cannot_receive_even_if_push_is_configured(self):
        notifier = FakeDiscord()
        session = FakeSession()
        wrapped, _ = self.quiet(with_web_push, notifier, USER, session=session,
                                environ={**ENV, "SUPABASE_USER_ID": "U" + "2" * 32})
        self.assertIs(wrapped, notifier)
        self.assertEqual(session.calls, [])

    def test_web_push_keeps_owner_fields_and_disallows_redirects(self):
        session = FakeSession()
        client = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session)
        sent, _ = self.quiet(client.notify, USER, {
            **breakout_message(**BREAKOUT), "line_user_id": None, "action": None,
        })
        self.assertTrue(sent)
        kwargs = session.calls[0][1]
        self.assertEqual(kwargs["json"]["line_user_id"], USER)
        self.assertEqual(kwargs["json"]["action"], "push.notify")
        self.assertFalse(kwargs["allow_redirects"])

    def test_stable_client_never_falls_back_after_an_old_edge_rejects_the_action(self):
        for status, outcome in ((401, Delivery.FAILED), (404, Delivery.FAILED), (503, Delivery.UNCONFIRMED)):
            with self.subTest(status=status):
                session = FakeSession(FakeResponse(status, {"ok": False, "error": "private fixture"}))
                client = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session)
                result, output = self.quiet(client.notify, USER, {
                    **breakout_message(**BREAKOUT), "stableDelivery": True, "eventId": str(uuid.uuid4()),
                })
                self.assertIs(result, outcome)
                self.assertEqual([arg["json"]["action"] for _, arg in session.calls], ["push.notifyStable"])
                self.assertNotIn("private fixture", output)

    def test_push_failures_never_break_the_alert_and_never_log_secrets(self):
        for session in (FakeSession(error=requests.Timeout("slow")), FakeSession(response=FakeResponse(503, {"ok": False})),
                        FakeSession(error=ValueError(SECRET))):
            notifier = PushingNotifier(FakeDiscord(), WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER)
            sent, output = self.quiet(notifier.send_breakout, **BREAKOUT)
            self.assertTrue(sent)
            self.assertIn("手機通知", output)
            self.assertNotIn("推播服務接受", output)
            self.assertNotIn(SECRET, output)
            self.assertNotIn("1,050", output)

    def test_messages_encode_symbols_and_use_drawing_timeframe(self):
        self.assertEqual(push_chart_url("^TWII"), "https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&tf=1D&symbol=%5ETWII")
        down = breakout_message(**{**BREAKOUT, "direction": "breakout_down", "display_name": "", "volume_forecast": None})
        self.assertEqual(down["title"], "⚠️ 2330.TW 向下跌破 MA20")
        self.assertEqual(down["body"], "現價 1,050.00（距 MA20 +5.00%）")
        line = drawing_message(ticker="NVDA", symbol="NVDA", display_name="NVIDIA", label="水平線", level=180,
                               price=181.8, direction="breakout_up", timeframe="4H")
        self.assertEqual(line["title"], "🚨 NVDA NVIDIA 向上突破 水平線 180.00")
        self.assertEqual(line["body"], "現價 181.80（+1.00%）｜週期 4H")
        self.assertEqual(line["url"], "https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&tf=4H&symbol=NVDA")
        self.assertEqual(line["tag"], "NVDA:line")

    def test_legacy_0_sent_is_unconfirmed_but_explicit_no_delivery_can_retry(self):
        for devices in (0, 1):
            session = FakeSession(response=FakeResponse(200, {"ok": True, "data": {"devices": devices, "sent": 0}}))
            client = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session)
            sent, output = self.quiet(client.notify, USER, breakout_message(**BREAKOUT))
            self.assertIs(sent, Delivery.UNCONFIRMED)
            self.assertIn(f"手機通知未確認：0/{devices}", output)
        for line, outcome in (("accepted", Delivery.ACCEPTED), ("no-target", Delivery.FAILED)):
            response = FakeResponse(data={"ok": True, "data": {"devices": 0, "sent": 0,
                                                               "line": line, "deliveryUnknown": False}})
            client = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=FakeSession(response=response))
            self.assertIs(self.quiet(client.notify, USER, breakout_message(**BREAKOUT))[0], outcome)

    def test_drawing_alert_hook_pushes_each_sent_line(self):
        session = FakeSession()
        notifier = PushingNotifier(FakeDiscord(), WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER)
        alert = SimpleNamespace(
            plan=SimpleNamespace(entry=SimpleNamespace(ticker="2330.TW", symbol="2330.TW", market="TW"), quote=SimpleNamespace(display_name="台積電"), price=1050,
                                 decision=SimpleNamespace(session_date="2026-12-17")),
            line=SimpleNamespace(key="synthetic-line#0", label="趨勢線", level=1000, timeframe="1W"),
            direction="breakout_down",
        )
        self.quiet(drawing_alerts.push_alert, notifier, alert)
        payload = session.calls[0][1]["json"]
        self.assertEqual(payload["title"], "⚠️ 2330.TW 台積電 向下跌破 趨勢線 1,000.00")
        self.assertIn("tf=1W", payload["url"])
        # A plain Discord notifier has no push hook: nothing happens.
        drawing_alerts.push_alert(FakeDiscord(), alert)

    def test_event_identity_is_scoped_by_recipient_rule_direction_and_market_day(self):
        base = [USER, "2330.TW", "ma", "20", "breakout_up", "2026-12-17"]
        reference = event_identity(*base)
        self.assertNotIn(USER, reference)
        self.assertEqual(reference, event_identity(*list(base)))
        for index, value in enumerate(("U" + "2" * 32, "2317.TW", "drawing", "50", "breakout_down", "2026-12-18")):
            candidate = list(base)
            candidate[index] = value
            self.assertNotEqual(reference, event_identity(*candidate))

    @staticmethod
    def breakout_inputs(group="fixture"):
        from datetime import datetime
        from breakout_alert.market_clock import get_market_decisions

        return dict(
            config={"ticker": "2330.TW", "group_id": group, "group_name": group, "market": "TW", "ma_list": [20]},
            quote=SimpleNamespace(price=1050, display_name="", source="fixture", quoted_at=""),
            analysis=SimpleNamespace(ma_values={"20": 1000}, volume_ratio=None, current_cumulative_volume=None,
                                     previous_cumulative_volume=None, current_session_date="2026-12-17",
                                     previous_session_date="2026-12-16", volume_source=None, volume_cutoff_minute=None),
            decision=get_market_decisions(datetime.fromisoformat("2026-12-17T06:00:00+00:00"))["TW"],
        )

    class State:
        def __init__(self, drop_final=False):
            self.row = {"ma_period": 20, "previous_side": "below"}
            self.drop_final = drop_final

        def get_states_for_stock(self, *_):
            return [dict(self.row)]

        def upsert_alert_state(self, **state):
            if self.drop_final and state.get("last_alert_at"):
                raise RuntimeError("fixture refuses final receipt")
            self.row = {**self.row, **state}

    def test_ma_monitor_durable_claim_blocks_second_round_after_timeout_or_legacy_0_0(self):
        from breakout_alert.breakout_engine import BreakoutEngine

        for failure, drop_final in (("timeout", False), ("legacy", False), ("final-write", True)):
            with self.subTest(failure=failure):
                if failure == "timeout":
                    session = FakeSession(error=requests.ReadTimeout("private fixture"))
                    discord = FakeDiscord(error=RuntimeError("fixture Discord down"))
                elif failure == "legacy":
                    session = FakeSession(response=FakeResponse(data={"ok": True, "data": {"devices": 0, "sent": 0}}))
                    discord = FakeDiscord(sent=False)
                else:
                    session, discord = FakeSession(), FakeDiscord(sent=False)
                push = WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session)
                state = self.State(drop_final)
                engine = BreakoutEngine(state, PushingNotifier(discord, push, USER))

                def step(engine=engine):
                    return self.quiet(engine.process_config, **self.breakout_inputs())[0][0]

                if drop_final:
                    with self.assertRaisesRegex(RuntimeError, "final receipt"):
                        step()
                else:
                    self.assertEqual(step().action, "alert_unconfirmed")
                self.assertEqual(step().action, "unchanged")
                self.assertEqual(discord.calls, 1)
                self.assertEqual(len(session.calls), 1)
                self.assertEqual(session.calls[0][1]["json"]["eventId"],
                                 event_identity(USER, "2330.TW", "ma", "sma:1D:20", "breakout_up", "2026-12-17"))
                claim = session.claim_calls[0][1]
                self.assertEqual(claim["json"]["event"], session.calls[0][1]["json"]["eventId"])
                self.assertEqual(claim["json"]["scope"], "monitor")
                self.assertFalse(claim["allow_redirects"])
                self.assertNotIn("last_alert_at", state.row)

    def test_two_owner_readers_and_different_groups_share_one_outbound_claim(self):
        from breakout_alert.breakout_engine import BreakoutEngine

        claimed, unblock = Event(), Event()

        class HeldDiscord(FakeDiscord):
            def send_breakout(self, **kwargs):
                claimed.set()
                if not unblock.wait(3):
                    raise AssertionError("second reader did not complete")
                return super().send_breakout(**kwargs)

        ledger = ({}, Lock())
        states = [self.State(), self.State()]
        sessions = [FakeSession(claims=ledger), FakeSession(claims=ledger)]
        notifiers = [HeldDiscord(), FakeDiscord()]
        engines = [BreakoutEngine(state, PushingNotifier(discord,
                    WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER))
                   for state, discord, session in zip(states, notifiers, sessions, strict=True)]
        with ThreadPoolExecutor(max_workers=2) as executor:
            winner = executor.submit(engines[0].process_config, **self.breakout_inputs("A"))
            try:
                self.assertTrue(claimed.wait(3))
                loser = executor.submit(engines[1].process_config, **self.breakout_inputs("B"))
                self.assertEqual(loser.result(timeout=3)[0].action, "alert_unconfirmed")
            finally:
                unblock.set()
            self.assertEqual(winner.result(timeout=3)[0].action, "alert_sent")
        self.assertEqual([s.row["previous_side"] for s in states], ["above", "above"])
        self.assertIn("last_alert_at", states[0].row)
        self.assertNotIn("last_alert_at", states[1].row)
        self.assertEqual([d.calls for d in notifiers], [1, 0])
        self.assertEqual([len(s.calls) for s in sessions], [1, 0])
        self.assertEqual(sessions[0].claim_calls[0][1]["json"]["event"], sessions[1].claim_calls[0][1]["json"]["event"])

    def test_monitor_known_rejection_can_retry_but_discord_timeout_cannot_and_inbox_accepts(self):
        from breakout_alert.breakout_engine import BreakoutEngine

        for stage, expected in (("read-timeout", "alert_unconfirmed"), ("connect-timeout", "alert_failed"),
                                ("inbox", "alert_sent"), ("missing-ledger", "alert_failed"),
                                ("unsupported-edge", "alert_failed")):
            with self.subTest(stage=stage):
                reply = FakeResponse(data={"ok": True, "data": {"devices": 0, "sent": 0, "line": "no-target",
                    "deliveryUnknown": False, "inboxStored": stage == "inbox"}})
                first = FakeResponse(401, {"ok": False, "error": "old Edge rejected the action"}) if stage == "unsupported-edge" else reply
                session = FakeSession(first, missing_ledger=stage == "missing-ledger")
                error = (requests.ReadTimeout("private-task") if stage == "read-timeout" else
                         requests.ConnectTimeout("private-task") if stage == "connect-timeout" else None)
                discord = FakeDiscord(sent=False, error=error)
                engine = BreakoutEngine(self.State(), PushingNotifier(discord,
                    WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER))
                result, output = self.quiet(engine.process_config, **self.breakout_inputs())
                self.assertEqual(result[0].action, expected)
                self.assertNotIn("private-task", output)
                if stage == "inbox":
                    self.assertIn("站內通知已存入", output)
                if stage in {"connect-timeout", "missing-ledger", "unsupported-edge"}:
                    if stage == "missing-ledger":
                        # Discord still decides; a failed Discord send sends no mobile push.
                        self.assertEqual((discord.calls, len(session.calls)), (1, 0))
                        session.missing_ledger = False
                    if stage == "unsupported-edge":
                        self.assertEqual(len(session.calls), 1)
                        session.response = FakeResponse()
                    discord.error, discord.sent = None, True
                    self.assertEqual(self.quiet(engine.process_config, **self.breakout_inputs())[0][0].action, "alert_sent")
                    expected_ops = ["claim", "claim"] if stage == "missing-ledger" else ["claim", "release", "claim"]
                    self.assertEqual([call[1]["json"]["operation"] for call in session.claim_calls], expected_ops)
                    self.assertEqual(len(session.calls), 1 if stage == "missing-ledger" else 2)
                    self.assertTrue(all(call[1]["json"]["action"] == "push.notifyStable" for call in session.calls))
                    self.assertEqual(self.quiet(engine.process_config, **self.breakout_inputs())[0][0].action, "unchanged")
                else:
                    self.assertEqual(self.quiet(engine.process_config, **self.breakout_inputs())[0][0].action, "unchanged")
                    self.assertEqual([call[1]["json"]["operation"] for call in session.claim_calls], ["claim"])
                    self.assertEqual(len(session.calls), 1)

    def test_missing_ledger_keeps_discord_and_sends_mobile_once_after_discord_accepts(self):
        from breakout_alert.breakout_engine import BreakoutEngine

        session = FakeSession(missing_ledger=True)
        discord = FakeDiscord()
        state = self.State()
        engine = BreakoutEngine(state, PushingNotifier(discord,
            WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER))
        result, output = self.quiet(engine.process_config, **self.breakout_inputs())
        self.assertEqual(result[0].action, "alert_sent")
        self.assertIn("通知登記尚未安裝", output)
        self.assertEqual(discord.calls, 1)
        self.assertEqual(len(session.calls), 1)
        payload = session.calls[0][1]["json"]
        # Pre-ledger action, accepted by the currently deployed and the new Edge.
        self.assertEqual(payload["action"], "push.notify")
        self.assertNotIn("stableDelivery", payload)
        self.assertNotIn("sessionStartAt", payload)
        self.assertEqual(payload["eventId"], event_identity(USER, "2330.TW", "ma", "sma:1D:20", "breakout_up", "2026-12-17"))
        self.assertEqual([call[1]["json"]["operation"] for call in session.claim_calls], ["claim"])
        self.assertEqual(self.quiet(engine.process_config, **self.breakout_inputs())[0][0].action, "unchanged")
        self.assertEqual((discord.calls, len(session.calls)), (1, 1))

    def claim_round(self, session, discord=None, state=None):
        from breakout_alert.breakout_engine import BreakoutEngine

        discord, state = discord or FakeDiscord(), state or self.State()
        # Every run builds a new notifier, as Cloud Run does.
        def run():
            engine = BreakoutEngine(state, PushingNotifier(discord,
                WebPushClient(ENV["WEB_PUSH_NOTIFY_URL"], SECRET, session=session), USER))
            result, output = self.quiet(engine.process_config, **self.breakout_inputs())
            self.assertNotIn("private ledger fixture", output)
            return result[0].action
        return run, discord, state

    def test_unanswered_claim_sends_nothing_and_the_next_run_sends_exactly_once(self):
        for lost in ("before", "after"):
            for idempotent in (False, True):
                with self.subTest(lost=lost, idempotent=idempotent):
                    session = FakeSession(claim_reply_lost=lost, idempotent=idempotent)
                    run, discord, state = self.claim_round(session)
                    for _ in range(2):  # a longer outage keeps asking with one attempt
                        self.assertEqual(run(), "alert_failed")
                        self.assertEqual((discord.calls, len(session.calls)), (0, 0))
                        self.assertEqual(state.row["previous_side"], "below")
                        self.assertNotIn("mobileDeliverySessions", state.row["metadata"])
                    session.claim_reply_lost = None
                    self.assertEqual(run(), "alert_sent")
                    self.assertEqual(len({call[1]["json"]["attempt"] for call in session.claim_calls}), 1)
                    self.assertEqual(run(), "unchanged")
                    self.assertEqual((discord.calls, len(session.calls)), (1, 1))
                    self.assertEqual(UNRESOLVED_ATTEMPTS, {})

    def test_one_lost_claim_reply_is_resolved_in_the_same_run_before_and_after_the_migration(self):
        for idempotent, operations in ((True, ["claim", "claim"]), (False, ["claim", "claim", "release", "claim"])):
            with self.subTest(idempotent=idempotent):
                session = FakeSession(claim_reply_lost="after", lost_replies=1, idempotent=idempotent)
                run, discord, _ = self.claim_round(session)
                self.assertEqual(run(), "alert_sent")
                self.assertEqual([call[1]["json"]["operation"] for call in session.claim_calls], operations)
                self.assertEqual(run(), "unchanged")
                self.assertEqual((discord.calls, len(session.calls)), (1, 1))

    def test_a_lost_reply_never_takes_over_another_senders_claim(self):
        event = event_identity(USER, "2330.TW", "ma", "sma:1D:20", "breakout_up", "2026-12-17")
        for idempotent in (False, True):
            with self.subTest(idempotent=idempotent):
                ledger = ({(USER, event, "monitor"): "another-sender"}, Lock())
                session = FakeSession(claims=ledger, claim_reply_lost="after", lost_replies=1, idempotent=idempotent)
                run, discord, _ = self.claim_round(session)
                self.assertEqual(run(), "alert_unconfirmed")
                self.assertEqual(list(ledger[0].values()), ["another-sender"])
                self.assertEqual(run(), "unchanged")
                self.assertEqual((discord.calls, len(session.calls)), (0, 0))

    def test_lost_release_reply_after_certain_non_delivery_is_retried_once_delivered(self):
        failed = FakeResponse(data={"ok": True, "data": {"devices": 0, "sent": 0, "line": "no-target",
                                                        "deliveryUnknown": False}})
        for lost, replies in (("after", 1), ("after", None), ("before", None)):
            with self.subTest(lost=lost, replies=replies):
                session = FakeSession(failed, claim_reply_lost=lost, lost_replies=replies, lost_operation="release")
                run, discord, state = self.claim_round(session, FakeDiscord(sent=False))
                self.assertEqual(run(), "alert_failed")
                self.assertEqual(state.row["previous_side"], "below")
                session.claim_reply_lost, session.response, discord.sent = None, FakeResponse(), True
                self.assertEqual(run(), "alert_sent")
                self.assertEqual(run(), "unchanged")
                self.assertEqual((discord.calls, len(session.calls)), (2, 2))

    def test_close_closes_both(self):
        session, discord = FakeSession(), FakeDiscord()
        PushingNotifier(discord, WebPushClient("https://abc.supabase.co/x", SECRET, session=session), USER).close()
        self.assertTrue(session.closed and discord.closed)


if __name__ == "__main__":
    unittest.main()
