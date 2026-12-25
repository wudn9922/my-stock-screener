"""Stored US EPS give way only to what SEC's own filings prove for the same period and net income."""
from copy import deepcopy
from datetime import datetime, timezone
import io
from contextlib import redirect_stdout
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import build_financials as fin
import correct_us_eps as step
import sec_eps_correction as correction
from test_us_class_eps import A, B, COVER, filing, statement

PLAIN = "EarningsPerShareDiluted"


def facts(rows, income=1e9):
    """companyfacts of annual reports: {filing day: {year: EPS, or (EPS, share count)}}."""
    gaap = {PLAIN: ("USD/shares", []), "NetIncomeLoss": ("USD", []), correction.SHARE_TAG: ("shares", [])}
    for filed, years in rows.items():
        for year, value in years.items():
            eps, shares = value if isinstance(value, tuple) else (value, None)
            for tag, number in ((PLAIN, eps), ("NetIncomeLoss", income), (correction.SHARE_TAG, shares)):
                if number is not None:
                    gaap[tag][1].append({"start": f"{year}-01-01", "end": f"{year}-12-31", "val": number, "form": "10-K",
                                         "filed": filed, "accn": "n" + filed})
    return {"facts": {"us-gaap": {tag: {"units": {unit: found}} for tag, (unit, found) in gaap.items()}}}


class CorrectionTests(unittest.TestCase):
    maxDiff = None

    def corrected(self, document, filings=None, plain=None, cover=COVER, **options):
        """→ {year: EPS} afterwards, {(year, field): (old, new, reason)}; a second run changes nothing."""
        before = deepcopy(document)
        updated, cells = correction.correct(document, filings or {}, plain, "2026-12-24", cover, **options)
        self.assertEqual(document, before)
        if updated:
            self.assertEqual(correction.correct(updated, filings or {}, plain, "2026-12-25", cover, **options), (None, []))
            self.assertEqual({(r["end"], r["field"], r["old"], r["new"], r["why"]) for r in updated["quality"]["revisions"]},
                             {(end, *rest) for _, end, *rest in cells})
        result = updated or document
        return (dict(zip(result["annual"]["fy"], result["annual"]["values"]["epsDiluted"], strict=True)),
                {(int(end[:4]), name): (old, new, why) for _, end, name, old, new, why in cells}, result)

    def test_another_class_gives_way_to_the_listed_one(self):
        """RBCAA, NRC: the line without a class was the other class's."""
        filings = {"a-1": filing("2019-02-20", {"": {2018: 5.0}, B: {2018: 5.0}, A: {2018: 1.0}})}
        found, cells, updated = self.corrected(statement({2018: 5.0}), filings)
        self.assertEqual((found, cells), ({2018: 1.0}, {(2018, "epsDiluted"): (5.0, 1.0, "other-class")}))
        receipt = updated["annual"]["epsClass"][0]["epsDiluted"]
        self.assertEqual((receipt["member"], receipt["accession"], receipt["reported"]), (A, "a-1", 1.0))
        self.assertEqual(self.corrected(statement({2018: 5.0}), filings, cover=None)[1], {})       # which class is not known
        other = {"a-1": filing("2019-02-20", {"": {2018: 5.0}, B: {2018: 5.0}, A: {2018: 1.0}}, income=2e9)}
        self.assertEqual(self.corrected(statement({2018: 5.0}), other)[1], {})                     # another version of the year

    def test_another_class_of_a_filing_from_before_a_later_split(self):
        """CVNA 2023: the line without a class had the basic 7.05 as the diluted EPS; the class's 3.60 is 0.72 today."""
        filings = {"n2019-02-20": filing("2019-02-20", {"": {2018: 7.0}, A: {2018: 3.6}, B: {2018: 7.0}})}
        for after, events, expected in (({2016: 1.0, 2020: 1.0}, self.EVENTS, {(2018, "epsDiluted"): (1.75, 0.9, "other-class")}),
                                        ({2020: 1.0}, self.EVENTS, {}), ({2016: 4.0, 2020: 1.0}, self.EVENTS, {})):
            plain = facts({"2019-02-20": {2016: 4.0, 2018: 7.0}, "2021-02-20": after})
            found, cells, updated = self.corrected(statement({2016: 1.0, 2018: 1.75, 2020: 1.0}, events=events), filings, plain)
            self.assertEqual(cells, expected, after)
            if cells:
                receipt = updated["annual"]["epsClass"][1]["epsDiluted"]
                self.assertEqual((receipt["member"], receipt["reported"]), (A, 3.6))

    def test_a_loss_filed_without_its_sign(self):
        filings = {"a-1": filing("2019-02-20", {"": {2018: 0.72}, A: {2018: -0.72}}, income=-1e9),
                   "a-2": filing("2020-02-20", {A: {2018: -0.72}}, income=-1e9)}
        self.assertEqual(self.corrected(statement({2018: 0.72}, income=-1e9), filings)[1],
                         {(2018, "epsDiluted"): (0.72, -0.72, "sign")})

    def test_a_restated_eps_but_never_a_split_nobody_shows(self):
        """V 2014: 2.20 was the EPS before a split that the file has in it already; 0.8 stands next to a year as stored."""
        plain = facts({"2019-02-20": {2017: 0.4, 2018: 0.5}})
        for new, year, expected in ((0.8, 0.4, {(2018, "epsDiluted"): (0.5, 0.8, "restated")}), (0.8, 0.6, {}), (2.0, 1.3, {}),
                                    (-0.1, 0.6, {(2018, "epsDiluted"): (0.5, -0.1, "restated")})):
            filings = {"a-2": filing("2020-02-20", {A: {2018: new, 2017: year}}, income=-1e9 if new < 0 else 1e9)}
            document = statement({2017: 0.4, 2018: 0.5}, income=-1e9 if new < 0 else 1e9)
            cells = self.corrected(document, filings, plain)[1]
            self.assertEqual({cell: found for cell, found in cells.items() if cell[0] == 2018}, expected, new)

    def test_basic_and_diluted_move_to_another_basis_together(self):
        """SNAL: only the basic line had the EPS after a reverse split."""
        filings = {"a-2": filing("2020-02-20", {A: {2018: 5.0, 2017: 0.4}}, letter="B")}
        for diluted, moved in ((0.5, {}), (4.9, {(2018, "epsBasic"): (0.5, 5.0, "restated")})):
            document = statement({2017: 0.4, 2018: diluted})
            document["annual"]["values"]["epsBasic"] = [0.4, 0.5]
            self.assertEqual(self.corrected(document, filings)[1], moved)

    def test_filings_that_disagree_change_nothing(self):
        filings = {"a-1": filing("2019-02-20", {"": {2018: 5.0}, B: {2018: 5.0}, A: {2018: 1.0}}),
                   "a-2": filing("2020-02-20", {A: {2018: 5.0}})}
        self.assertEqual(self.corrected(statement({2018: 5.0}), filings)[1], {})

    def test_classes_with_only_the_months_since_their_creation(self):
        """METC 2023: 1.77 for the year, 1.06 and 0.42 for the classes made in June."""
        filings = {"a-1": filing("2019-02-20", {"": {2018: 1.77}, A: {2018: 1.06}, B: {2018: 0.42}})}
        self.assertEqual(self.corrected(statement({2018: 1.77}), filings)[1], {})

    def test_a_year_from_a_corrected_value_nothing_of_another_class_stays(self):
        filings = {"a-1": filing("2019-02-20", {"": {2018: 5.0}, B: {2018: 5.0}, A: {2018: 1.0}})}
        plain = facts({"2018-02-20": {2015: 3.0, 2017: 4.0}})
        found, cells, updated = self.corrected(statement({2015: 3.0, 2017: 4.0, 2018: 5.0}), filings, plain)
        self.assertEqual((found, cells[2017, "epsDiluted"]), ({2015: 3.0, 2017: None, 2018: 1.0}, (4.0, None, "class-unproven")))
        self.assertTrue(fin.refuted(updated, "annual", "2017-12-31", "epsDiluted", 4.0))
        self.assertFalse(fin.refuted(updated, "annual", "2017-12-31", "epsDiluted", 4.1))
        updated["annual"]["values"]["epsDiluted"][1] = 4.0          # another step fills it again
        again, cells = correction.correct(updated, filings, plain, "2026-12-26", COVER)
        self.assertEqual((again["annual"]["values"]["epsDiluted"], cells),
                         ([3.0, None, 1.0], [("annual", "2017-12-31", "epsDiluted", 4.0, None, "refilled")]))
        self.assertEqual(len(again["quality"]["revisions"]), 2)

    EVENTS = [("2020-06-01", 4)]
    BEFORE = {2016: (4.0, 250_000_000), 2017: (6.0, 166_666_667), 2018: (8.0, 125_000_000)}

    def split(self, stored, after=None, events=EVENTS, plain=None, **options):
        shares = {2016: 250_000_000, 2017: 166_666_667, 2018: 125_000_000, 2019: 1_000_000_000, 2020: 1_000_000_000}
        document = statement(stored, events=events)
        document["annual"]["values"]["dilutedShares"] = [shares.get(year) for year in stored]
        rows = {"2019-02-20": self.BEFORE, "2021-02-20": {2018: (2.0, 500_000_000), 2019: 1.0, 2020: 1.0} if after is None else after}
        return self.corrected(document, None, facts({**rows, **(plain or {})}), cover=None, **options)

    def test_values_from_before_a_split_follow_it(self):
        """COKE, UA, PAGP: the later report shows one year, the older ones are the filed value over the ratio."""
        found, cells, updated = self.split({2016: 4.0, 2017: 6.0, 2018: 8.0, 2019: 1.0, 2020: 1.0})
        self.assertEqual(found, {2016: 1.0, 2017: 1.5, 2018: 2.0, 2019: 1.0, 2020: 1.0})
        self.assertEqual({why for _, _, why in cells.values()}, {"split-missed"})
        self.assertEqual(updated["annual"]["values"]["dilutedShares"], [1e9, 666_666_668, 5e8, 1e9, 1e9])
        self.assertEqual(self.split({2016: 1.0, 2017: 1.5, 2018: 2.0, 2019: 1.0, 2020: 1.0})[1], {})
        again = deepcopy(updated)               # a rebuild from Yahoo brings the old values back
        again["annual"]["values"]["epsDiluted"] = [4.0, 6.0, 8.0, 1.0, 1.0]
        again["annual"]["values"]["dilutedShares"] = [250_000_000, 166_666_667, 125_000_000, 1e9, 1e9]
        plain = facts({"2019-02-20": self.BEFORE, "2021-02-20": {2018: (2.0, 500_000_000), 2019: 1.0, 2020: 1.0}})
        again, _ = correction.correct(again, {}, plain, "2026-12-27")
        self.assertEqual((again["annual"]["values"], again["quality"]["revisions"]), (updated["annual"]["values"], updated["quality"]["revisions"]))

    def test_a_split_that_no_report_shows_is_no_proof(self):
        self.assertEqual(self.split({2016: 4.0, 2017: 6.0, 2018: 8.0}, after={2019: 1.0, 2020: 1.0})[1], {})

    def test_a_split_nobody_lists_is_learned_from_the_reports(self):
        after = {2017: 1.5, 2018: 2.0, 2019: 1.0, 2020: 1.0}
        self.assertEqual(self.split({2016: 4.0, 2017: 6.0, 2018: 8.0, 2019: 1.0}, after=after, events=())[0],
                         {2016: 1.0, 2017: 1.5, 2018: 2.0, 2019: 1.0})

    def test_a_class_fact_without_a_net_income_follows_by_its_note(self):
        """FWONK's last quarter of 2011 was filled as filed, before the split."""
        document = statement({2017: 6.0, 2018: 8.0, 2019: 1.0}, events=self.EVENTS)
        document["annual"]["values"]["netIncome"][0] = None
        document["annual"]["epsClass"] = [{"epsDiluted": {"accession": "n2019-02-20", "filed": "2019-02-20", "reported": 6.0}}, None, None]
        plain = facts({"2019-02-20": self.BEFORE, "2021-02-20": {2018: 2.0, 2019: 1.0}})
        self.assertEqual(self.corrected(document, None, plain, cover=None)[0], {2017: 1.5, 2018: 2.0, 2019: 1.0})

    def test_a_derived_value_among_them_follows_only_on_their_basis(self):
        BEFORE = {year: value for year, value in self.BEFORE.items() if year != 2017}
        with patch.object(self, "BEFORE", BEFORE):
            for derived, moved in ((4.4, 1.1), (1.05, 1.05), (2.3, None)):      # as before the split, as after it, neither
                found, cells, _ = self.split({2016: 4.0, 2017: derived, 2018: 4.0, 2019: 1.0}, plain={
                    "2019-02-20": {2016: 4.0, 2018: 4.0}, "2021-02-20": {2018: 1.0, 2019: 1.0}})
                self.assertEqual((found[2017], bool(cells)), (moved or derived, bool(moved)), derived)

    REVERSE = [("2020-06-01", 0.1)]
    LOSSES = {2016: -0.32, 2017: -0.46, 2018: -0.51}

    def reverse(self, stored, events=REVERSE, after=None, plain=None):
        rows = {"2019-02-20": self.LOSSES, "2021-02-20": {2018: -5.08, 2019: -5.5, 2020: -6.0} if after is None else after, **(plain or {})}
        return self.corrected(statement(stored, income=-1e9, events=events), None, facts(rows, income=-1e9), cover=None)[:2]

    def test_a_reverse_split_scales_the_rounding_up(self):
        """-0.51 became -5.08; CENN's split stands in the list twice, a week apart."""
        for events in (self.REVERSE, [*self.REVERSE, ("2020-06-08", 0.1)]):
            found = self.reverse({**self.LOSSES, 2019: -5.5, 2020: -6.0}, events)[0]
            self.assertEqual(found, {2016: -3.2, 2017: -4.6, 2018: -5.08, 2019: -5.5, 2020: -6.0})

    def test_a_merger_that_counts_the_old_shares_anew_is_no_split(self):
        """AAL 2013: one year went from 14.98 to 7.52, the next from 11.25 to 6.54."""
        after = {2017: 2.0, 2018: 4.0, 2019: 1.0, 2020: 1.0}
        self.assertEqual(self.split({2016: 4.0, 2017: 6.0, 2018: 8.0, 2019: 1.0}, after=after, events=())[1], {})

    def test_values_from_before_a_jump_nobody_explains_hold_the_file(self):
        """SMTK, ASTI: -0.4 became -13.88 between two reports, and no split of that ratio is listed."""
        jump = {"2016-02-20": {2014: -0.2, 2015: -0.3}, "2017-02-20": {2015: -10.5}}
        stored = {2015: -10.5, **self.LOSSES, 2019: -5.5}
        self.assertEqual(self.reverse(stored, plain=jump)[0][2015], -105.0)
        self.assertEqual(self.reverse({2014: -0.2, **stored}, plain=jump)[1], {})

    def test_a_share_count_that_then_falls_shows_another_split(self):
        """QXO: after the known split its values still gave 30 times the later share count."""
        after = {2018: 2.0, 2019: 20.0, 2020: 20.0}
        self.assertEqual(self.split({2016: 4.0, 2017: 6.0, 2018: 8.0, 2019: 20.0, 2020: 20.0}, after=after)[1], {})

    def test_a_value_on_the_new_basis_divided_again(self):
        """VFC, GE: the later report has 2018 after the split already, the file had it over the ratio once more."""
        stored = {2016: 1.0, 2017: 1.5, 2018: 0.5, 2019: 1.6, 2020: 1.0}
        found, cells = self.split(stored, after={2018: 2.0, 2019: 1.6, 2020: 1.0})[:2]
        self.assertEqual((found, cells), ({**stored, 2018: 2.0}, {(2018, "epsDiluted"): (0.5, 2.0, "split-twice")}))
        self.assertEqual(self.split({2016: 0.25, 2018: 0.5, 2019: 0.25})[1], {})         # not the share count of the years around it

    def test_a_spin_off_taken_for_a_split_is_undone(self):
        """DELL 2021: Yahoo's 1.973 divided the EPS and multiplied the shares of the older periods."""
        document = statement({2016: 2.0274, 2018: 4.0547, 2020: 5.0}, events=[("2020-06-01", 1.973)])
        document["annual"]["values"]["dilutedShares"] = [493_250_000, 246_625_000, None]
        plain = facts({"2019-02-20": {2016: (4.0, 250_000_000), 2018: (8.0, 125_000_000), 2019: 3.0},
                       "2020-02-20": {2018: 8.0, 2019: 3.0}, "2021-02-20": {2018: 8.0, 2019: 3.0, 2020: 5.0}})
        found, cells, updated = self.corrected(document, None, plain, cover=None)
        self.assertEqual((found, {why for _, _, why in cells.values()}), ({2016: 4.0, 2018: 8.0, 2020: 5.0}, {"no-split"}))
        self.assertEqual(updated["annual"]["values"]["dilutedShares"], [250_000_000, 125_000_000, None])

    def test_the_share_count_of_a_small_class_goes(self):
        """FOUR: 1.7 million shares next to 230 million of net income."""
        filings = {"n2019-02-20": filing("2019-02-20", {A: {2018: 3.0}, B: {2018: 3.0}}, income=2.3e8)}
        for shares, expected in ((1_700_000, None), (70_000_000, 70_000_000)):
            document = statement({2018: None}, income=2.3e8)
            document["annual"]["values"]["dilutedShares"] = [shares]
            plain = facts({"2019-02-20": {2018: (None, shares)}}, income=2.3e8)
            updated = self.corrected(document, filings, plain)[2]
            self.assertEqual(updated["annual"]["values"]["dilutedShares"], [expected])


class StepTests(unittest.TestCase):
    NOW = datetime(2026, 12, 24, tzinfo=timezone.utc)

    def test_every_stored_file_is_compared_offline(self):
        filings = {"a-1": filing("2019-02-20", {"": {2018: 5.0}, B: {2018: 5.0}, A: {2018: 1.0}})}
        store = {"companies": {"47111": filings}, "covers": {"47111": {"rows": COVER}}, "proven": {}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "HSY.json"
            path.write_text(json.dumps(statement({2018: 5.0})))
            archive = Mock()
            archive.company_facts.return_value = facts({"2019-02-20": {2018: 5.0}})
            for expected in (1, 0):
                self.assertEqual(len(step.correct_files(store, Path(folder), {"HSY": "0000047111"}, archive, self.NOW)), expected)
            self.assertEqual(json.loads(path.read_text())["annual"]["values"]["epsDiluted"], [1.0])

    def test_a_company_without_class_facts_is_checked_when_something_changed(self):
        rows = {"2019-02-20": {2017: 6.0, 2018: 8.0}, "2021-02-20": {2018: 2.0, 2019: 1.0, 2020: 1.0}}
        document = statement({2017: 6.0, 2018: 8.0, 2019: 1.0, 2020: 1.0}, symbol="ONE", events=CorrectionTests.EVENTS)
        store = {"companies": {}, "covers": {}, "proven": {}, "newest": {"1": ["2021-02-20", "a"], "2": ["2021-02-20", "b"]}}
        ciks = {"ONE": "0000000001", "TWO-A": "0000000002", "TWO-B": "0000000002", "NEW": "0000000003"}
        with tempfile.TemporaryDirectory() as folder:
            for symbol in ciks:
                (Path(folder) / f"{symbol}.json").write_text(json.dumps({**document, "symbol": symbol}))
            archive, checked = Mock(), {}
            archive.company_facts.return_value, archive.checksum.return_value = facts(rows), 1

            def run(clock=lambda: 0):
                archive.company_facts.reset_mock()
                with redirect_stdout(io.StringIO()):
                    done = step.correct_files(store, Path(folder), ciks, archive, self.NOW, checked, clock)
                return {cell[0] for cell in done}, archive.company_facts.call_count

            self.assertEqual(run(iter((0, step.BUDGET_SECONDS + 1)).__next__), (set(), 0))      # left for the next run
            self.assertEqual(run(), ({"ONE"}, 1))       # two tickers without a class: nothing tells whose EPS it is
            self.assertEqual(json.loads((Path(folder) / "ONE.json").read_text())["annual"]["values"]["epsDiluted"], [1.5, 2.0, 1.0, 1.0])
            self.assertEqual(run(), (set(), 0))
            archive.checksum.return_value = 2
            self.assertEqual(run(), (set(), 1))
            (Path(folder) / "ONE.json").write_text(json.dumps(document))
            self.assertEqual(run(), ({"ONE"}, 1))

    def test_nothing_is_done_without_the_whole_store_or_the_archive(self):
        whole = {name: {"on": "2026-12-24"} for name in step.quarters(self.NOW.date())}
        part = dict(list(whole.items())[:-1])
        for archive, done, runs in ((None, whole, False), (Mock(), part, False), (Mock(), {}, False), (Mock(), whole, True),
                                    (Mock(), dict(list(whole.items())[2:]), True)):
            with patch.object(step.sec_client, "facts_archive", return_value=archive), redirect_stdout(io.StringIO()), \
                    patch.object(step, "load_store", return_value={"done": done}), patch.object(step, "datetime") as clock, \
                    patch.object(step.sec_client, "SecClient"), patch.object(step, "correct_files", return_value=[]) as work:
                clock.now.return_value = self.NOW
                with tempfile.TemporaryDirectory() as folder:
                    step.main({"SEC_USER_AGENT": "tests tests@example.com", "US_EPS_LEDGER": folder + "/checked.json"})
                    self.assertEqual((Path(folder) / "checked.json").exists(), runs)
                self.assertEqual(work.called, runs)

    def test_the_workflow_runs_it_between_the_class_facts_and_the_growth_data(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/financials.yml").read_text()
        steps = [text.index("python -u scripts/" + name) for name in ("fill_us_class_eps.py", "correct_us_eps.py", "build_growth.py")]
        self.assertEqual(steps, sorted(steps))
        paths = json.loads((Path(__file__).resolve().parents[1] / ".github/generated-paths.json").read_text())
        self.assertIn(step.LEDGER.removeprefix("../"), paths["owners"]["financials"])


if __name__ == "__main__":
    unittest.main()
