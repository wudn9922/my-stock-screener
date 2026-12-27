"""Offline repair of gaps inside stored US statements: exact restoration, and a named reason for every refusal."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import build_financials as fin
import sec_history_heal as history
import sec_merge
import sec_parse
import split_follow
from test_sec_quarter_aliases import make_doc
from test_sec_quarter_append import CIK, NOW, QUARTER_ENDS, TAGS, company, quarter, stored, year

YEARS = [year(2024), year(2025)]
ROWS = [quarter(f"{number}-{end}") for number in (2024, 2025) for end in QUARTER_ENDS] + [
    quarter(f"2026-{end}") for end in QUARTER_ENDS[:3]]
FILED = [row for row in ROWS if not row["end"].endswith("12-31")]       # 10-Qs; a fourth quarter has none
WITH_Q4 = [{**row, "dilutedShares": None} if row["end"].endswith("12-31") else row for row in ROWS]


def records(facts, name):
    concept = facts["facts"]["us-gaap"][TAGS[name]]["units"]
    return next(iter(concept.values()))


def without(document, kind, end):
    result = deepcopy(document)
    section = result[kind]
    at = section["end"].index(end)
    for column in (*section["values"].values(), *(c for c in section.values() if isinstance(c, list))):
        del column[at]
    return result


def blank(document, kind, end, *names):
    result = deepcopy(document)
    for name in names:
        result[kind]["values"][name][result[kind]["end"].index(end)] = None
    return result


def chart(day=None, ratio=1):
    events = {}
    if day:
        stamp = datetime.combine(date.fromisoformat(day), datetime.min.time(), timezone.utc).timestamp()
        events = {"events": {"splits": {"1": {"date": stamp, "numerator": ratio, "denominator": 1}}}}
    return Mock(fetch_chart=Mock(return_value={"chart": {"result": [events]}}))


class HealTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):        # the synthetic company files no cash flow statement
        watched = patch.object(history, "WATCHED", tuple(n for n in history.WATCHED if n != "operatingCashFlow"))
        watched.start()
        self.addCleanup(watched.stop)

    def heal(self, document, facts, **kwargs):
        before = deepcopy(document)
        updated, reason, codes = history.heal(document, document["symbol"], CIK, facts, NOW, **kwargs)
        self.assertEqual(document, before)
        result = updated or document
        self.assertLessEqual(set(codes.values()), {*fin.SEC_GAPS_NONE, *fin.SEC_GAPS_PENDING, *fin.SEC_GAPS_HELD})
        self.assertEqual(set(codes), set(history.gaps(result)))
        return result, reason, codes

    def same(self, result, full):
        for kind in ("annual", "quarterly"):
            for name in ("end", "fy", "fq", "src"):
                self.assertEqual(result[kind].get(name), full[kind].get(name))
            for name, column in full[kind]["values"].items():
                self.assertEqual(result[kind]["values"][name], column, name)

    def untouched(self, document, facts, target, code, **kwargs):
        result, _, codes = self.heal(document, facts, **kwargs)
        self.assertEqual(result, document)
        self.assertEqual(codes.get(target), code)

    def test_xlab_and_nva_annual_only_do_not_use_a_nonexistent_quarter_anchor(self):
        # Both issuers have two annual records and zero stored quarters.
        # A 10-Q candidate must not establish an unproved fiscal/share anchor.
        for symbol, c, has_debt in (("XLAB", "0002109869", False), ("NVA", "0001852551", True)):
            with self.subTest(symbol=symbol):
                years = [*YEARS]
                if has_debt:
                    years[-1] = {**years[-1], "totalDebt": 1_281_668}
                d = stored([], years, symbol)
                facts = {**company(FILED, years), "cik": int(c)}
                before = deepcopy(d)
                self.assertEqual(history.heal(d, symbol, c, facts, NOW), (None, "anchor-not-sec", {}))
                self.assertEqual(d, before)
                self.assertEqual(history.append.append_quarters(d, symbol, c, facts, NOW),
                                 (None, "anchor-not-sec"))

    # --- missing periods ---------------------------------------------------------------------
    def test_missing_quarters_and_years_come_back_exactly_with_their_filing(self):
        years = [year(2023), *YEARS]
        full, facts = stored(WITH_Q4, years), company(FILED, years)
        for kind, end in (("quarterly", "2025-06-30"), ("quarterly", "2025-12-31"), ("quarterly", "2026-03-31"),
                          ("annual", "2024-12-31")):
            with self.subTest(end=end, kind=kind):
                result, reason, codes = self.heal(without(full, kind, end), facts)
                self.same(result, full)
                self.assertEqual((reason, codes), ("no-newer-quarter", {}))
                section = result[kind]
                at = section["end"].index(end)
                if kind == "quarterly" and section["fq"][at] == 4:
                    self.assertEqual(section["derived"][at], 1)
                    self.assertIsNone((section.get("epsFiling") or [None] * 20)[at])
                else:
                    self.assertEqual(section["epsFiling"][at]["end"], end)
                again, _, _ = history.heal(result, "TEST", CIK, facts, NOW)
                self.assertIsNone(again)

    def test_scheduled_rotation_defers_missing_recent_fourth_to_original_source_lane(self):
        full, facts = stored(WITH_Q4, YEARS), company(FILED, YEARS)
        cut = without(full, "quarterly", "2025-12-31")
        updated, reason, codes = history.heal(cut, "TEST", CIK, facts, NOW, defer_recent_q4=True)
        self.assertNotIn("2025-12-31",(updated or cut)["quarterly"]["end"])
        self.assertEqual(codes["q:2025-09-30/2026-03-31"], "filing-list-pending")
        # An explicitly recovered fourth quarter without a filed per-share amount cannot
        # acquire an estimate in either the generic repair path or its next Yahoo/SEC rotation.
        q = full["quarterly"]
        i = q["end"].index("2025-12-31")
        q["filedQuarter"] = [None] * len(q["end"])
        q["filedQuarter"][i] = {"method":"same-filing-ytd-difference"}
        for name in ("epsBasic","epsDiluted"):
            q["values"][name][i] = None
        self.assertEqual(fin.repair_q4_document(full), [])
        self.assertEqual((q["values"]["epsBasic"][i],q["values"]["epsDiluted"][i]),(None,None))

    def test_two_missing_quarters_in_a_row(self):
        full = stored(WITH_Q4, YEARS)
        cut = without(without(full, "quarterly", "2025-06-30"), "quarterly", "2025-09-30")
        self.same(self.heal(cut, company(FILED, YEARS))[0], full)

    def test_a_stored_neighbour_that_is_not_secs_figure_keeps_the_hole(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        cut["quarterly"]["values"]["revenue"][cut["quarterly"]["end"].index("2025-03-31")] *= 1.01
        self.untouched(cut, company(FILED, YEARS), "q:2025-03-31/2025-09-30", "conflict")

    def test_a_quarter_absent_from_companyfacts_awaits_the_filing_list(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        facts = company([row for row in FILED if row["end"] != "2025-06-30"], YEARS)
        self.untouched(cut, facts, "q:2025-03-31/2025-09-30", "filing-list-pending")

    def test_only_holes_the_filing_list_lane_works_on_are_shown_as_queued(self):
        """Historical gaps need a scheduled issuer check; a date alone cannot promise a slot."""
        old, cell, new = "q:2020-09-30/2021-03-31", "q:2026-03-31:epsDiluted", "q:2024-09-30/2025-03-31"
        groups = history.verified_gap_groups({"gaps": {"no-filed-period": [old, cell, new]}}, {})
        self.assertEqual(groups, {"unproven": [old], "no-filed-period": [cell], "filing-list-pending": [new]})
        self.assertTrue(history.awaits_filing_list(old))
        self.assertFalse(history.awaits_filing_list("q:2010-03-31/2010-09-30"))

    def test_half_year_minus_first_quarter_is_not_a_filed_quarter(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        facts = company(FILED, YEARS)
        for name in ("revenue", "netIncome"):
            row = next(r for r in records(facts, name) if r["end"] == "2025-06-30")
            row.update(start="2025-01-01", val=2 * row["val"])
        self.untouched(cut, facts, "q:2025-03-31/2025-09-30", "unproven")

    def test_a_filing_under_another_fiscal_quarter_is_not_used(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        facts = company(FILED, YEARS)
        for name in TAGS:
            for row in records(facts, name) if TAGS[name] in facts["facts"]["us-gaap"] else ():
                if row["end"] == "2025-06-30":
                    row["fy"], row["form"] = 2031, "10-Q/A"
        # The comparatives of no later filing report the quarter either
        for name in ("revenue",):
            next(r for r in records(facts, name) if r["end"] == "2025-06-30")["accn"] = f"{CIK}-26-000099"
        self.untouched(cut, facts, "q:2025-03-31/2025-09-30", "unproven")

    def test_a_recast_year_gives_its_fourth_quarter_from_the_original_10k(self):
        """D, AFL, ECHO 2021 Q4: a later 10-K shows the year on another scope, so it does not fit the nine months."""
        full, facts = stored(WITH_Q4, YEARS), company(FILED, YEARS)
        for name in ("revenue", "netIncome", "epsBasic", "epsDiluted"):
            facts_of = records(facts, name)
            original = next(r for r in facts_of if r["end"] == "2024-12-31" and r["accn"].endswith("101"))
            later = next(r for r in facts_of if r["end"] == "2024-12-31" and r["accn"].endswith("102"))
            later["val"] = original["val"] * .8
        nine = {"start": "2024-01-01", "fp": "Q3"}
        for name in ("revenue", "netIncome"):
            third = next(r for r in records(facts, name) if r["end"] == "2024-09-30")
            records(facts, name).append({**third, **nine, "val": 3 * third["val"]})
        cut = without(full, "quarterly", "2024-12-31")
        result, _, codes = self.heal(cut, facts)
        at = result["quarterly"]["end"].index("2024-12-31")
        values = {name: column[at] for name, column in result["quarterly"]["values"].items()}
        self.assertEqual({name: values[name] for name in ("revenue", "netIncome", "equity", "totalAssets", "epsDiluted")},
                         {name: ROWS[3][name] for name in ("revenue", "netIncome", "equity", "totalAssets", "epsDiluted")})
        self.assertEqual(result["quarterly"]["secRestatementIssues"][at], ["quarterly-as-reported"])
        self.assertEqual(result["quarterly"]["secFilingBasis"][at]["accn"], f"{CIK}-26-000101")
        self.assertEqual((result["annual"]["values"], codes), (cut["annual"]["values"], {}))
        # Without the nine months of the same version nothing connects the 10-K to the stored quarters.
        for name in ("revenue", "netIncome"):
            records(facts, name).pop()
        self.untouched(cut, facts, "q:2024-09-30/2025-03-31", "year-recast")

    def test_a_changed_fiscal_calendar_is_settled(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        facts = company([row for row in FILED if row["end"] != "2025-06-30"], YEARS)
        records(facts, "netIncome").append({**records(facts, "netIncome")[0], "start": "2025-04-01", "end": "2025-05-31",
                                            "form": "10-KT", "fp": "FY"})
        self.untouched(cut, facts, "q:2025-03-31/2025-09-30", "calendar-change")

    # --- empty cells -------------------------------------------------------------------------
    def test_empty_cells_of_any_age_take_secs_value_for_that_period(self):
        full, facts = stored(WITH_Q4, YEARS), company(FILED, YEARS)
        for kind, end, names in (("quarterly", "2024-06-30", ("equity", "totalAssets")),
                                 ("quarterly", "2025-12-31", ("revenue",)), ("quarterly", "2025-03-31", ("netIncome",)),
                                 ("quarterly", "2025-06-30", ("epsBasic", "epsDiluted")),
                                 ("quarterly", "2025-12-31", ("epsBasic", "epsDiluted")),
                                 ("quarterly", "2025-06-30", ("epsBasic",)), ("annual", "2025-12-31", ("epsDiluted",)),
                                 ("annual", "2024-12-31", ("revenue",))):
            with self.subTest(end=end, names=names):
                result, _, codes = self.heal(blank(full, kind, end, *names), facts)
                self.same(result, full)
                self.assertEqual(codes, {})

    def test_cells_are_left_empty_when_the_period_or_the_line_is_not_the_same(self):
        full, facts = stored(WITH_Q4, YEARS), company(FILED, YEARS)
        cut = blank(full, "quarterly", "2025-06-30", "revenue")
        changed = deepcopy(cut)
        changed["quarterly"]["values"]["netIncome"][5] *= 1.05
        self.untouched(changed, facts, "q:2025-06-30:revenue", "conflict")
        reviewed = deepcopy(cut)
        reviewed["quarterly"]["secKeepAsReported"] = [None] * 5 + [True] + [None] * 5
        self.untouched(reviewed, facts, "q:2025-06-30:revenue", "reviewed-row")
        # The stored neighbours carry another revenue line than SEC's current one
        other = deepcopy(cut)
        other["quarterly"]["values"]["revenue"] = [value and value * 2 for value in other["quarterly"]["values"]["revenue"]]
        self.untouched(other, facts, "q:2025-06-30:revenue", "scope-changed")

    def test_fourth_quarter_cell_is_left_empty_when_filings_disagree_on_the_year(self):
        facts = company(FILED, YEARS)
        next(r for r in records(facts, "revenue") if r["end"] == "2024-12-31" and r["accn"].endswith("102"))["val"] *= 1.1
        cut = blank(stored(WITH_Q4, YEARS), "quarterly", "2024-12-31", "revenue")
        result, _, codes = self.heal(cut, facts)
        self.assertIsNone(result["quarterly"]["values"]["revenue"][3])
        self.assertEqual(codes["q:2024-12-31:revenue"], "year-recast")

    def test_fourth_quarter_cell_needs_its_three_quarters_on_the_years_scope(self):
        """CARG 2023: the year was recast, one stored quarter was missing, and the remainder was no quarter's sales."""
        full, target = stored(WITH_Q4, YEARS), "q:2025-12-31:revenue"
        cut = blank(full, "quarterly", "2025-12-31", "revenue")
        absent = blank(without(cut, "quarterly", "2025-09-30"), "quarterly", "2025-12-31", "revenue")
        facts = company([row for row in FILED if row["end"] != "2025-09-30"], YEARS)
        for name in ("revenue", "netIncome"):
            nine = next(r for r in records(company(FILED, YEARS), name) if r["end"] == "2025-09-30")
            records(facts, name).append({**nine, "start": "2025-01-01", "val": 3 * nine["val"]})
        self.untouched(absent, facts, target, "not-derivable")
        facts = company(FILED, YEARS)       # its 10-K shows the year before without a business the 10-K before had
        next(r for r in records(facts, "revenue") if r["end"] == "2024-12-31" and r["accn"].endswith("102"))["val"] *= .7
        self.untouched(cut, facts, target, "year-recast")
        facts = company(FILED, [YEARS[0], {**YEARS[1], "revenue": 3_010_000_000}])
        narrow = deepcopy(cut)
        narrow["annual"]["values"]["revenue"][1] = 3_010_000_000
        self.untouched(narrow, facts, target, "unproven")

    def test_one_missing_eps_needs_its_filing_and_a_possible_sign(self):
        full = stored(WITH_Q4, YEARS)
        cut = blank(full, "quarterly", "2025-06-30", "epsBasic")
        facts = company(FILED, YEARS)
        next(r for r in records(facts, "epsBasic") if r["end"] == "2025-06-30")["val"] = -1.0
        self.untouched(cut, facts, "q:2025-06-30:epsBasic", "unproven")
        facts = company(FILED, YEARS)
        next(r for r in records(facts, "epsBasic") if r["end"] == "2025-06-30")["val"] = 0.5     # below diluted
        self.untouched(cut, facts, "q:2025-06-30:epsBasic", "unproven")

    # --- the newest quarter ------------------------------------------------------------------
    def yahoo_last(self, **changes):
        doc = stored(ROWS[8:10], YEARS)
        doc["quarterly"]["src"][-1] = "yahoo"
        for name, value in changes.items():
            doc["quarterly"]["values"][name][-1] = value
        return doc

    def test_a_yahoo_row_that_is_secs_quarter_is_filled_and_followed(self):
        doc = self.yahoo_last(revenue=None, netIncome=None, equity=None, totalAssets=None)
        result, reason, _ = self.heal(doc, company(FILED[6:], YEARS))
        self.assertIsNone(reason)
        q = result["quarterly"]
        self.assertEqual((q["end"], q["src"]), ([row["end"] for row in ROWS[8:]], ["sec", "yahoo", "sec"]))
        self.assertEqual(q["values"]["revenue"], [1_000_000_000] * 3)
        self.assertEqual(q["fieldSrc"][1], dict.fromkeys(("revenue", "netIncome", "equity", "totalAssets"), "sec"))
        self.assertEqual(q["secEnd"][1], "2026-06-30")

    def test_a_yahoo_row_that_contradicts_sec_still_ends_the_walk(self):
        doc = self.yahoo_last(revenue=None, epsDiluted=1.4, epsBasic=1.4)
        result, reason, codes = self.heal(doc, company(FILED[6:], YEARS))
        self.assertEqual((result, reason, codes["q:2026-06-30:revenue"]), (doc, "anchor-not-sec", "conflict"))

    def test_an_unreconcilable_fourth_quarter_is_named_and_the_next_quarters_follow(self):
        rows, years = [quarter(f"2025-{end}") for end in QUARTER_ENDS[:3]], [year(2023), year(2024), year(2025)]
        facts = company([*rows, *ROWS[8:]], years)
        for record in records(facts, "revenue"):
            if record["end"] == "2024-12-31" and record["accn"].endswith("103"):
                record["val"] = 3_000_000_000           # the 2025 10-K is on a new scope
        doc = stored(rows, years[:2])
        result, reason, codes = self.heal(doc, facts)
        self.assertIsNone(reason)
        self.assertEqual(result["quarterly"]["end"], [row["end"] for row in (*rows, *ROWS[8:])])
        self.assertEqual(codes["q:2025-09-30/2026-03-31"], "year-recast")

    def test_the_audited_restatement_keeps_every_replaced_figure(self):
        rows, years = [quarter(f"2025-{end}") for end in QUARTER_ENDS[:3]], [year(2023), year(2024), year(2025)]
        facts = company([*rows, *ROWS[8:]], years)
        for name in ("revenue", "netIncome", "epsBasic", "epsDiluted"):
            for record in records(facts, name):
                if record["end"] == "2024-12-31" and record["accn"].endswith("103"):
                    record["val"] *= .75
        doc = stored(rows, years[:2])
        result, _, _ = self.heal(doc, facts)
        self.assertEqual(result["annual"]["values"]["revenue"][1], 3_000_000_000)
        self.assertIn(("annual", "2024-12-31", "revenue", 4_000_000_000, 3_000_000_000), [
            tuple(r.get(k) for k in ("period", "end", "field", "old", "new")) for r in result["quality"]["revisions"]])

    def test_a_missing_eps_has_to_stand_next_to_the_stored_one_in_a_filing(self):
        """BH: a later 10-Q restates the basic EPS for new share classes and leaves the diluted one on the old basis."""
        at = [row["end"] for row in WITH_Q4].index("2025-06-30")
        for restated, expected in ((False, 1.0), (True, None)):
            rows, facts = [dict(row) for row in WITH_Q4], company(FILED, YEARS)
            rows[at]["epsDiluted"] = None
            if restated:
                rows[at]["epsBasic"] = 3.3
                old, new = (next(r for r in records(facts, "epsBasic") if r["end"] == end) for end in ("2025-06-30", "2026-06-30"))
                records(facts, "epsBasic").append({**old, **{k: new[k] for k in ("accn", "filed", "fy")}, "val": 3.3})
            with patch.object(history.line_totals, "fill", return_value=[]):
                values = self.heal(stored(rows, YEARS), facts)[0]["quarterly"]["values"]
            self.assertEqual((values["epsBasic"][at], values["epsDiluted"][at]), (rows[at]["epsBasic"], expected))

    # --- the newest quarters -----------------------------------------------------------------
    def newest(self, facts, rows=WITH_Q4[:-1], **kwargs):
        result, reason, codes = self.heal(stored(rows, YEARS), facts, **kwargs)
        return result["quarterly"]["end"][-1], reason, result, codes

    def test_a_changed_fiscal_year_name_needs_a_filing_right_after_the_quarter(self):
        """UHAL, NTCT: one 10-Q names fiscal 2027, the next 2026. Next year's comparative has another name as well."""
        facts = company(FILED, YEARS)
        named = [r for concept in facts["facts"]["us-gaap"].values() for points in concept["units"].values()
                 for r in points if r["end"] == "2026-09-30"]
        for r in named:
            r["fy"] = 2025
        end, reason, result, _ = self.newest(facts)
        self.assertEqual((end, reason, result["quarterly"]["fy"][-1]), ("2026-09-30", None, 2026))
        now = datetime(2027, 12, 1, tzinfo=timezone.utc)
        for r in named:
            r.update(fy=2027, filed="2027-11-05")
        updated, reason, _ = history.heal(stored(WITH_Q4[:-1], YEARS), "TEST", CIK, facts, now)
        self.assertEqual((updated, reason), (None, "filing-unverified"))

    def cumulative(self, facts, name, end="2026-09-30"):
        """The report gives nine months only: the quarter is their difference from the half year."""
        rows = records(facts, name)
        new = next(r for r in rows if r["end"] == end)
        half = next(r for r in rows if r["end"] == "2026-06-30")
        rows.append({**half, "start": "2026-01-01", "val": 2 * half["val"]})
        new.update(start="2026-01-01", val=3 * new["val"])

    def test_a_revenue_filed_for_the_year_to_date_only_does_not_block_the_quarter(self):
        facts = company(FILED, YEARS)
        self.cumulative(facts, "revenue")
        end, reason, result, _ = self.newest(facts)
        self.assertEqual((end, reason), ("2026-09-30", None))
        self.assertEqual(result["quarterly"]["values"]["netIncome"][-1], 100_000_000)

    def test_a_net_income_filed_for_the_year_to_date_only_needs_the_same_figure_on_another_line(self):
        """HE, AESI: NetIncomeLoss for nine months, the quarter's number as ProfitLoss."""
        facts = company(FILED, YEARS)
        self.cumulative(facts, "netIncome")
        self.assertEqual(self.newest(facts)[:2], ("2026-06-30", "filing-unverified"))
        quarterly = {**records(facts, "revenue")[-3], "end": "2026-09-30", "start": "2026-07-01"}
        quarterly.update({k: r[k] for r in records(facts, "revenue") if r["end"] == "2026-09-30" for k in ("accn", "filed", "fy", "fp", "form")})
        for value, expected in ((99_000_000, "2026-06-30"), (100_000_000, "2026-09-30")):
            facts["facts"]["us-gaap"]["ProfitLoss"] = {"units": {"USD": [{**quarterly, "val": value}]}}
            self.assertEqual(self.newest(facts)[0], expected)

    def test_without_net_income_three_equal_totals_identify_the_quarter(self):
        """ACT, TRUP: SEC tags no net income for the quarter; the other figures are the same to the dollar."""
        rows = [*WITH_Q4[:-2], {**WITH_Q4[-2], "netIncome": None}]
        facts = company([*FILED[:-2], {**FILED[-2], "netIncome": None}, FILED[-1]], YEARS)
        self.assertEqual(self.newest(facts, rows)[:2], ("2026-09-30", None))
        rows[-1] = {**rows[-1], "totalAssets": None}
        self.assertEqual(self.newest(facts, rows)[:2], ("2026-06-30", "anchor-unverified"))

    def test_a_quarter_sec_lacks_stays_a_named_gap_and_the_next_one_joins(self):
        """SMTC, WOLF, IDA: SEC has no data of one quarter; the next report proves itself."""
        doc, facts = stored(WITH_Q4[:-2], YEARS), company([*FILED[:-2], FILED[-1]], YEARS)
        result, reason, codes = self.heal(doc, facts)
        self.assertIsNone(reason)
        self.assertEqual([result["quarterly"][name][-2:] for name in ("end", "fq")], [["2026-03-31", "2026-09-30"], [1, 3]])
        self.assertEqual(codes["q:2026-03-31/2026-09-30"], "filing-list-pending")
        for name in ("revenue", "netIncome"):       # a half year is not the quarter behind the gap
            next(r for r in records(facts, name) if r["end"] == "2026-09-30")["start"] = "2026-04-01"
        self.assertEqual(self.heal(doc, facts)[0], doc)

    def test_a_quarter_no_filing_proves_does_not_block_the_next_one(self):
        facts = company(FILED, YEARS)
        next(r for r in records(facts, "netIncome") if r["end"] == "2026-06-30")["accn"] = f"{CIK}-26-000099"
        end, reason, result, codes = self.newest(facts, WITH_Q4[:-2])
        self.assertEqual((end, reason), ("2026-09-30", None))
        self.assertNotIn("2026-06-30", result["quarterly"]["end"])
        self.assertEqual(codes["q:2026-03-31/2026-09-30"], "unproven")

    def test_the_file_continues_on_the_revenue_line_it_is_stored_on(self):
        """PTEN: contract revenue is tagged next to the total the file holds."""
        facts, tag = company(FILED, YEARS), "SalesRevenueNet"
        gaap = facts["facts"]["us-gaap"]
        gaap[tag] = {"units": {"USD": [{**r, "val": r["val"] * 9 // 10} for r in records(facts, "revenue")]}}
        rows = [{**row, "revenue": 900_000_000} for row in WITH_Q4[:-1]]
        end, reason, result, _ = self.newest(facts, rows)
        self.assertEqual((end, reason, result["quarterly"]["values"]["revenue"][-1]), ("2026-09-30", None, 900_000_000))
        rows[-2] = {**rows[-2], "revenue": 901_000_000}
        self.assertEqual(self.newest(facts, rows)[:2], ("2026-06-30", "anchor-conflict"))

    # --- share basis -------------------------------------------------------------------------
    def split_company(self):
        """Filed before a 2:1 split of 2026-08-01 on the old basis, the third quarter of 2026 on the new one."""
        after = quarter("2026-09-30", dilutedShares=200_000_000, epsBasic=.5, epsDiluted=.5)
        return company([*FILED[:-1], after], YEARS)

    def test_stored_rows_move_over_a_split_sec_already_carries(self):
        splits = chart("2026-08-01", 2)
        result, reason, _ = self.heal(stored(WITH_Q4[:-1], YEARS), self.split_company(), splits=splits)
        self.assertIsNone(reason)
        values = result["quarterly"]["values"]
        self.assertEqual(values["dilutedShares"], [row["dilutedShares"] and 200_000_000 for row in WITH_Q4])
        self.assertEqual((values["epsDiluted"], values["epsBasic"]), ([.5] * 11, [.5] * 11))
        self.assertEqual(result["annual"]["values"]["epsDiluted"], [2.0, 2.0])
        self.assertEqual(values["revenue"], [1_000_000_000] * 11)
        self.assertEqual(result["split"], {"adjusted": True, "events": [["2026-08-01", 2]]})
        self.assertIn("split-adjusted", result["quality"]["issues"])

    def test_rows_already_on_the_new_basis_need_no_second_adjustment(self):
        """MLI: the file is adjusted for the split, SEC's quarter before it is not restated yet."""
        moved, _, _ = self.heal(stored(WITH_Q4[:-1], YEARS), self.split_company(), splits=chart("2026-08-01", 2))
        cut = without(moved, "quarterly", "2026-09-30")
        splits = chart("2026-08-01", 2)
        result, reason, _ = self.heal(cut, self.split_company(), splits=splits)
        self.assertIsNone(reason)
        self.assertEqual(result["quarterly"]["values"]["epsDiluted"], [.5] * 11)
        splits.fetch_chart.assert_not_called()

    def test_a_file_moved_over_a_split_no_report_carries_yet_still_matches_sec(self):
        """split_follow.carry before the third quarter is filed: its gaps heal, and the next report joins without a jump."""
        full = split_follow.carry(stored(WITH_Q4[:-1], YEARS), [["2026-08-01", 2]], 2)
        cut = without(full, "quarterly", "2025-06-30")
        before = company(FILED[:-1], YEARS)
        self.same(self.heal(cut, before)[0], full)
        cut["split"].pop("carried")
        self.assertNotIn("2025-06-30", self.heal(cut, before)[0]["quarterly"]["end"])
        result, reason, _ = self.heal(full, self.split_company(), splits=chart())
        self.assertIsNone(reason)
        self.assertEqual(result["quarterly"]["values"]["epsDiluted"], [.5] * 11)

    def test_a_share_jump_without_a_matching_split_is_held(self):
        doc = stored(WITH_Q4[:-1], YEARS)
        for splits in (None, chart(), chart("2026-08-01", 5), Mock(fetch_chart=Mock(side_effect=OSError))):
            with self.subTest(splits=splits):
                result, reason, _ = self.heal(doc, self.split_company(), splits=splits)
                self.assertEqual((result["quarterly"]["values"], reason), (doc["quarterly"]["values"], "share-basis"))

    def test_shares_really_issued_are_told_apart_by_last_years_unchanged_comparative(self):
        issued = quarter("2026-09-30", dilutedShares=250_000_000, epsBasic=.4, epsDiluted=.4)
        facts = company([*FILED[:-1], issued], YEARS)
        doc = stored(WITH_Q4[:-1], YEARS)
        self.assertEqual(self.heal(doc, facts, splits=chart())[1], "share-basis")
        for name in ("dilutedShares", "epsBasic", "epsDiluted"):    # the new 10-Q repeats 2025's quarter as it was
            rows = records(facts, name)
            before = next(r for r in rows if r["end"] == "2025-09-30")
            rows.append({**before, "accn": rows[-1]["accn"], "filed": rows[-1]["filed"], "fy": 2026})
        result, reason, _ = self.heal(doc, facts, splits=chart())
        self.assertIsNone(reason)
        self.assertEqual(result["quarterly"]["values"]["dilutedShares"][-2:], [100_000_000, 250_000_000])

    def stating(self, count, ratio=2, **changes):
        """The third quarter of 2026 after a split, its 10-Q restating last year's quarter to `count` shares."""
        eps = 1 / ratio
        facts = company([*FILED[:-1], quarter("2026-09-30", dilutedShares=int(100_000_000 * ratio), epsBasic=eps, epsDiluted=eps)], YEARS)
        for day, told in (("06-30", {}), ("09-30", {"dilutedShares": count, **changes})):
            for name in ("dilutedShares", "netIncome"):
                rows = records(facts, name)
                before, new = (next(r for r in rows if r["end"] == f"{number}-{day}") for number in (2025, 2026))
                rows.append({**before, **{k: new[k] for k in ("accn", "filed", "fy", "fp")}, "val": told.get(name, before["val"])})
        return facts

    def test_the_next_reports_own_comparative_proves_a_split_without_yahoo(self):
        """ATYR 1:40, BRCC 1:10: last year's count is restated by a whole factor, its net income is not."""
        for ratio in (2, .1):
            with self.subTest(ratio=ratio):
                end, reason, result, _ = self.newest(self.stating(int(100_000_000 * ratio), ratio))
                self.assertEqual((end, reason), ("2026-09-30", None))
                values = result["quarterly"]["values"]
                self.assertEqual(values["dilutedShares"], [row["dilutedShares"] and int(100_000_000 * ratio) for row in WITH_Q4])
                self.assertEqual(values["epsDiluted"], [1 / ratio] * 11)
                self.assertEqual(result["split"]["events"], [])       # no date is made up

    def next_day(self, document, facts, events, gap):
        """Every path that may meet the file on a later day, with the split events Yahoo then knows → {path: file}."""
        payload = {"chart": {"result": [{"events": {"splits": {str(i): {
            "date": datetime.fromisoformat(f"{day}T12:00+00:00").timestamp(), "numerator": by, "denominator": 1}
            for i, (day, by) in enumerate(events)}}}]}}
        parsed = sec_parse.extract_periods(facts, sec_merge.reference_from_document(document))
        merged = sec_merge.merge_into_document(deepcopy(document), parsed, document["symbol"], NOW, lambda: payload)[0]
        for name in history.EPS:      # a full extraction has no fourth quarter of a year whose quarters are on two bases
            column = merged["quarterly"]["values"][name]
            column[:] = [own if new is None and fq == 4 else new for own, new, fq in zip(
                document["quarterly"]["values"][name], column, document["quarterly"]["fq"], strict=True)]
        return {
            "heal": self.heal(document, facts, splits=Mock(fetch_chart=Mock(return_value=payload)))[0],
            "follow": split_follow.follow(document, events) or document,
            "carry": split_follow.carry(document, events, gap) or document,
            "merge": merged,
            "yahoo": fin.update_document(deepcopy(document), {"timeseries": {"result": []}}, document["symbol"], NOW, lambda: payload)[0]
            or document}

    def test_a_split_proven_without_a_date_moves_the_file_only_once(self):
        """BYND 1:30: Yahoo's dated event for the split comes after SEC's report has proven it."""
        for ratio in (2, .1):
            facts = self.stating(int(100_000_000 * ratio), ratio)
            result = self.newest(facts)[2]
            filed = next(r["filed"] for r in records(facts, "revenue") if r["end"] == "2026-09-30")
            self.assertEqual((result["split"]["carried"], result["split"]["proven"]), (filed, [[filed, ratio]]))
            for day in ("2026-08-01", "2026-10-05"):        # before the quarter's end, or before its report
                for path, later in self.next_day(result, facts, [[day, ratio]], ratio).items():
                    with self.subTest(ratio=ratio, day=day, path=path):
                        for kind in ("annual", "quarterly"):
                            for name in fin.PER_SHARE_FIELDS:
                                self.assertEqual(later[kind]["values"][name], result[kind]["values"][name], name)
                        self.assertEqual(later["split"]["carried"], filed)

    def test_a_second_split_after_a_proven_one_is_followed_once(self):
        facts = self.stating(10_000_000, .1)
        result = self.newest(facts)[2]
        events = [["2026-08-01", .1], ["2026-12-01", .1]]
        moved = split_follow.carry(result, events, .1)
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [100] * 11)
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"][-1], 1_000_000)
        for path, later in self.next_day(moved, facts, events, 1).items():
            with self.subTest(path=path):
                self.assertEqual(later["quarterly"]["values"]["epsDiluted"], [100] * 11)
                self.assertEqual(later["annual"]["values"]["epsDiluted"], moved["annual"]["values"]["epsDiluted"])

    def test_a_factor_that_is_no_split_or_a_recast_quarter_stays_held(self):
        for facts in (self.stating(204_000_000), self.stating(200_000_000, netIncome=90_000_000)):
            self.assertEqual(self.newest(facts)[:2], ("2026-06-30", "share-basis"))
        doc = stored(WITH_Q4[:-1], YEARS)       # one stored quarter is already on the new basis
        doc["quarterly"]["values"]["dilutedShares"][5] *= 2
        doc["quarterly"]["values"]["epsDiluted"][5] /= 2
        self.assertEqual(self.heal(doc, self.stating(200_000_000))[:2], (doc, "share-basis"))

    def test_an_unchanged_comparative_in_the_same_report_shows_issued_shares(self):
        end, reason, result, _ = self.newest(self.stating(100_000_000))
        self.assertEqual((end, reason), ("2026-09-30", None))
        self.assertEqual(result["quarterly"]["values"]["dilutedShares"][-2:], [100_000_000, 200_000_000])

    def test_a_count_moved_over_a_split_may_differ_from_secs_by_rounding(self):
        """ABTC: 59,966,261.6 stored, 59,965,954 restated by SEC."""
        moved, _, _ = self.heal(stored(WITH_Q4[:-1], YEARS), self.split_company(), splits=chart("2026-08-01", 2))
        at = moved["quarterly"]["end"].index("2025-09-30")
        for off, expected in ((1.00001, .5), (1.01, None)):
            doc = deepcopy(moved)
            doc["quarterly"]["values"]["dilutedShares"][at] *= off
            doc["quarterly"]["values"]["epsBasic"][at] = None
            facts = self.split_company()
            for name in ("dilutedShares", "epsBasic", "epsDiluted"):
                before, new = (next(r for r in records(facts, name) if r["end"] == end) for end in ("2025-09-30", "2026-09-30"))
                before.update({k: new[k] for k in ("accn", "filed", "fy", "val")})
            self.assertEqual(self.heal(doc, facts)[0]["quarterly"]["values"]["epsBasic"][at], expected)

    # --- duplicates, whole files, classification ------------------------------------------------
    def test_only_a_reviewed_duplicate_quarter_is_removed(self):
        document = make_doc("PEP")
        document["annual"] = {"end": [], "fy": [], "src": [], "values": {}}
        result, _, codes = history.heal(document, "PEP", CIK, None, NOW)
        self.assertEqual((result["quarterly"]["end"], codes.get("d:2026-09-05/2026-09-30")), (["2026-09-05"], None))
        document["symbol"] = "OTHER"
        result, _, codes = history.heal(document, "OTHER", CIK, None, NOW)
        self.assertIsNone(result)
        self.assertEqual(codes["d:2026-09-05/2026-09-30"], "no-company-facts")

    def test_banks_and_untagged_lines_are_classified_not_estimated(self):
        rows = [{**row, "revenue": None} for row in WITH_Q4]
        years = [{**row, "revenue": None} for row in YEARS]
        facts = company([row for row in rows if not row["end"].endswith("12-31")], years)
        doc = stored(rows, years)
        self.untouched(doc, facts, "q:*:revenue", "no-concept")
        income = records(facts, "netIncome")
        facts["facts"]["us-gaap"]["NoninterestIncome"] = {"units": {"USD": deepcopy(income)}}
        self.untouched(doc, facts, "q:*:revenue", "components-only")

    def test_whole_file_refusals_classify_every_gap(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        other = {**company(FILED, YEARS), "cik": 43}
        self.untouched(cut, other, "q:2025-03-31/2025-09-30", "identity-mismatch")
        self.untouched({**cut, "currency": "CAD"}, other, "q:2025-03-31/2025-09-30", "unsupported-basis")

    def test_the_ledger_packs_fifteen_years_of_cells_and_gives_every_one_back(self):
        document, today = stored(WITH_Q4, YEARS), NOW.date()
        values, ends = document["quarterly"]["values"], document["quarterly"]["end"]
        values["revenue"][:3] = [None] * 3
        values["equity"] = [None] * len(ends)
        values["epsBasic"][-2] = None
        found = history.gaps(document)
        self.assertIn(f"q:{ends[0]}:revenue", found)
        self.assertNotIn(f"q:{ends[0]}:revenue", history.gaps(document, recent=True))
        codes = {target: "not-reported" for target in found}
        entry = history.gap_entry(document, codes, today)
        packed = entry["gaps"]["not-reported"]
        self.assertIn(f"q:{ends[0]}~{ends[2]}:revenue", packed)
        self.assertLess(len(packed), len(found))
        self.assertEqual({target: history.codes_of(entry, document).get(target) for target in found}, codes)
        self.assertFalse(history.due(document, entry, today))
        # The audit still counts the last 12 quarters / 10 years: a column blank there but not before has its answer
        long = {**document, "quarterly": {"end": [f"{year}-{month}-28" for year in range(2016, 2026) for month in ("03", "06", "09", "12")]}}
        long["quarterly"]["values"] = {name: [1] * 40 for name in history.WATCHED}
        long["quarterly"]["values"]["revenue"] = [1] * 25 + [None] * 15
        entry = history.gap_entry(long, dict.fromkeys(history.gaps(long), "not-reported"), today)
        self.assertIn("q:*:revenue", history.gaps(long, recent=True))
        self.assertEqual(history.codes_of(entry, long)["q:*:revenue"], "not-reported")

    def test_settled_gaps_wait_long_and_new_ones_do_not(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")
        target, today = "q:2025-03-31/2025-09-30", NOW.date()
        self.assertFalse(history.due(stored(WITH_Q4, YEARS), None, today))
        self.assertTrue(history.due(cut, None, today))
        for code, days in (("no-filed-period", 180), ("not-filed-yet", 14), ("conflict", 30), (None, 7)):
            with self.subTest(code=code):
                cut["secAbsentPeriods"] = {target: {"cik": 123, "previous": "2025-03-31", "next":"2025-09-30",
                    "from":"2025-01-01", "through":"2025-12-31", "form":"10-Q"}} if code == "no-filed-period" else {}
                entry = history.gap_entry(cut, {target: code} if code else {}, today)
                self.assertFalse(history.due(cut, entry, today + timedelta(days=days - 1)))
                self.assertTrue(history.due(cut, entry, today + timedelta(days=days)))

    def test_a_result_that_would_change_a_stored_value_is_refused(self):
        cut = without(stored(WITH_Q4, YEARS), "quarterly", "2025-06-30")

        def spoil(document, kind, row, columns):
            document["annual"]["values"]["revenue"][0] += 1
        with patch.object(history, "insert_row", spoil), self.assertRaises(ValueError):
            history.heal(cut, "TEST", CIK, company(FILED, YEARS), NOW)


if __name__ == "__main__":
    unittest.main()
