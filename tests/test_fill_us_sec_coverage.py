"""Offline tests of the SEC coverage step: empty money cells, new files and Yahoo receipts. No network access."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
import build_financials as fin
import fill_us_sec_coverage as coverage
from sec_client import FetchError, SecForbidden
import sec_merge
import sec_parse
import sec_seed_fixtures as synth
from test_sec_ifrs import cny_us_gaap_concepts

CIK = "0000320193"
KEY = "SYN"
Q3_NOW = datetime(2025, 8, 20, tzinfo=timezone.utc)
Q4_NOW = datetime(2024, 11, 20, tzinfo=timezone.utc)
YTD_ONLY = ("operatingCashFlow", "capex", "dividendsPaid", "buybacks")


def filed_until(now, payload=None):
    facts = payload or synth.facts()
    for concept in facts["facts"]["us-gaap"].values():
        for unit, rows in concept["units"].items():
            concept["units"][unit] = [row for row in rows if row["filed"] <= now.date().isoformat()]
    return facts


def stored(facts, now, kinds=("quarterly",), label=None):
    """The seeded file whose newest period only has Yahoo's per-share figures under a month-end label."""
    document, _ = sec_merge.merge_into_document(None, sec_parse.extract_periods(facts), KEY, now)
    for kind in kinds:
        section = document[kind]
        section["end"][-1] = label
        section["src"][-1] = "yahoo"
        for name in ("secEnd", "derived"):
            if name in section:
                section[name][-1] = None
        for name, column in section["values"].items():
            if name not in fin.PER_SHARE_FIELDS:
                column[-1] = None
    return document


def last(document, kind="quarterly"):
    return {name: column[-1] for name, column in document[kind]["values"].items() if column[-1] is not None}


class CellTests(unittest.TestCase):
    def setUp(self):
        self.facts = filed_until(Q3_NOW)
        self.document = stored(self.facts, Q3_NOW, label="2025-06-30")

    def fill(self, document=None, facts=None, now=Q3_NOW, cik=CIK):
        return coverage.fill_cells(document or self.document, KEY, cik, facts or self.facts, now)

    def test_eps_only_quarter_takes_single_quarter_amounts_and_keeps_stored_values(self):
        before = deepcopy(self.document)
        result, filled, reason = self.fill()
        self.assertIsNone(reason)
        self.assertEqual(self.document, before)
        values = last(result)
        self.assertEqual(values["revenue"], synth.item("rev", 2025, 2))
        self.assertEqual(values["netIncome"], synth.item("ni", 2025, 2))
        # The 10-Q only has nine-month cash flows: the stored value is the third quarter alone
        for name, kind in zip(YTD_ONLY, ("ocf", "capex", "div", "buy"), strict=True):
            self.assertEqual(values[name], synth.item(kind, 2025, 2), name)
        for name in fin.PER_SHARE_FIELDS:
            self.assertEqual(result["quarterly"]["values"].get(name), before["quarterly"]["values"].get(name))
        section = result["quarterly"]
        self.assertEqual((section["end"][-1], section["src"][-1], section["secEnd"][-1]),
                         ("2025-06-30", "yahoo", "2025-06-28"))
        self.assertEqual(set(section["fieldSrc"][-1]), set(filled[0][2]))
        self.assertEqual(set(section["fieldSrc"][-1].values()), {"sec"})
        self.assertEqual(section["derived"][-1], 1)
        self.assertEqual(result["annual"], before["annual"])
        self.assertEqual(coverage.empty_cells(result, Q3_NOW.date()), [])

    def test_partial_quarter_only_fills_its_null_cells(self):
        full, _, _ = self.fill()
        for source in ("yahoo", "sec"):
            with self.subTest(source=source):
                document = deepcopy(full)
                section = document["quarterly"]
                section["src"][-1], section["fieldSrc"][-1] = source, None
                section["values"]["revenue"][-1] += 1000          # within 2% of SEC, not SEC's
                section["values"]["operatingCashFlow"][-1] = section["values"]["cash"][-1] = None
                result, filled, _ = self.fill(document)
                self.assertEqual(filled, [("quarterly", "2025-06-30", ["operatingCashFlow", "cash"])])
                self.assertEqual(last(result)["revenue"], last(document)["revenue"])
                self.assertEqual(last(result)["operatingCashFlow"], synth.item("ocf", 2025, 2))
                self.assertEqual(result["quarterly"]["fieldSrc"][-1],
                                 {"operatingCashFlow": "sec", "cash": "sec"} if source == "yahoo" else None)

    def test_fourth_quarter_is_the_year_minus_nine_months_and_the_year_is_filled_too(self):
        facts = filed_until(Q4_NOW)
        document = stored(facts, Q4_NOW, ("annual", "quarterly"), "2024-09-30")
        # The 10-K has no Q4 share count: Yahoo's EPS and count
        document["quarterly"]["values"]["epsDiluted"][-1] = synth.eps(2024, 3)
        document["quarterly"]["values"]["dilutedShares"][-1] = synth.SHARES[2024][3]
        self.assertEqual(document["quarterly"]["fq"][-1], 4)
        document["quality"].update(level="partial", issues=["missing-cashflow", "missing-balance"])
        result, _, _ = self.fill(document, facts, Q4_NOW)
        for name, kind in (("revenue", "rev"), ("netIncome", "ni"), ("operatingCashFlow", "ocf")):
            self.assertEqual(last(result)[name], synth.item(kind, 2024, 3), name)
            self.assertEqual(last(result, "annual")[name], synth.annual(kind, 2024), name)
        self.assertEqual((result["quality"]["level"], result["quality"]["issues"]), ("good", ["q4-derived"]))
        document["quarterly"]["values"]["epsDiluted"][-1] = round(synth.eps(2024, 3) * 1.1, 2)
        held, filled, _ = self.fill(document, facts, Q4_NOW)
        self.assertEqual([kind for kind, _, _ in filled], ["annual"])
        self.assertNotIn("revenue", last(held))

    def test_contradictions_and_unproven_periods_stay_empty(self):
        def eps(document, facts):
            document["quarterly"]["values"]["epsDiluted"][-1] += 0.01

        def shares(document, facts):
            document["quarterly"]["values"]["dilutedShares"][-1] = int(synth.SHARES[2025][2] * 1.05)

        def no_evidence(document, facts):
            for name in ("epsDiluted", "epsBasic"):
                document["quarterly"]["values"][name][-1] = None

        def revenue(document, facts):
            document["quarterly"]["values"]["revenue"][-1] = int(synth.item("rev", 2025, 2) * 1.03)

        def other_quarter(document, facts):
            document["quarterly"]["end"][-1] = "2025-07-31"

        def split(document, facts):
            document["split"]["events"] = [["2025-08-01", 4]]

        def fiscal_label(document, facts):
            document["quarterly"]["fq"][-1] = 4

        def protected(document, facts):
            count = len(document["quarterly"]["end"])
            document["quarterly"]["secKeepAsReported"] = [None] * (count - 1) + [True]

        def not_filed(document, facts):
            facts.update(filed_until(datetime(2025, 7, 1, tzinfo=timezone.utc), facts))

        def foreign(document, facts):
            document["foreignReporter"] = True

        for change in (eps, shares, no_evidence, revenue, other_quarter, split, fiscal_label, protected, not_filed, foreign):
            with self.subTest(change=change.__name__):
                document, facts = deepcopy(self.document), deepcopy(self.facts)
                change(document, facts)
                result, filled, reason = self.fill(document, facts)
                self.assertIsNone(result)
                self.assertEqual(filled, [])
                self.assertTrue(reason)
        self.assertIsNone(self.fill(cik="0000000001")[0])

    def test_field_whose_prior_quarter_has_another_scope_is_left_empty(self):
        columns = self.document["quarterly"]["values"]
        columns["cash"][-2] *= 2
        # Without a prior quarter the last quarter that has the field decides
        columns["revenue"][-2], columns["revenue"][-3] = None, columns["revenue"][-3] // 5
        columns["equity"][-2] = None
        result, _, _ = self.fill()
        self.assertNotIn("cash", last(result))
        self.assertNotIn("revenue", last(result))
        self.assertIn("equity", last(result))
        self.assertIn("operatingCashFlow", last(result))

    def test_yahoo_refresh_neither_undoes_nor_replaces_the_filled_amounts(self):
        filled, _, _ = self.fill()
        periods = fin.read_sections(filled)["quarterly"]
        per_share = {name: periods[-1]["values"][name] for name in fin.PER_SHARE_FIELDS}
        for incoming in (per_share, {**per_share, "revenue": 1, "operatingCashFlow": 2, "interestExpense": 3}):
            merged, revisions = fin.merge_section(periods, [fin.period("2025-06-30", incoming)], "quarterly", "2025-08-21")
            self.assertEqual(merged[-1]["values"], periods[-1]["values"])
            self.assertEqual(merged[-1]["extra"], periods[-1]["extra"])
            self.assertEqual(revisions, [])
        self.assertFalse(fin.partial_quarter_due(filled, Q3_NOW.date(), "2025-01-01"))
        # The whole Yahoo update, with other amounts for every period
        doubled = deepcopy(filled)
        for name in ("revenue", "netIncome"):
            doubled["quarterly"]["values"][name][-1] *= 2
        updated, _ = fin.update_document(filled, synth.yahoo_payload(doubled), KEY, Q3_NOW + timedelta(days=5), None)
        self.assertEqual(last(updated), last(filled))
        self.assertEqual(updated["quarterly"]["fieldSrc"], filled["quarterly"]["fieldSrc"])


class WorkflowTests(unittest.TestCase):
    def test_step_runs_after_the_rotation_and_before_the_growth_data(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/financials.yml").read_text(encoding="utf-8")
        steps = [workflow.index(name) for name in ("scripts/refresh_financials_us_rotation.py",
                                                   "scripts/fill_us_sec_coverage.py", "Build screener growth data")]
        self.assertEqual(steps, sorted(steps))


def submissions(name="Synthetic Inc.", ticker=KEY, sic="3571", forms=(("10-Q", "2025-08-02", "2025-06-28"),), cik=CIK):
    form, filed, report = zip(*forms, strict=True) if forms else ((), (), ())
    return {"cik": cik, "name": name, "tickers": [ticker], "sic": sic, "formerNames": [],
            "filings": {"recent": {"form": form, "filingDate": filed, "reportDate": report}}}


class FakeSec:
    """ticker → (CIK, submissions, companyfacts); an exception instance is raised instead of returned."""

    def __init__(self, issuers):
        self.issuers, self.calls = issuers, []

    def ticker_map(self):
        return {key: cik for key, (cik, _, _) in self.issuers.items() if cik}

    def _answer(self, cik, position):
        value = next(entry[position] for entry in self.issuers.values() if entry[0] == cik)
        self.calls.append((position, cik))
        if isinstance(value, Exception):
            raise value
        return value

    def get_json(self, url, allow_404=False):
        return self._answer(url.rsplit("CIK", 1)[1].removesuffix(".json"), 1)

    def company_facts(self, cik):
        return self._answer(cik, 2)


def short_facts(until="2025-08-20"):
    """The issuer's figures as a company listed this fiscal year has them: 10-Q rows only."""
    facts = synth.facts()
    for concept in facts["facts"]["us-gaap"].values():
        for unit, rows in concept["units"].items():
            concept["units"][unit] = [row for row in rows if row["form"] == "10-Q" and row["end"] >= "2024-12-28"
                                      and row["filed"] <= until]
    return facts


class FileTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.report = Path(temporary.name)
        self.out = self.report / "financials"
        self.out.mkdir()
        (self.out / "index.json").write_text(json.dumps({"version": 1, "items": {}}))

    def universe(self, rows, as_of="2025-08-19"):
        (self.report / "universe.json").write_text(json.dumps({
            "generatedAt": as_of + "T09:00:00Z", "fields": ["symbol", "name", "hiBars", "marketCap"],
            "markets": {"US": {"scope": "full", "asOf": as_of, "rows": rows}}}))

    def run_step(self, client, now=Q3_NOW, **limits):
        return coverage.run(self.report, self.out, now, client, clock=lambda: 0, **limits)["files"]

    def index(self):
        return json.loads((self.out / "index.json").read_text())

    def entry(self, key=KEY):
        return self.index()[coverage.STATE]["files"].get(key)

    def one(self, name="Synthetic Inc.", bars=252, **kwargs):
        facts = kwargs.pop("facts", filed_until(Q3_NOW))
        self.universe([[KEY, name, bars, 1]])
        client = FakeSec({KEY: (CIK, submissions(**kwargs), facts)})
        return client, self.run_step(client)

    def test_domestic_file_comes_from_the_normal_seeder(self):
        _, stats = self.one()
        self.assertEqual(stats["written"], 1)
        status, document = fin.load_document(self.out / f"{KEY}.json", KEY)
        self.assertEqual(status, "ok")
        expected, _ = sec_merge.merge_into_document(None, sec_parse.extract_periods(filed_until(Q3_NOW)), KEY, Q3_NOW)
        self.assertEqual(document, expected)
        self.assertEqual(self.index()["items"][KEY]["latestQuarter"], "2025-06-28")
        self.assertIsNone(self.entry())

    def test_domestic_10k_filer_in_another_currency_gets_the_foreign_document(self):
        facts = {**cny_us_gaap_concepts(), "cik": int(CIK)}
        newest = max(row["end"] for concept in facts["facts"]["us-gaap"].values()
                     for rows in concept["units"].values() for row in rows)
        for concept in facts["facts"]["us-gaap"].values():
            for row in [row for rows in concept["units"].values() for row in rows]:
                row["form"] = {"20-F": "10-K", "6-K": "10-Q"}.get(row["form"], row["form"])
        now = datetime.fromisoformat(newest).replace(tzinfo=timezone.utc) + timedelta(days=200)
        self.universe([[KEY, "Synthetic Inc.", 252, 1]], now.date().isoformat())
        client = FakeSec({KEY: (CIK, submissions(), facts)})
        self.assertEqual(self.run_step(client, now)["written"], 1)
        document = json.loads((self.out / f"{KEY}.json").read_text())
        self.assertEqual((document["currency"], document["foreignReporter"]), ("CNY", True))
        # Years later the same payload is not a current company's file
        (self.out / f"{KEY}.json").unlink()
        later = now + timedelta(days=500)
        self.universe([[KEY, "Synthetic Inc.", 252, 1]], later.date().isoformat())
        self.assertEqual(self.run_step(client, later)["held"], {"no-recent-report": 1})

    def test_refusals_are_held_with_a_reason_and_no_file(self):
        quarter = ("10-Q", "2025-08-02", "2025-06-28")
        cases = {
            "investment-company": dict(forms=(quarter, ("N-CSR", "2025-03-01", "2024-12-31")), sic=""),
            "blank-check": dict(sic="6770"),
            "asset-backed": dict(sic="6189"),
            "no-periodic-filing": dict(forms=(("424B4", "2025-08-01", ""),)),
            "name-differs": dict(name="Former Ticker Holder Corp"),
            "issuer-unverified": dict(ticker="OTHER"),
            "no-facts": dict(facts=None),
        }
        for outcome, change in cases.items():
            with self.subTest(outcome=outcome):
                (self.out / "index.json").write_text(json.dumps({"version": 1, "items": {}}))
                (self.out / f"{KEY}.json").unlink(missing_ok=True)
                client, stats = self.one(**change)
                self.assertEqual(stats["held"], {outcome: 1})
                self.assertEqual(self.entry(), {"checkedOn": "2025-08-20", "outcome": outcome})
                self.assertFalse((self.out / f"{KEY}.json").exists())
                self.assertEqual((2, CIK) in client.calls, outcome == "no-facts")
                # The miss uses no further run until its cooldown is over
                client.calls.clear()
                days = coverage.SETTLED_RECHECK_DAYS if outcome in coverage.SETTLED else coverage.NEW_RECHECK_DAYS
                for wait, due in ((days - 1, 0), (days, 1)):
                    now = Q3_NOW + timedelta(days=wait)
                    self.universe([[KEY, "Synthetic Inc.", 252, 1]], now.date().isoformat())
                    self.assertEqual(self.run_step(client, now)["due"], due)

    def test_former_name_of_the_same_registrant_is_the_issuer(self):
        renamed = {**submissions(name="Brand New Name Corp"), "formerNames": [{"name": "SYNTHETIC INC"}]}
        self.assertIsNone(coverage.screen(renamed, CIK, KEY, {"name": "Synthetic, Inc."}, Q3_NOW.date()))
        for left, right in (("CARTESIAN GROWTH CORP II", "Cartesian Growth Corporation II"),
                            ("ICICI BANK LTD", "ICICI Bank Limited"), ("HOLDCO INC /DE/", "Holdco, Inc. Class A")):
            self.assertTrue(coverage.same_issuer(left, right), left)
        self.assertFalse(coverage.same_issuer("PERMIAN BASIN ROYALTY TRUST", "PBT Land and Minerals, Inc."))

    def test_largest_first_bounded_and_resumed_without_repeating(self):
        names = {f"C{i}": (f"{i:010d}", {"cik": i, "sic": "6770", "tickers": [f"C{i}"], "name": "x"}, None) for i in range(1, 6)}
        self.universe([[key, "x", 10, i] for i, key in enumerate(names)])
        client = FakeSec(names)
        self.assertEqual(self.run_step(client, files={"max_checks": 2})["checked"], 2)
        self.run_step(client, files={"max_checks": 2})
        self.assertEqual([cik for _, cik in client.calls], [names[key][0] for key in ("C5", "C4", "C3", "C2")])
        # An out-of-date or partial list decides nothing
        self.universe([[KEY, "x", 10, 1]], "2025-07-01")
        self.assertEqual(self.run_step(client)["missing"], 0)

    def test_sec_refusal_mid_run_keeps_finished_files_and_the_queue(self):
        other = "0000000002"
        for error, recorded in ((SecForbidden("url"), None), (FetchError("HTTP 500"), "fetch-error")):
            with self.subTest(error=type(error).__name__):
                (self.out / f"{KEY}.json").unlink(missing_ok=True)
                (self.out / "index.json").write_text(json.dumps({"version": 1, "items": {}, "usSecMarketRotation": {"a": 1}}))
                self.universe([[KEY, "Synthetic Inc.", 252, 9], ["TWO", "Two Corp", 252, 1]])
                client = FakeSec({KEY: (CIK, submissions(), filed_until(Q3_NOW)), "TWO": (other, error, None)})
                stats = coverage.run(self.report, self.out, Q3_NOW, client, clock=lambda: 0)
                self.assertEqual(stats["status"], "source-hold")
                self.assertTrue((self.out / f"{KEY}.json").exists())
                index = self.index()
                self.assertIn(KEY, index["items"])
                self.assertEqual(index["usSecMarketRotation"], {"a": 1})
                self.assertEqual((index[coverage.STATE]["files"].get("TWO") or {}).get("outcome"), recorded)

    def test_no_contact_changes_nothing(self):
        before = (self.out / "index.json").read_bytes()
        self.assertEqual(coverage.run(self.report, self.out, Q3_NOW, None), {"status": "no-contact"})
        self.assertEqual((self.out / "index.json").read_bytes(), before)

    def test_cells_lane_fills_the_file_once_and_waits_after_a_hold(self):
        facts = filed_until(Q3_NOW)
        path = self.out / f"{KEY}.json"
        document = stored(facts, Q3_NOW, label="2025-06-30")
        path.write_text(json.dumps(document))
        (self.out / "index.json").write_text(json.dumps({"version": 1, "items": {KEY: fin.index_item(document)}}))
        self.universe([[KEY, "Synthetic Inc.", 252, 1]])
        early = filed_until(datetime(2025, 7, 1, tzinfo=timezone.utc))
        client = FakeSec({KEY: (CIK, None, early)})

        def cells(now=Q3_NOW):
            return coverage.run(self.report, self.out, now, client, clock=lambda: 0)["cells"]

        self.assertEqual(cells(), {"due": 1, "requested": 1, "filled": 0, "held": 1})
        self.assertEqual(self.index()[coverage.STATE]["cells"][KEY]["outcome"], "quarterly: not filed yet")
        self.assertEqual(json.loads(path.read_text()), document)
        self.assertEqual(cells()["due"], 0)
        client.issuers[KEY] = (CIK, None, facts)
        self.assertEqual(cells(Q3_NOW + timedelta(days=3))["filled"], 1)
        self.assertEqual(cells(Q3_NOW + timedelta(days=9))["due"], 0)
        self.assertEqual(self.index()[coverage.STATE]["cells"], {})
        client.issuers[KEY] = (CIK, None, SecForbidden("url"))
        path.write_text(json.dumps(document))
        self.assertEqual(coverage.run(self.report, self.out, Q3_NOW + timedelta(days=9), client)["status"], "source-hold")
        self.assertEqual(json.loads(path.read_text()), document)

    # --- receipts: a company too new for the seeder ------------------------------------------
    def receipt(self):
        self.one(facts=short_facts())
        entry = self.entry()
        self.assertEqual(entry["outcome"], "short-history")
        return entry["receipt"]

    def payload(self, quarters, years, currency="USD"):
        series = []
        for prefix, kind, rows in (("quarterly", "3M", quarters), ("annual", "12M", years)):
            for name, column in (("TotalRevenue", 0), ("NetIncome", 1)):
                series.append({"meta": {"type": [prefix + name]}, prefix + name: [
                    {"asOfDate": end, "periodType": kind, "currencyCode": currency, "reportedValue": {"raw": row[column]}}
                    for end, row in rows.items()]})
        return {"timeseries": {"result": series}}

    def refresh(self, payload, now=Q3_NOW):
        return fin.run_refresh([], str(self.out), lambda key: payload, now, 100, universe=[KEY], sleep=lambda _: None)

    def test_new_listing_is_created_from_yahoo_only_when_sec_agrees(self):
        receipt = self.receipt()
        self.assertEqual((receipt["cik"], receipt["foreign"], receipt["currency"]), (CIK, False, "USD"))
        sec_quarter = receipt["quarterly"][0]
        rows = {row["end"][:7] + "-28": (row["revenue"], row["netIncome"]) for row in receipt["quarterly"]}
        years = {"2023-09-30": (300, 30), "2024-09-30": (400, 40)}
        wrong = {end: (revenue * 2, income * 2) for end, (revenue, income) in rows.items()}
        for name, payload in (("reused ticker", self.payload(wrong, years)),
                              ("interrupted history", self.payload({"2020-03-31": (5, 1), **rows}, years)),
                              ("former issuer's years", self.payload(rows, {"2020-12-31": (5, 1)})),
                              ("no common period", self.payload({}, years)),
                              ("other currency", self.payload(rows, years, "EUR"))):
            with self.subTest(name):
                index = self.index()
                index["misses"] = {}
                (self.out / "index.json").write_text(json.dumps(index))
                self.assertEqual(self.refresh(payload)["receiptHeld"], [KEY])
                self.assertFalse((self.out / f"{KEY}.json").exists())
                self.assertEqual(self.index()["misses"], {KEY: "2025-08-20"})
                self.assertEqual(self.entry()["receipt"], receipt)          # Yahoo's index rebuild keeps the state
        self.assertEqual(self.refresh(self.payload(rows, years))["requested"], 0)      # the miss waits
        self.refresh(self.payload(rows, years), Q3_NOW + timedelta(days=7))
        document = json.loads((self.out / f"{KEY}.json").read_text())
        self.assertFalse(document["foreignReporter"])
        self.assertIn(sec_quarter["netIncome"], document["quarterly"]["values"]["netIncome"])
        # The receipt keeps the file in Yahoo's refresh list, and the next SEC step does not ask for it again
        self.assertEqual(self.refresh(self.payload(rows, years), Q3_NOW + timedelta(days=60))["requested"], 1)
        self.universe([[KEY, "Synthetic Inc.", 252, 1]], "2025-10-20")
        client = FakeSec({})
        self.run_step(client, datetime(2025, 10, 21, tzinfo=timezone.utc))
        self.assertEqual(client.calls, [])
        self.assertIn("receipt", self.entry())

    def test_foreign_issuer_without_xbrl_needs_annual_reports_and_a_full_year_of_trading(self):
        reports = (("6-K", "2025-07-20", "2025-06-30"), ("20-F", "2025-05-30", "2025-03-31"), ("20-F", "2024-05-30", "2024-03-31"))
        self.one(facts=None, forms=reports, bars=120)
        self.assertNotIn("receipt", self.entry())
        self.one(facts=None, forms=(("10-Q", "2025-08-02", "2025-06-28"), *reports))
        self.assertNotIn("receipt", self.entry() or {})
        (self.out / "index.json").write_text(json.dumps({"version": 1, "items": {}}))
        self.one(facts=None, forms=reports)
        self.assertEqual(self.entry()["receipt"], {"cik": CIK, "foreign": True, "annualEnds": ["2024-03-31", "2025-03-31"]})
        years = {f"{year}-03-31": (100, 10) for year in (2023, 2024, 2025)}
        self.assertEqual(self.refresh(self.payload({}, {"2023-12-31": (1, 1), "2024-12-31": (1, 1)}, "INR"))["receiptHeld"], [KEY])
        stats = self.refresh(self.payload({}, years, "USD"), Q3_NOW + timedelta(days=7))
        self.assertEqual((stats["foreign"]["listed"], stats["foreign"]["updated"]), (1, 1))
        document = json.loads((self.out / f"{KEY}.json").read_text())
        self.assertTrue(document["foreignReporter"])          # a 20-F filer reporting in USD stays in the foreign lane


if __name__ == "__main__":
    unittest.main()
