"""Release selection tests: independent previous originals and same-day siblings."""

from collections import Counter
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import _test_paths  # noqa: F401
import filed_cadence_release as lane
import fill_foreign_release_quarters as release
from test_filed_halfyear_cadence import fixture
from test_filed_interim_tables import YD, A, B, sample

OLD_DATE, NEW_DATE = "2025-07-20", "2026-07-22"
NOT_STATEMENTS = "0000000777-26-000011"


def page(acc, items):
    return (
        "<table>"
        + "".join(
            f'<tr><td>2</td><td>{desc}</td><td><a href="/Archives/edgar/data/777/{acc.replace("-", "")}/{name}">{name}</a></td>'
            f"<td>EX-99.1</td><td>{size}</td></tr>"
            for name, desc, size in items
        )
        + "</table>"
    )


class Transport:
    def __init__(self, bodies, history, limit):
        self.bodies, self.history, self.limit, self.count = bodies, history, limit, 0

    def get_text(self, url):
        if self.count >= self.limit:
            raise release.releases.OutOfBudget(url)
        self.count += 1
        self.history.append(url)
        return self.bodies.get(url)


class TestDocumentDiscovery(TestCase):
    def test_statements_first_without_mistaking_size_or_name_for_proof(self):
        raw = page(
            A,
            [
                ("giant.htm", "Annual general meeting", 5000000),
                ("unk.htm", "Cover", 3000000),
                ("buy.htm", "Repurchase", 2000000),
                ("right.htm", "Interim financial statements", 24000),
            ],
        )
        self.assertTrue(
            release.filing_documents(raw, interim_statement=True)[0][0].endswith(
                "/right.htm"
            )
        )
        self.assertEqual(len(release.filing_documents(raw, interim_statement=True)), 4)
        self.assertEqual(
            len(release.filing_documents(raw)), 3
        )  # old quarterly lane unchanged

    def test_same_day_competitors_and_original_in_separate_slices(self):
        doc, _ = fixture()
        doc["annual"]["values"]["revenue"][0] = 100_000_000
        raw = [
            (NEW_DATE, NOT_STATEMENTS, 9000000),
            (NEW_DATE, B, 3600000),
            (OLD_DATE, A, 3000000),
        ]
        bodies = {}
        for acc, year in [(A, 2025), (B, 2026), (NOT_STATEMENTS, None)]:
            base = (
                f"https://www.sec.gov/Archives/edgar/data/777/{acc.replace('-', '')}/"
            )
            items = [("ag.htm", "Annual meeting", 3000000)]
            if year:
                items.append(("interim.htm", "Interim results", 300000))
                bodies[base + "interim.htm"] = sample(
                    year,
                    (21, 3, 2, "0.5", 100) if year == 2025 else (30, 6, 4, "0.8", 100),
                )
            bodies[base + acc + "-index.htm"] = page(acc, items)
            bodies[base + "ag.htm"] = (
                "<h1>AGM Notice</h1>Financial statements will be published in September"
            )
        history, state = [], {}
        with patch.object(lane, "packet", return_value={}):
            while not state.get("complete"):
                change, state = lane.review_issuer(
                    Transport(bodies, history, 2),
                    777,
                    raw,
                    doc,
                    {YD: A},
                    date(2027, 1, 2),
                    state,
                )
                if not state["complete"]:
                    self.assertIsNone(change)
                self.assertLessEqual(len(history), len(bodies))
            self.assertEqual(
                change["halfYear"]["values"]["revenue"], [21_000_000, 30_000_000]
            )
            self.assertEqual(len(state["done"]), 3)
            self.assertEqual(set(Counter(history).values()), {1})
            again, _ = lane.review_issuer(
                Transport(bodies, history, 2),
                777,
                raw,
                change,
                {YD: A},
                date(2027, 1, 2),
                state,
            )
            self.assertIsNone(again)

    def test_preexisting_quarter_balances_survive_table_cadence_and_a_repeat(self):
        import filed_interim_evidence as evidence
        from test_filed_interim_tables import receipts

        d, _ = fixture([(YD, {"cash": 97000000, "totalDebt": 18000000})])
        d["annual"]["values"]["revenue"][0] = 100000000
        q = d["quarterly"]
        facts = receipts(d)
        first, _ = evidence.project(d, facts, {YD: A}, "2027-01-02")
        self.assertEqual(first["quarterly"], q)
        self.assertTrue(lane.preserves_values(d, first))
        self.assertFalse(lane.preserves_values(d, {**first, "quarterly": {}}))
        self.assertIsNone(evidence.project(first, facts, {YD: A}, "2027-01-02")[0])

    def test_no_untrusted_accession_paths(self):
        doc, _ = fixture()
        url = f"https://www.sec.gov/Archives/edgar/data/777/{A.replace('-', '')}/{A}-index.htm"
        wrong = page(B, [("elsewhere.htm", "Interim results", 230000)])
        seen = []
        result, state = lane.review_issuer(
            Transport({url: wrong}, seen, 4),
            777,
            [(OLD_DATE, A, 230000)],
            doc,
            {YD: A},
            date(2027, 1, 2),
            {},
        )
        self.assertIsNone(result)
        self.assertEqual(seen, [url])
        self.assertTrue(state["complete"])
