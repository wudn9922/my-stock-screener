"""The answers of the one-time pass over the foreign announcements: applied without SEC, and only to the years they proved."""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas" / "scripts"), str(ROOT / "tests")]
from test_foreign_release_quarters import M, NOW, YEARS, annual, filings, read, stored, total  # noqa: E402
import fill_foreign_release_quarters as step  # noqa: E402
import foreign_release_receipts as receipts  # noqa: E402

PROVEN = read(filings())[0]


def rows(document, proven=PROVEN):
    return {end: [step.mark(document, date.fromisoformat(end)), proof, [list(quarter) for quarter in quarters]]
            for end, (proof, quarters) in proven.items()}


class ApplyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(patch.stopall)
        self.out, self.ledger = Path(folder.name), {"items": {}}

    def put(self, document, freq="quarterly"):
        (self.out / "SPOT.json").write_text(json.dumps(document))
        (self.out / "index.json").write_text(json.dumps({"items": {}, step.fin.FOREIGN_COVERAGE_KEY: {
            "files": {"SPOT": {"freq": freq, "state": "none"}}}}))

    def book(self, filled=None, refused=None):
        found = {"checkedOn": "2026-12-27", "eps": {}, "filled": {"SPOT": filled or {}}, "refused": {"SPOT": refused or {}}}
        patch.object(receipts, "book", lambda: found).start()

    def apply(self):
        return step.apply_receipts(self.out, self.ledger, NOW)

    def quarterly(self):
        return json.loads((self.out / "SPOT.json").read_text())["quarterly"]

    def test_proven_years_are_filled_once_and_nothing_stored_changes(self):
        document = stored([("2019-06-30", 1667 * M, None), ("2020-03-31", 1848 * M, 1 * M)])
        self.put(document)
        self.book(rows(document))
        self.assertEqual([(key, len(filled)) for key, filled in self.apply()], [("SPOT", 8)])
        found = self.quarterly()
        self.assertEqual(found["values"]["netIncome"], [quarter[1] * M for year in (2018, 2019) for quarter in YEARS[year]] + [1 * M])
        self.assertEqual(found[step.COLUMN][0]["form"], "6-K")
        self.assertIn("SPOT", json.loads((self.out / "index.json").read_text())["items"])
        before = {path.name: path.read_bytes() for path in self.out.iterdir()}
        self.assertEqual(self.apply(), [])
        self.assertEqual({path.name: path.read_bytes() for path in self.out.iterdir()}, before)

    def test_a_restated_year_is_left_to_the_announcements(self):
        self.book(rows(stored()))
        sales, profit = total(2019)
        self.put(stored(years=lambda: annual(change={2019: (sales + 5, profit)})))
        self.assertEqual({end[:4] for _, filled in self.apply() for end, _ in filled}, {"2018"})

    def test_a_quarter_stored_since_with_another_number_keeps_the_year_as_it_is(self):
        document = stored([("2019-06-30", 1700 * M, -76 * M)])
        self.put(document)
        self.book(rows(document))
        self.assertEqual({end[:4] for _, filled in self.apply() for end, _ in filled}, {"2018"})
        self.assertEqual(self.quarterly()["values"]["revenue"][-1], 1700 * M)

    def test_only_quarterly_reporters_are_filled(self):
        document = stored()
        self.book(rows(document))
        self.put(document, freq="semiannual")
        self.assertEqual(self.apply(), [])

    def test_a_year_asked_for_in_vain_is_not_asked_again_until_it_changes(self):
        document = stored()
        self.put(document)
        end = "2020-12-31"
        self.book(refused={end: ["no-proof", step.mark(document, date.fromisoformat(end))]})
        self.apply()
        self.assertEqual(self.ledger["items"]["SPOT"], {end: {"on": "2026-12-27", "why": "no-proof",
                                                              "of": step.mark(document, date.fromisoformat(end))}})
        asked = [day.isoformat() for _, years in step.queue(self.out, self.out, self.ledger, NOW.date()) for day in years]
        self.assertEqual(asked, ["2019-12-31", "2018-12-31"])
        # the step's own later answer to the same figures stays
        self.ledger["items"]["SPOT"][end]["on"] = "2027-01-04"
        self.apply()
        self.assertEqual(self.ledger["items"]["SPOT"][end]["on"], "2027-01-04")

    def test_the_answers_are_applied_even_without_access_to_sec(self):
        document = stored()
        self.put(document)
        self.book(rows(document))
        ledger = self.out / "cache" / "ledger.json"
        step.main({"ATLAS_FINANCIALS_DIR": str(self.out), "FOREIGN_RELEASE_LEDGER": str(ledger)})
        self.assertEqual(len(self.quarterly()["end"]), 8)
        self.assertTrue(ledger.exists())


class BookTests(unittest.TestCase):
    def test_every_year_has_its_four_quarters_and_is_not_refused_too(self):
        book = json.loads((ROOT / "atlas/scripts/foreign_release_receipts.json").read_text())
        for symbol, years in book["filled"].items():
            for end, (mark, proof, quarters) in years.items():
                self.assertIsInstance(mark, int)
                self.assertIn(proof, ("year", "nine-months"), (symbol, end))
                self.assertEqual(quarters[-1][0], end)
                days = [date.fromisoformat(quarter[0]) for quarter in quarters]
                self.assertEqual([84 <= (new - old).days <= 98 for old, new in zip(days, days[1:], strict=False)], [True] * 3, (symbol, end))
                for _, sales, profit, printed in quarters:
                    self.assertTrue(type(sales) is type(profit) is int and type(printed) is bool, (symbol, end))


if __name__ == "__main__":
    unittest.main()
