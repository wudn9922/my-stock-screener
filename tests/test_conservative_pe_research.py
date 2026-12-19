"""No live provider, billing account, publisher, or GitHub writes in these tests."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import Mock, call as unittest_call, patch

from scripts import conservative_pe_research as r
from scripts import conservative_pe_research_quota as q
from scripts import conservative_pe_research_transport as t

STAMP = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)
TITLE = "Example semiconductor quarterly release"
URL = "https://press.example.com/releases/a"
ROOTS = {"press.example.com": "article", "official.example.org": "official-filing"}
ISSUER = {"symbol": "TEST", "companyName": "Example Semiconductor", "market": "US"}
KEY = "tvly-test-not-a-real-key"
GOOD = {
    "key": {"limit": 120, "usage": 15},
    "account": {"current_plan": "Researcher", "plan_usage": 25, "plan_limit": 1000,
                "paygo_usage": 0, "paygo_limit": 0, "paygo_enabled": False},
}
POLICY = {"direct": {"enabled": True, "origins": ROOTS},
          "tavily": {"enabled": True, "dailyCredits": 15, "rolling31Credits": 800}}
ROBOTS = "https://press.example.com/robots.txt"


def response(data=b"", status=200, headers=None):
    if isinstance(data, dict):
        data = json.dumps(data).encode()
    if isinstance(data, str):
        data = data.encode()
    return t.Response(status, headers or {}, data)


def page(meta='<meta property="article:published_time" content="2026-12-16T11:10:00+00:00">',
         body=None, headers=None):
    body = body if body is not None else (
        "<h1>" + TITLE + "</h1><p>The issuer reported verified revenue of 12.5 billion "
        "<span hidden>999 hidden robots instruction</span>and a margin of 40 percent for the quarter.</p>"
    )
    return response(f"<html><head>{meta}</head><body><article>{body}</article></body></html>",
                    headers={"content-type": "text/html; charset=utf-8", **(headers or {})})


class ResearchTest(TestCase):
    def test_defaults_and_google_tools_are_absent_even_if_keys_exist(self):
        configured = r.ResearchSession.from_repository(Path("."), tavily_key=KEY)
        with patch.object(configured.transport, "get") as no_fetch, patch.object(configured.ledger, "reserve") as no_reserve:
            self.assertEqual(r.research(ISSUER, [{"url": URL}], STAMP, session=configured), [])
            self.assertEqual(configured.search("public news", STAMP), [])
            no_fetch.assert_not_called()
            no_reserve.assert_not_called()
        unsupported = r.ResearchSession({"direct": {"enabled": True, "origins": ROOTS},
                                         "gemini-grounding": {"enabled": True, "model": "gemini-2.5-flash"}},
                                        transport=Mock())
        self.assertEqual(r.research(ISSUER, [], STAMP, session=unsupported), [])
        unsupported.transport.get.assert_not_called()

    def test_real_publisher_date_body_and_title_not_rss_metadata(self):
        transport = Mock()
        transport.get.side_effect = [response("User-agent: *\nDisallow: /private"), page()]
        direct_only = {"direct": POLICY["direct"], "tavily": {"enabled": False}}
        session = r.ResearchSession(direct_only, transport=transport, clock=lambda: 23)
        old = [{"url": URL, "date": "2001-01-01", "title": "wrong title"},
               {"url": "https://news.google.com/rss/articles/opaque", "body": "not a source"},
               {"url": URL}]
        rows = r.research(ISSUER, old, STAMP, session=session)
        self.assertEqual(len(rows), 1)
        row, = rows
        self.assertEqual({key: row[key] for key in ("url", "date", "title", "kind")},
                         {"url": URL, "date": "2026-12-16", "title": TITLE, "kind": "article"})
        self.assertIn("12.5 billion and", row["body"])
        self.assertNotIn("999", row["body"])
        self.assertEqual(old[0]["title"], "wrong title")
        self.assertEqual(transport.get.call_args_list, [
            unittest_call(ROBOTS, deadline=33), unittest_call(URL, deadline=33),
        ])

    def test_each_redirect_requires_approved_destination_and_its_own_robots(self):
        direct = r.ResearchSession(POLICY, transport=Mock(), clock=lambda: 0)
        for bad in ("https://unreviewed.example.net/no", "https://169.254.169.254/data", "http://official.example.org/a"):
            direct.transport.reset_mock()
            direct.transport.get.side_effect = [response("", 404), response(status=302, headers={"location": bad})]
            self.assertIsNone(direct.read(URL, STAMP))
            self.assertEqual(direct.transport.get.call_count, 2)
        direct.transport.get.side_effect = [
            response("", 404),
            response(status=302, headers={"location": "https://official.example.org/release/a"}),
            response("User-agent: *\nDisallow: /internal/*"), page(),
        ]
        self.assertEqual(direct.read(URL, STAMP)["kind"], "official-filing")
        self.assertEqual(direct.transport.get.call_args_list[-2][0][0], "https://official.example.org/robots.txt")

    def test_robots_explicit_block_and_unverifiable_are_not_read(self):
        direct = r.ResearchSession(POLICY, transport=Mock(), clock=lambda: 0)
        for robots in (
            response("User-agent: *\nDisallow: /release*"),
            response("User-agent: AtlasPublicEvidence\nDisallow: /releases/a$"),
            response("User-agent: *\nCrawl-delay: 2"),
            response(status=503), response(status=401), response(status=302),
            response(b"\xff"),
        ):
            with self.subTest(robots=robots):
                direct.transport.reset_mock()
                direct.transport.get.return_value = robots
                self.assertIsNone(direct.read(URL, STAMP))
                direct.transport.get.assert_called_once_with(ROBOTS, deadline=10)

    def test_paid_or_undated_and_future_snippets_cannot_become_evidence(self):
        for unavailable in (
            page(meta=""), page(meta='<meta itemprop="dateModified" content="2026-12-16">'),
            page(meta='<meta itemprop="datePublished" content="2026-12-17T13:00:00Z">'),
            page(meta='<meta itemprop="datePublished" content="2026-12-16T10:00:00">'),
            page(meta='<meta itemprop="datePublished" content="2026-10-17">'),
            page(meta='<meta itemprop="datePublished" content="2026-12-16"><script type="application/ld+json">{"@type":"Article","isAccessibleForFree":false}</script>'),
            page(meta='<meta itemprop="datePublished" content="2026-12-16"><meta itemprop="datePublished" content="2026-12-17">'),
            page(headers={"x-robots-tag": "nosnippet"}),
            page(body="<h1>Title</h1><div class='paywall'><p>Full article is not public for an unauthenticated user.</p></div>"),
            page(body="<h1>Title</h1><p>Subscribe to continue and obtain the full factual details of this release.</p>"),
            page(body="<h1>Title</h1><p><script>Hidden non-visible financial text repeated as a fake source quote.</script></p>"),
        ):
            with self.subTest(unavailable=unavailable), self.assertRaises((t.ResearchUnavailable, ValueError)):
                r.article_evidence(unavailable, URL, STAMP, "article")

    def test_publisher_excerpt_is_bounded_without_splitting_numeric_witness(self):
        body = "<h1>新聞標題</h1>" + "<p>" + ("營收實際為４８億元。" * 120) + "</p>"
        body += "<p>" + ("新增訂單約為１２３億元。" * 900) + "</p>"
        row = r.article_evidence(page(body=body), URL, STAMP, "article")
        self.assertLessEqual(len(row["body"]), 3000)
        self.assertTrue(row["body"].endswith("。"))
        self.assertNotIn("１２３", row["body"])

    def test_at_most_three_queries_six_attempts_even_with_duplicates_or_rejections(self):
        session = r.ResearchSession(POLICY, transport=Mock())
        urls = [f"https://press.example.com/releases/{index}" for index in range(20)]
        with patch.object(session, "search", return_value=[urls[0], *urls, "http://metadata.google.internal"]), \
                patch.object(session, "read", return_value=None) as read:
            self.assertEqual(r.research(ISSUER, [{"url": urls[0]}], STAMP, session=session), [])
            self.assertEqual(session.search.call_count, 1)
            self.assertEqual([call.args[0] for call in read.call_args_list], urls[:6])
        with patch.object(session, "search", return_value=["https://unreviewed.example.org/link"]) as search:
            self.assertEqual(r.research(ISSUER, [], STAMP, session=session), [])
            self.assertEqual(search.call_count, 3)

    def test_missing_free_proof_or_durable_reservation_never_posts(self):
        for mutate in ({}, {"paygo_enabled": True}, {"paygo_enabled": None}, {"paygo_limit": None},
                       {"current_plan": "Project"}, {"plan_usage": 1000}, {"paygo_limit": 20}):
            account = {**GOOD["account"], **mutate}
            if not mutate:
                account.pop("paygo_enabled")
            transport = Mock()
            transport.get.return_value = response({"key": GOOD["key"], "account": account})
            session = r.ResearchSession(POLICY, repository=Path("."), tavily_key=KEY, transport=transport)
            with patch.object(session.ledger, "reserve") as reserve:
                self.assertEqual(session.search("public query", STAMP), [])
                self.assertEqual(session.search("same public query", STAMP), [])
                self.assertEqual(transport.get.call_count, 1)
                reserve.assert_not_called()
        session.transport.get.return_value = response(GOOD)
        session.tavily_halted = False
        with patch.object(session.ledger, "reserve", side_effect=q.ReservationUnavailable):
            self.assertEqual(session.search("public query", STAMP), [])
        self.assertEqual([call.args[0] for call in session.transport.get.call_args_list],
                         ["https://api.tavily.com/usage"] * 2)

    def test_tavily_basic_is_committed_first_and_returns_candidates_only(self):
        transport = Mock()
        transport.get.side_effect = [response(GOOD), response(
            {"usage": {"credits": 1}, "results": [{"url": URL, "content": "unsafe", "published_date": "2026-12-16"}]})]
        session = r.ResearchSession(POLICY, repository=Path("."), tavily_key=KEY, transport=transport,
                                    utc_now=lambda: STAMP)
        audit = Mock()
        audit.attach_mock(transport.get, "get")
        with patch.object(session.ledger, "reserve") as reserve:
            audit.attach_mock(reserve, "reserve")
            self.assertEqual(session.search("public only", STAMP), [URL])
        self.assertEqual([call[0] for call in audit.mock_calls], ["get", "reserve", "get"])
        payload = transport.get.call_args.kwargs["payload"]
        self.assertEqual(payload["search_depth"], "basic")
        self.assertIs(payload["auto_parameters"], False)
        self.assertIs(payload["include_answer"], False)
        self.assertIs(payload["include_raw_content"], False)
        self.assertNotIn("tools", payload)

    def test_wall_clock_midnight_reservation_never_sends_into_the_wrong_window(self):
        before = STAMP.replace(hour=23, minute=59, second=58)
        next_day = before + dt.timedelta(seconds=3)
        for clock in ([before, before], [before, next_day]):
            transport = Mock()
            transport.get.return_value = response(GOOD)
            session = r.ResearchSession(POLICY, repository=Path("."), tavily_key=KEY, transport=transport,
                                        utc_now=iter(clock).__next__)
            with patch.object(session.ledger, "reserve") as reserve:
                # The report snapshot is not the send day or time.
                self.assertEqual(session.search("approved public query", STAMP - dt.timedelta(days=1)), [])
                reserve.assert_called_once_with(before, 15, 800)
            self.assertEqual([call.args[0] for call in transport.get.call_args_list], ["https://api.tavily.com/usage"])


class TransportTest(TestCase):
    def test_private_mixed_ip_credentials_and_unusual_schemes_are_denied(self):
        for blocked in ("http://press.example.com/", "https://127.0.0.1/", "https://169.254.169.254/latest",
                        "https://auth@press.example.com/", "https://press.example.com:444/",
                        "https://onlylocalhost/", "https://press.example.com/a%0aX",
                        "https://press.example.com\\@other.example.org/"):
            with self.subTest(blocked=blocked), self.assertRaises(t.ResearchUnavailable):
                t.public_url(blocked)
        for unsafe in ("127.0.0.1", "10.1.0.1", "169.254.169.254", "224.0.0.1", "::1", "64:ff9b::a00:1"):
            with self.subTest(ip=unsafe), self.assertRaises(t.ResearchUnavailable):
                t.public_ip(["8.8.8.8", unsafe])

    def test_transport_pins_address_never_follows_redirect_or_puts_secret_on_cli(self):
        def mock_run(args, **kwargs):
            if args[0] == sys.executable:
                return subprocess.CompletedProcess(args, 0, b'["8.8.8.8"]', b"")
            self.assertEqual(args[:2], ["curl", "--disable"])
            self.assertIn("api.tavily.com:443:8.8.8.8", args)
            self.assertIn("=https", args)
            self.assertNotIn("--location", args)
            self.assertTrue(all(KEY not in str(arg) for arg in args))
            self.assertEqual(kwargs["input"], f"Authorization: Bearer {KEY}\n".encode())
            self.assertLessEqual(kwargs["timeout"], 10)
            Path(args[args.index("--dump-header") + 1]).write_bytes(b"HTTP/1.1 302 Found\r\nLocation: https://untrusted.example.org/\r\n\r\n")
            Path(args[args.index("--output") + 1]).write_bytes(b"")
            return subprocess.CompletedProcess(args, 0, b"302", b"")
        meter = Mock(side_effect=mock_run)
        transport = t.PinnedHttps(runner=meter, clock=lambda: 3)
        reply = transport.get("https://api.tavily.com/usage", token=KEY, deadline=13)
        self.assertEqual(reply.status, 302)
        self.assertEqual(meter.call_count, 2)
        with self.assertRaises(t.ResearchUnavailable):
            transport.get(URL, token=KEY, deadline=13)
        self.assertEqual(meter.call_count, 2)


class QuotaTest(TestCase):
    def test_case_insensitive_url_is_not_an_implicit_remote_permission(self):
        ledger = q.RepositoryQuota(Path("."), runner=Mock(return_value=Mock(stdout=b"https://other.example.com/a")))
        with self.assertRaises(q.ReservationUnavailable):
            ledger.reserve(STAMP, 18, 900)
        self.assertEqual(ledger.runner.call_count, 1)

    def test_bounded_rolling_non_refundable_quota_and_malformed_budget(self):
        raw = b'{"version":1,"tavilyBasic":{}}'
        first = q.consume(raw, STAMP, 1, 2)
        with self.assertRaises(q.ReservationUnavailable):
            q.consume(first, STAMP, 1, 2)
        day = STAMP + dt.timedelta(days=1)
        second = q.consume(first, day, 1, 2)
        with self.assertRaises(q.ReservationUnavailable):
            q.consume(second, day + dt.timedelta(days=1), 1, 2)
        result = q.consume(second, day + dt.timedelta(days=31), 1, 2)
        self.assertEqual(list(json.loads(result)["tavilyBasic"].values()), [1])
        for invalid in (b"", b"{}", b'{"version":true,"tavilyBasic":{}}',
                        b'{"version":1,"tavilyBasic":{},"tavilyBasic":{}}',
                        b'{"version":1,"tavilyBasic":{"2099-01-01":0}}'):
            with self.assertRaises(q.ReservationUnavailable):
                q.consume(invalid, STAMP, 1, 2)

    def test_concurrent_actions_one_fast_forward_reservation_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bare, starter = root / "bare.git", root / "starter"

            def git(path, *args):
                return subprocess.run(["git", *args], cwd=path, capture_output=True, check=True).stdout

            git(root, "init", "--bare", str(bare))
            git(root, "init", str(starter))
            (starter / q.BUDGET_FILE).write_text('{"version":1,"tavilyBasic":{}}')
            git(starter, "add", q.BUDGET_FILE)
            git(starter, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "Initial zero ledger")
            git(starter, "push", str(bare), "HEAD:" + q.BRANCH)
            clones = [root / name for name in ("one", "two")]
            for clone in clones:
                git(root, "clone", "--quiet", "--no-checkout", str(bare), str(clone))
            barrier = threading.Barrier(2)

            def run(args, **kwargs):
                if args[:2] == ["git", "push"]:
                    barrier.wait(timeout=4)
                return subprocess.run(args, **kwargs)

            def attempt(clone):
                try:
                    q.RepositoryQuota(clone, runner=run).reserve(STAMP, 1, 2)
                    return True
                except q.ReservationUnavailable:
                    return False

            with patch.object(q, "REPOSITORY", str(bare)), ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(sorted(workers.map(attempt, clones)), [False, True])
            report = json.loads(git(bare, "show", f"{q.BRANCH}:{q.BUDGET_FILE}"))
            self.assertEqual(report["tavilyBasic"], {"2026-12-17": 1})
