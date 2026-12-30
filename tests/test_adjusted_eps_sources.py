import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib import error

from scripts import adjusted_eps_sources as sources


CIK = "0000000123"
SUB = f"https://data.sec.gov/submissions/CIK{CIK}.json"
ACC = "0000000123-26-000111"
ACC2 = "0000000123-26-000112"
TARGET = {"end": "2026-09-30", "anchorFiledOn": "2026-12-15"}
FILING = ("8-K", "2026-10-29", ACC, "2.02, 9.01")
EXHIBIT = b"<html><body>earnings reconciliation</body></html>"


def base(acc):
    return f"https://www.sec.gov/Archives/edgar/data/123/{acc.replace('-', '')}/"


def index(acc):
    return base(acc) + acc + "-index.htm"


def exhibit(acc, name="release.htm"):
    return base(acc) + name


def listing(rows=(FILING,), shards=(), cik=CIK):
    cols = list(zip(*rows, strict=True)) if rows else [[], [], [], []]
    return json.dumps({
        "cik": cik, "filings": {
            "recent": dict(zip(("form", "filingDate", "accessionNumber", "items"), cols, strict=True)),
            "files": list(shards),
        },
    }).encode()


def page(entries=(("release.htm", "EX-99.1"),)):
    rows = "".join(f"<tr><td>1</td><td>Release</td><td>{n}</td><td>{t}</td></tr>" for n, t in entries)
    return ("<html><table><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
            + rows + "</table></html>").encode()


class Body(io.BytesIO):
    headers = {}


class TestSources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = 1_798_000_000
        self.t = 0
        self.calls = []
        self.responses = {
            SUB: listing(), index(ACC): page(), exhibit(ACC): EXHIBIT,
        }

    def tick(self, delay):
        self.t += delay

    def opener(self, req, timeout):
        self.calls.append((req.full_url, self.t, timeout))
        self.assertGreater(timeout, 0)
        self.assertTrue(req.get_header("User-agent"))
        data = self.responses.get(req.full_url)
        if isinstance(data, tuple):
            status, headers = data
            raise error.HTTPError(req.full_url, status, "", headers, None)
        if data is None:
            raise error.HTTPError(req.full_url, 404, "", {}, None)
        return Body(data)

    def live(self, budget=32, wall=150):
        return sources.make_live(
            self.root, budget=budget, wall=wall, opener=self.opener, clock=lambda: self.t,
            epoch=lambda: self.now, sleep=self.tick,
        )

    def get(self, client=None, target=TARGET):
        return sources.list_exhibits(client or self.live(), CIK, target)

    def test_complete_item_202_and_real_index_type_required(self):
        self.responses[SUB] = listing(rows=(
            FILING,
            ("8-K", "2026-11-01", ACC2, "12.02, 9.01"),
            ("6-K", "2026-11-02", "0000000123-26-000113", "2.02"),
        ))
        self.responses[index(ACC)] = page((("release.htm", "EX-99.1"), ("fake-ex99.htm", "GRAPHIC")))
        out = self.get()
        self.assertTrue(out["complete"])
        self.assertEqual(out["exhibits"], [{
            "accession": ACC, "url": exhibit(ACC), "filed": "2026-10-29",
            "html": EXHIBIT.decode(),
        }])
        self.assertEqual([u for u, *_ in self.calls], [SUB, index(ACC), exhibit(ACC)])
        self.assertGreaterEqual(self.calls[1][1] - self.calls[0][1], 0.2)
        self.assertGreaterEqual(self.calls[2][1] - self.calls[1][1], 0.2)

    def test_exact_cik_and_shard_identity(self):
        self.responses[SUB] = listing(cik="999")
        out = self.get()
        self.assertFalse(out["complete"])
        self.assertEqual(out["exhibits"], [])
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(sources.list_exhibits(self.live(), "../../123", TARGET)["complete"])
        self.assertEqual(len(self.calls), 1)

    def test_no_partial_when_second_exhibit_or_filing_missing(self):
        self.responses[index(ACC)] = page((("a.htm", "EX-99"), ("b.htm", "EX-99.2")))
        self.responses[exhibit(ACC, "a.htm")] = EXHIBIT
        out = self.get()
        self.assertFalse(out["complete"])
        self.assertEqual(out["exhibits"], [])
        self.responses[exhibit(ACC, "b.htm")] = EXHIBIT
        out = self.get()
        self.assertTrue(out["complete"])
        self.assertEqual(len(out["exhibits"]), 2)

    def test_missing_or_nonhtml_exhibit_is_not_a_negative_conclusion(self):
        for invalid in (b"<html>Access incomplete</html>", page((("release.pdf", "EX-99.1"),))):
            with self.subTest(invalid=invalid):
                self.live().remember(index(ACC), invalid)
                out = self.get()
                self.assertFalse(out["complete"])
                self.assertEqual(out["exhibits"], [])

    def test_amendment_or_second_filing_is_examined_and_can_block(self):
        self.responses[SUB] = listing(rows=(FILING, ("8-K/A", "2026-11-01", ACC2, "2.02")))
        out = self.get()
        self.assertFalse(out["complete"])
        self.assertEqual(out["exhibits"], [])
        self.responses[index(ACC2)] = page()
        self.responses[exhibit(ACC2)] = EXHIBIT
        out = self.get()
        self.assertTrue(out["complete"])
        self.assertEqual([r["accession"] for r in out["exhibits"]], [ACC, ACC2])

    def test_budget_resume_and_offline_full_replay(self):
        client = self.live(budget=2)
        with self.assertRaisesRegex(sources.Stop, "request-budget"):
            self.get(client)
        self.assertEqual(client.requests, 2)
        offline = sources.make_offline(self.root)
        with self.assertRaisesRegex(sources.Stop, "offline-cache-miss"):
            self.get(offline)
        self.assertEqual(offline.requests, 0)
        resumed = self.live(budget=1)
        value = self.get(resumed)
        self.assertTrue(value["complete"])
        self.assertEqual(resumed.requests, 1)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.get(offline), value)
        self.assertEqual(len(self.calls), 3)

    def test_unconfigured_or_empty_optional_ci_secret_uses_identified_default(self):
        with patch.dict(os.environ, {"SEC_USER_AGENT": "   "}):
            c = self.live()
            self.assertTrue(c.sec.user_agent)
            self.assertEqual(c.sec.user_agent, sources.q4.seed.resolve_user_agent({}))
        with patch.dict(os.environ, {"SEC_USER_AGENT": "Test Operator test@example.invalid"}):
            c = self.live()
            self.assertEqual(c.sec.user_agent, "Test Operator test@example.invalid")

    def test_batch_budget_is_never_above_the_nightly_limit(self):
        client = self.live(budget=sources.MAX_HTTP + 1)
        self.assertEqual(client.sec.budget, sources.MAX_HTTP)
        self.assertEqual(client.requests, 0)

    def test_denial_and_retry_after_stop_once_with_persistent_cooldown(self):
        for status, headers in ((401, {}), (403, {}), (429, {"Retry-After": "90000"}),
                                (503, {"Retry-After": "100000"})):
            with self.subTest(code=status):
                self.calls.clear()
                for path in self.root.iterdir():
                    path.unlink()
                self.responses[SUB] = (status, headers)
                with self.assertRaises(sources.Stop) as got:
                    self.get()
                self.assertEqual(len(self.calls), 1)
                wait = max(86400, int(headers.get("Retry-After", 0)))
                self.assertEqual(got.exception.retry_after, self.now + wait)
                self.responses[SUB] = listing()
                with self.assertRaisesRegex(sources.Stop, "SEC retry window"):
                    self.get()
                self.assertEqual(len(self.calls), 1)
        self.now += 100001
        self.assertTrue(self.get()["complete"])

    def test_time_budget_includes_pacing_and_retry_delays(self):
        self.responses[SUB] = (503, {})
        client = self.live(wall=1)
        with self.assertRaisesRegex(sources.Stop, "time-budget"):
            self.get(client)
        self.assertEqual(len(self.calls), 1)

    def test_appendix_scope_and_malformed_submission_lists(self):
        name = f"CIK{CIK}-submissions-001.json"
        remote = "https://data.sec.gov/submissions/" + name
        shard = {"name": name, "filingFrom": "2025-01-01", "filingTo": "2026-11-01"}
        self.responses[SUB] = listing(rows=(), shards=(shard,))
        out = self.get()
        self.assertFalse(out["complete"])
        self.responses[remote] = json.dumps({
            "form": ["8-K"], "filingDate": [FILING[1]],
            "accessionNumber": [ACC], "items": ["2.02"],
        }).encode()
        self.assertTrue(self.get()["complete"])

    def test_anchor_filed_on_does_not_shrink_announcement_window(self):
        self.assertTrue(self.get()["complete"])
        self.assertEqual(sources._window(TARGET), ("2026-10-01", "2027-02-27"))

    def test_mutable_listings_refresh_but_historical_exhibits_stay_cached(self):
        self.assertTrue(self.get()["complete"])
        self.now += sources.SUBMISSION_TTL + 1
        self.assertTrue(self.get()["complete"])
        self.assertEqual([c[0] for c in self.calls], [SUB, index(ACC), exhibit(ACC), SUB])

    def test_no_network_url_escape_or_redirect(self):
        client = self.live()
        for host in ("https://sec.gov.example.com/files/company_tickers.json",
                     "https://www.sec.gov/Archives/edgar/data/123/111111111111111111/../../foo.htm",
                     "https://www.sec.gov/files/company_tickers.json?redirect=anything"):
            with self.assertRaises(ValueError):
                client.get(host)
        self.assertEqual(self.calls, [])
        self.responses[SUB] = (302, {"Location": "https://example.com/"})
        with self.assertRaisesRegex(sources.Stop, "redirected"):
            self.get(client)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
