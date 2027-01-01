"""Offline tests of the foreign-issuer refresh: frequency, gap ledger, SEC refill, currency rebuild. All data synthetic."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import _test_paths  # noqa: F401
import build_financials as fin
import foreign_statements as foreign
import refresh_financials_foreign as job
from sec_client import FetchError, SecForbidden
import sec_ifrs

NOW = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)
TODAY = NOW.date()
CIK = "0000000777"
YEARS = range(2020, 2026)
QUARTERS = [f"{year}-{day}" for year in (2024, 2025, 2026) for day in ("03-31", "06-30", "09-30")][:9]
INSTANTS = ("equity", "totalAssets")


def amounts(end, quarterly, scale=1):
    size = (int(end[:4]) - 2015) * 1_000_000 * scale // (4 if quarterly else 1) + int(end[5:7]) * 1000
    return {"revenue": size, "netIncome": size // 10, "operatingCashFlow": size // 8, "equity": size * 3,
            "totalAssets": size * 7, "epsBasic": round(size / 1e6, 2), "epsDiluted": round(size / 1e6, 2) - 0.01}


def add(facts, end, values, days, form, currency="USD", concepts=None, filed=None, accn=None):
    block = facts["facts"].setdefault("ifrs-full", {})
    stop = date.fromisoformat(end)
    filed = filed or (stop + timedelta(days=60)).isoformat()
    for name, value in values.items():
        concept = (concepts or {}).get(name) or sec_ifrs.IFRS_CONCEPTS[name][0][0]
        unit = f"{currency}/shares" if name.startswith("eps") else currency
        fact = {"end": end, "val": value, "filed": filed, "accn": accn or f"{form}-{end}", "form": form}
        if name not in INSTANTS:
            fact["start"] = (stop - timedelta(days=days)).isoformat()
        block.setdefault(concept, {"units": {}})["units"].setdefault(unit, []).append(fact)


def company(years=YEARS, quarters=QUARTERS):
    facts = {"cik": int(CIK), "facts": {}}
    for year in years:
        add(facts, f"{year}-12-31", amounts(f"{year}-12-31", False), 364, "20-F")
    for end in quarters:
        add(facts, end, amounts(end, True), 90, "6-K")
    return facts


def stored(facts=None):
    document, reason = sec_ifrs.build_document(facts or company(), "FPI", NOW)
    assert reason is None
    return document


def cell(document, kind, end, name):
    section = document[kind]
    return section["values"][name][section["end"].index(end)]


def blank(document, kind, end, *names):
    section = document[kind]
    for name in names:
        section["values"][name][section["end"].index(end)] = None
    return document


def drop(document, kind, *ends):
    section = document[kind]
    keep = [i for i, end in enumerate(section["end"]) if end not in ends]
    for name in ("end", "fy", "fq", "src", "secEnd"):
        if name in section:
            section[name] = [section[name][i] for i in keep]
    section["values"] = {name: [column[i] for i in keep] for name, column in section["values"].items()}
    return document


def per_adr(document, factor):
    for kind in ("annual", "quarterly"):
        for name in ("epsBasic", "epsDiluted"):
            column = document[kind]["values"][name]
            document[kind]["values"][name] = [fin.clean_value(value * factor) for value in column]
    document["adrRatio"] = {"epsFactor": factor, "basis": "ADR", "derivedAt": "2026-10-19", "pairs": 6}
    return document


def refill(document, facts, cik=CIK):
    before = deepcopy(document)
    result = foreign.refresh(document, "FPI", cik, facts, NOW)
    assert document == before
    return result


class FrequencyTest(unittest.TestCase):
    def gaps(self, document):
        sections = fin.read_sections(document)
        reported = foreign.frequency(sections, TODAY)
        return reported, foreign.find_gaps(sections, reported, TODAY)

    def half_yearly(self):
        """What Yahoo leaves of a half-year reporter: balance sheets only, no three-month income."""
        document = drop(stored(), "quarterly", *[end for end in QUARTERS if "-06-" not in end])
        for name in ("revenue", "netIncome", "operatingCashFlow", "epsBasic", "epsDiluted"):
            document["quarterly"]["values"][name] = [None] * len(document["quarterly"]["end"])
        section = document["quarterly"]
        for at, end in ((1, "2024-12-31"), (3, "2025-12-31")):
            for name in ("end", "fy", "fq", "src", "secEnd"):
                section[name].insert(at, end if name in ("end", "secEnd") else section[name][0])
            for column in section["values"].values():
                column.insert(at, column[0])
        return document

    def test_quarterly_reporter_counts_missing_and_null_quarters(self):
        reported, (gaps, _) = self.gaps(stored())
        self.assertEqual((reported, gaps), ("quarterly", {"quarterMissing": 2}))     # the 6-K has no fourth quarter
        document = blank(drop(stored(), "quarterly", "2025-06-30"), "quarterly", "2025-03-31", "epsBasic", "equity")
        self.assertEqual(self.gaps(document)[1], ({"quarterMissing": 3, "quarterNull": 2}, False))
        document = blank(stored(), "quarterly", "2026-09-30", "epsBasic")
        self.assertEqual(self.gaps(document)[1], ({"quarterMissing": 2, "quarterNull": 1}, True))
        late = drop(stored(), "quarterly", *QUARTERS[7:])
        self.assertEqual(self.gaps(late)[1], ({"quarterOld": 1, "quarterMissing": 2}, True))
        silent = drop(stored(), "quarterly", *QUARTERS[6:])          # overdue for so long that nothing is expected
        self.assertEqual(self.gaps(silent)[1], ({"quarterOld": 1, "quarterMissing": 1}, False))

    def test_half_year_periods_are_not_missing_quarters(self):
        self.assertEqual(self.gaps(self.half_yearly()), ("semiannual", ({}, False)))

    def test_annual_only_and_unknown(self):
        document = drop(stored(), "quarterly", *QUARTERS)
        self.assertEqual(self.gaps(document), ("annual", ({}, False)))
        document = drop(document, "annual", "2023-12-31", "2024-12-31", "2025-12-31")
        self.assertEqual(self.gaps(document), (None, ({"annualOld": 1}, False)))

    def test_filed_periods_show_a_half_year_reporter(self):
        facts = company(quarters=())
        for end in ("2025-06-30", "2026-06-30"):
            add(facts, end, {"netIncome": 5}, 180, "6-K")
        self.assertEqual(foreign.filed_frequency(facts, sec_ifrs.IFRS_BASIS, "USD", TODAY), "semiannual")
        self.assertEqual(foreign.filed_frequency(company(), sec_ifrs.IFRS_BASIS, "USD", TODAY), "quarterly")
        self.assertIsNone(foreign.filed_frequency(company(quarters=()), sec_ifrs.IFRS_BASIS, "USD", TODAY))

    def test_contradicting_files_are_named(self):
        document = stored()
        self.assertIsNone(foreign.data_conflict(document, fin.read_sections(document)))
        document["quality"]["issues"].append("quarter-annual-mismatch")
        self.assertEqual(foreign.data_conflict(document, fin.read_sections(document)), "quarter-annual-mismatch")
        sections = fin.read_sections(stored())
        sections["annual"].append(fin.period("2026-06-30", {"epsBasic": 3}))
        self.assertEqual(foreign.data_conflict(stored(), sections), "annual-off-cycle")


class RefillTest(unittest.TestCase):
    def test_null_cells_and_missing_periods_return_exactly(self):
        full = stored()
        document = blank(deepcopy(full), "quarterly", "2025-03-31", "revenue", "epsBasic", "equity")
        blank(document, "annual", "2024-12-31", "operatingCashFlow")
        drop(document, "quarterly", "2025-06-30", "2026-09-30")
        drop(document, "annual", "2025-12-31")
        document["checkedAt"] = "2026-11-01"
        updated, done, reason = refill(document, company())
        self.assertIsNone(reason)
        self.assertEqual(updated["annual"], full["annual"])
        self.assertEqual(updated["quarterly"], full["quarterly"])
        self.assertEqual(updated["checkedAt"], "2026-11-01")       # still the last Yahoo check
        self.assertEqual([(kind, end) for kind, end, _, new in done if new],
                         [("annual", "2025-12-31"), ("quarterly", "2025-06-30"), ("quarterly", "2026-09-30")])
        self.assertEqual(refill(updated, company()), (None, [], None))

    def test_eps_is_filled_per_adr_only_when_the_ratio_is_proven(self):
        document = blank(per_adr(stored(), 4), "quarterly", "2026-06-30", "epsBasic")
        updated, _, _ = refill(document, company())
        self.assertEqual(cell(updated, "quarterly", "2026-06-30", "epsBasic"),
                         fin.clean_value(4 * amounts("2026-06-30", True)["epsBasic"]))
        for change in ("other ratio", "Yahoo basis", "split since"):
            with self.subTest(change):
                held = deepcopy(document)
                if change == "other ratio":
                    held["adrRatio"]["epsFactor"] = 5
                elif change == "Yahoo basis":
                    held["adrRatio"] = {"epsFactor": 1, "basis": "Yahoo"}
                else:
                    held["split"]["events"] = [["2026-08-01", 2]]
                self.assertIsNone(refill(held, company())[0])

    def test_coarse_filed_eps_is_not_multiplied(self):
        facts = company(quarters=QUARTERS[:-1])
        add(facts, QUARTERS[-1], {**amounts(QUARTERS[-1], True), "epsBasic": 0.02, "epsDiluted": 0.02}, 90, "6-K")
        document = drop(per_adr(stored(), 100), "quarterly", QUARTERS[-1])
        updated, _, _ = refill(document, facts)
        self.assertIsNone(cell(updated, "quarterly", QUARTERS[-1], "epsBasic"))
        self.assertEqual(cell(updated, "quarterly", QUARTERS[-1], "netIncome"), amounts(QUARTERS[-1], True)["netIncome"])

    def test_yahoo_period_keeps_its_values_and_marks_the_filled_cells(self):
        document = blank(stored(), "quarterly", "2026-09-30", "revenue")
        document["quarterly"]["src"][-1] = "yahoo"
        updated, _, _ = refill(document, company())
        self.assertEqual(updated["quarterly"]["fieldSrc"][-1], {"revenue": "sec"})
        self.assertEqual(updated["quarterly"]["src"][-1], "yahoo")

    def test_a_period_that_differs_or_is_protected_is_not_filled(self):
        for change in ("restated", "protected", "no evidence"):
            with self.subTest(change):
                document = blank(stored(), "quarterly", "2025-03-31", "equity")
                section = document["quarterly"]
                at = section["end"].index("2025-03-31")
                if change == "restated":
                    section["values"]["netIncome"][at] = int(section["values"]["netIncome"][at] * 1.05)
                elif change == "protected":
                    section["secRestatementIssues"] = [None] * len(section["end"])
                    section["secRestatementIssues"][at] = ["restated"]
                else:
                    for column in section["values"].values():
                        column[at] = None
                    section["values"]["cash"] = [None] * len(section["end"])
                    section["values"]["cash"][at] = 5
                self.assertEqual(refill(document, company())[:2], (None, []))

    def test_another_concept_must_reproduce_the_stored_field(self):
        # The newest report only tags profit including minorities; its other years do not match the stored profit
        facts = company(years=range(2020, 2025))
        for year in (2024, 2025):
            values = amounts(f"{year}-12-31", False)
            add(facts, f"{year}-12-31", {"netIncome": int(values["netIncome"] * 1.2)}, 364, "20-F",
                concepts={"netIncome": "ProfitLoss"})
        add(facts, "2025-12-31", {k: v for k, v in amounts("2025-12-31", False).items() if k != "netIncome"}, 364, "20-F")
        updated, _, _ = refill(drop(stored(), "annual", "2025-12-31"), facts)
        self.assertIsNone(cell(updated, "annual", "2025-12-31", "netIncome"))
        self.assertEqual(cell(updated, "annual", "2025-12-31", "revenue"), amounts("2025-12-31", False)["revenue"])
        # A renamed concept that repeats the stored comparative year is the same field
        facts = company(years=range(2020, 2025))
        for year in (2024, 2025):
            add(facts, f"{year}-12-31", amounts(f"{year}-12-31", False), 364, "20-F",
                concepts={"revenue": "RevenueFromContractsWithCustomers"})
        updated, _, _ = refill(drop(stored(), "annual", "2025-12-31"), facts)
        self.assertEqual(updated["annual"], stored()["annual"])

    def test_six_month_figure_tagged_as_a_quarter_is_refused(self):
        facts = company(quarters=QUARTERS[:-2])
        values = amounts("2026-06-30", True)
        add(facts, "2026-06-30", values, 90, "6-K")
        add(facts, "2026-06-30", {"revenue": values["revenue"]}, 180, "6-K")
        document = drop(stored(), "quarterly", *QUARTERS[-2:])
        self.assertEqual(refill(document, facts), (None, [], None))
        # The honest filing has another figure for the half year
        facts = company(quarters=QUARTERS[:-1])
        add(facts, "2026-06-30", {"revenue": values["revenue"] * 2}, 180, "6-K")
        self.assertEqual(refill(document, facts)[0]["quarterly"]["end"][-1], "2026-06-30")

    def test_quarters_that_no_longer_add_up_to_the_year_are_refused(self):
        facts = company(quarters=[*QUARTERS[:3], *QUARTERS[4:]])
        add(facts, "2025-03-31", amounts("2025-03-31", True, 2), 90, "6-K")
        document = drop(stored(), "quarterly", "2025-03-31")
        fourth = fin.period("2025-12-31", {"revenue": amounts("2025-12-31", True)["revenue"]})
        sections = fin.read_sections(document)
        sections["quarterly"].append(fourth)
        sections["quarterly"].sort(key=lambda item: item["end"])
        document = foreign.assemble(document, sections, sections["annual"], sections["quarterly"], "FPI", NOW)
        self.assertEqual(refill(document, facts), (None, [], "quarters-exceed-year"))

    def test_other_issuer_currency_or_history_changes_nothing(self):
        document = drop(stored(), "annual", "2025-12-31")
        self.assertEqual(refill(document, company(), "0000000778")[2], "issuer-differs")
        euro = {"cik": int(CIK), "facts": {}}
        for year in YEARS:
            add(euro, f"{year}-12-31", amounts(f"{year}-12-31", False), 364, "20-F", "EUR")
        self.assertEqual(refill(document, euro), (None, [], "currency-absent"))
        self.assertEqual(refill(document, {"cik": int(CIK), "facts": {}})[2], "no-facts")
        other = {"cik": int(CIK), "facts": {}}
        for year in YEARS:
            add(other, f"{year}-12-31", amounts(f"{year}-12-31", False, 3), 364, "20-F")
        self.assertEqual(refill(document, other), (None, [], "anchor-conflict"))
        document["quality"]["issues"] = ["foreign-currency"]
        self.assertEqual(refill(document, company())[2], "basis-unknown")

    def test_new_fiscal_year_end_is_left_to_a_person(self):
        facts = company(years=range(2020, 2025), quarters=())
        add(facts, "2026-03-31", amounts("2026-03-31", False), 364, "20-F")
        document = drop(stored(), "annual", "2025-12-31")
        self.assertEqual(refill(document, facts), (None, [], "fiscal-year-changed"))


def yahoo(rows, currency):
    kinds = {"revenue": "TotalRevenue", "netIncome": "NetIncome", "epsBasic": "BasicEPS", "epsDiluted": "DilutedEPS",
             "totalAssets": "TotalAssets", "equity": "StockholdersEquity", "operatingCashFlow": "OperatingCashFlow"}
    result = []
    for prefix, length, periods in (("annual", "12M", rows[0]), ("quarterly", "3M", rows[1])):
        for name, kind in kinds.items():
            result.append({"meta": {"type": [prefix + kind]}, prefix + kind: [
                {"asOfDate": end, "periodType": length, "currencyCode": currency, "reportedValue": {"raw": values[name]}}
                for end, values in periods.items() if name in values]})
    return {"timeseries": {"result": result}}


class CurrencyTest(unittest.TestCase):
    """The stored file is in EUR up to 2023; the 20-F of 2024 and 2025 report in USD with comparative years."""

    def setUp(self):
        facts = {"cik": int(CIK), "facts": {}}
        for year in range(2019, 2024):
            add(facts, f"{year}-12-31", amounts(f"{year}-12-31", False), 364, "20-F", "EUR")
        self.document = stored(facts)
        self.assertEqual(self.document["currency"], "EUR")
        self.document["adrRatio"] = {"epsFactor": 5, "basis": "ADR", "pairs": 4, "derivedAt": "2026-10-19"}
        for year in (2024, 2025):
            for end in (f"{year - 1}-12-31", f"{year}-12-31"):
                add(facts, end, amounts(end, False, 2), 364, "20-F", filed=f"{year + 1}-03-20", accn=f"us-{year}")
        self.facts = facts
        years = {f"{year}-12-31": amounts(f"{year}-12-31", False, 2) for year in (2024, 2025)}
        for values in years.values():
            values.update(epsBasic=values["epsBasic"] * 4, epsDiluted=values["epsDiluted"] * 4)    # 1 ADR = 4 shares
        self.years = years
        self.payload = yahoo((years, {"2026-06-30": {"revenue": 9, "netIncome": 1, "epsBasic": 1}}), "USD")

    def rebuild(self, payload=None, facts=None, target="USD", document=None):
        return foreign.rebuild_currency(document or self.document, "FPI", CIK, facts or self.facts,
                                        payload or self.payload, target, NOW)

    def test_sec_and_yahoo_rebuild_one_currency_without_inventing_eps_basis(self):
        rebuilt, reason = self.rebuild()
        self.assertIsNone(reason)
        self.assertEqual((rebuilt["currency"], rebuilt["annual"]["end"]),
                         ("USD", ["2023-12-31", "2024-12-31", "2025-12-31"]))
        self.assertEqual(cell(rebuilt, "annual", "2023-12-31", "revenue"), amounts("2023-12-31", False, 2)["revenue"])
        self.assertNotIn("adrRatio", rebuilt)  # neither cross-currency nor Yahoo overlap proves a factor
        self.assertIsNone(cell(rebuilt, "annual", "2025-12-31", "epsBasic"))
        self.assertEqual(rebuilt["currencyHistory"][-1]["epsHold"], "listed-share-terms-unconfirmed")
        self.assertEqual(rebuilt["quarterly"]["end"], ["2026-06-30"])
        note = rebuilt["currencyHistory"][-1]
        self.assertEqual((note["from"], note["to"], note["previousAdrRatio"]["epsFactor"]), ("EUR", "USD", 5))
        self.assertIn("currency-changed", rebuilt["quality"]["issues"])

    def test_coarse_filed_eps_and_yahoo_cannot_establish_share_unit_on_rebuild(self):
        for block in self.facts["facts"]["ifrs-full"].values():
            for fact in block["units"].get("USD/shares", []):
                if fact["end"] == "2025-12-31":
                    fact["val"] = 0.02                                              # filed to the cent, 1 ADR = 4 shares
        self.years["2025-12-31"].update(epsBasic=0.0855, epsDiluted=0.0855)
        rebuilt, _ = self.rebuild(yahoo((self.years, {"2026-06-30": {"revenue": 9, "netIncome": 1}}), "USD"))
        self.assertNotIn("adrRatio", rebuilt)
        self.assertIsNone(cell(rebuilt, "annual", "2025-12-31", "epsBasic"))

    def test_without_two_agreeing_sources_the_series_stays(self):
        other = deepcopy(self.years)
        other["2025-12-31"]["netIncome"] *= 2
        cases = {
            "Yahoo disagrees": self.rebuild(yahoo((other, {}), "USD")),
            "Yahoo sees another currency": self.rebuild(yahoo((self.years, {}), "GBP")),
            "SEC reports another currency": self.rebuild(target="GBP"),
        }
        for name, (rebuilt, reason) in cases.items():
            with self.subTest(name):
                self.assertEqual((rebuilt, reason), (None, "currency-unconfirmed"))

    def test_convenience_translation_is_not_a_currency_change(self):
        facts = company(quarters=())
        document = stored(facts)
        facts = {"cik": int(CIK), "facts": {}}
        for year in YEARS:
            for end in (f"{year - 1}-12-31", f"{year}-12-31"):
                add(facts, end, amounts(end, False), 364, "20-F", "CNY", filed=f"{year + 1}-03-20", accn=f"cn-{year}")
            add(facts, f"{year}-12-31", amounts(f"{year}-12-31", False, 2), 364, "20-F", "USD",
                filed=f"{year + 1}-03-20", accn=f"cn-{year}")
        self.assertEqual(foreign.presentation(facts)[1], "CNY")
        document["currency"] = "CNY"
        self.assertEqual(self.rebuild(facts=facts, document=document), (None, "currency-unconfirmed"))

    def test_history_must_be_long_enough_and_never_step_back(self):
        facts = {"cik": int(CIK), "facts": {}}
        for end in ("2024-12-31", "2025-12-31"):
            add(facts, end, amounts(end, False, 2), 364, "20-F", accn="one", filed="2026-03-20")
        self.assertEqual(self.rebuild(facts=facts), (None, "currency-short-history"))
        self.document["annual"]["end"][-1] = "2026-06-30"
        self.assertEqual(self.rebuild(), (None, "currency-short-history"))


class Client:
    def __init__(self, facts, ciks=None, error=None):
        self.facts, self.error, self.asked = facts, error, []
        self.ciks = ciks or {key: CIK for key in facts}

    def ticker_map(self):
        return dict(self.ciks)

    def company_facts(self, cik):
        key = next(key for key, value in self.ciks.items() if value == cik)
        self.asked.append(key)
        if self.error:
            raise self.error
        facts = deepcopy(self.facts[key])
        return facts and {**facts, "cik": int(cik)}


class RunTest(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.report = Path(self.temporary.name)
        self.out = self.report / "financials"
        self.out.mkdir()
        self.enterContext(mock.patch("builtins.print"))

    def files(self, documents, caps=None, observations=None, ledger=None):
        rows = [[key, (caps or {}).get(key, 1)] for key in documents]
        (self.report / "universe.json").write_text(json.dumps({"fields": ["symbol", "marketCap"], "markets": {"US": {
            "scope": "full", "asOf": "2026-11-19", "rows": rows}}}))
        for key, document in documents.items():
            (self.out / f"{key}.json").write_text(json.dumps({**document, "symbol": key}))
        index = {"version": 1, "items": {key: {**fin.index_item(document), "secCheckedAt": "2026-10-01"}
                                         for key, document in documents.items()},
                 "currencyObservations": observations or {}}
        if ledger:
            index[job.STATE] = {"version": 1, "files": ledger}
        (self.out / "index.json").write_text(json.dumps(index))

    def index(self):
        return json.loads((self.out / "index.json").read_text())

    def ledger(self):
        return self.index()[job.STATE]["files"]

    def run_job(self, client, now=NOW, fetch=None, **limits):
        return job.run(self.report, self.out, now, client, fetch or mock.Mock(side_effect=AssertionError), **limits)

    def test_gap_is_filled_and_the_rest_settles_until_the_slow_recheck(self):
        self.files({"FPI": blank(stored(), "quarterly", "2025-03-31", "equity"), "USD": {
            **stored(), "foreignReporter": False}})
        client = Client({"FPI": company()})
        stats = self.run_job(client)
        self.assertEqual((stats["listed"], stats["requested"], stats["updated"], stats["cells"], stats["periods"]),
                         (1, 1, 1, 1, 0))
        # The fourth quarters are in no source: settled, not retried every day
        self.assertEqual(self.ledger(), {"FPI": {"freq": "quarterly", "state": "none", "gaps": {"quarterMissing": 2},
                                                 "secAt": "2026-11-20"}})
        self.assertEqual(self.index()["items"]["FPI"]["secCheckedAt"], "2026-10-01")

        def later(days):
            moment = NOW + timedelta(days=days)
            path = self.report / "universe.json"
            path.write_text(path.read_text().replace(json.loads(path.read_text())["markets"]["US"]["asOf"],
                                                     moment.date().isoformat()))
            return self.run_job(client, moment)["requested"]
        self.assertEqual(later(44), 0)
        self.assertEqual(later(45), 1)

    def test_due_order_is_evidence_then_unchecked_by_size_and_the_run_is_bounded(self):
        whole = stored()
        missing = drop(stored(), "annual", "2025-12-31")
        documents = {"BIG": whole, "SMALL": whole, "OLD": missing, "NEWER": whole}
        self.files(documents, {"BIG": 9, "SMALL": 2, "OLD": 1, "NEWER": 1},
                   ledger={"OLD": {"freq": "quarterly", "secAt": "2026-11-15", "state": "none"}})
        (self.report / "fundamentals").mkdir()
        (self.report / "fundamentals/us-sec.json").write_text(json.dumps({
            "version": 1, "asOf": "2026-11-19", "foreignAt": "2026-11-17", "fields": ["symbol", "yEnd"],
            "rows": [["OLD", "2025-12-31"], ["BIG", "2025-12-31"]]}))
        ciks = {key: f"{n:010d}" for n, key in enumerate(documents, 1)}
        client = Client(dict.fromkeys(documents, company()), ciks)
        stats = self.run_job(client, max_facts=2)
        self.assertEqual(client.asked, ["OLD", "BIG"])
        self.assertEqual((stats["due"], stats["periods"]), (4, 1))
        self.assertEqual([key for key, entry in self.ledger().items() if "secAt" not in entry], ["NEWER", "SMALL"])
        self.run_job(client)
        self.assertEqual(client.asked[2:], ["SMALL", "NEWER"])

    def test_sec_refusal_keeps_everything_and_leaves_the_company_due(self):
        document = blank(stored(), "quarterly", "2025-03-31", "equity")
        for error in (SecForbidden("x"), FetchError("HTTP 429", 429)):
            with self.subTest(type(error).__name__):
                self.files({"FPI": document, "TWO": document})
                client = Client({"FPI": company(), "TWO": company()}, {"FPI": "0000000001", "TWO": "0000000002"}, error)
                self.assertEqual(self.run_job(client)["status"], "source-hold")
                self.assertEqual(len(client.asked), 1)
                self.assertEqual({entry["state"] for entry in self.ledger().values()}, {"pending"})
                self.assertFalse(any("secAt" in entry for entry in self.ledger().values()))
                self.assertEqual(json.loads((self.out / "FPI.json").read_text()), {**document, "symbol": "FPI"})
        self.assertEqual(self.run_job(None)["status"], "no-contact")

    def test_conflicts_need_a_person_and_missing_facts_do_not(self):
        document = drop(stored(), "annual", "2025-12-31")
        other = {"cik": 1, "facts": {}}
        for year in YEARS:
            add(other, f"{year}-12-31", amounts(f"{year}-12-31", False, 3), 364, "20-F")
        documents = {key: document for key in ("CONFL", "NOFACT", "NOCIK", "BAD")}
        self.files(documents)
        client = Client({"CONFL": other, "NOFACT": None, "BAD": {"facts": {"ifrs-full": {}}}},
                        {"CONFL": "0000000001", "NOFACT": "0000000002", "BAD": "0000000003"})
        self.run_job(client)
        found = {key: (entry["state"], entry["reason"]) for key, entry in self.ledger().items()}
        self.assertEqual(found, {"CONFL": ("person", "anchor-conflict"), "NOFACT": ("none", "no-facts"),
                                 "NOCIK": ("none", "no-cik"), "BAD": ("none", "no-facts")})

    def test_currency_change_waits_for_yahoo_and_then_clears_the_observation(self):
        case = CurrencyTest("rebuild")
        case.setUp()
        self.files({"FPI": case.document}, observations={"FPI": {"from": "EUR", "to": "USD", "reason": "x"}})
        client = Client({"FPI": case.facts})
        self.run_job(client, fetch=mock.Mock(side_effect=OSError))
        self.assertEqual(self.ledger()["FPI"]["failedAt"], "2026-11-20")
        self.assertIn("FPI", self.index()["currencyObservations"])
        # Both sources agree, but replacing stored values waits for approval
        before = (self.out / "FPI.json").read_text()
        stats = self.run_job(client, NOW + timedelta(days=1), mock.Mock(return_value=case.payload))
        self.assertEqual((stats["rebuilt"], (self.out / "FPI.json").read_text()), (0, before))
        self.assertEqual((self.ledger()["FPI"]["state"], self.ledger()["FPI"]["reason"]), ("person", "currency-ready"))
        self.assertIn("FPI", self.index()["currencyObservations"])
        universe = self.report / "universe.json"
        universe.write_text(universe.read_text().replace("2026-11-19", "2026-11-28"))
        stats = self.run_job(client, NOW + timedelta(days=8), mock.Mock(return_value=case.payload), rebuild=True)
        self.assertEqual((stats["rebuilt"], self.index()["currencyObservations"]), (1, {}))
        self.assertEqual(self.index()["items"]["FPI"]["currency"], "USD")
        self.assertEqual(self.ledger()["FPI"]["state"], "none")  # No published ADS terms to fill the new currency EPS.
        self.assertEqual(json.loads((self.out / "FPI.json").read_text())["currencyHistory"][-1]["epsHold"],
                         "listed-share-terms-unconfirmed")

    def test_yahoo_refresh_keeps_the_ledger_and_asks_weekly_for_a_pending_file(self):
        document = {**stored(), "checkedAt": "2026-11-10"}
        for state, requested in (("pending", 1), ("none", 0)):
            with self.subTest(state):
                self.files({"FPI": document}, ledger={"FPI": {"freq": "quarterly", "state": state}})
                before = self.index()[job.STATE]
                stats = fin.run_refresh([], str(self.out), lambda key: {}, NOW, 60, delay=0, universe=["FPI"])
                self.assertEqual(stats["requested"], requested)
                self.assertEqual(self.index()[job.STATE], before)

    def test_trailing_year_eps_is_not_an_annual_period(self):
        document = stored()
        payload = yahoo(({"2026-06-30": {"epsBasic": 9}, "2026-12-31": {"epsBasic": 9, "revenue": 1000}}, {}), "USD")
        later = NOW + timedelta(days=90)
        updated, _ = fin.update_document(document, payload, "FPI", later)
        self.assertEqual(updated["annual"]["end"][-2:], ["2025-12-31", "2026-12-31"])


if __name__ == "__main__":
    unittest.main()
