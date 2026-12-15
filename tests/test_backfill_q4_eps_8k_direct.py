"""Pinned table replay using synthetic grids. No SEC requests or production data."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import direct_sec_quarters as direct
import fill_financial_q4 as manual
import preview_direct_sec_quarters as preview


END = "2019-12-31"
TICKERS = {"fields": ["cik", "name", "ticker", "exchange"], "data": [[1503274, "Quanterix", "QTRX", "Nasdaq"]]}


def sample():
    q = {"end": ["2019-09-30", END, "2020-03-31"], "fy": [2019, 2019, 2020],
         "fq": [3, 4, 1], "src": ["sec"] * 3,
         "values": {"revenue": [1, 100000, 2], "netIncome": [1, -3000, 2], "dilutedShares": [100000, None, 100000],
                    "epsBasic": [0.11, None, 0.13], "epsDiluted": [0.1, None, 0.12]}}
    annual = {"end": [END], "fy": [2019], "src": ["sec"],
              "values": {"revenue": [450000], "netIncome": [-20000], "dilutedShares": [100000],
                         "epsBasic": [-0.2], "epsDiluted": [-0.2]}}
    return {"symbol": "QTRX", "version": 1, "market": "US", "currency": "USD", "fyEndMonth": 12,
            "foreignReporter": False, "quality": {"issues": []}, "split": {"adjusted": False, "events": []},
            "quarterly": q, "annual": annual}


def fixture(confirmation="(0.03)"):
    base = direct.REVIEWS["QTRX", END]
    bodies = {}

    def layout(template, title, eps):
        rows = [[title, "Q1", "Q2", "Q3", "Q4", "Total Year"],
                ["Total revenue", "100000", "120000", "130000", "100000", "450000"],
                ["Net loss", "(5000)", "(6000)", "(6000)", "(3000)", "(20000)"],
                ["Net loss per share, basic and diluted", "(0.05)", "(0.06)", "(0.06)", eps, "(0.20)"],
                ["Weighted shares, basic and diluted", "100000", "100000", "100000", "100000", "100000"]]
        html = "<table>" + "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows) + "</table>"
        filing = template.filing._replace(grid=direct.grid_id(direct.releases.tables_of(html)))
        bodies[filing.accession] = html
        return template._replace(filing=filing, rows=(1, 2, 3, 3, 4, 4), money=1)

    first = layout(base.original, "2019", "(0.03)")
    second = layout(base.comparator, "2019 comparative", confirmation)
    return base._replace(original=first, comparator=second), bodies


class QuarterTests(unittest.TestCase):
    def test_manual_entry_only_two_nulls_and_idempotent(self):
        pair, bodies = fixture()
        sec = Mock()
        sec.get_json.return_value = TICKERS
        sec.get_text.side_effect = list(bodies.values())
        args = manual.parse_target(f"QTRX {END} {END} {pair.original.filing.accession}")
        with TemporaryDirectory() as root, patch.dict(direct.REVIEWS, {("QTRX", END): pair}):
            path = Path(root) / "QTRX.json"
            path.write_text(json.dumps(sample()))
            with self.assertRaisesRegex(ValueError, "not available"):
                manual.fill_one(args, sec, root, today="2021-03-04")
            self.assertFalse(sec.mock_calls)
            manual.fill_one(args, sec, root, today="2021-03-06")
            data = path.read_bytes()
            doc = json.loads(data)
            q = doc["quarterly"]
            self.assertEqual(q.pop("epsFiling")[1]["confirmedBy"]["method"], "10-K")
            quality = q.pop("epsQuality")[1]
            for field in direct.EPS:
                self.assertEqual(quality[field + "Filed"], "2021-03-05")
                self.assertEqual(q["values"][field][1], -0.03)
                q["values"][field][1] = None
            self.assertEqual(doc, sample())
            sec.reset_mock()
            self.assertIn("unchanged", manual.fill_one(args, sec, root))
            self.assertEqual(path.read_bytes(), data)
            self.assertFalse(sec.mock_calls)

    def test_single_source_conflict_wrong_basis_and_preexisting_values(self):
        pair, bodies = fixture()
        for mutate in (
            lambda d: d.update(split={"adjusted": False, "events": [["2022-01-01", 2]]}),
            lambda d: d.update(secQ4EpsFacts={END: {}}),
            lambda d: d["quarterly"]["values"].update(epsBasic=[1, 0, 2]),
            lambda d: d["quarterly"]["values"].update(dilutedShares=[50000, None, 100000]),
            lambda d: d["quarterly"].update(fq=[3, 4, 2]),
            lambda d: d["annual"]["values"].update(netIncome=[-20001]),
            lambda d: d.update(foreignReporter=True),
        ):
            doc = sample()
            mutate(doc)
            before = deepcopy(doc)
            with self.assertRaises(ValueError):
                direct.candidate(doc, pair, TICKERS, bodies, "2022-01-01")
            self.assertEqual(doc, before)
        for review, html in (fixture("(0.04)"), (pair._replace(comparator=pair.original), bodies),
                             (pair, {k: v.replace("Net loss per share", "Adjusted EPS") for k, v in bodies.items()}),
                             (pair, {k: v.replace("Q4", "YTD") for k, v in bodies.items()})):
            with self.assertRaises(ValueError):
                direct.candidate(sample(), review, TICKERS, html, "2022-01-01")

    def test_rounding_interval_and_signed_ties(self):
        layout = direct.QTRX19._replace(money=1)
        for sign in (-1, 1):
            row = dict(basicShares=100000, dilutedShares=100000, epsBasic=sign * .03, epsDiluted=sign * .03)
            direct.reconcile(dict(row, netIncome=sign * 3499), layout)
            for income, scale in [(3500, 1), (3499, 1000)]:
                with self.assertRaisesRegex(ValueError, "rounding"):
                    direct.reconcile(dict(row, netIncome=sign * income), layout._replace(money=scale))

    def test_budget_offline_and_stop_at_denial(self):
        with TemporaryDirectory() as root, patch.object(preview.sec_client, "urllib_opener", return_value=(403, b"")) as fetch, \
                patch.object(preview.time, "sleep"):
            for budget in (0, 5):
                cache = preview.Cache(Path(root), budget)
                with self.assertRaises(RuntimeError):
                    cache.get_json(manual.TICKERS_EXCHANGE_URL)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_comparative_quarter_precedes_ytd_and_keeps_share_classes_separate(self):
        rows = [
            ["", "2021", "2020", "2021", "2020"],
            ["Revenue", "153616", "17265", "513045", "25018"],
            ["Net income", "79812", "3321", "280503", "1365"],
            ["Basic", "2.74", "0.15", "9.68", "0.06"],
            ["Diluted", "2.59", "0.14", "9.10", "0.06"],
            ["Basic shares", "29150", "21747", "28991", "21828"],
            ["Diluted shares", "30830", "22920", "30809", "22824"],
            ["Adjusted diluted", "3.00", "0.50", "9.23", "0.50"],
        ]
        body = "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in rows) + "</table>"
        template = direct.FLGT21Q2
        layout = template._replace(rows=(1, 2, 3, 4, 5, 6),
                                   filing=template.filing._replace(grid=direct.grid_id(direct.releases.tables_of(body))))
        reported, annual = direct.read_column(body, layout, "2020-06-30")
        self.assertEqual((reported["epsBasic"], reported["epsDiluted"], annual), (0.15, 0.14, None))
        self.assertEqual(reported["dilutedShares"], 22920000)
        with self.assertRaises(ValueError):
            direct.read_column(body.replace("Diluted", "Class A Diluted"), layout, "2020-06-30")
        with self.assertRaises(ValueError):
            direct.read_column(body, layout, "2020-12-31")

    def test_no_overlap_with_manual_reviews_or_control_filings(self):
        for (key, end), pair in direct.REVIEWS.items():
            self.assertNotIn((key, end), manual.statements.REVIEWS)
            self.assertFalse(key in manual.historical.REVIEWS and manual.historical.REVIEWS[key].end == end)
            self.assertNotIn((key, end), {(symbol, day) for symbol, day, _ in preview.CONTROLS})
            self.assertNotEqual(pair.original.filing.accession, pair.comparator.filing.accession)
            self.assertNotEqual(pair.original.filing.grid, pair.comparator.filing.grid)
            self.assertLess(end, pair.original.filing.filed)
            self.assertLess(pair.original.filing.filed, pair.comparator.filing.filed)
