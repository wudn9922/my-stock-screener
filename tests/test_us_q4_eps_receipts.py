"""The answers of the one-time pass over the fourth quarters: applied without SEC, and only to the figures they were compared with."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas/scripts"), str(ROOT / "tests")]
from test_fill_us_q4_eps import Case, Site, UI, UI_YEAR, document, step  # noqa: E402
import fill_us_q4_eps  # noqa: E402
import us_q4_eps_receipts as receipts  # noqa: E402

END = "2014-06-30"
FOUND = {"epsDiluted": .55, "epsBasic": .56, "dilutedShares": 90000000.0, "accession": "0000000100-14-000001",
         "url": "https://www.sec.gov/Archives/edgar/data/100/000000010014000001/ex991.htm", "filingDate": "2014-08-07",
         "proof": "year", "receipt": {"proof": "year", "reported": {"epsDiluted": .55}}}


def mark_of(doc):
    return step.compared_with(doc, next(step.cells(doc)))


class ReceiptTests(Case):
    def book(self, filled=None, refused=None):
        found = {"checkedOn": "2026-12-27", "filled": filled or {}, "refused": refused or {}}
        patch.object(receipts, "book", lambda: found).start()

    def test_an_answer_is_filled_without_asking_sec_and_only_once(self):
        doc = document()
        self.put(doc)
        self.book({"UI": {END: {"of": mark_of(doc), "found": FOUND}}})
        site = Site("")
        done, *_, left, stopped = self.run_step(site)
        self.assertEqual((done, left, stopped, site.asked), ([("UI", END, ["epsDiluted", "epsBasic"])], 0, None, []))
        self.assertEqual(self.eps(), (.55, .56))
        stored = self.stored()
        self.assertEqual((stored["q4EpsSources"][END]["accession"], stored["quarterly"]["epsQuality"][3]["epsDiluted"]),
                         (FOUND["accession"], "A"))
        for name, column in doc["quarterly"]["values"].items():
            self.assertEqual(stored["quarterly"]["values"][name][:3], column[:3], name)
        before = (self.out / "UI.json").read_text()
        self.assertEqual(self.run_step(site)[0], [])
        self.assertEqual((site.asked, (self.out / "UI.json").read_text()), ([], before))

    def test_a_derived_value_is_replaced_and_noted(self):
        doc = document(quarters=[*UI[:3], (END, 49418000, .55, .57)])
        doc["quarterly"]["derived"] = [0, 0, 0, 1]
        doc["quarterly"]["epsQuality"] = [None] * 3 + [{"epsDiluted": "Y", "epsBasic": "Y"}]
        self.put(doc)
        self.assertEqual(next(step.cells(doc))["old"], {"epsDiluted": .55, "epsBasic": .57})
        self.book({"UI": {END: {"of": mark_of(doc), "found": {**FOUND, "epsDiluted": .54}}}})
        self.run_step(Site(""))
        self.assertEqual(self.eps(), (.54, .56))
        notes = [(note["field"], note["accn"]) for note in self.stored()["quality"]["revisions"]]
        self.assertEqual(notes, [("epsDiluted", FOUND["accession"]), ("epsBasic", FOUND["accession"])])

    def test_other_stored_figures_a_split_or_a_refuted_value_leave_it_to_sec(self):
        rows = {"UI": {END: {"of": mark_of(document()), "found": FOUND}}}
        restated = document(year=(END, 170000000, 1.9, 1.95))
        split = document(events=[("2020-06-01", 2.0)])
        for doc in (restated, split):
            self.book(rows)
            self.put(doc)
            self.ledger["items"] = {}
            self.run_step(Site("<p>no table</p>"))
            self.assertEqual((self.eps(), self.why()), ((None, None), {END: "no-quarter-table"}))
        self.book(rows)
        self.put(document())
        self.ledger["items"] = {}
        with patch.object(fill_us_q4_eps.fin, "refuted", return_value=True):
            self.assertEqual(self.run_step(Site("<p>no table</p>"))[0], [])

    def test_a_quarter_asked_for_in_vain_is_not_asked_again_until_its_figures_change(self):
        doc = document()
        self.put(doc)
        self.book(refused={"UI": {END: ["no-quarter-table", mark_of(doc)]}})
        site = Site("")
        self.assertEqual((self.run_step(site)[0], site.asked, self.why()), ([], [], {END: "no-quarter-table"}))
        self.assertEqual(self.ledger["items"]["UI"][END]["on"], "2026-12-27")
        # the lane's own later answer to the same figures stays
        self.ledger["items"]["UI"][END]["on"] = "2027-01-04"
        self.run_step(site)
        self.assertEqual(self.ledger["items"]["UI"][END]["on"], "2027-01-04")
        self.put(document(year=(END, UI_YEAR[1] + 1000000, *UI_YEAR[2:])))
        self.run_step(site)
        self.assertTrue(site.asked)


class BookTests(Case):
    def test_every_row_can_be_traced_and_none_is_both(self):
        book = json.loads((ROOT / "atlas/scripts/us_q4_eps_receipts.json").read_text())
        for symbol, rows in book["filled"].items():
            for end, row in rows.items():
                found = row["found"]
                self.assertTrue(found["url"].startswith("https://www.sec.gov/Archives/edgar/data/"), (symbol, end))
                self.assertTrue(found["accession"].replace("-", "") in found["url"] and end < found["filingDate"] <= book["checkedOn"], (symbol, end))
                self.assertIsNotNone(found["epsDiluted"], (symbol, end))
                self.assertIn(found["proof"], ("year", "quarters"))
                self.assertNotIn(end, book["refused"].get(symbol, {}))
        self.assertLessEqual({why for rows in book["refused"].values() for why, _ in rows.values()}, {
            *step.CODES.values(), "too-coarse", "year-differs", "basis-unproven", "other-eps-differs", "basic-not-stated",
            "refuted", "table-refused"} - {step.UNREADABLE})
