import json
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dry_run_us_dividend_archive as dry
from kline_archive import csv_text, normalize
from universe_cache import frame_from_rows

NOW = datetime.fromisoformat("2026-12-05T02:30:00+00:00")
OLD = [("2026-12-02", 100, 110, 90, 100, 500), ("2026-12-03", 100, 110, 90, 100, 500)]
NEW = [("2026-12-02", 99, 108.9, 89.1, 99, 500), ("2026-12-03", 99, 108.9, 89.1, 99, 500),
       ("2026-12-04", 99, 105, 95, 103, 555)]


def write_archive(root, symbol, rows):
    folder = root / "us" / symbol
    folder.mkdir(parents=True)
    index = root / "index/us"
    index.mkdir(parents=True, exist_ok=True)
    body = csv_text([normalize(row) for row in rows]).encode()
    (folder / "2026.csv").write_bytes(body)
    (index / (symbol.replace("^", "%5E") + ".json")).write_text(json.dumps({
        "symbol": symbol, "version": 1, "market": "us",
        "years": {"2026": {"sha256": sha256(body).hexdigest(), "rows": len(rows),
                            "csvBytes": len(body), "firstDate": rows[0][0], "lastDate": rows[-1][0]}},
    }), encoding="utf-8")


class DryRunTest(TestCase):
    def trial(self, *, credentials=True, omit_action=False, corrupt_basis=False, missing_currency=False, details=None):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "archive"
            scratch = root / "temp"
            scratch.mkdir()
            write_archive(archive, "KMB", OLD)
            write_archive(archive, "^GSPC", OLD)
            before = {p: p.read_bytes() for p in archive.rglob("*") if p.is_file()}
            fresh = frame_from_rows(NEW)
            if corrupt_basis:
                fresh.loc["2026-12-02", "Close"] = 98
            fresh.attrs[dry.dividend.SOURCE_ATTR] = ({
                "meta": {"symbol": "KMB", "currency": "USD", "exchangeTimezoneName": "America/New_York",
                         "dataGranularity": "1d"},
                "events": {} if omit_action else {"dividends": {"178": {
                    "date": int(datetime.fromisoformat("2026-12-04T14:30:00+00:00").timestamp()),
                    "amount": "1.00", "currency": "USD"}}},
            }, ())

            if missing_currency:
                del fresh.attrs[dry.dividend.SOURCE_ATTR][0]["events"]["dividends"]["178"]["currency"]

            def witness(_, day, *, adjustment):
                assert adjustment == "split"
                row = next(r for r in [OLD[-1], NEW[-1]] if r[0] == day)
                return (dict(zip(("Open", "High", "Low", "Close", "Volume"), row[1:], strict=True)),)
            with (patch.object(dry.Run, "fetch_chart", return_value=fresh),
                  patch.object(dry.alpaca_bars, "enabled", return_value=credentials),
                  patch.object(dry.alpaca_bars, "prefetch", return_value=True),
                  patch.object(dry.alpaca_bars, "alpaca_bar", side_effect=witness),
                  patch("requests.sessions.Session.request") as request):
                results = list(dry.report(archive, scratch, SimpleNamespace(denied=None, last_failure=None), dry.BoundedAlpaca(),
                                          symbols=("KMB",), now=NOW, details=details))
                request.assert_not_called()
            self.assertEqual({p: p.read_bytes() for p in archive.rglob("*") if p.is_file()}, before)
            self.assertEqual(set(root.iterdir()), {archive, scratch})
            return results

    def test_actual_adjustment_verifies_without_writing_even_one_bar(self):
        self.assertEqual(self.trial(), [("KMB", "verified-append", "same-basis-and-independent-sip-verified", 1)])

    def test_missing_alpaca_is_unknown_not_a_pass_or_a_verification_failure(self):
        self.assertEqual(self.trial(credentials=False),
                         [("KMB", "indeterminate", "alpaca-credentials-unavailable", 0)])

    def test_missing_dividend_event_is_hold(self):
        self.assertEqual(self.trial(omit_action=True),
                         [("KMB", "hold", "dividend-unverified:events-missing", 0)])

    def test_bad_basis_is_hold(self):
        self.assertEqual(self.trial(corrupt_basis=True),
                         [("KMB", "hold", "dividend-unverified:same-basis", 0)])

    def test_event_currency_absence_is_visible_but_does_not_change_the_gate(self):
        details = {}
        self.assertEqual(self.trial(missing_currency=True, details=details),
                         [("KMB", "hold", "dividend-unverified:events-ambiguous-or-invalid", 0)])
        item = details["KMB"]
        self.assertEqual((item["first_ex"], item["max_fresh"], item["changed_until"]),
                         ("2026-12-04", "2026-12-04", "2026-12-03"))
        self.assertEqual(item["meta"], {"symbol": "KMB", "currency": "USD", "exchangeTimezoneName": "America/New_York",
                                        "dataGranularity": "1d"})
        self.assertEqual(item["dividendCountInRange"], 1)
        dividend = item["dividends"][0]
        self.assertTrue(dividend["datePresent"] and dividend["amountPresent"])
        self.assertFalse(dividend["currencyPresent"])
        self.assertIsNone(dividend["currency"])
        self.assertEqual(dividend["hypotheticalFactor"], "0.9900000000")
        self.assertEqual([x["outsideGateTolerance"] for x in item["samples"]], [[], []])

    def test_exc_shape_exposes_high_only_discrepancy_and_three_distinct_dates(self):
        # Illustrative EXC shape, not a claim about any real archived value.
        from us_dividend_diagnostic_detail import describe
        days = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"]
        old = [(day, 100, 110, 90, 100, 500) for day in days]
        new = {day: (day, 99, 111 if i == 2 else 108.9, 89.1, 99, 500) for i, day in enumerate(days)}
        new["2026-12-04"] = ("2026-12-04", 101, 105, 95, 103, 550)
        ts = int(datetime.fromisoformat("2026-12-04T14:30:00+00:00").timestamp())
        packet = {"meta": {"symbol": "EXC", "currency": "USD", "exchangeTimezoneName": "America/New_York",
                           "dataGranularity": "1d", "private": "not-for-logs"},
                  "events": {"dividends": {"a": {"date": ts - 86400, "amount": 200},
                                           "b": {"date": ts, "amount": 1, "currency": "USD"},
                                           "c": {"date": ts + 86400, "amount": 3}}}}
        item = describe(packet, "2026-12-04", "2026-12-04", old, new, {})
        self.assertEqual(item["changed_until"], "2026-12-03")
        self.assertNotIn("not-for-logs", json.dumps(item))
        self.assertEqual(item["dividendCountInRange"], 1)
        samples = item["samples"]
        self.assertEqual([x["date"] for x in samples], ["2026-11-30", "2026-12-02", "2026-12-03"])
        self.assertEqual(samples[1]["outsideGateTolerance"], ["high"])
        self.assertEqual(samples[1]["freshOverArchived"]["close"], samples[1]["expectedScale"])
        self.assertEqual(samples[1]["freshOverArchived"]["high"], "1.0090909091")

    def test_undated_entries_do_not_supply_currency_or_factor_from_other_metadata(self):
        from us_dividend_diagnostic_detail import describe
        ts = int(datetime.fromisoformat("2026-12-04T14:30:00+00:00").timestamp())
        item = describe({"meta": {"currency": "USD"}, "events": {"dividends": {
            str(ts): {"amount": 1}, "bad-key": {"amount": 2}}}},
            "2026-12-04", "2026-12-04", OLD, {r[0]: r for r in NEW}, {})
        self.assertEqual(item["undatedDividends"], 1)
        self.assertEqual(item["dividendCountInRange"], 1)
        self.assertEqual(item["dividends"][0]["locatedByKey"], "2026-12-04")
        self.assertFalse(item["dividends"][0]["datePresent"])
        self.assertIsNone(item["dividends"][0]["hypotheticalFactor"])
        self.assertTrue(all(x["expectedScale"] is None for x in item["samples"]))

    def test_yahoo_request_does_not_retry_or_switch_after_429(self):
        net = dry.PublicYahoo()
        net.session = Mock()
        net.session.get.return_value.status_code = 429
        with self.assertRaisesRegex(dry.YahooUnavailable, "yahoo:http-429"):
            net.chart("KMB", "2y")
        with self.assertRaisesRegex(dry.YahooUnavailable, "yahoo-source-stopped:http-429"):
            net.chart("EXC", "2y")
        net.session.get.assert_called_once()
        self.assertIs(net.session.get.call_args.kwargs["allow_redirects"], False)

    def test_alpaca_does_not_make_live_or_out_of_scope_requests(self):
        now = datetime.now(UTC)
        net = dry.BoundedAlpaca()
        params = {"symbols": "KMB", "feed": "sip", "adjustment": "split", "timeframe": "1Day",
                  "start": (now - timedelta(days=3)).isoformat(), "end": now.isoformat()}
        with (patch.object(dry.alpaca_bars, "enabled", return_value=True),
              patch("requests.get") as request):
            self.assertIsNone(net.request(params))
            self.assertEqual(net.result, "alpaca-request-outside-free-history")
            self.assertIsNone(net.request(params | {"symbols": "AAPL"}))
            self.assertEqual(net.result, "alpaca-unexpected-query")
            request.assert_not_called()

    def test_opt_in_pin_disables_all_other_jobs_and_never_persists_credentials(self):
        import yaml

        root = Path(__file__).resolve().parents[1]
        source = root / ".github/workflows/kline-alpaca-us-compare.yml"
        workflow = yaml.load(source.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        self.assertEqual(workflow["on"]["workflow_dispatch"]["inputs"]["dividend_dry_run"],
                         {"type": "boolean", "default": "false",
                          "description": "Read-only dividend append diagnostic (PR #588 only)"})
        jobs = workflow["jobs"]
        self.assertIn("!inputs.dividend_dry_run", jobs["compare"]["if"])
        self.assertIn("!inputs.dividend_dry_run", jobs["notify-system-failure"]["if"])
        dry_job = jobs["dividend-dry-run"]
        self.assertEqual(dry_job["permissions"], {"contents": "read"})
        self.assertIn("refs/heads/dot/maint24-dividend-proof", dry_job["if"])
        self.assertIn("&& inputs.dividend_dry_run", dry_job["if"])
        checkouts = [step for step in dry_job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
        self.assertEqual([step["with"]["ref"] for step in checkouts], ["${{ github.sha }}", "kline-archive"])
        self.assertEqual([step["with"]["persist-credentials"] for step in checkouts], ["false", "false"])
        self.assertFalse(any("actions/upload-artifact" in step.get("uses", "") for step in dry_job["steps"]))
        self.assertFalse(any("git push" in step.get("run", "") for step in dry_job["steps"]))
        archive_paths = set(checkouts[-1]["with"]["sparse-checkout"].splitlines())
        self.assertEqual({name[3:-1] for name in archive_paths if name.startswith("us/")}, {*dry.SYMBOLS, "^GSPC"})
