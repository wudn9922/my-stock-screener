"""Prove the bounded filing input uses two actual statement columns, never inferred EPS."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import fill_financial_q4 as manual
import review_historical_sec_rows as statements


def test_data(annual=False):
    key, end, start, previous, successor, net, shares, eps = (
        ("FLGT", "2019-12-31", "2019-01-01", "2018-12-31", "2020-12-31", -411000, 18709000, -0.02)
        if annual else
        ("LFST", "2025-09-30", "2025-07-01", "2025-06-30", "2025-12-31", 1077000, 388895000, 0)
    )
    fiscal = int(end[:4])
    base = statements.REVIEWS[key, end]
    anchors = [12_000_000, net, shares]
    block = {"end": [previous, end, successor], "fy": [fiscal - 1 if annual else fiscal, fiscal,
                                                     fiscal + 1 if annual else fiscal],
             "src": ["sec"] * 3,
             "values": {name: [1, value, 2] for name, value in
                        zip(("revenue", "netIncome", "dilutedShares", "epsBasic", "epsDiluted"),
                            [*anchors, None, None], strict=True)}}
    if not annual:
        block["fq"] = [2, 3, 4]
    doc = {"version": 1, "symbol": key, "market": "US", "currency": "USD",
           "foreignReporter": False, "quality": {"issues": []}, "split": {"adjusted": False, "events": []},
           "annual": {"end": [], "values": {}}, "quarterly": {"end": [], "values": {}},
           base.kind: block}
    if annual:
        doc["q4EpsSources"] = {end: {"grade": "A", "method": "8-K EX-99.1", "filingDate": "2020-01-26"}}

    def fixture(statement, comparative):
        position = int(comparative)
        width = 2 if annual else 4
        years = [str(fiscal + int(comparative)), str(fiscal - 1 + int(comparative))]
        labels = ["Revenue", "Net Income", "Basic", "Diluted", "Weighted Basic", "Weighted Diluted"]
        rows = [["Year Ended December 31," if annual else "Three Months Ended September 30,"],
                ["", *years * (width // 2)]]
        for label, amount in zip(labels, [anchors[0] / 1000, net / 1000, eps, eps, shares / 1000, shares / 1000],
                                 strict=True):
            vals = [2] * width
            vals[position] = amount
            rows.append([label, *vals])
        html = "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
                                   for row in rows) + "</table>"
        filing = statement.filing._replace(grid=statements.grid_id(statements.releases.tables_of(html)))
        return statements.Statement(filing, 1, position, (2, 3, 4, 5, 6, 7)), html

    original, h1 = fixture(base.original, False)
    comparator, h2 = fixture(base.comparator, True)
    review = base._replace(original=original, comparator=comparator, start=start)
    proofs = {original.filing.accession: h1, comparator.filing.accession: h2}
    tickers = {"fields": ["cik", "name", "ticker", "exchange"], "data": [[base.cik, key, key, "NASDAQ"]]}
    return key, doc, review, proofs, tickers, eps


class ReviewedStatementTests(unittest.TestCase):
    def test_manual_explicit_reported_zero_and_annual_preserve_other_period_and_early_gate(self):
        for annual in (False, True):
            key, doc, review, proofs, tickers, eps = test_data(annual)
            end = review.end
            target = manual.parse_target(f"{key} {end} {end} {review.original.filing.accession}")
            sec = Mock()
            sec.get_json.return_value = tickers
            sec.get_text.side_effect = [proofs[f.filing.accession] for f in (review.original, review.comparator)]
            with self.subTest(annual=annual), TemporaryDirectory() as root, patch.dict(statements.REVIEWS, {(key, end): review}):
                path = Path(root) / (key + ".json")
                path.write_text(json.dumps(doc), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "not available"):
                    manual.fill_one(target, sec, root, today=review.original.filing.filed)
                self.assertEqual(sec.mock_calls, [])
                self.assertIn("filled 2 historical EPS cells", manual.fill_one(target, sec, root, today="2026-12-15"))
                saved = json.loads(path.read_text())
                saved_block = saved[review.kind]
                for field in ("epsBasic", "epsDiluted"):
                    self.assertEqual(saved_block["values"][field], [1, eps, 2])
                    self.assertEqual(saved_block["epsQuality"][1][field + "Filed"], review.comparator.filing.filed)
                self.assertEqual(saved.get("q4EpsSources"), doc.get("q4EpsSources"))
                self.assertEqual(saved_block["epsFiling"][1]["reportedEnd"], end)
                self.assertEqual(sec.get_text.call_count, 2)
                sec.reset_mock()
                before = path.read_bytes()
                self.assertIn("unchanged", manual.fill_one(target, sec, root, today="2026-12-15"))
                self.assertEqual(sec.mock_calls, [])
                self.assertEqual(path.read_bytes(), before)

    def test_competing_basis_existing_values_and_changed_filing_fail_closed(self):
        key, doc, review, proofs, tickers, _ = test_data(False)
        today = "2026-12-15"
        for field in ("revenue", "netIncome", "dilutedShares", "epsBasic", "epsDiluted"):
            bad = deepcopy(doc)
            bad[review.kind]["values"][field][1] = (
                0 if field.startswith("eps") else bad[review.kind]["values"][field][1] + 1)
            frozen = deepcopy(bad)
            with self.subTest(field=field), self.assertRaises(ValueError):
                statements.candidate(bad, key, review, tickers, proofs, today)
            self.assertEqual(bad, frozen)
        for change in [
            {"foreignReporter": True}, {"split": {"adjusted": False, "events": [["2026-05-05", 2]]}},
            {"quality": {"issues": ["split-check-pending"]}},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                statements.candidate({**doc, **change}, key, review, tickers, proofs, today)
        with self.assertRaisesRegex(ValueError, "reviewed total EPS statement"):
            bad = {**proofs, review.comparator.filing.accession: "<table></table>"}
            statements.candidate(doc, key, review, tickers, bad, today)
        with self.assertRaisesRegex(ValueError, "issuer"):
            wrong = {**tickers, "data": [[777, key, key, "NASDAQ"]]}
            statements.candidate(doc, key, review, wrong, proofs, today)
