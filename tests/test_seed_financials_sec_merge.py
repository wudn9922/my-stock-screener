"""Offline SEC seeder merge tests, using hand-written synthetic payloads."""
import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

from sec_seed_fixtures import (
    B, D, FOREIGN_BYTES, FYS, FakeSec, FakeYahoo, Fetch, ISSUER_BYTES, ISSUER_FACTS, M, NOW,
    ROOT, Runner, SCRIPTS, SHARES_CONCEPT, SPLITS, SPLIT_BYTES, SPLIT_CHART, SPLIT_FACTS,
    SYNTHETIC_BYTES, TODAY, annual, chart, columns, facts, facts_of, fin, fixture,
    issuer_shares, item, k, labels_unique, mini, plain_company, q_start, quarter_doc,
    quarters, read_bytes, read_json, replace_row, rev, sec, sec_result, split_companyfacts,
    split_income, strip, three_year_payload, today_shares, values_by_end, world, write_json,
    yahoo_document, yahoo_payload, year,
    setUpModule as setUpModule,
    tearDownModule as tearDownModule,
)


# ---------------------------------------------------------------------------------------------
# Merge into stored documents, quality gates
# ---------------------------------------------------------------------------------------------
class MergeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = sec.extract_periods(facts())
        cls.doc0, cls.info0 = sec.merge_into_document(None, cls.result, "AAPL", NOW)
        cls.yahoo = fixture("sample-AAPL.json")
        cls.doc1, cls.info1 = sec.merge_into_document(copy.deepcopy(cls.yahoo), cls.result, "AAPL", NOW)

    def test_fresh_document_schema(self):
        doc = self.doc0
        self.assertEqual(self.info0["status"], "ok")
        self.assertEqual(list(doc)[:13], list(fin.DOCUMENT_KEYS))
        self.assertEqual(list(doc)[13:], ["secConcepts"])
        self.assertEqual((doc["symbol"], doc["market"], doc["currency"], doc["foreignReporter"]),
                         ("AAPL", "US", "USD", False))
        self.assertEqual(doc["source"], fin.SOURCE_MIXED)
        self.assertEqual(doc["generatedAt"], "2026-10-11T09:00:00Z")
        self.assertEqual(doc["checkedAt"], TODAY)
        self.assertEqual(doc["fyEndMonth"], 9)
        self.assertEqual(doc["quality"]["level"], "good")
        self.assertEqual(doc["quality"]["issues"], ["debt-approx", "q4-derived"])
        self.assertEqual(doc["annual"]["src"], ["sec"] * 5)
        self.assertEqual(doc["quarterly"]["src"], ["sec"] * 23)
        self.assertEqual(doc["quarterly"]["fq"][:4], [1, 2, 3, 4])
        labels = dict(zip(doc["quarterly"]["end"], zip(doc["quarterly"]["fy"], doc["quarterly"]["fq"], strict=False), strict=False))
        self.assertEqual(labels["2022-12-31"], (2023, 1))           # 53-week FY2023
        self.assertEqual(labels["2023-09-30"], (2023, 4))
        sections = fin.read_sections(json.loads(json.dumps(doc)))   # loads through the reader without error
        self.assertEqual(len(sections["annual"]), 5)
        self.assertEqual(len(sections["quarterly"]), 23)
        self.assertEqual(doc["quarterly"]["derived"][3], 1)

    def test_merge_is_deterministic_and_idempotent(self):
        again, _ = sec.merge_into_document(None, self.result, "AAPL", NOW + timedelta(days=3))
        self.assertTrue(fin.same_content(self.doc0, again))
        over_itself, info = sec.merge_into_document(copy.deepcopy(self.doc0), self.result, "AAPL", NOW + timedelta(days=3))
        self.assertTrue(fin.same_content(self.doc0, over_itself))
        self.assertEqual(info["counts"]["replacedSec"], 28)
        self.assertEqual(info["counts"]["replacedYahoo"], 0)

    def test_previous_document_is_not_modified(self):
        yahoo = fixture("sample-AAPL.json")
        before = copy.deepcopy(yahoo)
        sec.merge_into_document(yahoo, self.result, "AAPL", NOW)
        self.assertEqual(yahoo, before)

    def test_merge_over_yahoo_file(self):
        doc, info = self.doc1, self.info1
        self.assertEqual((info["status"], info["previous"]), ("ok", "ok"))
        self.assertEqual(doc["annual"]["end"], [FYS[y][1][3] for y in range(2020, 2025)] + ["2025-09-27"])
        self.assertEqual(doc["annual"]["src"], ["sec"] * 5 + ["yahoo"])
        self.assertEqual(doc["quarterly"]["src"], ["sec"] * 23 + ["yahoo"] * 4)
        # newer Yahoo-only periods are preserved
        self.assertEqual(doc["quarterly"]["end"][-4:], ["2025-09-27", "2025-12-27", "2026-03-28", "2026-06-27"])
        revenue = dict(zip(doc["annual"]["end"], doc["annual"]["values"]["revenue"], strict=False))
        self.assertEqual(revenue["2022-09-24"], annual("rev", 2022))            # SEC value wins
        self.assertEqual(revenue["2025-09-27"], 416 * B)                         # Yahoo-only year kept
        fcf = dict(zip(doc["annual"]["end"], doc["annual"]["values"]["fcfYahoo"], strict=False))
        self.assertIsNone(fcf["2024-09-28"])                                    # no Yahoo values copied into SEC periods
        self.assertEqual(fcf["2025-09-27"], 108160000000)
        self.assertEqual(doc["_fixture"], self.yahoo["_fixture"])               # unknown top-level keys survive
        self.assertEqual(list(doc).index("secConcepts"), len(doc) - 1)
        self.assertEqual(self.info1["counts"]["replacedYahoo"], 4 + 5)          # 4 annual + 5 quarterly overlaps

    def test_yahoo_month_end_label_of_52_53_week_year_is_not_duplicated(self):
        # Yahoo labels the SEC 2022-09-24 year end as 2022-09-30 (6 days apart, beyond SAME_PERIOD_DAYS)
        prev = fixture("sample-AAPL.json")
        index = prev["annual"]["end"].index("2022-09-24")
        prev["annual"]["end"][index] = "2022-09-30"
        doc, info = sec.merge_into_document(prev, self.result, "AAPL", NOW)
        self.assertNotIn("2022-09-30", doc["annual"]["end"])
        self.assertIn("2022-09-24", doc["annual"]["end"])
        self.assertEqual(len(doc["annual"]["end"]), len(set(doc["annual"]["end"])))
        self.assertEqual(info["counts"]["replacedYahoo"], self.info1["counts"]["replacedYahoo"])
        # a Yahoo year 12 days away is beyond the annual window, but overlaps the SEC year: it is not
        # kept next to it (B3, never two overlapping periods)
        prev = fixture("sample-AAPL.json")
        prev["annual"]["end"][index] = "2022-10-06"
        doc, info = sec.merge_into_document(prev, self.result, "AAPL", NOW)
        self.assertNotIn("2022-10-06", doc["annual"]["end"])
        self.assertEqual(info["counts"]["droppedOverlap"], 1)

    def test_yahoo_differs_revision_over_two_percent_only(self):
        revisions = self.doc1["quality"]["revisions"]
        kinds = {(r["kind"], r["period"], r["end"], r["field"]) for r in revisions}
        self.assertIn(("yahoo-differs", "annual", "2022-09-24", "revenue"), kinds)
        self.assertNotIn(("yahoo-differs", "annual", "2024-09-28", "revenue"), kinds)       # within 2 %
        r = next(r for r in revisions if r["end"] == "2022-09-24" and r["field"] == "revenue")
        # same orientation as build_financials.merge_section: old = SEC value, new = Yahoo value
        self.assertEqual((r["old"], r["new"], r["seen"]), (annual("rev", 2022), 394 * B, TODAY))
        self.assertIn("yahoo-differs", self.doc1["quality"]["issues"])
        self.assertEqual(self.doc1["quality"]["issues"][-2:], ["debt-approx", "q4-derived"])   # SEC-only codes last

    def test_second_seed_over_merged_file_is_stable(self):
        doc2, info2 = sec.merge_into_document(copy.deepcopy(self.doc1), self.result, "AAPL", NOW + timedelta(days=1))
        self.assertTrue(fin.same_content(self.doc1, doc2))
        self.assertEqual(info2["counts"]["replacedYahoo"], 0)
        self.assertEqual(info2["counts"]["replacedSec"], 28)

    def test_yahoo_run_never_overwrites_sec_periods(self):
        before = fin.read_sections(self.doc1)
        sec_before = {(f, p["end"]): dict(p["values"]) for f in ("annual", "quarterly")
                      for p in before[f] if p["src"] == "sec"}
        payload = fixture("yahoo_us_full.json")
        updated, _ = fin.update_document(copy.deepcopy(self.doc1), payload, "AAPL", NOW + timedelta(days=2))
        after = fin.read_sections(updated)
        for frequency in ("annual", "quarterly"):
            for p in after[frequency]:
                if (frequency, p["end"]) in sec_before:
                    self.assertEqual(p["src"], "sec", p["end"])
                    for field, value in sec_before[(frequency, p["end"])].items():
                        self.assertEqual(p["values"].get(field), value, (p["end"], field))
        self.assertEqual(updated["annual"]["src"][:5], ["sec"] * 5)
        self.assertEqual(len(sec_before), 28)
        self.assertEqual(sum(1 for f in ("annual", "quarterly") for p in after[f] if p["src"] == "sec"), 28)
        self.assertEqual(updated["secConcepts"], self.doc1["secConcepts"])
        self.assertIn("derived", updated["quarterly"])
        # SEC seeding on top of the Yahoo-updated file lands on the same content again
        doc4, _ = sec.merge_into_document(copy.deepcopy(updated), self.result, "AAPL", NOW + timedelta(days=3))
        doc5, _ = sec.merge_into_document(copy.deepcopy(doc4), self.result, "AAPL", NOW + timedelta(days=4))
        self.assertTrue(fin.same_content(doc4, doc5))

    def test_corrupt_or_foreign_previous_is_flagged(self):
        bad = copy.deepcopy(self.doc1)
        bad["annual"]["src"] = ["sec"]
        doc, info = sec.merge_into_document(bad, self.result, "AAPL", NOW)
        self.assertEqual((info["status"], info["previous"]), ("corrupt-previous", "corrupt"))
        self.assertNotIn("_fixture", doc)                      # nothing of a broken file is carried over
        other = copy.deepcopy(self.doc1)
        other["symbol"] = "MSFT"
        self.assertEqual(sec.merge_into_document(other, self.result, "AAPL", NOW)[1]["status"], "corrupt-previous")
        eur = fixture("sample-AAPL.json")
        eur["currency"] = "EUR"
        self.assertIsNone(sec.merge_into_document(eur, self.result, "AAPL", NOW)[0])
        self.assertIsNone(sec.merge_into_document(None, self.result, "2330.TW", NOW)[0])

    def test_quality_partial_with_fewer_than_four_annual_years(self):
        result = sec.extract_periods(three_year_payload())
        self.assertEqual(len(result.annual), 3)
        doc, info = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertEqual(doc["quality"]["level"], "partial")
        self.assertIn("short-history", doc["quality"]["issues"])
        self.assertEqual(info["level"], "partial")

    def test_quality_gate_four_years_of_each_field(self):
        gated = copy.deepcopy(self.result)
        for p in gated.annual[:2]:                    # only 3 years of operating cash flow
            p["values"].pop("operatingCashFlow")
        doc, _ = sec.merge_into_document(None, gated, "AAPL", NOW)
        self.assertEqual(doc["quality"]["level"], "partial")
        self.assertEqual(self.doc0["quality"]["level"], "good")

    def test_quality_limited_with_quarter_annual_mismatch(self):
        # A reported FY2022 Q4 (a 3-month value in the 10-K) that does not fit the annual value
        payload = facts()
        concept = "RevenueFromContractWithCustomerExcludingAssessedTax"
        points = payload["facts"]["us-gaap"][concept]["units"]["USD"]
        k10 = max((p for p in points if p["form"] == "10-K" and p["end"] == "2022-09-24" and p["start"] == "2021-09-26"),
                  key=lambda p: p["filed"])         # the FY2024 10-K, which also reports FY2022
        # CHANGED (Q4 scope check): a Q4 twice what the 10-K's year leaves after nine months is another
        # scope and is rejected; Q4 is then derived from the year and the 9-month YTD as usual
        doubled = copy.deepcopy(payload)
        doubled["facts"]["us-gaap"][concept]["units"]["USD"].append(dict(k10, start=q_start(2022, 3), val=rev(2022, 3) * 2))
        q = {p["end"]: p for p in sec.extract_periods(doubled).quarterly}["2022-09-24"]
        self.assertNotEqual(q["values"]["revenue"], rev(2022, 3) * 2)
        self.assertEqual(q["extra"]["derived"], 1)
        # 24% too high: still in the year's scope (25%), but four quarters miss the year by > 5%
        points.append(dict(k10, start=q_start(2022, 3), val=round(rev(2022, 3) * 1.24)))
        result = sec.extract_periods(payload)
        self.assertEqual({p["end"]: p["values"]["revenue"] for p in result.quarterly}["2022-09-24"],
                         round(rev(2022, 3) * 1.24))
        doc, _ = sec.merge_into_document(None, result, "AAPL", NOW)
        self.assertIn("quarter-annual-mismatch", doc["quality"]["issues"])
        self.assertEqual(doc["quality"]["level"], "limited")
        # CHANGED (rule C): a doubled Q2 3-month value no longer yields a Q4 that absorbs the error
        # (Q1+Q2+Q3 ≠ 9-month YTD → no Q4 at all instead of a fabricated one)
        payload = facts()
        for point in payload["facts"]["us-gaap"][concept]["units"]["USD"]:
            if point["end"] == "2022-03-26" and point["start"] == "2021-12-26":    # FY2022 Q2, 3M value only
                point["val"] = point["val"] * 2
        q = {p["end"]: p["values"] for p in sec.extract_periods(payload).quarterly}
        self.assertNotIn("revenue", q["2022-09-24"])
        self.assertEqual(q["2022-09-24"]["netIncome"], annual("ni", 2022, True) - sum(item("ni", 2022, i) for i in range(3)))

    def test_eps_inconsistent_flagged(self):
        bad = copy.deepcopy(self.result)
        bad.annual[1]["values"]["epsDiluted"] *= 2
        doc, _ = sec.merge_into_document(None, bad, "AAPL", NOW)
        self.assertIn("eps-inconsistent", doc["quality"]["issues"])
        self.assertNotIn("eps-inconsistent", self.doc0["quality"]["issues"])
        self.assertTrue(sec.eps_inconsistent({"epsDiluted": 1.0, "netIncome": 100, "dilutedShares": 50}))
        self.assertFalse(sec.eps_inconsistent({"epsDiluted": 1.0, "netIncome": 100, "dilutedShares": 100}))
        self.assertFalse(sec.eps_inconsistent({"epsDiluted": 1.0}))

    def test_negative_equity_flagged(self):
        negative = copy.deepcopy(self.result)
        negative.annual[-1]["values"]["equity"] = -5 * B
        doc, _ = sec.merge_into_document(None, negative, "AAPL", NOW)
        self.assertIn("negative-equity", doc["quality"]["issues"])
        self.assertNotIn("negative-equity", self.doc0["quality"]["issues"])

    def test_retention_20_annual_60_quarterly(self):
        many = copy.deepcopy(self.result)
        many.annual = [fin.period("%d-09-28" % y, {"revenue": y, "netIncome": 1}, "sec") for y in range(1995, 2020)] + many.annual
        many.quarterly = [
            fin.period((D("2000-01-01") + timedelta(days=91 * n)).isoformat(), {"revenue": n + 1}, "sec")
            for n in range(60)
        ] + many.quarterly
        doc, info = sec.merge_into_document(None, many, "AAPL", NOW)
        self.assertEqual(len(doc["annual"]["end"]), 20)
        self.assertEqual(doc["annual"]["end"][0], "2005-09-28")
        self.assertEqual(doc["annual"]["end"][-1], "2024-09-28")
        self.assertEqual(len(doc["quarterly"]["end"]), 60)
        self.assertEqual(doc["quarterly"]["end"][-1], "2025-06-28")
        self.assertEqual(info["counts"]["trimmedSec"], 10 + 23)
        self.assertEqual((fin.KEEP_ANNUAL, fin.KEEP_QUARTERLY), (20, 60))

    def test_stored_sec_period_missing_from_new_run_is_kept(self):
        older = copy.deepcopy(self.doc0)
        older["annual"]["end"].insert(0, "2018-09-29")
        older["annual"]["fy"].insert(0, 2018)
        older["annual"]["src"].insert(0, "sec")
        for column in older["annual"]["values"].values():
            column.insert(0, None)
        older["annual"]["values"]["revenue"][0] = 1
        doc, info = sec.merge_into_document(older, self.result, "AAPL", NOW)
        self.assertEqual(doc["annual"]["end"][0], "2018-09-29")
        self.assertEqual(info["counts"]["keptSec"], 1)
        again, _ = sec.merge_into_document(copy.deepcopy(doc), self.result, "AAPL", NOW)
        self.assertTrue(fin.same_content(doc, again))


# ---------------------------------------------------------------------------------------------
# main(): the CLI end to end
# ---------------------------------------------------------------------------------------------
class MainTest(unittest.TestCase):
    ENTRIES = {
        "AAPL": (320193, SYNTHETIC_BYTES),
        "MSFT": (789019, SYNTHETIC_BYTES),
        "BRK-B": (1067983, SYNTHETIC_BYTES),
        "TSM": (1046179, FOREIGN_BYTES),
        "GONE": (999, 404),
    }

    def test_successor_registrant_without_history_falls_back_to_predecessor_cik(self):
        # synthetic: XOM's SEC ticker entry now points at a holding company with a single 10-K year
        successor = mini({"Revenues": [k("2025-01-01", "2025-12-31", 121, filed="2026-02-01")]})
        entries = {"XOM": (2115436, successor), "OLD": (34088, SYNTHETIC_BYTES)}
        runner = Runner(self)
        with mock.patch.dict(sec.PREDECESSOR_CIKS, {}, clear=True):
            code, text = runner.run(world(entries), "--tickers", "XOM", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("XOM skipped (short-history)", text)
        self.assertEqual(runner.files(), [])
        fake = world(entries)
        with mock.patch.dict(sec.PREDECESSOR_CIKS, {"XOM": "0000034088"}, clear=True):
            code, text = runner.run(fake, "--tickers", "XOM", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("XOM written", text)
        self.assertEqual(read_json(runner.path("XOM.json"))["symbol"], "XOM")
        self.assertIn("https://data.sec.gov/api/xbrl/companyfacts/CIK0000034088.json", fake.urls())

    def test_end_to_end_new_files(self):
        runner = Runner(self)
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--tickers", "aapl, MSFT,brk.b,TSM,GONE,NOCIK,2330.TW,^bad")
        self.assertEqual(code, 0, text)
        self.assertEqual(runner.files(), ["AAPL.json", "BRK-B.json", "MSFT.json"])    # no foreign / 404 / tmp files
        for key in ("AAPL", "MSFT", "BRK-B"):
            document = read_json(runner.path(key + ".json"))
            self.assertEqual(document["symbol"], key)
            self.assertEqual(list(document)[:13], list(fin.DOCUMENT_KEYS))
            fin.read_sections(document)
            self.assertEqual(fin.load_document(runner.path(key + ".json"), key)[0], "ok")
        # progress lines: index/total, key, result, counts, level
        self.assertIn("[1/6] AAPL written annual=5 quarters=23 level=good (new file)", text)
        self.assertIn("[3/6] BRK-B written", text)
        self.assertIn("[4/6] TSM skipped (foreign-filer)", text)
        self.assertIn("[5/6] GONE no-facts", text)
        self.assertIn("[6/6] NOCIK no-cik", text)
        self.assertIn("2330.TW not-us", text)
        self.assertIn("^bad bad-ticker", text)
        self.assertIn("Reminder: estimated duration", text)
        self.assertIn("written: 3", text)
        self.assertIn("skip reason foreign-filer: 1", text)
        self.assertIn("index.json: absent", text)           # never created
        self.assertRegex(text, r"written \d{5,} bytes")
        # requests: tickers map + facts of the 5 tickers having a CIK, in order, zero padded
        self.assertEqual(fake.urls(), [
            sec.TICKERS_URL,
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json",
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0001067983.json",
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0001046179.json",
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000999.json",
        ])
        self.assertEqual(runner.sleeps, [sec.MIN_INTERVAL] * 6)
        # written with the Yahoo flow's writer: compact JSON + newline
        with open(runner.path("AAPL.json"), encoding="utf-8") as file:
            body = file.read()
        self.assertTrue(body.endswith("}\n"))
        self.assertEqual(body, json.dumps(json.loads(body), ensure_ascii=False, separators=(",", ":")) + "\n")
        self.assertFalse(os.path.exists(runner.report))

    def test_second_run_skips_and_force_is_idempotent(self):
        runner = Runner(self)
        fake = world(self.ENTRIES)
        runner.run(fake, "--tickers", "AAPL,MSFT")
        first = {name: read_bytes(runner.path(name)) for name in runner.files()}
        before = len(fake.requests)
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT", now=NOW + timedelta(days=9))
        self.assertEqual(code, 0)
        self.assertIn("AAPL already-sec", text)
        self.assertIn("already-sec: 2", text)
        self.assertEqual(len(fake.requests) - before, 1)       # only the ticker map
        self.assertEqual(first, {name: read_bytes(runner.path(name)) for name in runner.files()})
        # --force fetches again; identical content → the files are not rewritten at all
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT", "--force", now=NOW + timedelta(days=9))
        self.assertEqual(code, 0)
        self.assertIn("AAPL unchanged", text)
        self.assertEqual(first, {name: read_bytes(runner.path(name)) for name in runner.files()})
        # a fresh run elsewhere on another day equals the first one apart from the run timestamps
        other = Runner(self)
        other.run(fake, "--tickers", "AAPL,MSFT", now=NOW + timedelta(days=40))
        for key in ("AAPL", "MSFT"):
            self.assertEqual(strip(read_json(other.path(key + ".json"))), strip(read_json(runner.path(key + ".json"))))
            self.assertNotEqual(read_json(other.path(key + ".json"))["generatedAt"],
                                read_json(runner.path(key + ".json"))["generatedAt"])

    def test_merge_into_existing_yahoo_file_keeps_cadence(self):
        runner = Runner(self)
        yahoo = fixture("sample-AAPL.json")
        yahoo["checkedAt"] = "2026-09-20"
        write_json(runner.path("AAPL.json"), yahoo)
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--tickers", "AAPL")
        self.assertEqual(code, 0)
        self.assertIn("AAPL written", text)
        self.assertIn("(merged into existing file)", text)
        document = read_json(runner.path("AAPL.json"))
        self.assertEqual(document["annual"]["src"], ["sec"] * 5 + ["yahoo"])
        self.assertEqual(document["checkedAt"], "2026-09-20")          # Yahoo cadence untouched
        self.assertEqual(document["generatedAt"], "2026-10-11T09:00:00Z")
        # Yahoo-only newer periods survive, the Yahoo run keeps SEC periods afterwards
        updated, _ = fin.update_document(document, fixture("yahoo_us_full.json"), "AAPL", NOW + timedelta(days=1))
        self.assertEqual(updated["annual"]["src"][:5], ["sec"] * 5)

    def test_index_json_only_touches_written_entries(self):
        runner = Runner(self)
        write_json(runner.path("AAPL.json"), dict(fixture("sample-AAPL.json"), checkedAt="2026-09-20"))
        index = {
            "version": 1, "generatedAt": "2026-10-01T00:00:00Z",
            "items": {
                "AAPL": {"market": "US", "currency": "USD", "latestAnnual": "2025-09-27",
                         "latestQuarter": "2026-06-27", "checkedAt": "2026-09-20", "level": "good",
                         "lastListed": "2026-07-01"},
                "OTHER": {"market": "US", "currency": "USD", "latestAnnual": None, "latestQuarter": None,
                          "checkedAt": "2026-08-01", "level": "limited", "lastListed": "2026-08-02"},
            },
            "misses": {"NOPE": "2026-09-01"},
            "failures": {"BAD": "2026-09-02"},
        }
        write_json(runner.path("index.json"), index)
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT,TSM")
        self.assertEqual(code, 0)
        self.assertIn("index.json: updated (2 entries)", text)
        after = read_json(runner.path("index.json"))
        self.assertEqual(after["items"]["OTHER"], index["items"]["OTHER"])
        self.assertEqual((after["version"], after["generatedAt"], after["misses"], after["failures"]),
                         (1, index["generatedAt"], index["misses"], index["failures"]))
        self.assertEqual(sorted(after["items"]), ["AAPL", "MSFT", "OTHER"])
        aapl = read_json(runner.path("AAPL.json"))
        self.assertEqual(after["items"]["AAPL"], fin.index_item(aapl, "2026-09-20", "2026-07-01"))
        self.assertEqual(after["items"]["AAPL"]["lastListed"], "2026-07-01")           # preserved
        self.assertEqual(after["items"]["AAPL"]["checkedAt"], "2026-09-20")
        self.assertEqual(after["items"]["AAPL"]["latestQuarter"], "2026-06-27")
        self.assertEqual(after["items"]["MSFT"]["lastListed"], TODAY)                   # new entry: today
        self.assertEqual(after["items"]["MSFT"]["level"], "good")
        self.assertNotIn("TSM", after["items"])
        self.assertEqual(runner.files(), ["AAPL.json", "MSFT.json", "index.json"])
        # an unreadable index.json is left alone
        write_json(runner.path("index.json"), ["not", "an", "index"])
        os.remove(runner.path("MSFT.json"))
        code, text = runner.run(fake, "--tickers", "MSFT")
        self.assertIn("index.json: unreadable", text)
        self.assertEqual(read_json(runner.path("index.json")), ["not", "an", "index"])

    def test_corrupt_previous_file_is_never_overwritten(self):
        runner = Runner(self)
        os.makedirs(runner.out)
        garbage = '{"version": 1, "annual": {"end": ["2024-12-31"], "values": {"revenue": []}}}'
        with open(runner.path("AAPL.json"), "w", encoding="utf-8") as file:
            file.write(garbage)
        other = fixture("sample-AAPL.json")
        other["symbol"] = "AAPL"
        write_json(runner.path("MSFT.json"), other)               # MSFT.json holding another stock's data
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT", "--force")
        self.assertEqual(code, 0)
        self.assertIn("AAPL corrupt-previous", text)
        self.assertIn("MSFT corrupt-previous", text)
        self.assertEqual(read_bytes(runner.path("AAPL.json")).decode("utf-8"), garbage)
        self.assertEqual(read_json(runner.path("MSFT.json")), other)
        self.assertEqual(fake.urls(), [sec.TICKERS_URL])           # not even fetched

    def test_symbol_list_comes_from_collect_symbols_and_limit(self):
        runner = Runner(self)
        write_json(os.path.join(runner.report, "latest.json"), {"groups": [
            {"items": [{"symbol": "2330.TW"}, {"symbol": "MSFT"}, {"symbol": "brk.b"}]}]})
        write_json(os.path.join(runner.report, "themes.json"), {"themes": [{"constituents": [{"symbol": "AAPL"}, {"symbol": "MSFT"}]}]})
        write_json(os.path.join(runner.report, "universe.json"), {"fields": ["symbol", "name"], "markets": {
            "US": {"rows": [["AAPL", ""], ["ZZZZ", ""]]}, "TW": {"rows": [["2330.TW", ""]]}}})
        fake = world(self.ENTRIES)
        code, text = runner.run(fake)
        self.assertEqual(code, 0, text)
        # TW dropped, duplicates dropped, order: latest.json, themes.json, universe.json
        self.assertIn("[1/4] MSFT written", text)
        self.assertIn("[2/4] BRK-B written", text)
        self.assertIn("[3/4] AAPL written", text)
        self.assertIn("[4/4] ZZZZ no-cik", text)
        self.assertEqual(runner.files(), ["AAPL.json", "BRK-B.json", "MSFT.json"])
        limited = Runner(self)
        limited.report = runner.report
        fake = world(self.ENTRIES)
        code, text = limited.run(fake, "--limit", "2")
        self.assertEqual(limited.files(), ["BRK-B.json", "MSFT.json"])
        self.assertIn("2 tickers", text)
        self.assertEqual(len(fake.requests), 3)

    def test_tickers_bypasses_collect_symbols(self):
        runner = Runner(self)
        fake = world(self.ENTRIES)
        with mock.patch.object(sec, "collect_symbols", side_effect=AssertionError("must not be called")):
            code, text = runner.run(fake, "--tickers", "msft")
        self.assertEqual(code, 0)
        self.assertEqual(runner.files(), ["MSFT.json"])
        with mock.patch.object(sec, "collect_symbols", side_effect=AssertionError):
            code, text = runner.run(world(self.ENTRIES), "--tickers", "AAPL,MSFT,BRK-B", "--limit", "1", "--force")
        self.assertIn("[1/1] AAPL", text)

    def test_default_directories_are_relative_to_the_repo_root(self):
        self.assertEqual(os.path.normcase(sec.REPO_ROOT), os.path.normcase(ROOT))
        tmp = tempfile.mkdtemp(prefix="sec-seed-root-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_json(os.path.join(tmp, "docs", "report", "universe.json"),
                   {"fields": ["symbol"], "markets": {"US": {"rows": [["AAPL"]]}}})
        fake = world(self.ENTRIES)
        client = sec.SecClient("T", opener=fake, sleeper=lambda s: None)
        with mock.patch.object(sec, "REPO_ROOT", tmp), contextlib.redirect_stdout(io.StringIO()):
            code = sec.main([], client=client, now=NOW, environ={})
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(tmp, "docs", "report", "financials", "AAPL.json")))

    def test_stops_after_ten_consecutive_failures_keeping_written_files(self):
        runner = Runner(self)
        entries = {"AAPL": (320193, SYNTHETIC_BYTES), "MSFT": (789019, SYNTHETIC_BYTES)}
        for number in range(6):
            entries["BAD%d" % number] = (5000 + number, 429)
        fake = world(entries)
        write_json(runner.path("index.json"), {"version": 1, "generatedAt": "x", "items": {}, "misses": {}, "failures": {}})
        code, text = runner.run(fake, "--tickers", ",".join(entries))
        self.assertEqual(code, 1)
        self.assertIn("STOPPED: 10 consecutive failed requests", text)
        self.assertEqual(runner.files(), ["AAPL.json", "MSFT.json", "index.json"])
        self.assertIn("[3/8] BAD0 fetch-error", text)          # 6 attempts, then on to the next ticker
        self.assertNotIn("BAD2 ", text)
        self.assertIn("not-processed: 5", text)
        self.assertEqual(sorted(read_json(runner.path("index.json"))["items"]), ["AAPL", "MSFT"])
        self.assertEqual(fin.load_document(runner.path("AAPL.json"), "AAPL")[0], "ok")
        # exponential backoff was used for the 429s (injected sleeper, nothing really slept)
        self.assertEqual([s for s in runner.sleeps if s != sec.MIN_INTERVAL][:5], [2, 4, 8, 16, 32])
        self.assertTrue(all(s >= sec.MIN_INTERVAL for s in runner.sleeps))

    def test_ticker_map_failure_stops_cleanly(self):
        runner = Runner(self)
        fake = FakeSec()
        fake.route(sec.TICKERS_URL, (503, b""))
        code, text = runner.run(fake, "--tickers", "AAPL")
        self.assertEqual(code, 1)
        self.assertIn("STOPPED", text)
        self.assertEqual(runner.files(), [])

    def test_fetch_error_of_one_ticker_does_not_stop_the_run(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, 500), "MSFT": (789019, SYNTHETIC_BYTES)})
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT")
        self.assertEqual(code, 0)
        self.assertIn("AAPL fetch-error", text)
        self.assertIn("MSFT written", text)
        self.assertEqual(runner.files(), ["MSFT.json"])

    def test_garbage_payload_is_an_error_not_a_crash(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, json.dumps({"facts": {"us-gaap": "junk"}}).encode()),
                      "MSFT": (789019, SYNTHETIC_BYTES)})
        code, text = runner.run(fake, "--tickers", "AAPL,MSFT")
        self.assertEqual(code, 0)
        self.assertIn("AAPL skipped (no-us-gaap)", text)
        self.assertEqual(runner.files(), ["MSFT.json"])

    def test_unexpected_extraction_error_is_logged_and_the_run_continues(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, SYNTHETIC_BYTES), "MSFT": (789019, SYNTHETIC_BYTES)})
        real = sec.extract_periods
        calls = []

        def flaky(payload, reference=None):
            calls.append(1)
            if len(calls) == 1:
                raise KeyError("boom")
            return real(payload, reference)

        with mock.patch.object(sec, "extract_periods", flaky):
            code, text = runner.run(fake, "--tickers", "AAPL,MSFT")
        self.assertEqual(code, 0)
        self.assertIn("AAPL extract-error (KeyError", text)
        self.assertIn("MSFT written", text)
        self.assertEqual(runner.files(), ["MSFT.json"])

    def test_script_entry_point_refuses_in_ci_without_touching_the_network(self):
        import subprocess
        env = dict(os.environ, CI="true")
        env.pop("SEC_USER_AGENT", None)
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "seed_financials_sec.py"), "--tickers", "AAPL"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)
        self.assertIn("local manual use only", done.stdout)
        env = dict(os.environ, SEC_USER_AGENT="  ")
        env.pop("CI", None)
        env.pop("GITHUB_ACTIONS", None)
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "seed_financials_sec.py"), "--tickers", "AAPL"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)
        self.assertIn("SEC_USER_AGENT", done.stdout)

    def test_nothing_to_do(self):
        runner = Runner(self)
        fake = world(self.ENTRIES)
        code, text = runner.run(fake)            # empty report / data dirs
        self.assertEqual(code, 0)
        self.assertIn("No US symbols", text)
        self.assertEqual(fake.requests, [])


class SplitMergeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = sec.extract_periods(copy.deepcopy(SPLIT_FACTS))
        cls.fetch = Fetch(SPLIT_CHART)
        cls.doc, cls.info = sec.merge_into_document(None, cls.result, "SYN", NOW, cls.fetch)
        cls.raw, cls.raw_info = sec.merge_into_document(None, cls.result, "SYN", NOW)

    def assert_one_basis(self, document):
        """Every share count is today's, every EPS = net income / today's share count (± the 2-decimal
        rounding of the reported EPS; a missed split would be off by ×4 or more)."""
        for frequency in ("annual", "quarterly"):
            for end, values in columns(document, frequency).items():
                year = int(end[:4])
                if values.get("dilutedShares") is not None:
                    self.assertEqual(values["dilutedShares"], today_shares(year), (frequency, end))
                if values.get("epsDiluted") is not None:
                    q4 = frequency == "quarterly" and end.endswith("12-31")    # annual − 3 rounded quarters
                    self.assertAlmostEqual(values["epsDiluted"], values["netIncome"] / today_shares(year),
                                           delta=0.0201 if q4 else 0.0051, msg=(frequency, end))
        sections = fin.read_sections(json.loads(json.dumps(document)))
        self.assertFalse(fin.share_jump([sections["annual"], sections["quarterly"]]))

    def test_synthetic_input_mixes_raw_and_restated_periods(self):
        a = {p["end"]: p["values"] for p in self.result.annual}
        self.assertEqual(a["2011-12-31"]["dilutedShares"], today_shares(2011) // 28)   # last filed 2014-02 (pre 7:1)
        self.assertEqual(a["2012-12-31"]["dilutedShares"], today_shares(2012) // 4)    # restated by the 2015 10-K
        self.assertEqual(a["2017-12-31"]["dilutedShares"], today_shares(2017) // 4)
        self.assertEqual(a["2018-12-31"]["dilutedShares"], today_shares(2018))         # restated after the 4:1
        q = {p["end"]: p["values"] for p in self.result.quarterly}
        self.assertEqual(q["2013-03-31"]["dilutedShares"], today_shares(2013) // 28)   # 10-Q filed 2014-05
        self.assertEqual(q["2013-09-30"]["dilutedShares"], today_shares(2013) // 4)    # 10-Q filed 2014-11
        self.assertTrue(fin.share_jump([self.result.annual, self.result.quarterly]))

    def test_split_fetched_once_and_applied_to_annual_and_quarterly(self):
        self.assertEqual(self.fetch.calls, 1)
        self.assertEqual(self.info["chart"], "fetched")
        self.assertFalse(self.info["shareJump"])
        self.assertTrue(self.info["splitAdjusted"])
        self.assertEqual(self.doc["split"], {"adjusted": True, "events": [["2014-06-09", 7], ["2020-08-31", 4]]})
        self.assertIn("split-adjusted", self.doc["quality"]["issues"])
        self.assertNotIn("eps-inconsistent", self.doc["quality"]["issues"])
        self.assert_one_basis(self.doc)
        a = columns(self.doc, "annual")
        self.assertEqual(a["2011-12-31"]["dilutedShares"], today_shares(2011))         # × 28
        self.assertEqual(a["2011-12-31"]["epsDiluted"], round(round(split_income(2011) / (today_shares(2011) // 28), 2) / 28, 4))
        self.assertEqual(a["2015-12-31"]["dilutedShares"], today_shares(2015))         # × 4
        # periods already on today's basis are left exactly as reported
        reported = {p["end"]: p["values"] for p in self.result.annual}
        for end in ("2018-12-31", "2021-12-31", "2023-12-31"):
            self.assertEqual(a[end]["epsDiluted"], reported[end]["epsDiluted"])
            self.assertEqual(a[end]["dilutedShares"], reported[end]["dilutedShares"])
        # money values never change
        self.assertEqual(self.doc["annual"]["values"]["netIncome"], self.raw["annual"]["values"]["netIncome"])
        self.assertEqual(self.doc["quarterly"]["values"]["revenue"], self.raw["quarterly"]["values"]["revenue"])

    def test_q4_eps_follows_its_annual_period_and_mixed_bases_are_not_derived(self):
        q = columns(self.doc, "quarterly")
        # FY2016: annual EPS and Q1-Q3 EPS all on the ÷4 basis → derived, then × 1/4 with the annual period
        q4_income = split_income(2016) - 3 * (split_income(2016) // 4)
        self.assertAlmostEqual(q["2016-12-31"]["epsDiluted"], q4_income / today_shares(2016), delta=0.002)
        self.assertIsNone(q["2016-12-31"]["dilutedShares"])
        self.assertAlmostEqual(q["2010-12-31"]["epsDiluted"],
                               (split_income(2010) - 3 * (split_income(2010) // 4)) / today_shares(2010), delta=0.002)
        # FY2012 (annual ÷4, quarters ÷28) and FY2019 (quarters ÷4): as reported the four pieces have no one share
        # basis, so extraction derives no Q4 EPS. The split adjustment then puts annual and quarterly values on
        # today's basis, and fill_q4_eps derives the Q4 EPS there (± the cent rounding of the reported EPS)
        raw_q = {p["end"]: p["values"] for p in self.result.quarterly}
        for end in ("2012-12-31", "2019-12-31"):
            self.assertNotIn("epsDiluted", raw_q[end], end)
            self.assertIsNotNone(q[end]["netIncome"], end)
            self.assertAlmostEqual(q[end]["epsDiluted"], q[end]["netIncome"] / today_shares(int(end[:4])),
                                   delta=0.0201, msg=end)
        self.assertIn("epsDiluted", raw_q["2022-12-31"])

    def test_without_fetch_values_stay_as_reported_and_jump_is_flagged(self):
        self.assertTrue(self.raw_info["shareJump"])
        self.assertIsNone(self.raw_info["chart"])
        self.assertEqual(self.raw["split"], {"adjusted": False, "events": []})
        self.assertNotIn("split-adjusted", self.raw["quality"]["issues"])
        a = columns(self.raw, "annual")
        self.assertEqual(a["2011-12-31"]["dilutedShares"], today_shares(2011) // 28)

    def test_fetch_failure_keeps_as_reported_values_and_never_raises_or_prints(self):
        failing = Fetch(RuntimeError("HTTP 429"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            doc, info = sec.merge_into_document(None, self.result, "SYN", NOW, failing)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual(failing.calls, 1)
        self.assertEqual(info["chart"], "failed")
        self.assertEqual(info["chartError"], "RuntimeError: HTTP 429")
        self.assertTrue(info["shareJump"])
        self.assertFalse(info["splitAdjusted"])
        self.assertTrue(fin.same_content(doc, self.raw))
        # an unparsable chart payload counts as fetched without events (as in update_document)
        doc, info = sec.merge_into_document(None, self.result, "SYN", NOW, Fetch({"junk": 1}))
        self.assertEqual(info["chart"], "fetched")
        self.assertTrue(fin.same_content(doc, self.raw))

    def test_second_merge_reuses_stored_events_and_is_idempotent(self):
        never = Fetch(AssertionError("must not fetch again"))
        again, info = sec.merge_into_document(copy.deepcopy(self.doc), self.result, "SYN", NOW + timedelta(days=5), never)
        self.assertEqual(never.calls, 0)                    # no jump left after the stored events
        self.assertIsNone(info["chart"])
        self.assertTrue(info["splitAdjusted"])              # fresh raw SEC values adjusted again …
        self.assertTrue(fin.same_content(self.doc, again))  # … to exactly the same content (not twice)
        plain, info = sec.merge_into_document(copy.deepcopy(self.doc), self.result, "SYN", NOW, None)
        self.assertTrue(fin.same_content(self.doc, plain))
        self.assertFalse(info["shareJump"])
        # the Yahoo run's own pass over the stored events finds nothing left to adjust
        sections = fin.read_sections(json.loads(json.dumps(self.doc)))
        self.assertFalse(fin.adjust_splits([sections["annual"], sections["quarterly"]], sections["events"]))

    def test_stored_events_are_used_without_a_fetch(self):
        stored = {"version": 1, "symbol": "SYN",
                  "split": {"adjusted": True, "events": [["2014-06-09", 7], ["2020-08-31", 4]]}}
        never = Fetch(AssertionError("must not fetch"))
        doc, info = sec.merge_into_document(stored, self.result, "SYN", NOW, never)
        self.assertEqual(never.calls, 0)
        self.assertTrue(fin.same_content(doc, self.doc))
        # only the newer event stored (e.g. by a Yahoo run): the jump left over triggers one fetch
        partial = {"version": 1, "symbol": "SYN", "split": {"adjusted": True, "events": [["2020-08-31", 4]]}}
        once = Fetch(SPLIT_CHART)
        doc, info = sec.merge_into_document(partial, self.result, "SYN", NOW, once)
        self.assertEqual(once.calls, 1)
        self.assertTrue(fin.same_content(doc, self.doc))

    def test_adjusted_flag_is_kept_forever(self):
        stored = copy.deepcopy(self.doc)
        doc, info = sec.merge_into_document(stored, sec.extract_periods(facts()), "SYN", NOW)
        self.assertTrue(doc["split"]["adjusted"])
        self.assertIn("split-adjusted", doc["quality"]["issues"])

    def test_real_share_count_change_without_split_is_not_altered(self):
        result = sec.extract_periods(copy.deepcopy(ISSUER_FACTS))
        self.assertTrue(fin.share_jump([result.annual, result.quarterly]))
        reference, _ = sec.merge_into_document(None, result, "ISS", NOW)
        for payload in (chart(), chart(("1999-05-03", 2, 1))):          # no event / only an older split
            fetch = Fetch(payload)
            doc, info = sec.merge_into_document(None, result, "ISS", NOW, fetch)
            self.assertEqual(fetch.calls, 1)
            self.assertEqual(info["chart"], "fetched")
            self.assertFalse(info["splitAdjusted"])
            self.assertFalse(info["shareJump"])                         # checked: the jump is real
            self.assertFalse(doc["split"]["adjusted"])
            self.assertEqual(doc["annual"]["values"], reference["annual"]["values"])
            self.assertEqual(doc["quarterly"]["values"], reference["quarterly"]["values"])
            self.assertNotIn("split-adjusted", doc["quality"]["issues"])
        self.assertEqual(doc["split"]["events"], [["1999-05-03", 2]])
        a = columns(doc, "annual")
        self.assertEqual(a["2018-12-31"]["dilutedShares"], issuer_shares(2018))
        self.assertEqual(a["2017-12-31"]["dilutedShares"], issuer_shares(2017))


class SplitMainTest(unittest.TestCase):
    ENTRIES = {
        "AAPL": (320193, SYNTHETIC_BYTES),
        "SPLT": (4242, SPLIT_BYTES),
        "SPLU": (4243, SPLIT_BYTES),
        "ISSU": (4244, ISSUER_BYTES),
    }

    def factory(self, charts, fail=0):
        log = []

        def make():
            log.append(("connect",))
            if len([e for e in log if e[0] == "connect"]) <= fail:
                raise RuntimeError("Yahoo crumb HTTP 429")
            return FakeYahoo(charts, log)
        return make, log

    @staticmethod
    def url(key):
        return fin.CHART_URL.format(symbol=key)

    def test_yahoo_created_lazily_once_and_splits_applied(self):
        runner = Runner(self)
        make, log = self.factory({self.url("SPLT"): SPLIT_CHART, self.url("SPLU"): SPLIT_CHART,
                                  self.url("ISSU"): chart()})
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--tickers", "AAPL,SPLT,ISSU,SPLU", yahoo=make)
        self.assertEqual(code, 0, text)
        self.assertEqual(log, [
            ("connect",),
            ("chart", self.url("SPLT"), {"events": "split", "range": "max", "interval": "1mo"}),
            ("chart", self.url("ISSU"), {"events": "split", "range": "max", "interval": "1mo"}),
            ("chart", self.url("SPLU"), {"events": "split", "range": "max", "interval": "1mo"}),
        ])
        self.assertEqual(runner.yahoo_sleeps, [fin.REQUEST_DELAY] * 3)      # after every chart request
        self.assertEqual(runner.sleeps, [sec.MIN_INTERVAL] * 5)             # SEC pacing unchanged
        self.assertIn("[2/4] SPLT written", text)
        self.assertIn("[split-adjusted, 2 event(s)]", text)
        self.assertNotIn("split-check-pending", text.split("Summary")[0])
        self.assertIn("split checks: Yahoo connected, 3 chart request(s)", text)
        self.assertIn("split events fetched: 3 ticker(s), 2 with split events (SPLT, SPLU)", text)
        self.assertIn("split-adjusted: 2 ticker(s) (SPLT, SPLU)", text)
        self.assertIn("split-check-pending: 0 ticker(s)", text)
        document = read_json(runner.path("SPLT.json"))
        self.assertEqual(document["split"]["events"], [["2014-06-09", 7], ["2020-08-31", 4]])
        SplitMergeTest.assert_one_basis(self, document)
        # a --force re-run reuses the stored events: no Yahoo session at all, files unchanged
        before = read_bytes(runner.path("SPLT.json"))
        make2, log2 = self.factory({self.url("ISSU"): chart()})
        code, text = runner.run(world(self.ENTRIES), "--tickers", "SPLT,SPLU", "--force", yahoo=make2)
        self.assertEqual(log2, [])
        self.assertIn("SPLT unchanged", text)
        self.assertEqual(read_bytes(runner.path("SPLT.json")), before)

    def test_no_yahoo_when_no_share_jump(self):
        runner = Runner(self)
        code, text = runner.run(world(self.ENTRIES), "--tickers", "AAPL")
        self.assertEqual(code, 0)
        self.assertEqual(runner.unexpected_yahoo, [])
        self.assertEqual(runner.yahoo_sleeps, [])
        self.assertIn("split checks: Yahoo not needed, 0 chart request(s)", text)
        self.assertIn("split-check-pending: 0 ticker(s)", text)

    def test_connect_failure_is_remembered_and_seeding_continues(self):
        runner = Runner(self)
        make, log = self.factory({}, fail=99)
        code, text = runner.run(world(self.ENTRIES), "--tickers", "SPLT,AAPL,SPLU", yahoo=make)
        self.assertEqual(code, 0, text)
        # connect_yahoo's own retries (len(CONNECT_DELAYS) + 1 attempts), once for the whole run
        self.assertEqual(log, [("connect",)] * (len(fin.CONNECT_DELAYS) + 1))
        self.assertEqual(runner.yahoo_sleeps, list(fin.CONNECT_DELAYS))
        self.assertEqual(text.count("continuing without split checks"), 1)       # logged once
        self.assertIn("[1/3] SPLT written", text)
        self.assertIn("[split-check-pending] (split events unavailable: SplitUnavailable: Yahoo connection failed", text)
        self.assertIn("[3/3] SPLU written", text)
        self.assertIn("split checks: Yahoo unavailable (Yahoo connection failed: RuntimeError: Yahoo crumb HTTP 429)", text)
        self.assertIn("split-check-pending: 2 ticker(s) (SPLT, SPLU)", text)
        document = read_json(runner.path("SPLT.json"))
        self.assertEqual(document["split"], {"adjusted": False, "events": []})
        raw, _ = sec.merge_into_document(None, sec.extract_periods(copy.deepcopy(SPLIT_FACTS)), "SPLT", NOW)
        self.assertEqual(document["annual"]["values"], raw["annual"]["values"])       # as reported
        self.assertEqual(runner.files(), ["AAPL.json", "SPLT.json", "SPLU.json"])

    def test_connect_retry_then_success(self):
        runner = Runner(self)
        make, log = self.factory({self.url("SPLT"): SPLIT_CHART}, fail=1)
        code, text = runner.run(world(self.ENTRIES), "--tickers", "SPLT", yahoo=make)
        self.assertEqual(code, 0)
        self.assertEqual([e[0] for e in log], ["connect", "connect", "chart"])
        self.assertEqual(runner.yahoo_sleeps, [fin.CONNECT_DELAYS[0], fin.REQUEST_DELAY])
        self.assertIn("split-adjusted: 1 ticker(s) (SPLT)", text)

    def test_chart_failures_flag_pending_and_stop_split_checks(self):
        runner = Runner(self)
        entries = {"SPL%d" % n: (5000 + n, SPLIT_BYTES) for n in range(5)}
        make, log = self.factory({})                                      # every chart request fails
        code, text = runner.run(world(entries), "--tickers", ",".join(entries), yahoo=make)
        self.assertEqual(code, 0)
        self.assertEqual([e[0] for e in log], ["connect"] + ["chart"] * sec.MAX_CHART_FAILURES)
        self.assertEqual(runner.yahoo_sleeps, [fin.REQUEST_DELAY] * sec.MAX_CHART_FAILURES)
        self.assertIn("split-check-pending: 5 ticker(s) (SPL0, SPL1, SPL2, SPL3, SPL4)", text)
        self.assertEqual(len(runner.files()), 5)

    def test_no_splits_flag_never_contacts_yahoo(self):
        runner = Runner(self)
        code, text = runner.run(world(self.ENTRIES), "--tickers", "SPLT,AAPL", "--no-splits")
        self.assertEqual(code, 0)
        self.assertEqual(runner.unexpected_yahoo, [])
        self.assertIn("[1/2] SPLT written", text)
        self.assertIn("[split-check-pending]", text)
        self.assertIn("split checks: disabled (--no-splits)", text)
        self.assertIn("split-check-pending: 1 ticker(s) (SPLT)", text)
        self.assertEqual(read_json(runner.path("SPLT.json"))["split"], {"adjusted": False, "events": []})


class UnitErrorTest(unittest.TestCase):
    """B1 (synthetic): XBRL scale errors are never adopted; real splits are never touched."""

    def test_refiled_version_in_another_scale_is_passed_over_for_every_concept(self):
        rows = plain_company()
        shares = rows[SHARES_CONCEPT]
        # WAT-like: a later 10-Q's comparative column files Q1 2023 in thousands-as-units (× 1000)
        shares.append(k("2023-01-01", "2023-03-31", 500 * M * 1000, form="10-Q", filed="2024-05-10", accn="c24"))
        # NTRS-like: a later 10-K re-files the 2018 year × 10^6
        shares.append(year(2018, 500 * M * 10 ** 6, filed="2020-02-15", accn="k2019b"))
        # the first filing was the wrong one: Q2 2019 filed / 1000, corrected by the next year's comparative
        shares[:] = replace_row(shares, "2019-06-30", 500 * M // 1000)
        shares.append(k("2019-04-01", "2019-06-30", 500 * M, form="10-Q", filed="2020-08-10", accn="c20"))
        # any concept: revenue of 2020 re-filed × 1000
        rows["Revenues"].append(year(2020, 16 * 250 * M * 1000, filed="2022-02-15", accn="k2021b"))
        result = sec.extract_periods(facts_of(rows))
        a, q = values_by_end(result.annual, "dilutedShares"), values_by_end(result.quarterly, "dilutedShares")
        self.assertEqual(q["2023-03-31"], 500 * M)
        self.assertEqual(a["2018-12-31"], 500 * M)
        self.assertEqual(q["2019-06-30"], 500 * M)
        self.assertEqual(values_by_end(result.annual, "revenue")["2020-12-31"], 4000 * M)
        self.assertEqual(result.dropped.get("unitRefiled"), 4)
        self.assertNotIn("dilutedShares", result.dropped)
        self.assertFalse(fin.share_jump([result.annual, result.quarterly]))
        doc, info = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertEqual(info["dropped"], result.dropped)

    def test_single_version_share_count_outliers_are_null(self):
        rows = plain_company()
        shares = rows[SHARES_CONCEPT]
        shares[:] = replace_row(shares, "2017-09-30", 500 * M * 1000)            # BWXT-like 118.6B among 118M
        shares[:] = replace_row(shares, "2016-12-31", 500.0, form="10-K")         # HST-like 739.1 (millions)
        for end in ("2024-06-30", "2024-09-30"):                                   # WAT-like tail: 82.1B, 98.2B
            shares[:] = replace_row(shares, end, 500 * M * 1000)
        result = sec.extract_periods(facts_of(rows))
        a, q = values_by_end(result.annual, "dilutedShares"), values_by_end(result.quarterly, "dilutedShares")
        for end in ("2017-09-30", "2024-06-30", "2024-09-30"):
            self.assertIsNone(q[end], end)
        self.assertIsNone(a["2016-12-31"])
        self.assertEqual(result.dropped["dilutedShares"], 4)
        kept = [v for v in list(a.values()) + list(q.values()) if v is not None]
        self.assertEqual(set(kept), {500 * M})
        # EPS / net income of those periods are untouched (null, never rescaled)
        self.assertEqual(values_by_end(result.quarterly, "epsDiluted")["2024-06-30"], 0.5)
        doc, info = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertFalse(info["shareJump"])
        self.assertEqual(info["dropped"]["dilutedShares"], 4)

    def test_a_run_of_10q_counts_in_thousands_is_judged_by_the_eps_implied_level(self):
        # ECHO-like: two years of 10-Q share counts in thousands next to the 10-K's units; the counts
        # themselves are the majority locally, net income / EPS tells which scale is right
        rows = plain_company()
        for y in (2021, 2022):
            for end in ("03-31", "06-30", "09-30"):
                rows[SHARES_CONCEPT] = replace_row(rows[SHARES_CONCEPT], f"{y}-{end}", 500 * M // 1000, form="10-Q")
        result = sec.extract_periods(facts_of(rows))
        q = values_by_end(result.quarterly, "dilutedShares")
        a = values_by_end(result.annual, "dilutedShares")
        self.assertEqual([q[f"{y}-{e}"] for y in (2021, 2022) for e in ("03-31", "06-30", "09-30")], [None] * 6)
        self.assertEqual(a["2021-12-31"], 500 * M)
        self.assertEqual(a["2022-12-31"], 500 * M)
        self.assertEqual(result.dropped["dilutedShares"], 6)

    def test_eps_in_another_scale_is_null(self):
        rows = plain_company()
        eps = rows["EarningsPerShareDiluted"]
        eps[:] = replace_row(eps, "2021-09-30", 500000.0)                  # HAL-like 260000 for 0.26
        eps[:] = replace_row(eps, "2019-12-31", 2.0e6, form="10-K")         # an annual value × 10^6
        # ASTS-like: no share count in 2015-2016, EPS tagged with a share-like number
        rows[SHARES_CONCEPT] = [row for row in rows[SHARES_CONCEPT] if row[1] >= "2017"]
        for end in ("2015-03-31", "2015-06-30", "2016-03-31"):
            eps[:] = replace_row(eps, end, 17600000)
        result = sec.extract_periods(facts_of(rows))
        q, a = values_by_end(result.quarterly, "epsDiluted"), values_by_end(result.annual, "epsDiluted")
        for end in ("2021-09-30", "2015-03-31", "2015-06-30", "2016-03-31"):
            self.assertIsNone(q[end], end)
        self.assertIsNone(a["2019-12-31"])
        self.assertIsNone(q["2019-12-31"])              # no Q4 from a dropped annual value
        self.assertIsNone(q["2021-12-31"])              # nor from a dropped quarter
        self.assertEqual(q["2021-06-30"], 0.5)
        self.assertEqual(q["2015-09-30"], 0.5)          # same years, plausible values stay
        self.assertEqual(result.dropped["epsDiluted"], 5)
        self.assertTrue(all(abs(v) < 100 for v in list(q.values()) + list(a.values()) if v is not None))

    def test_real_splits_are_never_dropped(self):
        # AAPL-like 7:1 + 4:1, NVDA-like 4:1 + 10:1 and CMG-like 50:1: as-reported counts / EPS mix bases
        # (dated so that the newest periods are filed after the splits, as in real life)
        for splits in (SPLITS, (("2017-07-20", 4), ("2020-06-10", 10)), (("2019-06-26", 50),)):
            payload = split_companyfacts(splits=splits)
            result = sec.extract_periods(copy.deepcopy(payload))
            self.assertEqual({k_: v for k_, v in result.dropped.items() if k_ != "unitRefiled"}, {}, splits)
            self.assertNotIn("unitRefiled", result.dropped, splits)
            reported = {}
            for row in payload["facts"]["us-gaap"][SHARES_CONCEPT]["units"]["shares"]:
                reported.setdefault(row["end"], set()).add(row["val"])
            for p in result.annual + result.quarterly:
                if p["values"].get("dilutedShares") is not None:
                    self.assertIn(p["values"]["dilutedShares"], reported[p["end"]])
            events = [(day, ratio, 1) for day, ratio in splits]
            doc, info = sec.merge_into_document(None, result, "SYN", NOW, Fetch(chart(*events)))
            self.assertTrue(info["splitAdjusted"], splits)
            SplitMergeTest.assert_one_basis(self, doc)


GOOGL_SPLITS = (("2022-07-15", 20),)


def googl_companyfacts():
    """GOOGL-like (synthetic): one 20:1 split, EPS as reported, NO share count without a class dimension."""
    payload = split_companyfacts(splits=GOOGL_SPLITS, name="Synthetic Alphabet")
    del payload["facts"]["us-gaap"][SHARES_CONCEPT]
    return payload


class ImpliedShareBasisTest(unittest.TestCase):
    """B2 (synthetic): Q4 EPS needs one share basis, also where only net income / EPS tells it."""

    def test_q4_eps_on_mixed_bases_is_not_derived_without_share_counts(self):
        result = sec.extract_periods(googl_companyfacts())
        q = {p["end"]: p["values"] for p in result.quarterly}
        a = {p["end"]: p["values"] for p in result.annual}
        # FY2020: annual EPS restated after the split (filed 2023), Q1-Q3 as reported before it (2021)
        self.assertLess(a["2020-12-31"]["epsDiluted"], 2)
        self.assertGreater(q["2020-09-30"]["epsDiluted"], 3)
        for end in ("2020-12-31", "2021-12-31"):
            self.assertNotIn("epsDiluted", q[end], end)
            self.assertIn("netIncome", q[end], end)
        for end in ("2019-12-31", "2022-12-31", "2023-12-31"):          # one basis: derived
            self.assertIn("epsDiluted", q[end], end)
        for end, values in q.items():
            if values.get("epsDiluted") and values.get("netIncome"):
                self.assertEqual(values["epsDiluted"] > 0, values["netIncome"] > 0, end)

    def test_split_check_and_adjustment_work_on_implied_share_counts(self):
        result = sec.extract_periods(googl_companyfacts())
        fetch = Fetch(chart(("2022-07-15", 20, 1)))
        doc, info = sec.merge_into_document(None, result, "GOOGL", NOW, fetch)
        self.assertEqual(fetch.calls, 1)                    # the implied counts jump × 20
        self.assertEqual(info["chart"], "fetched")
        self.assertTrue(info["splitAdjusted"])
        self.assertFalse(info["shareJump"])
        self.assertEqual(doc["split"], {"adjusted": True, "events": [["2022-07-15", 20]]})
        for frequency in ("annual", "quarterly"):
            self.assertNotIn("dilutedShares", doc[frequency]["values"])     # implied counts are never written
        SplitMergeTest.assert_one_basis(self, doc)
        a = columns(doc, "annual")
        self.assertAlmostEqual(a["2019-12-31"]["epsDiluted"], split_income(2019) / today_shares(2019), delta=0.001)
        # re-seeding over the result is idempotent and needs no new fetch (stored event)
        never = Fetch(AssertionError("no second fetch"))
        again, info = sec.merge_into_document(copy.deepcopy(doc), result, "GOOGL", NOW, never)
        self.assertEqual(never.calls, 0)
        self.assertTrue(fin.same_content(doc, again))
        # without a chart fetch the jump is reported (split-check-pending), values stay as reported
        raw, info = sec.merge_into_document(None, result, "GOOGL", NOW)
        self.assertTrue(info["shareJump"])
        self.assertNotIn("dilutedShares", raw["annual"]["values"])

    def test_derived_q4_eps_of_the_wrong_sign_is_null(self):
        # ADI / AMD / HPQ-like: four pieces on one basis whose difference contradicts the Q4 net income
        rows = {
            "NetIncomeLoss": quarters(2023, [25 * M] * 3) + [year(2023, 100 * M)],
            "EarningsPerShareDiluted": quarters(2023, [0.40] * 3, prefix="e") + [year(2023, 1.00)],
            SHARES_CONCEPT: quarters(2023, [100 * M] * 3, prefix="s") + [year(2023, 100 * M)],
        }
        result = sec.extract_periods(facts_of(rows))
        q4 = {p["end"]: p for p in result.quarterly}["2023-12-31"]
        self.assertEqual(q4["values"]["netIncome"], 25 * M)
        self.assertNotIn("epsDiluted", q4["values"])                     # 1.00 − 1.20 < 0 < 25M
        self.assertEqual(result.dropped["epsDiluted"], 1)
        self.assertEqual(q4["extra"]["derived"], 1)                      # net income is still derived


NFLX_SPLIT = ("2024-11-20", 10)


def nflx_like_companyfacts():
    """
    SYNTHETIC NFLX-like filer (10:1 split on 2024-11-20): the FY2024 10-K (filed 2025-02-15) restates FY2023 and
    FY2024 EPS and share counts on the new basis, while every 2023-2024 quarter was reported before the split.
    Extraction therefore sees two share bases for each Q4 and derives no Q4 EPS (the NFLX 2023 / 2024 gap).
    """
    pre_2023, pre_2024 = 450 * M, 440 * M
    ni_2023, ni_2024 = [1_300_000_000, 1_490_000_000, 1_680_000_000], [2_330_000_000, 2_150_000_000, 2_360_000_000]
    eps = lambda income, shares: round(income / shares, 2)     # reported EPS: two decimals
    # the Q1 2025 10-Q (filed after the split) is the one post-split quarter: it makes the quarterly counts jump
    post_q1 = k("2025-01-01", "2025-03-31", 4_400_000_000, form="10-Q", filed="2025-05-10", accn="q125")
    rows = {
        "NetIncomeLoss": quarters(2023, ni_2023, prefix="ni") + [year(2023, 5_400_000_000, filed="2024-02-15",
                                                                      accn="k23")]
        + quarters(2024, ni_2024, prefix="nj") + [year(2024, 8_700_000_000, filed="2025-02-15", accn="k24"),
                                                  k("2025-01-01", "2025-03-31", 2_500_000_000, form="10-Q",
                                                    filed="2025-05-10", accn="q125")],
        "EarningsPerShareDiluted": quarters(2023, [eps(v, pre_2023) for v in ni_2023], prefix="ed")
        + [year(2023, 12.0, filed="2024-02-15", accn="k23"), year(2023, 1.2, filed="2025-02-15", accn="k24r")]
        + quarters(2024, [eps(v, pre_2024) for v in ni_2024], prefix="ee")
        + [year(2024, 1.98, filed="2025-02-15", accn="k24")],
        SHARES_CONCEPT: quarters(2023, [pre_2023] * 3, prefix="sd") + [year(2023, pre_2023, filed="2024-02-15",
                                                                              accn="k23"),
                                                                       year(2023, 10 * pre_2023, filed="2025-02-15",
                                                                            accn="k24r")]
        + quarters(2024, [pre_2024] * 3, prefix="se")
        + [year(2024, 10 * pre_2024 - 40 * M, filed="2025-02-15", accn="k24"), post_q1],
    }
    return facts_of(rows, name="Synthetic Netflix-like")


class Q4AfterSplitTest(unittest.TestCase):
    """SYNTHETIC NFLX-like filer: Q4 EPS is derived on the basis the stored periods hold after the split."""

    @classmethod
    def setUpClass(cls):
        cls.result = sec.extract_periods(nflx_like_companyfacts())

    def test_extraction_sees_two_share_bases_and_derives_no_q4_eps(self):
        q = {p["end"]: p["values"] for p in self.result.quarterly}
        self.assertNotIn("epsDiluted", q["2023-12-31"])
        self.assertNotIn("epsDiluted", q["2024-12-31"])
        self.assertEqual(q["2023-12-31"]["netIncome"], 930_000_000)        # Q4 net income is still derived
        self.assertEqual(q["2024-12-31"]["netIncome"], 1_860_000_000)

    def test_merge_derives_q4_eps_on_the_adjusted_basis(self):
        fetch = Fetch(chart((NFLX_SPLIT[0], NFLX_SPLIT[1], 1)))
        doc, info = sec.merge_into_document(None, self.result, "NFX", NOW, fetch)
        self.assertEqual(fetch.calls, 1)
        self.assertTrue(info["splitAdjusted"])
        self.assertFalse(info["shareJump"])
        q, a = columns(doc, "quarterly"), columns(doc, "annual")
        # annual EPS − (Q1..Q3 EPS, each adjusted ÷10 to 4 decimals): 1.20 − (0.289 + 0.331 + 0.373) and
        # 1.98 − (0.530 + 0.489 + 0.536); both lie within a cent of net income ÷ today's share count
        self.assertEqual(q["2023-12-31"]["epsDiluted"], 0.207)
        self.assertEqual(q["2024-12-31"]["epsDiluted"], 0.425)
        for end in ("2023-12-31", "2024-12-31"):
            self.assertAlmostEqual(q[end]["epsDiluted"], q[end]["netIncome"] / a[end]["dilutedShares"],
                                   delta=0.0201, msg=end)
        self.assertIn("q4-derived", doc["quality"]["issues"])
        self.assertEqual(doc["quarterly"]["derived"][doc["quarterly"]["end"].index("2023-12-31")], 1)

    def test_without_the_split_check_the_q4_eps_stays_null(self):
        doc, info = sec.merge_into_document(None, self.result, "NFX", NOW)
        self.assertTrue(info["shareJump"])
        self.assertIsNone(columns(doc, "quarterly")["2023-12-31"]["epsDiluted"])
        self.assertIsNone(columns(doc, "quarterly")["2024-12-31"]["epsDiluted"])

    def test_merge_is_idempotent_over_the_derived_q4_eps(self):
        doc, _ = sec.merge_into_document(None, self.result, "NFX", NOW, Fetch(chart((NFLX_SPLIT[0], NFLX_SPLIT[1], 1))))
        again, _ = sec.merge_into_document(copy.deepcopy(doc), self.result, "NFX", NOW, Fetch(AssertionError("no fetch")))
        self.assertTrue(fin.same_content(doc, again))


class DuplicatePeriodTest(unittest.TestCase):
    """B3 / B4 (synthetic): no duplicate fiscal period after the seed, nor after the next Yahoo runs."""

    def test_azo_like_empty_label_does_not_leave_the_real_one_behind(self):
        result = sec_result({"2024-08-31": 4000, "2025-08-30": 4100},
                            {"2025-08-30": 1500, "2025-11-22": 1000, "2026-02-14": 950, "2026-05-09": 1300})
        stored = quarter_doc({"2024-08-31": 4000, "2025-08-31": 4100},
                             {"2025-08-31": 1500, "2025-11-30": 1000, "2026-02-28": 950,
                              "2026-04-30": None, "2026-05-31": 1300})
        doc, info = sec.merge_into_document(stored, result, "TEST", NOW)
        self.assertEqual(doc["quarterly"]["end"], ["2025-08-30", "2025-11-22", "2026-02-14", "2026-05-31"])
        self.assertEqual(doc["quarterly"]["src"], ["sec"] * 4)
        self.assertEqual(doc["quarterly"]["values"]["revenue"][-1], 1300)        # SEC values, Yahoo's label
        self.assertEqual(info["counts"]["replacedYahoo"], 2 + 5)
        labels_unique(self, doc)
        run, _ = fin.update_document(copy.deepcopy(doc), yahoo_payload(stored), "TEST", NOW + timedelta(days=1))
        self.assertEqual(run["quarterly"]["end"], doc["quarterly"]["end"])
        labels_unique(self, run)

    def test_dpz_like_earlier_empty_and_later_label(self):
        result = sec_result({"2024-12-29": 4700, "2025-12-28": 4900},
                            {"2025-12-28": 1500, "2026-03-22": 1150, "2026-06-14": 1190})
        stored = quarter_doc({"2024-12-31": 4700, "2025-12-31": 4900},
                             {"2025-12-31": 1500, "2026-03-31": 1150, "2026-05-31": None, "2026-06-30": 1190})
        doc, _ = sec.merge_into_document(stored, result, "TEST", NOW)
        self.assertEqual(doc["quarterly"]["end"], ["2025-12-28", "2026-03-22", "2026-06-30"])
        labels_unique(self, doc)
        run, _ = fin.update_document(copy.deepcopy(doc), yahoo_payload(stored), "TEST", NOW + timedelta(days=1))
        self.assertEqual(run["quarterly"]["end"], doc["quarterly"]["end"])

    def test_csco_like_tail_takes_the_yahoo_label_and_the_next_yahoo_runs_add_nothing_twice(self):
        annual = {"2023-07-29": 57000, "2024-07-27": 54000, "2025-07-26": 56600, "2026-07-25": 59000}
        quarterly = {"2025-10-25": 14800, "2026-01-24": 14900, "2026-04-25": 14700, "2026-07-25": 14600}
        stored = quarter_doc({"2023-07-31": 57000, "2024-07-31": 54000, "2025-07-31": 56600, "2026-07-31": 59000},
                             {"2025-10-31": 14800, "2026-01-31": 14900, "2026-04-30": 14700, "2026-07-31": 14600},
                             key="CSCO", fy_end=7)
        result = sec_result(annual, quarterly)
        doc, info = sec.merge_into_document(stored, result, "CSCO", NOW)
        # only the tail (whose Yahoo label lies after every SEC end) is re-labelled; SEC values kept
        self.assertEqual(doc["annual"]["end"], ["2023-07-29", "2024-07-27", "2025-07-26", "2026-07-31"])
        self.assertEqual(doc["quarterly"]["end"], ["2025-10-25", "2026-01-24", "2026-04-25", "2026-07-31"])
        self.assertEqual(doc["annual"]["src"], ["sec"] * 4)
        self.assertEqual(doc["annual"]["fy"][-1], 2026)
        self.assertEqual(doc["quarterly"]["fq"][-1], 4)
        labels_unique(self, doc)
        # the next Yahoo run finds its 2026-07-31 within ±5 days: nothing is appended
        run1, _ = fin.update_document(copy.deepcopy(doc), yahoo_payload(stored), "CSCO", NOW + timedelta(days=1))
        self.assertEqual((run1["annual"]["end"], run1["quarterly"]["end"]), (doc["annual"]["end"], doc["quarterly"]["end"]))
        # re-seeding (--force) over the seeded and over the Yahoo-updated file is idempotent
        for base in (doc, run1):
            again, info = sec.merge_into_document(copy.deepcopy(base), result, "CSCO", NOW + timedelta(days=2))
            self.assertTrue(fin.same_content(doc, again))
        # a later Yahoo run appends the next quarter once; a later seed with the SEC 2026-10-24 quarter
        # takes that label and gives 2026-07-31 back its SEC date, still without duplicates
        nxt = quarter_doc({}, {"2026-07-31": 14600, "2026-10-31": 15000}, fy_end=7)
        run2, _ = fin.update_document(copy.deepcopy(run1), yahoo_payload(nxt), "CSCO", NOW + timedelta(days=95))
        self.assertEqual(run2["quarterly"]["end"][-2:], ["2026-07-31", "2026-10-31"])
        labels_unique(self, run2)
        later = sec_result(annual, dict(quarterly, **{"2026-10-24": 15000}))
        reseeded, info = sec.merge_into_document(copy.deepcopy(run2), later, "CSCO", NOW + timedelta(days=96))
        self.assertEqual(reseeded["quarterly"]["end"][-2:], ["2026-07-25", "2026-10-31"])
        labels_unique(self, reseeded)
        run3, _ = fin.update_document(copy.deepcopy(reseeded), yahoo_payload(nxt), "CSCO", NOW + timedelta(days=97))
        self.assertEqual(run3["quarterly"]["end"], reseeded["quarterly"]["end"])

    def test_nvda_like_annual_label_six_days_later(self):
        result = sec_result({"2025-01-26": 130000, "2026-01-25": 216000},
                            {"2026-01-25": 68000, "2026-04-26": 74000, "2026-07-26": 80000})
        stored = quarter_doc({"2025-01-31": 130000, "2026-01-31": 216000},
                             {"2026-01-31": 68000, "2026-04-30": 74000, "2026-07-31": 80000}, key="NVDA", fy_end=1)
        doc, _ = sec.merge_into_document(stored, result, "NVDA", NOW)
        self.assertEqual(doc["annual"]["end"], ["2025-01-26", "2026-01-31"])
        # the quarterly tail is within ±5 days of Yahoo's label: build_financials matches it as it is
        self.assertEqual(doc["quarterly"]["end"], ["2026-01-25", "2026-04-26", "2026-07-26"])
        run, _ = fin.update_document(copy.deepcopy(doc), yahoo_payload(stored), "NVDA", NOW + timedelta(days=1))
        self.assertEqual((run["annual"]["end"], run["quarterly"]["end"]), (doc["annual"]["end"], doc["quarterly"]["end"]))
        labels_unique(self, run)
        again, _ = sec.merge_into_document(copy.deepcopy(run), result, "NVDA", NOW + timedelta(days=2))
        self.assertTrue(fin.same_content(doc, again))

    def test_ferg_like_fiscal_year_change_keeps_distinct_periods_but_never_overlapping_ones(self):
        result = sec_result({"2024-07-31": 29600, "2025-07-31": 30700},
                            {"2024-10-31": 7700, "2025-03-31": 7200, "2025-06-30": 8300, "2025-10-31": 8100,
                             "2026-03-31": 7400, "2026-06-30": 8700})
        stored = quarter_doc({"2024-07-31": 29600, "2025-07-31": 30700, "2025-12-31": None},
                             {"2025-04-30": 7600, "2025-07-31": 8500, "2025-12-31": None, "2026-09-30": 8800},
                             key="FERG", fy_end=7)
        doc, info = sec.merge_into_document(stored, result, "FERG", NOW)
        self.assertEqual(doc["quarterly"]["end"], ["2024-10-31", "2025-03-31", "2025-06-30", "2025-10-31",
                                                   "2026-03-31", "2026-06-30", "2026-09-30"])
        self.assertEqual(doc["quarterly"]["src"][-1], "yahoo")           # a distinct newer Yahoo quarter stays
        self.assertEqual(doc["annual"]["end"], ["2024-07-31", "2025-07-31"])
        self.assertEqual(info["counts"]["droppedOverlap"], 3 + 1)

    def test_final_label_pass_keeps_sec_over_yahoo(self):
        def item(end, src, fy, fq=None):
            p = fin.period(end, {"revenue": 1}, src)
            p["fy"], p["fq"] = fy, fq
            return p
        annual = [item("2024-12-28", "sec", 2024), item("2024-12-31", "yahoo", 2024), item("2025-12-31", "yahoo", 2025)]
        quarterly = [item("2025-03-29", "sec", 2025, 1), item("2025-04-30", "yahoo", 2025, 1),
                     item("2025-06-30", "yahoo", 2025, 2), item("2025-09-27", "sec", 2025, 3),
                     item("2025-09-30", "sec", 2025, 3)]
        self.assertEqual(sec._dedupe_labels(annual, quarterly), 2)
        self.assertEqual([p["end"] for p in annual], ["2024-12-28", "2025-12-31"])
        self.assertEqual([p["end"] for p in quarterly], ["2025-03-29", "2025-06-30", "2025-09-27", "2025-09-30"])


class FollowUpTest(unittest.TestCase):
    """(i)-(iv) of the third audit (synthetic)."""

    class Client:
        def __init__(self, payloads, failure=None):
            self.payloads, self.failure = payloads, failure

        def company_facts(self, cik):
            if cik == "0000034088" and self.failure is not None:
                raise self.failure
            return self.payloads.get(cik)

    def seed_xom(self, failure):
        tmp = tempfile.mkdtemp(prefix="sec-seed-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        successor = mini({"Revenues": [k("2025-01-01", "2025-12-31", 121, filed="2026-02-01")]})
        client = self.Client({"0002115436": successor}, failure)
        with mock.patch.dict(sec.PREDECESSOR_CIKS, {"XOM": "0000034088"}, clear=True):
            return sec.seed_ticker("XOM", {"XOM": "0002115436"}, client, tmp, False, NOW)

    def test_predecessor_fetch_failures_are_not_extraction_errors(self):
        with self.assertRaises(sec.TooManyFailures):
            self.seed_xom(sec.TooManyFailures("10 consecutive failed requests"))
        outcome = self.seed_xom(sec.FetchError("HTTP 500 for x"))
        self.assertEqual((outcome["result"], outcome["detail"]), ("fetch-error", "HTTP 500 for x"))

    def test_missing_curl_cffi_fails_at_once_without_connect_retries(self):
        sleeps, logs = [], []
        checker = sec.SplitChecker(sleep=sleeps.append, log=logs.append)
        with mock.patch.object(sec.importlib.util, "find_spec", return_value=None):
            with self.assertRaises(sec.SplitUnavailable):
                checker.fetch_chart("AAPL")
        self.assertEqual(sleeps, [])                    # no 30 + 60 + 120 s of retries
        self.assertIn("curl_cffi is not installed", checker.failed)
        with self.assertRaises(sec.SplitUnavailable):  # remembered
            checker.fetch_chart("MSFT")
        self.assertEqual(len(logs), 1)

    def test_foreign_filer_code_only_while_the_filer_still_files_foreign_forms(self):
        # CRH-like: 20-F / IFRS until 2023, 10-K since; the reverse (a 10-K once, 20-F now) stays foreign
        def payload(ifrs_filed, tenk_years):
            data = mini({"Revenues": [year(y, 100 + y) for y in tenk_years],
                         "NetIncomeLoss": [year(y, 10) for y in tenk_years]})
            data["facts"]["ifrs-full"] = {"Revenue": {"units": {"USD": [
                {"start": "2021-01-01", "end": "2021-12-31", "val": 5, "form": "20-F", "filed": ifrs_filed}]}}}
            return data
        moved = sec.extract_periods(payload("2023-03-10", (2023, 2024, 2025)))
        self.assertNotIn("foreign-filer", moved.issues)
        self.assertIsNone(moved.skip)
        still = sec.extract_periods(payload("2026-03-10", (2019, 2020)))
        self.assertIn("foreign-filer", still.issues)
        self.assertEqual(sec.extract_periods(payload("2026-03-10", (2020,))).skip, "foreign-filer")

    def test_eps_fallback_concepts(self):
        cont = "IncomeLossFromContinuingOperationsPerDilutedShare"
        both = "EarningsPerShareBasicAndDiluted"
        years = range(2019, 2025)
        rows = {
            "NetIncomeLoss": [row for y in years for row in quarters(y, [50 * M] * 3) + [year(y, 200 * M)]],
            SHARES_CONCEPT: [row for y in years for row in quarters(y, [100 * M] * 3, prefix="s") + [year(y, 100 * M)]],
            # VRSN-like: the EPS tag stops after 2021, continuing-operations EPS goes on
            "EarningsPerShareDiluted": [row for y in (2019, 2020) for row in quarters(y, [0.5] * 3, prefix="e")
                                        + [year(y, 2.0)]],
            cont: [row for y in years for row in quarters(y, [0.5] * 3, prefix="c") + [year(y, 2.0 if y != 2023 else 1.8)]],
            # ENPH-like: basic = diluted tagged with the combined concept (2021 only here)
            both: quarters(2021, [0.5] * 3, prefix="b") + [year(2021, 2.0)],
        }
        result = sec.extract_periods(facts_of(rows))
        a, q = values_by_end(result.annual, "epsDiluted"), values_by_end(result.quarterly, "epsDiluted")
        self.assertEqual(a["2021-12-31"], 2.0)                            # combined tag before continuing
        self.assertEqual(a["2022-12-31"], 2.0)                            # continuing = net income / shares
        self.assertIsNone(a["2023-12-31"])                                # 1.8 ≠ 2.0: discontinued operations
        self.assertEqual(q["2024-06-30"], 0.5)
        self.assertEqual(q["2021-12-31"], 0.5)                            # Q4 of the combined tag
        self.assertIsNone(q["2022-12-31"])                                # never a Q4 of continuing EPS
        self.assertEqual(result.concepts["epsDiluted"], sorted(["EarningsPerShareDiluted", both, cont]))


# ---------------------------------------------------------------------------------------------
# --due: the quarterly re-check of the stored US files. SYNTHETIC stored files and payloads only.
# ---------------------------------------------------------------------------------------------
TODAY_DAY = NOW.date()


def ago(days):
    return (TODAY_DAY - timedelta(days=days)).isoformat()


def stored_file(key, quarter_ends, annual_ends=("2025-12-31",), src="sec"):
    """A minimal stored file that read_sections accepts: one revenue value per period."""
    def section(ends):
        return {"end": list(ends), "src": [src] * len(ends), "values": {"revenue": [1] * len(ends)}}
    return {"version": fin.VERSION, "symbol": key, "market": fin.market_of(key),
            "currency": "TWD" if key.endswith(".TW") else "USD",
            "annual": section(annual_ends), "quarterly": section(quarter_ends)}


class DueRuleTest(unittest.TestCase):
    """due_reason: the 45 / 100 / 3 day boundaries, with the SEC check date as checkedAt."""

    def reason(self, checked, latest_quarter):
        state = {"checkedAt": checked, "latestQuarter": latest_quarter, "latestAnnual": None}
        return sec.due_reason(state, TODAY_DAY)

    def test_never_checked_is_due(self):
        self.assertEqual(self.reason(None, ago(10)), "never checked")

    def test_last_check_older_than_45_days(self):
        self.assertIsNone(self.reason(ago(45), ago(10)))                 # 45 days is not older than 45
        self.assertEqual(self.reason(ago(46), ago(10)), "last check older than 45 days")

    def test_latest_period_older_than_100_days_and_checked_more_than_3_days_ago(self):
        self.assertIsNone(self.reason(ago(10), ago(100)))                # 100 days is not older than 100
        self.assertEqual(self.reason(ago(10), ago(101)), "latest period older than 100 days")
        self.assertIsNone(self.reason(ago(3), ago(101)))                 # checked 3 days ago: not yet
        self.assertEqual(self.reason(ago(4), ago(101)), "latest period older than 100 days")

    def test_a_finished_run_leaves_nothing_due(self):
        self.assertIsNone(self.reason(ago(0), ago(400)))
        self.assertIsNone(self.reason(ago(0), ago(10)))


class SelectDueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sec-due-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "financials")
        write_json(os.path.join(self.out, "AAPL.json"), stored_file("AAPL", [ago(103)]))
        write_json(os.path.join(self.out, "MSFT.json"), stored_file("MSFT", [ago(10)]))
        write_json(os.path.join(self.out, "NVDA.json"), stored_file("NVDA", [ago(10)]))
        write_json(os.path.join(self.out, "XOM.json"), stored_file("XOM", [ago(10)]))
        write_json(os.path.join(self.out, "YAHOO.json"), stored_file("YAHOO", [ago(10)], src="yahoo"))
        write_json(os.path.join(self.out, "1101.TW.json"), stored_file("1101.TW", [ago(10)]))
        with open(os.path.join(self.out, "BAD.json"), "w", encoding="utf-8") as file:
            file.write("{")
        self.items = {
            "AAPL": {"checkedAt": "2026-09-20", "secCheckedAt": ago(10)},     # Yahoo date is not the SEC one
            "MSFT": {"secCheckedAt": ago(10)},
            "XOM": {"secCheckedAt": ago(50)},
            "1101.TW": {"secCheckedAt": ago(50)},
        }

    def test_candidates_are_us_files_with_sec_periods_oldest_check_first(self):
        due, left = sec.select_due(self.out, self.items, TODAY_DAY)
        self.assertEqual(due, [
            ("NVDA", "never checked", None),
            ("XOM", "last check older than 45 days", ago(50)),
            ("AAPL", "latest period older than 100 days", ago(10)),
        ])
        self.assertEqual(dict(left), {"not due": 1, "not US": 1, "no SEC periods": 1, "unreadable": 1})

    def test_only_narrows_the_candidates(self):
        due, left = sec.select_due(self.out, self.items, TODAY_DAY, only={"AAPL", "1101.TW"})
        self.assertEqual([key for key, _, _ in due], ["AAPL"])
        self.assertEqual(dict(left), {"not US": 1})


class DueRunTest(unittest.TestCase):
    """The --due CLI end to end against FakeSec: dry run, resume, 403 stop, index.json."""

    ENTRIES = {
        "AAPL": (320193, SYNTHETIC_BYTES),
        "BRK-B": (1067983, SYNTHETIC_BYTES),
        "MSFT": (789019, SYNTHETIC_BYTES),
    }

    def seeded(self, runner):
        """SEC files of the three tickers from a plain seed run, and an index.json without any SEC check date."""
        runner.run(world(self.ENTRIES), "--tickers", "AAPL,BRK-B,MSFT", "--no-splits")
        write_json(runner.path("index.json"), {"version": 1, "generatedAt": "2026-10-01T00:00:00Z",
                                               "items": {}, "misses": {}, "failures": {}})

    def items(self, runner):
        return read_json(runner.path("index.json"))["items"]

    @staticmethod
    def facts(cik):
        return sec.FACTS_URL.format(cik=sec.cik10(cik))

    def test_dry_run_lists_due_files_offline_and_writes_nothing(self):
        runner = Runner(self)
        self.seeded(runner)
        write_json(runner.path("1101.TW.json"), stored_file("1101.TW", [ago(10)]))
        before = {name: read_bytes(runner.path(name)) for name in runner.files()}
        fake = world(self.ENTRIES)
        with mock.patch.object(sec.urllib.request, "urlopen", side_effect=AssertionError("network")):
            code, text = runner.run(fake, "--due", "--dry-run")
            code2, text2 = runner.run(fake, "--due", "--dry-run", "--tickers", "MSFT,2330.TW")
        self.assertEqual((code, code2), (0, 0))
        self.assertEqual(fake.requests, [])
        self.assertIn("due now 3 (never checked: 3)", text)
        self.assertIn("not US 1", text)
        self.assertIn("AAPL BRK-B MSFT", text)
        self.assertNotIn("1101.TW", text.split("Dry run")[1])               # Taiwan file is never a candidate
        self.assertIn("[-] 2330.TW not-us", text2)
        self.assertIn("due now 1 (never checked: 1)", text2)
        self.assertEqual(before, {name: read_bytes(runner.path(name)) for name in runner.files()})

    def test_live_run_checks_each_due_file_once_and_the_next_run_has_nothing_due(self):
        runner = Runner(self)
        self.seeded(runner)
        fake = world(self.ENTRIES)
        before = {name: read_bytes(runner.path(name)) for name in runner.files() if name != "index.json"}
        code, text = runner.run(fake, "--due", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("3 due file(s) -> ", text)
        self.assertIn("[1/3] AAPL unchanged", text)
        self.assertIn("[3/3] MSFT unchanged", text)
        self.assertIn("due at start: 3", text)
        self.assertIn("unchanged: 3", text)
        self.assertIn("remaining due: 0", text)
        self.assertIn("index.json: updated (3 entries)", text)
        self.assertEqual(fake.urls(), [sec.TICKERS_URL, self.facts(320193), self.facts(1067983), self.facts(789019)])
        self.assertEqual({key: item[sec.SEC_CHECKED_KEY] for key, item in self.items(runner).items()},
                         {"AAPL": TODAY, "BRK-B": TODAY, "MSFT": TODAY})
        # unchanged files are not rewritten
        self.assertEqual(before, {name: read_bytes(runner.path(name)) for name in before})
        self.assertEqual(len(before), 3)
        # the next run and the offline dry run find nothing due
        fake2 = world(self.ENTRIES)
        code, text = runner.run(fake2, "--due", "--no-splits")
        self.assertEqual(code, 0)
        self.assertIn("Nothing is due for a re-check.", text)
        self.assertEqual(fake2.requests, [])
        code, text = runner.run(fake2, "--due", "--dry-run")
        self.assertIn("due now 0", text)

    def test_budget_pauses_between_tickers_and_a_rerun_continues(self):
        runner = Runner(self)
        self.seeded(runner)
        ticks = iter([0, 10, 20, 30, 40, 50])               # clock: start, then one reading per ticker
        code, text = runner.run(world(self.ENTRIES), "--due", "--no-splits", "--budget", "25",
                                clock=lambda: next(ticks))
        self.assertEqual(code, 0, text)
        self.assertIn("[2/3] BRK-B unchanged", text)
        self.assertNotIn("[3/3]", text)
        self.assertIn("PAUSED: time budget of 25 s used up; 1 not processed yet", text)
        self.assertIn("remaining due: 1", text)
        self.assertEqual(sorted(key for key, item in self.items(runner).items() if sec.SEC_CHECKED_KEY in item),
                         ["AAPL", "BRK-B"])
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--due", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("due at start: 1", text)
        self.assertIn("remaining due: 0", text)
        self.assertNotIn("PAUSED", text)
        self.assertEqual(fake.urls(), [sec.TICKERS_URL, self.facts(789019)])

    def test_http_403_stops_at_once_without_retry_and_the_file_in_progress_is_not_recorded(self):
        runner = Runner(self)
        self.seeded(runner)
        entries = dict(self.ENTRIES)
        entries["BRK-B"] = (1067983, 403)
        fake = world(entries)
        sleeps = len(runner.sleeps)
        code, text = runner.run(fake, "--due", "--no-splits")
        self.assertEqual(code, 1, text)
        self.assertIn("[1/3] AAPL unchanged", text)
        self.assertIn("STOPPED: SEC returned HTTP 403 for " + self.facts(1067983), text)
        self.assertNotIn("MSFT", text)                       # the stop comes before the third ticker
        self.assertIn("remaining due: 2", text)
        self.assertEqual(fake.urls(), [sec.TICKERS_URL, self.facts(320193), self.facts(1067983)])   # no retry
        self.assertEqual(runner.sleeps[sleeps:], [sec.MIN_INTERVAL] * 3)                           # no backoff
        self.assertEqual(sorted(key for key, item in self.items(runner).items() if sec.SEC_CHECKED_KEY in item),
                         ["AAPL"])

    def test_every_answer_but_a_403_is_a_check(self):
        runner = Runner(self)
        self.seeded(runner)
        entries = dict(self.ENTRIES, **{"BRK-B": (1067983, 500), "MSFT": (789019, 404)})
        code, text = runner.run(world(entries), "--due", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("BRK-B fetch-error", text)
        self.assertIn("MSFT no-facts", text)
        self.assertIn("remaining due: 0", text)
        self.assertEqual(sorted(self.items(runner)), ["AAPL", "BRK-B", "MSFT"])
        code, text = runner.run(world(entries), "--due", "--no-splits")
        self.assertIn("Nothing is due for a re-check.", text)

    def test_refuses_without_index_json_and_makes_no_request(self):
        runner = Runner(self)
        runner.run(world(self.ENTRIES), "--tickers", "AAPL", "--no-splits")      # no index.json is written
        fake = world(self.ENTRIES)
        code, text = runner.run(fake, "--due", "--no-splits")
        self.assertEqual(code, 2, text)
        self.assertIn("index.json is absent", text)
        self.assertEqual(fake.requests, [])

    def test_index_items_keep_their_sec_check_date_unless_checked_again(self):
        runner = Runner(self)
        self.seeded(runner)
        write_json(runner.path("index.json"), {"version": 1, "items": {"AAPL": {
            "market": "US", "checkedAt": "2026-09-20", "lastListed": "2026-10-01", sec.SEC_CHECKED_KEY: "2026-10-01"}}})
        documents = {"AAPL": read_json(runner.path("AAPL.json")), "MSFT": read_json(runner.path("MSFT.json"))}
        self.assertEqual(sec.update_index(runner.out, documents, TODAY), ("updated", 2, mock.ANY))
        items = self.items(runner)
        self.assertEqual(items["AAPL"][sec.SEC_CHECKED_KEY], "2026-10-01")       # written, not checked: kept
        self.assertEqual(items["AAPL"]["lastListed"], "2026-10-01")
        self.assertNotIn(sec.SEC_CHECKED_KEY, items["MSFT"])
        self.assertEqual(sec.update_index(runner.out, {}, TODAY), ("unchanged", 0, 0))

    def test_index_items_keep_the_sec_gap_and_fill_check_dates(self):
        # refresh_sec_eps_gaps.py keeps these dates in index.json; a rewritten item must not drop them
        runner = Runner(self)
        self.seeded(runner)
        write_json(runner.path("index.json"), {"version": 1, "items": {"AAPL": {
            "market": "US", "checkedAt": "2026-09-20", "lastListed": "2026-10-01",
            "secGapCheckedAt": "2026-10-02", "secFillCheckedAt": "2026-10-03"}}})
        documents = {"AAPL": read_json(runner.path("AAPL.json"))}
        self.assertEqual(sec.update_index(runner.out, documents, TODAY), ("updated", 1, mock.ANY))
        item = self.items(runner)["AAPL"]
        self.assertEqual((item["secGapCheckedAt"], item["secFillCheckedAt"]), ("2026-10-02", "2026-10-03"))

    def test_dry_run_needs_due(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sec.parse_args(["--dry-run"])


def section_column(section, field):
    """{end: value} of one column of a stored section (a dict with end and values)."""
    # The legacy fixture helper accepts shorter value columns.
    return dict(zip(section["end"], section["values"].get(field) or [None] * len(section["end"]), strict=False))


class AdrBasisSeedTest(unittest.TestCase):
    """
    A file whose EPS are per ADR (adrRatio epsFactor k): the SEC values merged into it go onto the same basis,
    EPS × k and the diluted share count ÷ k, so a later rerun cannot put per-ordinary-share EPS back.
    Synthetic company: 500M ordinary shares, 250M net income a year, EPS 2.00 (calendar years).
    """
    def merged(self, factor):
        result = sec.extract_periods(facts_of(plain_company(years=range(2020, 2025))))
        previous = yahoo_document({"2023-12-31": 4000 * M, "2024-12-31": 4000 * M})
        if factor is not None:
            previous["adrRatio"] = {"epsFactor": factor, "basis": "ADR", "derivedAt": "2026-01-02", "pairs": 4}
        return sec.merge_into_document(previous, result, "TEST", NOW)

    def test_rebuilt_currency_requires_verified_factor_before_domestic_seed(self):
        result = sec.extract_periods(facts_of(plain_company(years=range(2020, 2025))))
        previous = yahoo_document({"2024-12-31": 4000 * M})
        previous.update(foreignReporter=True, currencyHistory=[{"from": "EUR", "to": "USD"}],
                        adrRatio={"basis": "Yahoo", "epsFactor": 1, "pairs": 0})
        document, info = sec.merge_into_document(previous, result, "TEST", NOW)
        self.assertIsNone(document)
        self.assertEqual(info["status"], "skipped")
        previous["adrRatio"] = {"basis": "ADR", "epsFactor": 5, "pairs": 3}
        held, why = sec.merge_into_document(previous, result, "TEST", NOW)
        self.assertIsNone(held)
        self.assertEqual(why["status"], "skipped")
        previous["adrRatio"]["proof"] = "https://www.sec.gov/Archives/edgar/data/777/000000077726000001/R1.htm"
        document, info = sec.merge_into_document(previous, result, "TEST", NOW)
        self.assertEqual(info["status"], "ok")
        self.assertTrue(document["foreignReporter"])
        self.assertEqual(document["currencyHistory"], previous["currencyHistory"])
        self.assertIn("currency-changed", document["quality"]["issues"])
        self.assertEqual(section_column(document["annual"], "epsDiluted")["2024-12-31"], 10.0)

    def test_sec_values_follow_the_adr_basis(self):
        document, info = self.merged(5)
        self.assertEqual(info["status"], "ok")
        annual = document["annual"]
        self.assertEqual(section_column(annual, "epsDiluted")["2024-12-31"], 10.0)
        self.assertEqual(section_column(annual, "dilutedShares")["2024-12-31"], 100 * M)
        self.assertEqual(section_column(annual, "netIncome")["2024-12-31"], 250 * M * 4)
        self.assertEqual(document["adrRatio"]["epsFactor"], 5)            # carried over unchanged
        self.assertIn("adr-eps-rescaled", document["quality"]["issues"])
        self.assertNotIn("eps-inconsistent", document["quality"]["issues"])   # EPS and count stay consistent

    def test_without_an_adr_ratio_the_sec_values_are_unchanged(self):
        document, _ = self.merged(None)
        annual = document["annual"]
        self.assertEqual(section_column(annual, "epsDiluted")["2024-12-31"], 2.0)
        self.assertEqual(section_column(annual, "dilutedShares")["2024-12-31"], 500 * M)
        self.assertNotIn("adrRatio", document)
        self.assertNotIn("adr-eps-rescaled", document["quality"]["issues"])

    def test_unity_ratio_changes_nothing_and_adds_no_note(self):
        document, _ = self.merged(1)
        self.assertEqual(section_column(document["annual"], "epsDiluted")["2024-12-31"], 2.0)
        self.assertEqual(document["adrRatio"]["epsFactor"], 1)
        self.assertNotIn("adr-eps-rescaled", document["quality"]["issues"])

    def test_rerunning_the_seed_does_not_scale_twice(self):
        first, _ = self.merged(5)
        again, _ = sec.merge_into_document(copy.deepcopy(first), sec.extract_periods(
            facts_of(plain_company(years=range(2020, 2025)))), "TEST", NOW + timedelta(days=1))
        self.assertEqual(section_column(again["annual"], "epsDiluted"), section_column(first["annual"], "epsDiluted"))
        self.assertEqual(section_column(again["annual"], "dilutedShares"), section_column(first["annual"], "dilutedShares"))
        self.assertEqual(again["adrRatio"], first["adrRatio"])


if __name__ == "__main__":
    unittest.main()
