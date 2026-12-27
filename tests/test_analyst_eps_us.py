"""Offline tests: realistic quoteSummary wire shape, archival rotation and the public-data rights gate."""

import copy
from datetime import date, datetime, time, timezone
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from atlas.scripts.build_valuation_us import Yahoo
from scripts import analyst_eps_us as e
from scripts import build_analyst_eps_us as job


def daynum(day):
    return int(
        datetime.combine(date.fromisoformat(day), time(), timezone.utc).timestamp()
    )


def wire(sym="CRM", rows=(("2026-10-31", 4.14, 3.45),), trends=(), split=None):
    return {
        "quoteSummary": {
            "result": [
                {
                    "price": {"symbol": sym, "quoteType": "EQUITY", "currency": "USD"},
                    "earningsHistory": {
                        "history": [
                            {
                                "quarter": {"raw": daynum(d), "fmt": d},
                                "epsActual": {"raw": a},
                                "epsEstimate": {"raw": b},
                            }
                            for d, a, b in rows
                        ]
                    },
                    "earningsTrend": {
                        "trend": [
                            {
                                "period": p,
                                "endDate": d,
                                "earningsEstimate": {
                                    "avg": {"raw": v},
                                    "numberOfAnalysts": {"raw": n},
                                },
                            }
                            for p, d, v, n in trends
                        ]
                    },
                    "defaultKeyStatistics": split or {},
                }
            ],
            "error": None,
        }
    }


def financial(sym="CRM", ends=("2026-10-31",), **kw):
    return {
        "symbol": sym,
        "market": "US",
        "currency": "USD",
        "foreignReporter": False,
        "quarterly": {"end": list(ends)},
        "split": {"adjusted": False, "events": []},
        **kw,
    }


class History(unittest.TestCase):
    def test_fiscal_week_crosses_month_and_month_end_is_not_always_a_filed_date(self):
        self.assertEqual(
            e.filing_dates(financial("MU", ["2026-09-03", "2026-12-03"]), "2026-11-30")[
                "end"
            ],
            "2026-12-03",
        )
        doc = financial(
            "AMD", quarterly={"end": ["2026-09-30"], "secEnd": ["2026-09-26"]}
        )
        match = e.filing_dates(doc, "2026-09-30")
        self.assertEqual(
            (match["end"], match["financialEnd"], match["dateMatch"]),
            ("2026-09-26", "2026-09-30", "filed-end"),
        )
        self.assertEqual(
            e.filing_dates(financial("AMD", ["2026-09-30"]), "2026-09-30")["dateMatch"],
            "financial-label-only",
        )
        for ends, why in [
            (["2026-03-31"], "unmatched"),
            (["2026-09-15", "2026-10-03"], "ambiguous"),
        ]:
            q = e.filing_dates(financial(ends=ends), "2026-09-30")
            self.assertEqual((q["end"], q["dateMatch"]), ("2026-09-30", why))
            self.assertNotIn("financialEnd", q)

    def test_vendor_dates_cannot_fan_in_and_conflicting_file_days_do_not_join(self):
        d = financial(
            quarterly={
                "end": ["2026-10-31"],
                "secEnd": ["2026-10-29"],
                "epsFiling": [{"end": "2026-10-30"}],
            }
        )
        self.assertEqual(
            e.filing_dates(d, "2026-10-31")["dateMatch"], "conflicting-filing-ends"
        )
        both = e.apply(
            {},
            financial(),
            wire(rows=[("2026-10-31", 1, 2), ("2026-11-02", 3, 4)]),
            "2026-12-27",
        )
        self.assertEqual(
            [q["dateMatch"] for q in both["quarters"]], ["ambiguous-source-labels"] * 2
        )

    def test_rotating_four_quarters_revisions_and_frozen_estimate(self):
        ends = ["2025-07-31", "2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31"]
        entry, doc = {}, financial(ends=ends)
        e.apply(
            entry,
            doc,
            wire(rows=[(d, i, i + 0.1) for i, d in enumerate(ends[:4])]),
            "2026-06-01",
        )
        e.apply(
            entry,
            doc,
            wire(rows=[(d, i + 2, 999) for i, d in enumerate(ends[1:])]),
            "2026-09-01",
        )
        q = entry["quarters"][1]
        self.assertEqual(len(entry["quarters"]), 5)
        self.assertEqual(entry["quarters"][0]["actual"], 0)
        self.assertEqual(
            (q["firstSeen"], q["actual"], q["estimate"]), ("2026-06-01", 2, 1.1)
        )
        self.assertEqual(
            q["actualRevisions"],
            [{"on": "2026-06-01", "value": 1, "replacedOn": "2026-09-01"}],
        )
        self.assertEqual(q["estimateSource"], "first-seen-with-actual")
        before = copy.deepcopy(entry)
        e.apply(
            entry,
            doc,
            wire(rows=[(d, i + 2, 999) for i, d in enumerate(ends[1:])]),
            "2026-09-01",
        )
        self.assertEqual(before, entry)

    def test_release_forecast_and_null_estimate_stay_frozen(self):
        doc, entry = financial(), {}
        e.apply(
            entry,
            doc,
            wire(rows=[], trends=[("0q", "2026-10-31", 3.4, 42)]),
            "2026-10-30",
        )
        e.apply(entry, doc, wire(), "2026-12-01")
        self.assertEqual(entry["quarters"][0]["estimate"], 3.45)
        self.assertEqual(
            entry["quarters"][0]["estimateSource"], "first-seen-with-actual"
        )
        self.assertEqual(
            entry["quarters"][0]["lastObservedForward"],
            {"value": 3.4, "on": "2026-10-30"},
        )
        e.apply(entry, doc, wire(rows=[("2026-07-31", -2, None)]), "2026-12-02")
        e.apply(entry, doc, wire(rows=[("2026-07-31", -2, 5)]), "2026-12-03")
        self.assertIsNone(entry["quarters"][0]["estimate"])

    def test_splits_rebase_without_revising_earnings_or_fake_double_split(self):
        doc, entry = financial(), {}
        e.apply(
            entry,
            doc,
            wire(rows=[("2026-10-31", 8, 6)], trends=[("0q", "2027-01-31", 4, 12)]),
            "2026-11-01",
        )
        doc["split"]["events"] = [["2026-11-02", 4]]
        e.present(entry, doc, "2026-11-03")  # even if not in the current batch
        self.assertEqual(
            (
                entry["quarters"][0]["actual"],
                entry["quarters"][0]["estimate"],
                entry["next"][0]["estimate"],
            ),
            (2, 1.5, 1),
        )
        e.apply(
            entry, doc, wire(rows=[("2026-10-31", 2, 77)]), "2026-11-04"
        )  # Yahoo has rebased too
        self.assertEqual(
            (entry["quarters"][0]["actual"], entry["quarters"][0]["estimate"]), (2, 1.5)
        )
        self.assertNotIn("actualRevisions", entry["quarters"][0])
        e.apply(
            entry, doc, wire(rows=[("2026-10-31", 3, 77)]), "2026-11-05"
        )  # not comparable
        self.assertIsNone(entry["quarters"][0]["actual"])
        self.assertEqual(entry["quarters"][0]["unconfirmedObservations"][0]["value"], 3)
        # Fresh import after a split: not equivalent to having observed the pre-split value.
        self.assertIsNone(
            e.apply({}, doc, wire(), "2026-12-27")["quarters"][0]["actual"]
        )

    def test_last_split_without_local_witness_and_unknown_ex_date_suppress(self):
        doc, entry = financial(), {}
        e.apply(entry, doc, wire(rows=[("2026-10-31", 2, 1)]), "2026-11-01")
        stats = {
            "lastSplitDate": {"raw": daynum("2026-11-03")},
            "lastSplitFactor": "1:5",
        }
        e.apply(entry, doc, wire(rows=[], split=stats), "2026-11-04")
        self.assertIsNone(entry["quarters"][0]["actual"])
        doc["split"]["events"] = [["2026-11-03", 0.2]]
        e.present(entry, doc, "2026-11-05")
        self.assertEqual(entry["quarters"][0]["actual"], 10)
        doc["split"]["proven"] = [["2026-11-05", 3]]
        self.assertIsNone(e.present(entry, doc, "2026-11-05")["quarters"][0]["actual"])

    def test_foreign_currency_and_adr(self):
        self.assertIsNone(e.qualify("CRM", "Salesforce", financial()))
        self.assertEqual(
            e.qualify("CRM", "ADR", financial(currency="TWD")),
            "reporting-currency-not-USD",
        )
        for doc in [
            financial(foreignReporter=True),
            financial(adrRatio={"basis": "ADR", "epsFactor": 5, "pairs": 6}),
        ]:
            self.assertEqual(
                e.qualify("CRM", "American Depositary Shares", doc),
                "ADR-unit-unverified",
            )
        doc = financial(
            foreignReporter=True, adrRatio={"basis": "ADR", "epsFactor": 1, "pairs": 4}
        )
        self.assertIsNone(e.qualify("CRM", "1:1 ADR", doc))
        entry = e.apply({}, financial(), wire(), "2026-12-25")
        self.assertIsNone(
            e.present(entry, doc, "2026-12-26", "reporting-currency-not-USD")[
                "quarters"
            ][0]["actual"]
        )
        self.assertEqual(entry["quarters"][0]["observations"]["actual"]["value"], 4.14)

    def test_forecasts_negative_zero_analyst_count_and_currency(self):
        nexts = [
            (a, "2027-01-31", 0 if a == "0q" else -1, 42)
            for a in ("0q", "+1q", "0y", "+1y", "+5y")
        ]
        data = wire(trends=nexts)
        h, fs, _ = e.parse("CRM", data, "2026-12-27")
        self.assertEqual(h, {"2026-10-31": (4.14, 3.45)})
        self.assertEqual([f["period"] for f in fs], list(e.PERIODS))
        self.assertEqual(
            (fs[0]["estimate"], fs[1]["estimate"], fs[0]["analysts"]), (0, -1, 42)
        )
        data["quoteSummary"]["result"][0]["price"]["currency"] = "EUR"
        with self.assertRaises(ValueError):
            e.parse("CRM", data, "2026-12-27")


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.syms = ["ACME", "BETA", "ZZZ"]
        self.put(
            "docs/atlas/symbols/directory.json",
            {"items": [[s, s, "NYSE"] for s in self.syms]},
        )
        self.put(
            "docs/report/universe.json",
            {
                "fields": ["symbol", "marketCap"],
                "markets": {
                    "US": {"rows": [[s, 100 - i] for i, s in enumerate(self.syms)]}
                },
            },
        )
        self.put(
            "docs/atlas/valuation/us-events.json",
            {"history": {"ZZZ": {"2026-12-24": "amc"}}},
        )
        for s in self.syms:
            self.put("docs/report/financials/" + s + ".json", financial(s))

    def put(self, p, obj):
        f = self.root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(obj), encoding="utf8")

    def run_batch(self, d, results):
        calls = []

        def consume(url, params):
            s = url.rsplit("/", 1)[-1]
            calls.append(s)
            self.assertEqual(
                params["modules"],
                "earningsHistory,earningsTrend,price,defaultKeyStatistics",
            )
            val = results.get(s, wire(s))
            if isinstance(val, Exception):
                raise val
            return val

        got = job.collect(
            self.root,
            make_client=lambda *_: SimpleNamespace(get_json=consume),
            now=datetime(2026, 12, d, 19, tzinfo=timezone.utc),
            pause=lambda _: None,
        )
        return got, calls

    def test_rights_disabled_no_network_no_disk(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(job, "collect", side_effect=AssertionError),
        ):
            self.assertEqual(job.main(), 0)
            with self.assertRaises(job.StopSource):
                job.live_client(1, lambda: 0)
        self.assertFalse((self.root / job.OUTPUT).exists())

    def test_429_stops_saves_completed_only_then_resumes_oldest(self):
        original = (self.root / "docs/report/financials/ZZZ.json").read_bytes()
        result, calls = self.run_batch(26, {"ACME": job.StopSource("HTTP 429")})
        self.assertEqual(calls, ["ZZZ", "ACME"])
        self.assertEqual(result["result"], "HTTP 429")
        baseline = json.loads((self.root / job.OUTPUT).read_text())
        self.assertEqual(set(baseline["items"]), {"ZZZ"})
        self.assertNotIn("ACME", baseline["items"])
        self.assertEqual(self.run_batch(26, {})[1], [])
        self.assertEqual(self.run_batch(27, {})[1][:2], ["ACME", "BETA"])
        self.assertEqual(
            (self.root / "docs/report/financials/ZZZ.json").read_bytes(), original
        )
        self.assertEqual(
            set(json.loads((self.root / job.OUTPUT).read_text())["items"]),
            set(self.syms),
        )

    def test_failed_first_request_and_malformed_archive_never_replace_history(self):
        self.run_batch(26, {})
        f = self.root / job.OUTPUT
        saved = f.read_bytes()
        self.run_batch(27, {"ACME": job.StopSource("HTTP 429")})
        self.assertEqual(f.read_bytes(), saved)
        f.write_text("{bad json")
        with self.assertRaises(ValueError):
            self.run_batch(27, {})
        self.assertEqual(f.read_text(), "{bad json")

    def test_fair_rotation_and_daily_budget(self):
        syms = {f"X{i:03}" for i in range(170)}
        caps = {s: int(s[1:]) for s in syms}
        releases = {s: ("2026-12-26" if int(s[1:]) < 70 else "") for s in syms}
        runs = job.queue(syms, caps, releases, {}, "2026-12-27")
        self.assertEqual(len(set(runs)), 80)
        self.assertEqual(runs[:16], [f"X{x:03}" for x in range(69, 53, -1)])
        self.assertEqual(runs[16], "X169")
        stamps = {s: {"lastAttemptOn": "2026-12-27"} for s in runs}
        nxt = job.queue(syms, caps, releases, stamps, "2026-12-28")
        self.assertFalse(set(runs) & set(nxt))

    def test_shared_handshake_429_before_crumb_and_request_count(self):
        session = Mock()
        session.get.return_value = SimpleNamespace(status_code=429, text="not logged")
        client = job.CountedSession(session, 100, lambda: 0)
        with self.assertRaises(job.StopSource):
            Yahoo(session=client)
        self.assertEqual(session.get.call_count, 1)
        session.get.return_value = SimpleNamespace(status_code=200)
        with patch.object(job, "HTTP_LIMIT", 2):
            client.get("example", timeout=30)
            with self.assertRaises(job.StopSource):
                client.get("example", timeout=30)
        self.assertEqual(session.get.call_count, 2)

    def test_generated_scope_and_workflow_does_not_run_on_pr_or_call_notification(self):
        base = Path(__file__).resolve().parents[1]
        config = json.loads((base / ".github/generated-paths.json").read_text())
        self.assertEqual(config["owners"]["analystEpsUs"], [str(job.OUTPUT)])
        maintenance = (base / ".github/workflows/generated-squash.yml").read_text()
        lane = maintenance.split("  analyst-eps:\n", 1)[1].split(
            "  notify-system-failure:\n", 1
        )[0]
        self.assertIn("needs: [delivery-slot, squash]", lane)
        self.assertIn("needs['delivery-slot'].outputs.skip == 'true'", lane)
        self.assertIn("needs.squash.result == 'success'", lane)
        self.assertIn("github.event_name == 'schedule'", lane)
        self.assertIn("github.ref == 'refs/heads/main'", lane)
        self.assertIn("group: analyst-eps-us", lane)
        self.assertIn("continue-on-error: true", lane)
        self.assertIn(job.RIGHTS, lane)
        notifier = maintenance.split("  notify-system-failure:\n", 1)[1]
        for result in ("needs['delivery-slot'].result", "needs.squash.result"):
            self.assertIn(f"""contains(fromJSON('[\"failure\",\"cancelled\"]'), {result})""", notifier)
        # The reusable Pages workflow stays contents:read and is never granted a publisher token.
        pages = (base / ".github/workflows/generated-pages.yml").read_text()
        self.assertNotIn("contents: write", pages)
        self.assertNotIn("analyst-eps", pages)
        for unwanted in [
            "workflow_dispatch:",
            "pull_request:",
            "cron:",
            "notify-failure",
            "LINE_TOKEN",
        ]:
            self.assertNotIn(unwanted, lane)

    def test_429_without_results_keeps_public_file_and_respects_retry_after_across_natural_runs(
        self,
    ):
        self.run_batch(25, {})
        before = (self.root / job.OUTPUT).read_bytes()
        got, calls = self.run_batch(26, {"ACME": job.StopSource("HTTP 429", "172800")})
        self.assertEqual((got["result"], calls), ("HTTP 429", ["ACME"]))
        self.assertEqual((self.root / job.OUTPUT).read_bytes(), before)
        self.assertEqual(self.run_batch(26, {})[1], [])
        self.assertEqual(self.run_batch(27, {})[1], [])
        self.assertTrue(self.run_batch(28, {})[1])


if __name__ == "__main__":
    unittest.main()
