"""The generated-series boundary, incremental queue, split projection and no-network replay."""

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib import request

from scripts import (
    adjusted_eps_quarters as q,
    adjusted_eps_sources as sec,
    build_adjusted_eps_us as run,
)

ACC = "0001108524-26-000258"
URL = f"https://www.sec.gov/Archives/edgar/data/1108524/{ACC.replace('-', '')}/release.htm"


def now(d):
    return datetime.fromisoformat(d).replace(tzinfo=timezone.utc)


def financial(symbol="EXAMPLE", end="2026-10-31", filed="2026-12-03"):
    return {
        "symbol": symbol,
        "market": "US",
        "currency": "USD",
        "foreignReporter": False,
        "split": {"events": [], "adjusted": False},
        "quarterly": {
            "end": [end],
            "fy": [2027],
            "fq": [3],
            "epsFiling": [
                {"cik": "0001108524", "form": "10-Q", "end": end, "filed": filed}
            ],
            "values": {"epsDiluted": [2.47], "netIncome": [2_034_000_000]},
        },
    }


def printed(end="2026-10-31", n=4.14, accession=ACC, url=URL):
    return {
        "end": end,
        "sources": [
            {
                "accession": accession,
                "url": url,
                "filed": "2026-12-03",
                "printed": n,
                "label": "Non-GAAP diluted earnings per share",
                "evidence": {
                    "witnesses": [
                        {
                            "kind": "gaap-net-income",
                            "digits": 0,
                            "printed": 2034,
                            "scale": 1_000_000,
                        }
                    ]
                },
            }
        ],
    }


def sample_table():
    return (
        "<table><tr><th>USD</th><th>Three months ended October 31, 2026</th></tr>"
        "<tr><td>GAAP diluted earnings per share</td><td>2.47</td></tr>"
        "<tr><td>Non-GAAP diluted earnings per share</td><td>4.14</td></tr></table>"
    )


class Fake:
    requests = 0
    offline = True

    def get_json(self, url):
        self.requests += 1
        return {"0": {"ticker": "EXAMPLE", "cik_str": 1108524}}


class Quarters(unittest.TestCase):
    def test_source_does_not_fabricate_day_and_handles_fiscal_week_ambiguity(self):
        d = financial(end="2026-12-03")
        self.assertEqual(
            q.target_for(d, "2026-11-30", nearby=True)["end"], "2026-12-03"
        )
        self.assertIsNone(q.target_for(d, "2026-11-30"))
        d["quarterly"]["secEnd"] = ["2026-12-01"]
        self.assertIsNone(q.target_for(d, "2026-12-03"))
        d["quarterly"]["end"].append("2026-11-28")
        self.assertIsNone(q.target_for(d, "2026-11-30", nearby=True))

    def test_saved_normalized_quarter_proof_rechecks_exact_date_without_refetch(self):
        d = financial(end="2026-09-30", filed="2026-11-03")
        quarter = d["quarterly"]
        quarter["epsFiling"] = [None]
        quarter["values"]["epsDiluted"] = [0.56]
        quarter["fy"] = [2026]
        exhibit = {
            "filed": "2026-11-03",
            "accession": ACC,
            "url": URL,
            "html": sample_table()
            .replace("October 31", "September 27")
            .replace("2.47", "0.56")
            .replace("4.14", "0.87"),
        }
        today = "2026-12-27"
        target = q.target_for(d, "2026-09-30")
        self.assertIsNone(target["secEnd"])
        saved, why = q.prove(target, d, [exhibit], today)
        self.assertIsNone(why)
        self.assertEqual(saved["adjusted"], 0.87)
        self.assertEqual(saved["sources"][0]["evidence"]["sourceEnd"], "2026-09-27")

        # Not a changed EPS or split: the later exact date alone contradicts
        # the archived proof, and the original evidence must survive.
        quarter["secEnd"] = ["2026-09-28"]
        hidden = q.project(saved, d, today)
        self.assertIsNone(hidden["adjusted"])
        self.assertEqual(hidden["sources"], saved["sources"])
        self.assertEqual(hidden["basisStatus"], "filed-GAAP-anchor-changed")
        self.assertEqual(q.project(hidden, d, today), hidden)

        quarter["secEnd"] = ["2026-09-27"]
        self.assertEqual(q.project(hidden, d, today), saved)

        # Conflicting exact witnesses must make the target unprovable even
        # when one of them agrees with the release.
        quarter["epsFiling"] = [
            {"form": "10-Q", "end": "2026-09-28", "filed": "2026-11-03"}
        ]
        self.assertIsNone(q.target_for(d, "2026-09-30"))
        self.assertIsNone(q.project(saved, d, today)["adjusted"])
        quarter["epsFiling"][0]["end"] = "2026-09-27"
        self.assertEqual(q.project(hidden, d, today), saved)

    def test_saved_fiscal_quarter_label_without_exact_date_stays_uninferred(self):
        d = financial()
        exhibit = {
            "filed": "2026-12-03",
            "accession": ACC,
            "url": URL,
            "html": sample_table().replace(
                "Three months ended October 31, 2026", "Third Quarter 2027"
            ),
        }
        today = "2026-12-27"
        saved, why = q.prove(q.target_for(d, "2026-10-31"), d, [exhibit], today)
        self.assertIsNone(why)
        self.assertEqual(saved["adjusted"], 4.14)
        self.assertIsNone(saved["sources"][0]["evidence"]["sourceEnd"])
        d["quarterly"]["epsFiling"][0]["end"] = "2026-10-30"
        self.assertEqual(q.project(saved, d, today), saved)

    def test_no_foreign_currency_or_unproved_depositary_basis(self):
        d = financial()
        self.assertTrue(q.eligible("EXAMPLE", d))
        for fields in (
            {"currency": "CAD"},
            {"symbol": "OTHER"},
            {"market": "TW"},
            {"foreignReporter": True},
            {"adrRatio": {"basis": "ADR", "epsFactor": 4, "pairs": 10}},
        ):
            self.assertFalse(q.eligible("EXAMPLE", {**d, **fields}))

    def test_split_reverse_split_are_reprojected_from_print_and_unknown_is_null(self):
        d = financial()
        raw = printed()
        before = copy.deepcopy(raw)
        d["split"] = {
            "adjusted": True,
            "events": [["2027-01-01", 2], ["2027-02-01", 0.25]],
        }
        self.assertEqual(q.project(raw, d, "2027-01-20")["adjusted"], 2.07)
        self.assertEqual(q.project(raw, d, "2027-02-20")["adjusted"], 8.28)
        self.assertEqual(
            q.project(q.project(raw, d, "2027-02-20"), d, "2027-02-20"),
            q.project(raw, d, "2027-02-20"),
        )
        self.assertEqual(raw, before)
        for ledger in (
            None,
            {"events": [["2027-01-01", 0]]},
            {"events": [["2027-01-01", 2]], "adjusted": False},
            {"events": [], "proven": [["2027-02-01", 3]]},
        ):
            d["split"] = ledger
            self.assertIsNone(q.project(raw, d, "2027-02-20")["adjusted"])

    def test_restatement_and_same_day_split_hide_until_verified(self):
        d = financial()
        raw = printed()
        self.assertEqual(q.project(raw, d, "2026-12-27")["adjusted"], 4.14)
        d["quarterly"]["values"]["netIncome"] = [2_031_000_000]
        self.assertEqual(
            q.project(raw, d, "2026-12-27")["basisStatus"], "filed-GAAP-anchor-changed"
        )
        d = financial()
        d["split"] = {"adjusted": True, "events": [["2026-12-03", 2]]}
        self.assertIsNone(q.project(raw, d, "2026-12-27")["adjusted"])

    def test_conflicting_answers_in_exhibits_or_amendments_are_never_replaced(self):
        a = printed()
        b = printed(
            n=4.33,
            accession="0001108524-26-000259",
            url=URL.replace("release", "supplement"),
        )
        d = financial()
        row = q.merge_record(a, b, d, "2026-12-27")
        self.assertIsNone(row["adjusted"])
        self.assertEqual(len(row["sources"]), 2)
        self.assertEqual(q.merge_record(row, b, d, "2026-12-27"), row)
        self.assertIn("conflicting", row["basisStatus"])
        self.assertEqual(q.merge_record(a, a, d, "2026-12-27")["adjusted"], 4.14)


class Boundary(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / "docs/report/financials/EXAMPLE.json"
        self.d = financial()
        run.write(self.file, self.d)

    def test_first_run_no_history_sweep_and_only_new_quarters_later(self):
        state = run.checkpoint(self.root / run.STATE)
        run.observe(self.root, state, {}, "2026-12-27")
        self.assertEqual(state["latest"], {"EXAMPLE": "2026-10-31"})
        self.assertFalse(state["pending"])
        d = financial(end="2027-01-31", filed="2027-02-27")
        d["quarterly"]["epsFiling"] = [None]
        run.write(self.file, d)
        run.observe(self.root, state, {}, "2027-03-05")
        self.assertEqual(set(state["pending"]), {"EXAMPLE|2027-01-31"})
        self.assertEqual(run.order_pending(state, "2027-03-05"), ["EXAMPLE|2027-01-31"])

    def test_bounds_and_resumes_partial_without_starving_the_last_symbols(self):
        st = {
            "pending": {
                f"S{i}|2026-10-31": {
                    "queuedOn": "2026-12-01",
                    "count": i % 3,
                    "lastOn": f"2026-12-{i + 1:02d}",
                    "cursor": i == 4,
                }
                for i in range(14)
            }
        }
        with patch.object(run, "MAX_TARGETS", 8):
            order = run.order_pending(st, "2026-12-25")
        self.assertEqual(len(order), 8)
        self.assertTrue(order[0].startswith("S4|"))
        self.assertTrue(any(st["pending"][k]["count"] == 0 for k in order))

    def test_real_generator_records_adjusted_only_and_idempotent_same_day(self):
        raw = self.file.read_bytes()
        client = Fake()
        exhibits = {
            "complete": True,
            "reason": None,
            "exhibits": [
                {
                    "filed": "2026-12-03",
                    "accession": ACC,
                    "url": URL,
                    "html": sample_table(),
                }
            ],
        }
        with patch.object(sec, "list_exhibits", return_value=exhibits):
            x = run.daily(self.root, now("2026-12-04"), lambda p: client)
            self.assertTrue(x["published"])
            out = self.root / run.OUTPUT
            first = out.read_bytes()
            result = json.loads(first)["items"]["EXAMPLE"]["quarters"][0]
            self.assertEqual(
                (result["adjusted"], result["end"], result["accession"]),
                (4.14, "2026-10-31", ACC),
            )
            self.assertNotIn("estimate", result)
            self.assertNotIn("next", result)
            self.assertEqual(
                run.daily(
                    self.root, now("2026-12-04"), lambda p: self.fail("no extra client")
                )["http"],
                0,
            )
            self.assertEqual(out.read_bytes(), first)
            self.assertEqual(self.file.read_bytes(), raw)

    def test_history_read_once_is_taken_only_while_its_filed_figures_match(self):
        d = financial()
        d["quarterly"].update(end=["2026-07-31", "2026-10-31"], fy=[2027, 2027], fq=[2, 3], epsFiling=[None, None])
        d["quarterly"]["values"] = {"epsDiluted": [2.1, 2.47], "netIncome": [None, None]}
        run.write(self.file, d)
        for other in ("AFTER", "ZLAST"):
            run.write(self.file.with_name(other + ".json"), {**d, "symbol": other})
        line = [3.9, "2026-08-27", ACC, URL, "Non-GAAP diluted EPS", "2026-07-31"]
        gaap = {"kind": "gaap-diluted-eps", "digits": 2, "printed": 2.1}
        book = {"version": 1, "items": {s: {"2026-07-31": [[*line, [gaap]]]} for s in ("EXAMPLE", "GONE", "ZLAST")}}
        run.write(self.root / run.RECEIPTS, book)
        result = run.daily(self.root, now("2026-12-27"), lambda p: Fake())
        self.assertEqual((result["published"], result["pending"]), (True, 0))
        saved = run.public(self.root / run.OUTPUT)["items"]
        self.assertEqual([(r["end"], r["adjusted"]) for r in saved["EXAMPLE"]["quarters"]], [("2026-07-31", 3.9)])
        self.assertNotIn("GONE", saved)
        self.assertEqual(
            run.read(self.root / run.VIEW),
            {"version": 1, "stocks": {s: [["2026-07-31", 3.9]] for s in ("EXAMPLE", "ZLAST")}},
        )
        before = (self.root / run.OUTPUT).read_bytes()
        self.assertFalse(run.daily(self.root, now("2026-12-28"), lambda p: Fake())["published"])
        self.assertEqual((self.root / run.OUTPUT).read_bytes(), before)
        # What the job has read itself is never replaced, and a changed filing hides the old figure from the site.
        items = {"EXAMPLE": {"quarters": [{"end": "2026-07-31", "adjusted": 4.0, "sources": []}]}}
        run.take_receipts(items, "EXAMPLE", d, run.receipts(self.root / run.RECEIPTS), "2026-12-28")
        self.assertEqual(items["EXAMPLE"]["quarters"][0]["adjusted"], 4.0)
        d["quarterly"]["values"]["epsDiluted"][0] = 1.8
        run.write(self.file, d)
        run.daily(self.root, now("2026-12-29"), lambda p: Fake())
        self.assertEqual(set(run.read(self.root / run.VIEW)["stocks"]), {"ZLAST"})
        items = {}
        run.take_receipts(items, "EXAMPLE", d, run.receipts(self.root / run.RECEIPTS), "2026-12-29")
        self.assertEqual(items, {})

    def test_a_figure_proven_by_a_second_table_keeps_both_tables(self):
        d = financial()
        d["quarterly"].update(end=["2026-07-31", "2026-10-31"], fy=[2027, 2027], fq=[2, 3], epsFiling=[None, None])
        d["quarterly"]["values"] = {"epsDiluted": [2.1, 2.47], "netIncome": [None, None]}
        header = "Three months ended July 31 2026"
        for table, stated, taken in ((7, header, True), (1, header, False), (7, header.replace("July", "April"), False)):
            proof = {"kind": "diluted-reconciliation", "digits": 2, "printed": 3.9, "table": table, "header": stated}
            line = [3.9, "2026-08-27", ACC, URL, "Adjusted EPS", "2026-07-31", [proof], 1, "Three Months Ended July 31 2026"]
            run.write(self.root / run.RECEIPTS, {"version": 1, "items": {"EXAMPLE": {"2026-07-31": [line]}}})
            items = {}
            run.take_receipts(items, "EXAMPLE", d, run.receipts(self.root / run.RECEIPTS), "2026-12-28")
            self.assertEqual("EXAMPLE" in items, taken)

    def test_refusal_preserves_existing_bytes_and_queue_until_retry_after(self):
        out = self.root / run.OUTPUT
        d = financial()
        old = printed(end="2026-07-31")
        run.write(
            out,
            {
                "version": 1,
                "asOf": "2026-12-01T00:00:00Z",
                "items": {"EXAMPLE": {"quarters": [q.project(old, d, "2026-12-03")]}},
            },
        )
        before = out.read_bytes()
        wait = int(now("2026-12-07").timestamp())
        with patch.object(
            sec, "list_exhibits", side_effect=sec.Stop("SEC HTTP 429", wait)
        ):
            result = run.daily(self.root, now("2026-12-04"), lambda p: Fake())
        self.assertFalse(result["published"])
        self.assertEqual(out.read_bytes(), before)
        self.assertEqual(run.checkpoint(self.root / run.STATE)["notBefore"], wait)
        self.assertEqual(len(run.checkpoint(self.root / run.STATE)["pending"]), 1)
        self.assertEqual(
            run.daily(self.root, now("2026-12-06"), lambda p: self.fail("no request"))[
                "http"
            ],
            0,
        )

    def test_bounded_new_quarter_amendment_check_keeps_conflicting_prints_hidden(self):
        raw = self.file.read_bytes()
        first = {
            "filed": "2026-12-03",
            "accession": ACC,
            "url": URL,
            "html": sample_table(),
        }
        second = {
            **first,
            "accession": "0001108524-26-000260",
            "url": URL.replace("release", "revised"),
            "html": sample_table().replace("4.14", "4.22"),
        }
        for stamp, releases in [
            ("2026-12-04", [first]),
            ("2026-12-11", [first, second]),
            ("2027-01-03", [first, second]),
        ]:
            with patch.object(
                sec,
                "list_exhibits",
                return_value={"complete": True, "reason": None, "exhibits": releases},
            ):
                run.daily(self.root, now(stamp), lambda p: Fake())
        data = run.public(self.root / run.OUTPUT)["items"]["EXAMPLE"]["quarters"][0]
        self.assertIsNone(data["adjusted"])
        self.assertEqual(data["basisStatus"], "conflicting-printed-answers")
        self.assertIsNone(
            next(iter(run.checkpoint(self.root / run.STATE)["review"].values()))[
                "nextOn"
            ]
        )
        self.assertEqual(raw, self.file.read_bytes())

    def test_no_partial_or_wrong_registrant_as_evidence(self):
        t = q.target_for(self.d, "2026-10-31")
        bad = run.check_one(self.d, t, {"EXAMPLE": 99}, Fake(), "2026-12-27")
        self.assertEqual(bad[1], "unverified-issuer-CIK")
        with patch.object(
            sec,
            "list_exhibits",
            return_value={
                "complete": False,
                "reason": "unavailable",
                "exhibits": [{"html": sample_table()}],
            },
        ):
            self.assertEqual(
                run.check_one(self.d, t, {"EXAMPLE": 1108524}, Fake(), "2026-12-27"),
                (None, "unavailable"),
            )

    def test_offline_cli_zero_network_with_representative_sec_index_and_repeat_is_identical(
        self,
    ):
        cache = self.root / "replay"
        client = sec.make_offline(cache)
        from atlas.scripts.backfill_q4_eps_8k import TICKERS_URL, SUBMISSIONS_URL

        client.remember(TICKERS_URL, b'{"0":{"ticker":"EXAMPLE","cik_str":1108524}}')
        body = {
            "cik": "0001108524",
            "filings": {
                "files": [],
                "recent": {
                    "form": ["8-K"],
                    "filingDate": ["2026-12-03"],
                    "accessionNumber": [ACC],
                    "items": ["2.02,9.01"],
                },
            },
        }
        client.remember(SUBMISSIONS_URL.format(cik=1108524), json.dumps(body).encode())
        index = (
            "<table><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
            "<tr><td>2</td><td>news release</td><td>release.htm</td><td>EX-99.1</td></tr></table>"
        )
        client.remember(
            URL.rsplit("/", 1)[0] + "/" + ACC + "-index.htm", index.encode()
        )
        client.remember(URL, sample_table().encode())
        targets = [{"symbol": "EXAMPLE", "end": "2026-10-31"}]
        out = self.root / "offline.json"
        audit = self.root / "audit.json"
        raw = self.file.read_bytes()
        with patch.object(
            request.OpenerDirector,
            "open",
            side_effect=AssertionError("network forbidden"),
        ):
            actual = run.replay(
                self.root, targets, cache, out, audit, now("2026-12-27")
            )
            self.assertEqual((actual["accepted"], actual["http"]), (1, 0))
            before = out.read_bytes()
            self.assertFalse(
                run.replay(self.root, targets, cache, out, audit, now("2026-12-27"))[
                    "changed"
                ]
            )
            self.assertEqual(out.read_bytes(), before)
            self.assertEqual(self.file.read_bytes(), raw)

    def test_runner_cache_age_and_size_limits_do_not_drop_the_refusal_checkpoint(self):
        from os import utime

        cache = self.root / "cache"
        cache.mkdir()
        for name, stamp in [
            ("old.body", 10),
            ("mid.body", 90),
            ("new.body", 95),
            ("retry-until", 1),
        ]:
            f = cache / name
            f.write_bytes(b"123456")
            utime(f, (stamp, stamp))
        run.trim_runner_cache(cache, total=8, age=60, now=100)
        self.assertEqual(
            sorted(p.name for p in cache.iterdir()), ["new.body", "retry-until"]
        )

    def test_generated_owner_cannot_touch_reported_financials_and_no_manual_trigger_or_notifications(
        self,
    ):
        root = Path(__file__).resolve().parents[1]
        manifest = run.read(root / ".github/generated-paths.json")
        self.assertEqual(
            set(manifest["owners"]["adjustedEpsUs"]),
            {str(run.OUTPUT), str(run.VIEW), str(run.STATE)},
        )
        s = (root / ".github/workflows/generated-squash.yml").read_text()
        part = s.split("  adjusted-eps:\n", 1)[1].split("  notify-system-failure:", 1)[
            0
        ]
        for expected in (
            "github.event_name == 'schedule'",
            "needs.squash.result == 'success'",
            "continue-on-error: true",
            "publish adjustedEpsUs",
            "SEC_USER_AGENT",
        ):
            self.assertIn(expected, part)
        for forbidden in (
            "curl_cffi",
            "yahoo",
            "LINE_ACCESS_TOKEN",
            "notify-failure",
            "workflow_dispatch",
            "cron:",
        ):
            self.assertNotIn(forbidden, part)
        self.assertNotIn("analystEpsUs", manifest["owners"])
        self.assertNotIn(
            "contents: write",
            (root / ".github/workflows/generated-pages.yml").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
