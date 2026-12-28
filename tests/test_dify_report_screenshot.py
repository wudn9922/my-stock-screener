import os
import runpy
from contextlib import chdir
import sys
import types
import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

# CI 不一定裝 playwright；本測試用假物件取代
if "playwright.sync_api" not in sys.modules:
    fake_pkg = types.ModuleType("playwright")
    fake_api = types.ModuleType("playwright.sync_api")
    fake_api.sync_playwright = lambda: None
    sys.modules["playwright"] = fake_pkg
    sys.modules["playwright.sync_api"] = fake_api

import dify_report  # noqa: E402
import news_screenshots  # noqa: E402


class FakeFrame:
    def __init__(self, text="", url="https://www.wsj.com/", fail=False):
        self.text = text
        self.url = url
        self.fail = fail

    def evaluate(self, _script):
        if self.fail:
            raise RuntimeError("frame detached")
        return self.text


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self.payload = payload
        self.status = status
        self.status_code = status
        self.ok = status < 400
        self.text = ""

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return self.payload


class FakePage:
    def __init__(self, frames, status=200, scroll_y=650):
        self.frames = frames
        self._status = status
        self._scroll_y = scroll_y
        self.screenshots = []
        self.goto_urls = []

    def add_init_script(self, _script):
        pass

    @property
    def url(self):
        return self.goto_urls[-1]

    def goto(self, url, **_kwargs):
        self.goto_urls.append(url)
        return types.SimpleNamespace(status=self._status)

    def wait_for_timeout(self, _ms):
        pass

    def evaluate(self, script, *_args):
        if "scrollY" in script and "scrollTo" not in script:
            return self._scroll_y
        return None

    def screenshot(self, **kwargs):
        self.screenshots.append(kwargs)


def fake_playwright(page):
    """讓 sync_playwright() 永遠回傳同一個假頁面。"""

    class PW:
        def __call__(self):
            return self

        def __enter__(self):
            context = types.SimpleNamespace(new_page=lambda: page)
            browser = types.SimpleNamespace(
                new_context=lambda **_kw: context,
                close=lambda: None,
            )
            return types.SimpleNamespace(
                firefox=types.SimpleNamespace(launch=lambda **_kw: browser)
            )

        def __exit__(self, *_exc):
            return False

    return PW()


def snapshot_payload(hours_ago, status="200", available=True, now=None):
    ts = (
        (now or datetime.now(timezone.utc)) - timedelta(hours=hours_ago)
    ).strftime("%Y%m%d%H%M%S")
    return {
        "archived_snapshots": {
            "closest": {
                "available": available,
                "status": status,
                "timestamp": ts,
                "url": "http://web.archive.org/...",
            }
        }
    }


def cdx_payload(captures, now=None):
    now = now or datetime.now(timezone.utc)
    return [["timestamp", "statuscode", "mimetype"]] + [
        [
            (now - timedelta(hours=hours)).strftime("%Y%m%d%H%M%S"),
            status,
            mimetype,
        ]
        for hours, status, mimetype in captures
    ]


class BlockedPageTest(unittest.TestCase):
    def test_detects_verification_page(self):
        self.assertTrue(dify_report.is_blocked_page(
            "The Wall Street Journal\nVerification Required\nSlide right"
        ))

    def test_normal_page_is_not_blocked(self):
        self.assertFalse(dify_report.is_blocked_page("Stocks rally as ..."))
        self.assertFalse(dify_report.is_blocked_page(None))

    def test_http_error_status_is_blocked(self):
        page = types.SimpleNamespace(frames=[FakeFrame("")])
        response = types.SimpleNamespace(status=403)
        self.assertIn("403", dify_report.detect_blocked_page(page, response))

    def test_verification_text_inside_iframe_is_blocked(self):
        page = types.SimpleNamespace(
            frames=[FakeFrame(""), FakeFrame("Verification Required")]
        )
        response = types.SimpleNamespace(status=200)
        self.assertIsNotNone(dify_report.detect_blocked_page(page, response))

    def test_captcha_iframe_url_is_blocked_even_if_text_unreadable(self):
        page = types.SimpleNamespace(frames=[
            FakeFrame("Top stories"),
            FakeFrame(fail=True, url="https://geo.captcha-delivery.com/x"),
        ])
        self.assertIsNotNone(
            dify_report.detect_blocked_page(page, None)
        )

    def test_detached_frame_is_ignored(self):
        page = types.SimpleNamespace(
            frames=[FakeFrame(fail=True), FakeFrame("Markets")]
        )
        response = types.SimpleNamespace(status=200)
        self.assertIsNone(dify_report.detect_blocked_page(page, response))


class WaybackSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 25, 9, 30, tzinfo=timezone.utc)
        clock = mock.patch.object(news_screenshots, "datetime", wraps=datetime)
        self.addCleanup(clock.stop)
        clock.start().now.return_value = self.now

    def call(self, payload, captures=()):
        def fake_get(url, **_kwargs):
            if url == dify_report.WAYBACK_AVAILABLE_API:
                return FakeResponse(payload)
            self.assertEqual(url, dify_report.WAYBACK_CDX_API)
            return FakeResponse(cdx_payload(captures, now=self.now))

        with mock.patch.object(
            news_screenshots.requests, "get", side_effect=fake_get,
        ):
            return dify_report.get_wayback_snapshot(
                "wsj.com", "https://www.wsj.com/", max_age_hours=36
            )

    def test_builds_toolbar_free_url(self):
        url, snapshot_time = self.call(snapshot_payload(5, now=self.now))
        self.assertTrue(url.startswith("https://web.archive.org/web/"))
        self.assertIn("if_/https://www.wsj.com/", url)
        self.assertLess(
            self.now - snapshot_time, timedelta(hours=6)
        )

    def test_stale_snapshot_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "超過上限 36 小時"):
            self.call(
                snapshot_payload(50, now=self.now),
                captures=[(50, "200", "text/html")],
            )

    def test_fresh_canonical_fallback_can_replace_stale_bare_domain_snapshot(self):
        def fetch(url, *, params, **_):
            if url == news_screenshots.WAYBACK_CDX_API:
                return FakeResponse(cdx_payload([(50, "200", "text/html")], now=self.now))
            hours = 50 if params["url"] == "barrons.com" else 2
            return FakeResponse(snapshot_payload(hours, now=self.now))
        with mock.patch.object(news_screenshots.requests, "get", side_effect=fetch):
            url, captured = news_screenshots.get_wayback_snapshot(
                "barrons.com", "https://www.barrons.com/", max_age_hours=36)
        self.assertEqual(captured, self.now - timedelta(hours=2))
        self.assertIn("if_/https://www.barrons.com/", url)
        self.assertEqual(news_screenshots._navigation_failure(
            "Wayback 最近存檔已是 52.7 小時前，超過上限 36 小時"), "archive-too-old")

    def test_missing_or_bad_snapshot_rejected(self):
        with self.assertRaises(RuntimeError):
            self.call({"archived_snapshots": {}})
        with self.assertRaises(RuntimeError):
            self.call(snapshot_payload(1, status="404"))
        with self.assertRaises(RuntimeError):
            self.call(snapshot_payload(1, available=False))

    def test_uses_newest_valid_html_skipping_newer_bad_captures(self):
        # CDX 的列順序不保證是由新到舊；最近一筆是空的 204 存檔。
        captures = [
            (5, "200", "text/html"),
            (1, "204", "text/html"),
            (3, "200", "text/html"),
            (2, "200", "application/pdf"),
        ]
        with mock.patch.object(
            news_screenshots.requests, "get",
            return_value=FakeResponse(cdx_payload(captures, now=self.now)),
        ) as get, mock.patch("builtins.print") as log:
            url, snapshot_time = dify_report.get_wayback_snapshot(
                "wsj.com", "https://www.wsj.com/", max_age_hours=36
            )

        self.assertEqual(snapshot_time, self.now - timedelta(hours=3))
        self.assertEqual(
            url, "https://web.archive.org/web/20261025063000if_/https://www.wsj.com/"
        )
        get.assert_called_once_with(
            dify_report.WAYBACK_CDX_API,
            params={
                "url": "wsj.com",
                "from": "20261023213000",
                "to": "20261025093000",
                "output": "json",
                "fl": "timestamp,statuscode,mimetype",
            },
            timeout=30,
        )
        logs = "\n".join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn("20261025063000", logs)
        self.assertIn("略過 2 筆較新存檔", logs)
        self.assertIn("HTTP 204", logs)
        self.assertIn("mimetype application/pdf", logs)

    def test_barrons_refused_index_never_retries_or_falls_back(self):
        for status in (401, 403, 429):
            for position in range(3):  # CDX, available, or existing canonical fallback
                with self.subTest(status=status, position=position):
                    replies = [FakeResponse(cdx_payload([], now=self.now)),
                               FakeResponse(snapshot_payload(90, now=self.now))][:position]
                    with mock.patch.object(news_screenshots.requests, "get",
                                           side_effect=[*replies, FakeResponse(status=status)]) as get, \
                         mock.patch.object(news_screenshots.time, "sleep") as sleep:
                        with self.assertRaisesRegex(news_screenshots.ArchiveAccessRefused, str(status)):
                            news_screenshots.get_wayback_snapshot("barrons.com", "https://www.barrons.com/")
                        self.assertEqual(get.call_count, position + 1)
                        sleep.assert_not_called()

    def test_capture_at_max_age_is_accepted(self):
        with mock.patch.object(news_screenshots, "WAYBACK_MAX_AGE_HOURS", 12):
            with mock.patch.object(
                news_screenshots.requests, "get",
                return_value=FakeResponse(cdx_payload(
                    [(12, "200", "text/html")], now=self.now
                )),
            ) as get:
                _, snapshot_time = dify_report.get_wayback_snapshot(
                    "wsj.com", "https://www.wsj.com/"
                )
        self.assertEqual(snapshot_time, self.now - timedelta(hours=12))
        self.assertEqual(get.call_args.kwargs["params"]["from"], "20261024213000")

    def test_cdx_error_retries_then_falls_back_to_available(self):
        with mock.patch.object(
            news_screenshots.requests, "get", side_effect=[
                FakeResponse(status=503),
                news_screenshots.requests.Timeout("CDX timeout"),
                FakeResponse(status=503),
                FakeResponse(snapshot_payload(5, now=self.now)),
            ],
        ) as get, mock.patch.object(news_screenshots.time, "sleep") as sleep:
            url, snapshot_time = dify_report.get_wayback_snapshot(
                "wsj.com", "https://www.wsj.com/", max_age_hours=36
            )

        self.assertEqual(snapshot_time, self.now - timedelta(hours=5))
        self.assertIn("20261025043000if_/https://www.wsj.com/", url)
        self.assertEqual(
            [call.args[0] for call in get.call_args_list],
            [dify_report.WAYBACK_CDX_API] * 3 + [dify_report.WAYBACK_AVAILABLE_API],
        )
        self.assertTrue(all(
            call.kwargs["timeout"] == 30 for call in get.call_args_list
        ))
        self.assertEqual(sleep.call_args_list, [mock.call(5), mock.call(5)])

    def test_cdx_retry_success_does_not_call_available(self):
        with mock.patch.object(
            news_screenshots.requests, "get", side_effect=[
                FakeResponse(status=503),
                FakeResponse(cdx_payload([(2, "200", "text/html")], now=self.now)),
            ],
        ) as get, mock.patch.object(news_screenshots.time, "sleep") as sleep:
            _, snapshot_time = dify_report.get_wayback_snapshot(
                "wsj.com", "https://www.wsj.com/", max_age_hours=36
            )
        self.assertEqual(snapshot_time, self.now - timedelta(hours=2))
        self.assertEqual(get.call_count, 2)
        self.assertTrue(all(
            call.args[0] == dify_report.WAYBACK_CDX_API for call in get.call_args_list
        ))
        sleep.assert_called_once_with(5)

    def test_unusable_cdx_captures_fall_back_to_available(self):
        _, snapshot_time = self.call(
            snapshot_payload(5, now=self.now),
            captures=[(1, "204", "text/html"), (2, "200", "application/json")],
        )
        self.assertEqual(snapshot_time, self.now - timedelta(hours=5))


class SequencedPage(FakePage):
    """第一次造訪（WSJ）顯示驗證頁，第二次（Barron's）顯示正常頁。"""

    def __init__(self, first_is_blocked=True):
        super().__init__([])
        self.visit = 0
        self.first_is_blocked = first_is_blocked

    def goto(self, url, **kwargs):
        self.visit += 1
        self.goto_urls.append(url)

        if self.visit == 1 and self.first_is_blocked:
            self.frames = [FakeFrame("Verification Required")]
        else:
            self.frames = [FakeFrame("Top stories")]

        return types.SimpleNamespace(status=200)


class CaptureFlowTest(unittest.TestCase):
    def capture(self, page, state=None, *, now=None):
        with mock.patch.object(
            news_screenshots, "sync_playwright", fake_playwright(page)
        ), mock.patch.object(
            news_screenshots.requests, "get",
            return_value=FakeResponse(cdx_payload([(2, "200", "text/html")])),
        ), mock.patch.object(
            news_screenshots, "publish_screenshots"
        ) as publish, mock.patch.object(news_screenshots.os, "makedirs"):
            captured, failures = dify_report.capture_and_upload_screenshots(state, now=now)

        return captured, failures, publish

    def test_blocked_wsj_is_reported_and_not_sent(self):
        page = SequencedPage()
        captured, failures, publish = self.capture(page)

        self.assertEqual([c["name"] for c in captured], ["Barron's"])
        self.assertEqual([f["name"] for f in failures], ["WSJ"])
        # 驗證頁沒有被截圖，只截了 Barron's 一張，且是 JPEG
        self.assertEqual(len(page.screenshots), 1)
        self.assertEqual(page.screenshots[0]["type"], "jpeg")
        # 截圖本身不發佈；去重複與發佈由 capture_prepare_and_publish 負責
        publish.assert_not_called()

    def test_wsj_goes_through_wayback(self):
        page = SequencedPage(first_is_blocked=False)
        captured, failures, _ = self.capture(page)

        self.assertEqual([c["name"] for c in captured], ["WSJ", "Barron's"])
        self.assertEqual(failures, [])
        self.assertTrue(
            page.goto_urls[0].startswith("https://web.archive.org/web/")
        )
        # 2026-11-05 起 Barron's 直接連線回 401，比照 WSJ 改截 Wayback
        self.assertTrue(
            page.goto_urls[1].startswith("https://web.archive.org/web/")
        )
        self.assertTrue(page.goto_urls[1].endswith("if_/https://www.barrons.com/"))
        self.assertTrue(all(c.get("snapshot") for c in captured))

    def test_reset_retries_once_with_next_valid_capture_and_dates_actual_replay(self):
        class Reset(FakePage):
            def goto(self, url, **kwargs):
                response = super().goto(url, **kwargs)
                if len(self.goto_urls) == 2:
                    raise RuntimeError("Page.goto: NS_ERROR_NET_RESET")
                return response

        page = Reset([FakeFrame("Top stories")])
        rows = cdx_payload([(2, "200", "text/html"), (3, "401", "text/html"),
                            (4, "200", "text/html"), (37, "200", "text/html")])
        with mock.patch.object(news_screenshots, "sync_playwright", fake_playwright(page)), \
             mock.patch.object(news_screenshots.requests, "get", return_value=FakeResponse(rows)), \
             mock.patch.object(news_screenshots.time, "sleep") as delay:
            captured, failures = dify_report.capture_and_upload_screenshots()
        self.assertFalse(failures)
        delay.assert_called_once_with(5)
        self.assertEqual(len(page.goto_urls), 3)
        self.assertIn(rows[3][0], page.goto_urls[2])
        self.assertEqual(datetime.fromisoformat(captured[1]["snapshot"]).strftime("%Y%m%d%H%M%S"), rows[3][0])

        with tempfile.TemporaryDirectory() as tmp:
            for item in captured:
                image = Path(tmp) / (item["name"] + ".jpg")
                image.write_bytes(item["snapshot"].encode())
                item["path"] = str(image)
            state = {"version": 1, "sources": {"Barron's": {"failStreak": 3}}}
            news_screenshots.prepare_news_items(captured, failures, datetime.now(timezone.utc), state, news_dir=tmp)
            path = Path(tmp) / "state.json"
            news_screenshots.save_news_state(state, path)
            saved = news_screenshots.load_news_state(path)["sources"]["Barron's"]
            self.assertEqual(saved["failStreak"], 0)
            self.assertEqual(saved["snapshot"], captured[1]["snapshot"])

    def test_wayback_canonical_homepages_only_no_login_or_direct_retry(self):
        class Redirect(FakePage):
            suffix = ""
            @property
            def url(self):
                return super().url.replace("if_/https://www.", "/http://").rstrip("/") + self.suffix

        page = Redirect([FakeFrame("Top stories")])
        self.assertEqual(len(self.capture(page)[0]), 2)
        for suffix in (".example.org", "/subscribe", "/login", "?redirect=blocked"):
            page.suffix = suffix
            captured, failures, _ = self.capture(page)
            self.assertFalse(captured)
            self.assertEqual(len(failures), 2)
            self.assertEqual(news_screenshots._navigation_failure(failures[0]["reason"]), "replay-url")
        with mock.patch.object(news_screenshots, "get_wayback_snapshot", side_effect=RuntimeError("unavailable")):
            offline = FakePage([])
            self.assertFalse(self.capture(offline)[0])
            self.assertEqual(offline.goto_urls, [])

    def test_timeout_bounded_and_denials_or_expired_replay_do_not_retry(self):
        page = FakePage([FakeFrame("Top stories")])
        with mock.patch.object(page, "goto", side_effect=RuntimeError("Page.goto: Timeout 90000ms")) as visit, \
             mock.patch.object(news_screenshots.time, "sleep"):
            captured, failures, _ = self.capture(page)
        self.assertEqual((captured, len(failures), visit.call_count), ([], 2, 4))
        denied = FakePage([], status=403)
        self.assertFalse(self.capture(denied)[0])
        self.assertEqual(len(denied.goto_urls), 2)

        class OldRedirect(FakePage):
            @property
            def url(self):
                return super().url.replace(super().url.split("/")[4][:14], "20200101120000")
        redirected = OldRedirect([FakeFrame("Top stories")])
        self.assertFalse(self.capture(redirected)[0])
        self.assertEqual(len(redirected.goto_urls), 2)
        current = {"sources": {"Barron's": {"snapshot": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}}}
        captured, failed, _ = self.capture(FakePage([]), current)
        self.assertEqual([row["name"] for row in captured], ["WSJ"])
        self.assertIn("早於上次", failed[0]["reason"])

    def test_http_status_from_actual_capture_distinguishes_refusal_missing_and_rate_limit(self):
        cases = (
            (401, "", "access-denied", "擷取遭來源拒絕"),
            (403, "", "access-denied", "擷取遭來源拒絕"),
            (404, "", "replay-no-resource", "找不到可回放的頁面"),
            (410, "", "replay-no-resource", "找不到可回放的頁面"),
            (429, "", "replay-rate-limited", "回放來源暫時限制請求"),
            (503, "", "capture-failed", "擷取失敗"),
            (200, "Verification Required", "access-denied", "擷取遭來源拒絕"),
        )
        now = datetime(2026, 12, 18, 10, tzinfo=timezone.utc)
        old_snapshot = "2026-12-07T12:00:00+00:00"
        for status, content, code, label in cases:
            with self.subTest(status=status, content=content):
                state = {"sources": {"WSJ": {"snapshot": old_snapshot}}}
                for attempt in range(1, 8):
                    page = FakePage([FakeFrame(content)], status=status)
                    slot = now + timedelta(days=4 * attempt)  # independent scheduled attempts, outside cooldown
                    captured, failures, publish = self.capture(page, state, now=slot)
                    self.assertEqual((captured, len(failures), len(page.goto_urls)), ([], 2, 2))
                    self.assertEqual(page.screenshots, [])
                    publish.assert_not_called()
                    send, notices = news_screenshots.prepare_news_items(captured, failures, slot, state)
                    self.assertEqual(send, [])
                    self.assertEqual(state["sources"]["WSJ"]["snapshot"], old_snapshot)
                    notice = next(item for item in notices if item["name"] == "WSJ")
                    self.assertEqual((notice["failureCode"], notice["streak"]), (code, attempt))
                    detail = f"（{label}）" if attempt == 1 else f"（{label}，已連續 7 次）" if attempt == 7 else ""
                    self.assertEqual(dify_report.no_news_lines([notice]),
                                     f"📰 WSJ：未取得新截圖{detail}；原站 https://www.wsj.com/")

    def test_unscrollable_page_is_rejected(self):
        page = FakePage([FakeFrame("Top stories")], scroll_y=0)
        captured, failures, _ = self.capture(page)

        self.assertEqual(captured, [])
        self.assertEqual(len(failures), 2)
        self.assertEqual(page.screenshots, [])


class BarronsPauseTest(unittest.TestCase):
    def test_scheduled_entry_skips_index_browser_and_notifications_then_recovers(self):
        start = datetime(2026, 12, 28, 9, 32, tzinfo=timezone.utc)
        old = {"failStreak": 4, "failureCode": "archive-too-old", "lastFailure": start.isoformat(),
               "sentAt": "2026-12-23T09:40:15+00:00", "snapshot": "2026-12-22T01:09:20+00:00"}
        class Page(FakePage):
            def screenshot(self, **kw):
                super().screenshot(**kw)
                Path(kw["path"]).write_bytes(kw["path"].encode())

        def run(hours, available):
            slot = start + timedelta(hours=hours)
            page = Page([FakeFrame("News")])
            lookups = []
            def get(url, *, params, **kw):
                lookups.append((params["url"], url))
                if not available and "barrons" in params["url"]:
                    return FakeResponse(status=503)
                return FakeResponse(cdx_payload([(1, "200", "text/html")], now=slot))
            with mock.patch.object(news_screenshots, "datetime", wraps=datetime) as clock, \
                 mock.patch.object(news_screenshots, "sync_playwright", fake_playwright(page)), \
                 mock.patch.object(news_screenshots.requests, "get", side_effect=get), \
                 mock.patch.object(news_screenshots.time, "sleep") as sleep, \
                 mock.patch.object(news_screenshots, "publish_screenshots"):
                clock.now.return_value = slot
                send, notices = news_screenshots.capture_prepare_and_publish(slot)
            sleep.assert_not_called()
            self.assertIn(("wsj.com", news_screenshots.WAYBACK_CDX_API), lookups)
            return (news_screenshots.load_news_state()["sources"]["Barron's"],
                    [url for host, url in lookups if "barrons" in host],
                    [url for url in page.goto_urls if "barrons" in url],
                    [i["name"] for i in send], [n for n in notices if n["name"] == "Barron's"])

        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            news_screenshots.save_news_state({"version": 1, "sources": {"Barron's": old.copy()}})
            current, calls, visits, send, notices = run(24, False)
            self.assertEqual((current, calls, visits, send, notices), (old, [], [], ["WSJ"], []))
            current, calls, visits, send, notices = run(72, False)
            self.assertEqual(calls, [news_screenshots.WAYBACK_CDX_API, news_screenshots.WAYBACK_AVAILABLE_API])
            self.assertEqual((current["failStreak"], visits, send, notices[0]["reason"]), (5, [], [], "failed"))
            self.assertEqual((current["sentAt"], current["snapshot"]), (old["sentAt"], old["snapshot"]))
            self.assertEqual(run(143, True), (current, [], [], [], []))  # skips must not slide the timeout
            fixed, calls, visits, send, notices = run(144, True)
            self.assertEqual((fixed["failStreak"], len(calls), len(visits), send, notices),
                             (0, 1, 1, ["Barron's"], []))
            same, calls, _, send, notices = run(168, True)
            self.assertEqual((len(calls), send, notices[0]["reason"]), (1, [], "same"))
            self.assertEqual(same["sentAt"], fixed["sentAt"])  # success != re-sending an identical picture
            self.assertGreater(same["lastCaptureAt"], same["sentAt"])
            self.assertGreater(same["lastCaptureSnapshot"], same["snapshot"])

    def test_refusal_pauses_immediately_transient_needs_two_attempts(self):
        last = "2026-12-28T09:32:00+00:00"
        for code in ("access-denied", "replay-rate-limited", "timeout", "archive-too-old"):
            row = {"lastFailure": last, "failureCode": code, "failStreak": 1}
            self.assertEqual(bool(news_screenshots.barrons_next_probe(row)), code in {"access-denied", "replay-rate-limited"})
            self.assertEqual(news_screenshots.barrons_next_probe({**row, "failStreak": 2}),
                             datetime.fromisoformat(last) + timedelta(hours=72))
            self.assertIsNone(news_screenshots.barrons_next_probe({**row, "failStreak": 0}))


class LineMessagesTest(unittest.TestCase):
    URLS = ["https://x/wsj.jpg?v=1", "https://x/barrons.jpg?v=1"]

    def test_text_plus_images_is_two_messages(self):
        messages = dify_report.build_line_messages("report", self.URLS)
        self.assertEqual([m["type"] for m in messages], ["text", "flex"])
        images = messages[1]["contents"]["body"]["contents"]
        self.assertEqual([i["url"] for i in images], self.URLS)

    def test_no_images_is_one_message(self):
        messages = dify_report.build_line_messages("report", [None])
        self.assertEqual([m["type"] for m in messages], ["text"])

    def test_plain_image_fallback(self):
        messages = dify_report.build_line_messages(
            "report", self.URLS, as_flex=False
        )
        self.assertEqual(
            [m["type"] for m in messages], ["text", "image", "image"]
        )

    def test_news_module_exposes_no_direct_line_sender(self):
        self.assertFalse(hasattr(dify_report, "send_line_report"))
        self.assertFalse(hasattr(dify_report, "push_line_messages"))


if __name__ == "__main__":
    unittest.main()


class DifyDailyBuildTests(unittest.TestCase):
    def test_hard_build_failure_returns_nonzero_and_does_not_leak_upstream_error(self):
        with mock.patch.object(dify_report, "build_daily_dify", side_effect=RuntimeError("private-fixture")), \
             mock.patch("builtins.print") as output:
            self.assertEqual(dify_report.main(), 1)
        self.assertIn("RuntimeError", str(output.mock_calls))
        self.assertNotIn("private-fixture", str(output.mock_calls))

    def test_failed_translation_cannot_stage_a_news_or_image_push(self):
        screenshot = {"url": "https://images.example.invalid/sample.jpg", "name": "Sample"}
        with mock.patch.multiple(
            dify_report,
            capture_prepare_and_publish=mock.Mock(return_value=([screenshot], [])),
            fetch_yahoo_realtime_trending=mock.Mock(return_value=""),
            fetch_us_rates_report=mock.Mock(return_value=""),
            run_dify_workflow=mock.Mock(side_effect=RuntimeError("fixture")),
            insert_rates_below_trending=mock.Mock(side_effect=lambda text, rates: text),
            save_trending_stocks=mock.Mock(return_value=True),
            stage_news=mock.DEFAULT,
        ) as patched:
            self.assertEqual(dify_report.main(), 0)
        patched["stage_news"].assert_not_called()


class PublishScreenshotsTest(unittest.TestCase):
    ITEMS = [{"name": "WSJ", "path": "docs/wsj.jpg", "url": None,
              "publish_path": "docs/news/wsj-20261106-0123456789ab.jpg"}]

    def publish(self, env, returncode=0):
        calls = []

        def fake_run(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return types.SimpleNamespace(returncode=returncode)

        items = [dict(item) for item in self.ITEMS]

        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(news_screenshots.subprocess, "run", fake_run):
            dify_report.publish_screenshots(items)

        return items, calls

    def test_generated_mode_publishes_via_script_and_uses_generated_url(self):
        items, calls = self.publish({
            "GENERATED_BRANCH_MODE": "1",
            "GITHUB_REPOSITORY": "o/r",
        })

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1:], [
            "scripts/generated_branch.py", "publish", "screenshots",
        ])
        # 專屬檔名、不帶 ?v=：舊 LINE 訊息重新讀取時仍是當天那張
        self.assertEqual(
            items[0]["url"],
            "https://raw.githubusercontent.com/o/r/generated/docs/news/wsj-20261106-0123456789ab.jpg",
        )

    def test_generated_mode_failure_omits_image_url(self):
        items, _ = self.publish(
            {"GENERATED_BRANCH_MODE": "1", "GITHUB_REPOSITORY": "o/r"},
            returncode=1,
        )
        self.assertIsNone(items[0]["url"])

    def test_normal_mode_pushes_current_branch(self):
        items, calls = self.publish({
            "GENERATED_BRANCH_MODE": "0",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_REF_NAME": "main",
        })

        self.assertTrue(any(c[:2] == ["git", "push"] for c in calls))
        self.assertIn("/o/r/main/docs/news/wsj-20261106-0123456789ab.jpg", items[0]["url"])
        self.assertIn(["git", "add", "-A", "-f", "--", "docs/news"], calls)


class NewsDedupTest(unittest.TestCase):
    """截圖缺少或重複時顯示實際狀態，不誤稱沒有新聞。"""

    NOW = datetime(2026, 11, 6, 9, 30, tzinfo=timezone.utc)

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.news = os.path.join(self.root, "news")

    def shot(self, name, content):
        path = os.path.join(self.root, f"{name}.jpg")
        with open(path, "wb") as f:
            f.write(content)
        return path

    def prepare(self, captured, failures, state, now=None):
        return dify_report.prepare_news_items(captured, failures, now or self.NOW, state, news_dir=self.news)

    def test_new_image_gets_an_immutable_dated_fingerprint_name(self):
        state = {"version": 1, "sources": {}}
        item = {"name": "Barron's", "path": self.shot("barrons", b"day1"), "url": None, "snapshot": "x"}
        send, no_news = self.prepare([item], [], state)
        self.assertEqual(no_news, [])
        self.assertEqual(len(send), 1)
        digest = dify_report.file_sha256(item["path"])
        expected = f"{self.news}/barrons-20261106-{digest[:12]}.jpg"
        self.assertEqual(send[0]["publish_path"], expected)
        with open(expected, "rb") as f:
            self.assertEqual(f.read(), b"day1")
        self.assertEqual(state["sources"]["Barron's"]["sha256"], digest)
        self.assertEqual(state["sources"]["Barron's"]["failStreak"], 0)

    def test_identical_image_is_not_sent_again(self):
        state = {"version": 1, "sources": {}}
        first = {"name": "WSJ", "path": self.shot("wsj", b"same"), "url": None}
        self.prepare([first], [], state)
        send, no_news = self.prepare([dict(first)], [], state, self.NOW + timedelta(days=1))
        self.assertEqual(send, [])
        self.assertEqual(no_news, [{"name": "WSJ", "reason": "same", "streak": 0}])
        self.assertEqual(dify_report.no_news_lines(no_news),
                         "📰 WSJ：截圖與上次相同，未重送；原站 https://www.wsj.com/")

    def test_failed_transport_does_not_publish_raw_errors_or_advance_snapshot(self):
        old = {"snapshot": "2026-11-05T11:00:00Z", "sentAt": "2026-11-05T13:00:00Z"}
        state = {"sources": {"Barron's": dict(old)}}
        send, no_news = self.prepare([], [{"name": "Barron's", "reason": "NS_ERROR_NET_RESET private-detail"}], state)
        self.assertEqual(send, [])
        self.assertNotIn("private-detail", json.dumps(state))
        self.assertEqual(state["sources"]["Barron's"], {**old, "lastFailure": self.NOW.isoformat(),
                                                       "failureCode": "connection-reset", "failStreak": 1})
        message = dify_report.no_news_lines(no_news)
        self.assertEqual(message, "📰 Barron's：未取得新截圖（連線重設）；原站 https://www.barrons.com/")
        self.assertNotIn("private-detail", message)

    def test_changed_image_is_sent_with_a_new_name_and_old_file_kept(self):
        state = {"version": 1, "sources": {}}
        path = self.shot("wsj", b"day1")
        first, _ = self.prepare([{"name": "WSJ", "path": path, "url": None}], [], state)
        self.shot("wsj", b"day2")
        second, _ = self.prepare([{"name": "WSJ", "path": path, "url": None}], [], state, self.NOW + timedelta(days=1))
        self.assertNotEqual(first[0]["publish_path"], second[0]["publish_path"])
        self.assertTrue(os.path.exists(first[0]["publish_path"]))
        self.assertIn("-20261107-", second[0]["publish_path"])

    def test_failures_count_consecutive_days_and_notice_only_on_day_one_and_seven(self):
        state = {"version": 1, "sources": {}}
        lines = []
        for day in range(1, 9):
            _, no_news = self.prepare([], [{"name": "Barron's", "reason": "網站回傳防機器人驗證頁：HTTP 401"}], state,
                                      self.NOW + timedelta(days=day))
            lines.append(dify_report.no_news_lines(no_news))
        self.assertIn("擷取遭來源拒絕", lines[0])
        self.assertNotIn("連續", lines[0])
        self.assertTrue(all(line == "📰 Barron's：未取得新截圖；原站 https://www.barrons.com/"
                            for line in lines[1:6] + lines[7:]))
        self.assertIn("已連續 7 次", lines[6])
        # 恢復成功後連續失敗歸零
        item = {"name": "Barron's", "path": self.shot("barrons", b"back"), "url": None}
        self.prepare([item], [], state)
        self.assertEqual(state["sources"]["Barron's"]["failStreak"], 0)

    def test_timeout_and_expiry_do_not_claim_news_absence_or_a_block(self):
        for raw, detail in (("Page.goto: Timeout exceeded", "連線逾時"),
                            ("Wayback 回放時間超出範圍", "近期存檔已過期"),
                            ("網站回傳防機器人驗證頁：HTTP 503", "擷取失敗"),
                            ("私有輸出和網址 https://example.invalid/secret", "擷取失敗")):
            with self.subTest(raw=raw):
                send, notices = self.prepare([], [{"name": "WSJ", "reason": raw}], {"sources": {}})
                self.assertEqual(send, [])
                line = dify_report.no_news_lines(notices)
                self.assertEqual(line, f"📰 WSJ：未取得新截圖（{detail}）；原站 https://www.wsj.com/")
                for forbidden in ("今日無新聞", "遭來源拒絕", raw, "example.invalid"):
                    self.assertNotIn(forbidden, line)

    def test_prune_keeps_recent_and_unrelated_files(self):
        os.makedirs(self.news)
        names = ["wsj-20261006-aaaaaaaaaaaa.jpg", "wsj-20261007-bbbbbbbbbbbb.jpg",
                 "wsj-20261106-cccccccccccc.jpg", "keep-me.jpg"]
        for name in names:
            open(os.path.join(self.news, name), "wb").close()
        removed = dify_report.prune_news_files(self.NOW, self.news, keep_days=30)
        self.assertEqual(removed, [f"{self.news}/wsj-20261006-aaaaaaaaaaaa.jpg"])
        self.assertEqual(sorted(os.listdir(self.news)), sorted(names[1:]))

    def test_state_roundtrip_and_corrupt_state_starts_fresh(self):
        path = os.path.join(self.root, "state.json")
        dify_report.save_news_state({"version": 1, "sources": {"WSJ": {"sha256": "x"}}}, path)
        self.assertEqual(dify_report.load_news_state(path)["sources"]["WSJ"]["sha256"], "x")
        with open(path, "w") as f:
            f.write("{broken")
        self.assertEqual(dify_report.load_news_state(path), {"version": 1, "sources": {}})

    def test_full_flow_publishes_state_even_without_new_images(self):
        old_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old_cwd)
        os.makedirs("docs")
        with open("docs/wsj.jpg", "wb") as f:
            f.write(b"wsj")
        captured = [{"name": "WSJ", "path": "docs/wsj.jpg", "url": None}]
        failures = [{"name": "Barron's", "reason": "HTTP 401"}]
        with mock.patch.object(news_screenshots, "capture_and_upload_screenshots",
                               return_value=(captured, failures)), \
             mock.patch.object(news_screenshots, "publish_screenshots") as publish:
            send, no_news = dify_report.capture_prepare_and_publish(self.NOW)
            self.assertEqual([i["name"] for i in send], ["WSJ"])
            self.assertTrue(os.path.exists(send[0]["publish_path"]))
            self.assertEqual([n["name"] for n in no_news], ["Barron's"])
            publish.assert_called_once_with(send)
            # 隔天同一張 WSJ：不送圖，但仍發佈狀態檔
            send2, no_news2 = dify_report.capture_prepare_and_publish(self.NOW + timedelta(days=1))
        self.assertEqual(send2, [])
        self.assertEqual([(n["name"], n["reason"]) for n in no_news2], [("WSJ", "same"), ("Barron's", "failed")])
        self.assertEqual(publish.call_count, 2)
        state = dify_report.load_news_state()
        self.assertEqual(state["sources"]["Barron's"]["failStreak"], 2)


class NewsDigestTest(unittest.TestCase):
    def test_connection_reset_stages_no_new_image_separately_from_a_duplicate(self):
        now = datetime(2026, 12, 18, 9, 28, tzinfo=timezone.utc)
        for same_image in (True, False):
            with self.subTest(same_image=same_image), tempfile.TemporaryDirectory() as tmp, chdir(tmp):
                digest = Path("docs/report/news-digest.json")
                digest.parent.mkdir(parents=True)
                previous = b'{"latest":{"screenshots":[{"file":"old.jpg"}]}}'
                digest.write_bytes(previous)
                unchanged = Path("barrons.jpg")
                unchanged.write_bytes(b"synthetic-repeat")
                state = {"sources": {"Barron's": {"sha256": dify_report.file_sha256(unchanged)}}}
                screenshots = [{"name": "Barron's", "path": str(unchanged), "url": None}] if same_image else []
                failures = [{"name": "WSJ", "reason": "Page.goto: NS_ERROR_NET_RESET private-detail"}]
                if not same_image:
                    failures.append({"name": "Barron's", "reason": "Page.goto: Timeout exceeded"})
                captured, notices = dify_report.prepare_news_items(screenshots, failures, now, state)
                with mock.patch.multiple(
                    dify_report,
                    capture_prepare_and_publish=mock.Mock(return_value=(captured, notices)),
                    fetch_yahoo_realtime_trending=mock.Mock(return_value="NVDA"),
                    fetch_us_rates_report=mock.Mock(return_value=""),
                    run_dify_workflow=mock.DEFAULT,
                    intended_day=mock.Mock(return_value=now.date()),
                    stage_news=mock.DEFAULT,
                ) as patched, mock.patch("report_line_messages.push_line_messages") as push:
                    self.assertEqual(dify_report.main(), 0)
                self.assertEqual(captured, [])
                self.assertEqual(state["sources"]["WSJ"]["failureCode"], "connection-reset")
                patched["run_dify_workflow"].assert_not_called()
                push.assert_not_called()
                patched["stage_news"].assert_not_called()
                status_text = dify_report.no_news_lines(notices)
                self.assertIn("WSJ：未取得新截圖（連線重設）；原站 https://www.wsj.com/", status_text)
                barrons = "截圖與上次相同，未重送" if same_image else "未取得新截圖（連線逾時）"
                self.assertIn(f"Barron's：{barrons}；原站 https://www.barrons.com/", status_text)
                for forbidden in ("old.jpg", "今日無新聞", "遭來源拒絕", "private-detail"):
                    self.assertNotIn(forbidden, status_text)
                self.assertEqual(digest.read_bytes(), previous)

    def test_public_news_uses_daily_source_before_line_only_enrichment(self):
        from breakout_alert.account_permissions import DEFAULT_ADMIN_LINE_ID as owner
        import yaml
        workflow = yaml.safe_load((Path(ROOT) / ".github/workflows/schedule.yml").read_text())
        steps = {row["name"]: row for row in workflow["jobs"]["build"]["steps"] if "name" in row}
        self.assertEqual(steps["Run Dify Wall Street Report"]["env"]["SUPABASE_USER_ID"],
                         steps["Run Screener"]["env"]["SUPABASE_USER_ID"])

        for source, recipient, summary, publish in [
            (owner, "private-recipient", "新聞摘要", True),
            ("", owner, "新聞摘要", True),
            ("non-owner", owner, "新聞摘要", False),
            ("", "", "新聞摘要", False),
            (owner, "private-recipient", None, False),
        ]:
            with self.subTest(publish=publish), tempfile.TemporaryDirectory() as tmp, chdir(tmp), \
                 mock.patch.dict(os.environ, {"ADMIN_LINE_USER_ID": owner, "SUPABASE_USER_ID": source}), \
                 mock.patch("dify_config.LINE_USER_ID", recipient), mock.patch("dify_config.LINE_ACCESS_TOKEN", "fixture"), \
                 mock.patch("news_screenshots.capture_prepare_and_publish", return_value=([{"name": "WSJ"}], [])), \
                 mock.patch("trending_stocks.fetch_yahoo_realtime_trending", return_value="NVDA"), \
                 mock.patch("us_rates_report.fetch_us_rates_report", return_value=""), \
                 mock.patch("dify_client.run_dify_workflow", return_value=summary,
                            side_effect=None if summary else RuntimeError("failed")), \
                 mock.patch("breakout_alert.atlas_links.plain_ticker_links", return_value="LINE-private-link"), \
                 mock.patch("report_line_messages.push_line_messages", side_effect=RuntimeError("offline")):
                with self.assertRaises(SystemExit) as recorded:
                    runpy.run_path(str(Path(ROOT) / "dify_report.py"), run_name="__main__")
                self.assertEqual(recorded.exception.code, 0)
                path = Path("docs/report/news-digest.json")
                self.assertEqual(path.exists(), publish)
                if publish:
                    digest = json.loads(path.read_text())
                    self.assertEqual(digest["latest"]["text"], "新聞摘要")
                    self.assertNotIn("private", path.read_text())

    def test_public_report_history_images_and_empty_retention(self):
        from breakout_alert.account_permissions import DEFAULT_ADMIN_LINE_ID
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"ADMIN_LINE_USER_ID": DEFAULT_ADMIN_LINE_ID}):
            root = Path(folder)
            news = root / "news"
            news.mkdir()
            path = root / "news-digest.json"
            image = news / "wsj-20261128-abc.jpg"
            image.write_bytes(b"fixture")
            now = datetime(2026, 11, 28, tzinfo=timezone.utc)
            item = {"name": "WSJ", "publish_path": str(image), "url": "https://example.invalid/image.jpg", "snapshot": now.isoformat()}
            state = {"sources": {"WSJ": {"file": str(image), "sentAt": now.isoformat()}}}
            def save(text, **kwargs):
                return dify_report.save_news_digest(text, [item], source_user_id=DEFAULT_ADMIN_LINE_ID, path=path,
                    news_dir=news, state=state, **kwargs)
            self.assertTrue(save("📰 Barron's：今日無新聞（網站擋下截圖）\n\n摘要\n\n📈 Atlas 圖表\nhttps://example.invalid", now=now))
            first = json.loads(path.read_text())["latest"]
            self.assertEqual(first["text"], "📰 Barron's：今日無新聞（網站擋下截圖）\n\n摘要")
            self.assertEqual(first["screenshots"], [{"source": "WSJ", "file": image.name, "snapshot": now.isoformat(), "sentAt": now.isoformat()}])
            raw = path.read_bytes()
            self.assertFalse(save("", now=now + timedelta(days=1)))
            self.assertEqual(path.read_bytes(), raw)
            self.assertFalse(dify_report.save_news_digest("private", [], source_user_id="private", path=path))
            self.assertEqual(path.read_bytes(), raw)
            image.unlink()
            self.assertTrue(save("new", now=now + timedelta(days=1)))
            value = json.loads(path.read_text())
            self.assertEqual(value["latest"]["screenshots"], [])
            self.assertEqual(value["history"][0]["screenshots"], [])
            self.assertTrue(save("later", now=now + timedelta(days=16)))
            self.assertEqual(json.loads(path.read_text())["history"], [])
