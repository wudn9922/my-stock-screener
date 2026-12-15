"""Offline US Q4 dry run. Reduced GAAP layouts, no SEC or Yahoo requests."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import fill_financial_q4 as manual
import review_historical_q4 as q4

# Sales, attributable net income, directly reported basic & diluted EPS.
# Both earnings releases for each reviewed year show exactly these numbers.
ROWS = {
    "AMD": ((5599, 21, 0.01, 0.01), (23601, 1320, 0.85, 0.84)),
    "ENPH": ((724652, 153753, 1.13, 1.06), (2330853, 397362, 2.94, 2.77)),
    "AA": ((3486, 202, 0.77, 0.76), (11895, 60, 0.26, 0.26)),
}
TICKERS = {"fields": ["cik", "name", "ticker", "exchange"],
           "data": [[2488, "AMD", "AMD", "Nasdaq"], [1463101, "Enphase", "ENPH", "Nasdaq"],
                    [1675149, "Alcoa", "AA", "NYSE"]]}
TODAY = "2026-12-13"


def history(key):
    review = q4.REVIEWS[key]
    year = int(review.end[:4])
    prev = "2022-09-24" if key == "AMD" else f"{year}-09-30"
    scale = review.unit
    (sales, net, *_), annual = ROWS[key]
    values = {k: [v * scale if i < 2 else v] for i, (k, v) in enumerate(zip(q4.FIELDS, annual, strict=True))}
    return {
        "version": 1, "symbol": key, "market": "US", "currency": "USD", "foreignReporter": False,
        "split": {"adjusted": False, "events": []}, "fyEndMonth": 12, "quality": {"issues": []},
        "quarterly": {"end": [prev, review.end, f"{year+1}-03-31"], "fy": [year, year, year+1],
                      "fq": [3, 4, 1], "src": ["sec"] * 3,
                      "values": {"revenue": [1, sales * scale, 3], "netIncome": [1, net * scale, 3],
                                 "epsBasic": [1, None, 3], "epsDiluted": [1, None, 3]}},
        "annual": {"end": [review.end], "fy": [year], "src": ["sec"], "values": values},
        "q4EpsEstimates": {review.end: {"grade": "C", "epsDiluted": 1.0733}},
        "q4EpsSources": {"2016-12-31": {"keep": True}},
    }


def table(rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                               for row in rows) + "</table>"


def exhibit(key, compare):
    end = "December 31," + q4.REVIEWS[key].end[:4]
    q, a = ROWS[key]
    if key == "AA":
        net = "Net income" if compare else "Net income (loss)"
        parts = []
        for title, values, n in [("Quarter Ended", q, 3), ("Year Ended", a, 2)]:
            def row(label, value, n=n):
                return [label, *([10] * (n-1) + [value] if compare else [value] + [10] * (n-1))]
            parts.append(table([[], [title], row("", end), row("Sales", values[0]),
                                row(net.upper() + " ATTRIBUTABLE TO ALCOA CORPORATION", values[1]),
                                ["EARNINGS PER SHARE ATTRIBUTABLE TO ALCOA CORPORATION COMMON SHAREHOLDERS(1):"],
                                ["Basic:"], row(net, values[2]), row("Average number of common shares", 100),
                                ["Diluted:"], row(net, values[3])]))
        return "".join(parts)

    def line(name, x, y):
        if compare:
            return [name, 3, 4, x, 5, y]
        return [name, x, *([8] if key == "AMD" else [8, 9]), y, 7]

    return table([[], ["Three Months Ended", "Year Ended"], line("", end, end),
                  line("Net revenue" if key == "AMD" else "Net revenues", q[0], a[0]),
                  line("Net income", q[1], a[1]), ["Earnings per share" if key == "AMD" else "Net income per share:"],
                  line("Basic", q[2], a[2]), line("Diluted", q[3], a[3])])


def fixture(key):
    r = q4.REVIEWS[key]
    return {r.original.accession: exhibit(key, False), r.comparator.accession: exhibit(key, True)}


def reduced(key, files):
    # Only the tests bind the reviewed layouts to shortened exhibits.
    review = q4.REVIEWS[key]
    def bind(f):
        return f._replace(grid=q4.grid_id(q4.releases.tables_of(files[f.accession])))
    return review._replace(original=bind(review.original), comparator=bind(review.comparator))


class HistoricalTests(unittest.TestCase):
    def test_explicit_input_uses_dual_receipt_then_replays_without_network(self):
        key = "AMD"
        proofs = fixture(key)
        r = reduced(key, proofs)
        doc = history(key)
        sec = Mock()
        sec.get_json.return_value = TICKERS
        sec.get_text.side_effect = {f.receipt(r.cik)["url"]: proofs[f.accession]
                                    for f in (r.original, r.comparator)}.__getitem__
        target = manual.parse_target(f"{key} {r.end} {r.end} {r.original.accession}")
        with patch.dict(q4.REVIEWS, {key: r}), TemporaryDirectory() as root:
            path = Path(root) / f"{key}.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not available"):
                manual.fill_one(target, sec, root, today=r.original.filed)
            self.assertEqual(sec.mock_calls, [])
            self.assertEqual(json.loads(path.read_text()), doc)
            # An unknown accession cannot opt into the reviewed SEC branch.
            wrong = (*target[:3], r.comparator.accession)
            with self.assertRaisesRegex(ValueError, "limited to Yahoo"):
                manual.fill_one(wrong, sec, root, today=TODAY)
            self.assertEqual(sec.mock_calls, [])
            self.assertIn("filled 2 historical EPS cells", manual.fill_one(target, sec, root, today=TODAY))
            self.assertEqual(sec.get_text.call_count, 2)
            result = json.loads(path.read_text())
            expected = q4.candidate(doc, TICKERS, proofs, TODAY)
            expected["q4EpsSources"][r.end]["dateOnlyPublicationGuard"] = True
            self.assertEqual(result, expected)
            sec.reset_mock()
            self.assertIn("already populated", manual.fill_one(target, sec, root, today=TODAY))
            self.assertEqual(sec.mock_calls, [])
            self.assertEqual(json.loads(path.read_text()), result)

    def test_missing_or_mutated_sec_confirmation_never_writes(self):
        key = "AA"
        proofs = fixture(key)
        r = reduced(key, proofs)
        doc = history(key)
        target = manual.parse_target(f"{key} {r.end} {r.end} {r.original.accession}")
        with patch.dict(q4.REVIEWS, {key: r}), TemporaryDirectory() as root:
            path = Path(root) / f"{key}.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            for bad in (None, proofs[r.comparator.accession].replace("0.77", "0.79")):
                sec = Mock()
                sec.get_json.return_value = TICKERS
                sec.get_text.side_effect = [proofs[r.original.accession], bad]
                before = path.read_bytes()
                with self.assertRaises(ValueError):
                    manual.fill_one(target, sec, root, today=TODAY)
                self.assertEqual(path.read_bytes(), before)

    def test_two_disclosures_required_no_lookahead_or_changes_to_estimates(self):
        for key in ROWS:
            new = history(key)
            proofs = fixture(key)
            r = reduced(key, proofs)
            with self.subTest(key=key), patch.dict(q4.REVIEWS, {key: r}):
                with self.assertRaisesRegex(ValueError, "filing not available"):
                    q4.candidate(new, TICKERS, proofs, r.original.filed)
                out = q4.candidate(new, TICKERS, proofs, r.comparator.filed)
                self.assertIsNone(q4.candidate(out, TICKERS, proofs, TODAY))
                self.assertEqual(history(key), new)
                self.assertEqual(new["q4EpsEstimates"], out["q4EpsEstimates"])
                self.assertEqual(new["annual"], out["annual"])
                self.assertEqual(new["q4EpsSources"]["2016-12-31"], out["q4EpsSources"]["2016-12-31"])
                receipt = out["q4EpsSources"][r.end]
                self.assertEqual(receipt["symbol"], key)
                self.assertEqual(receipt["accession"], r.original.accession)
                self.assertEqual(receipt["confirmedBy"]["accession"], r.comparator.accession)
                self.assertEqual(receipt["start"], r.start)
                q = out["quarterly"]
                for f, value in zip(q4.FIELDS[2:], ROWS[key][0][2:], strict=True):
                    self.assertEqual(q["values"][f], [1, value, 3])
                    self.assertEqual(q["epsQuality"][1][f], "A")
                    self.assertEqual(q["epsQuality"][1][f + "Filed"], r.comparator.filed)
                self.assertEqual(q["epsQuality"][1]["epsDilutedEnd"], r.end)

    def test_ambiguous_missing_revised_or_wrong_scope(self):
        key = "AMD"
        doc = history(key)
        r = q4.REVIEWS[key]
        proofs = fixture(key)
        with self.assertRaisesRegex(ValueError, "unreviewed table"):
            q4.candidate(doc, TICKERS, proofs, TODAY)
        with self.assertRaises(KeyError):
            q4.candidate(doc, TICKERS, {}, TODAY)
        text = proofs[r.comparator.accession]
        for wrong in (text + text, text.replace("0.01", "0.02"), text.replace("December", "November"),
                      text.replace("Earnings per share", "Continuing earnings per share"),
                      text.replace("Diluted", "Adjusted diluted"), text.replace("0.01", "—")):
            bad = {**proofs, r.comparator.accession: wrong}
            with patch.dict(q4.REVIEWS, {key: reduced(key, bad)}), self.assertRaises(ValueError):
                q4.candidate(doc, TICKERS, bad, TODAY)

    def test_nonapproved_class_recast_and_mismatched_net_are_not_targets(self):
        # HPQ and GDDY recast; BKR and CPNG disagree on net; DELL components only.
        for key, end in [("HPQ", "2022-10-31"), ("GDDY", "2023-12-31"), ("BKR", "2023-12-31"),
                         ("CPNG", "2021-12-31"), ("DELL", "2022-01-28"), ("VRSK", "2026-09-30")]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "not reviewed"):
                q4.candidate({"symbol": key, "quarterly": {"end": [end]}}, TICKERS, {}, TODAY)

    def test_preserve_basis_prior_receipts_and_partial_eps(self):
        doc = history("ENPH")
        proofs = fixture("ENPH")
        r = reduced("ENPH", proofs)
        with patch.dict(q4.REVIEWS, {"ENPH": r}):
            for field in q4.FIELDS[2:]:
                changed = deepcopy(doc)
                changed["quarterly"]["values"][field][1] = 0
                self.assertIsNone(q4.candidate(changed, TICKERS, proofs, TODAY))
            for mutate in [
                lambda d: d["quarterly"]["values"]["revenue"].__setitem__(1, 1),
                lambda d: d["quarterly"]["values"]["netIncome"].__setitem__(1, 1),
                lambda d: d["annual"]["values"]["epsBasic"].__setitem__(0, 1),
                lambda d: d["quarterly"]["end"].__setitem__(0, "2022-09-29"),
                lambda d: d["quarterly"]["fy"].__setitem__(1, 2021),
                lambda d: d["quarterly"]["src"].__setitem__(1, "yahoo"),
                lambda d: d.update(currency="EUR"),
                lambda d: d.update(adrRatio=2),
                lambda d: d["split"]["events"].append(["2024-01-01", 2]),
                lambda d: d["quarterly"].update(secRestatementIssues=[None, ["blocked"], None]),
                lambda d: d["q4EpsSources"].update({r.end: {}}),
            ]:
                changed = deepcopy(doc)
                mutate(changed)
                with self.assertRaises(ValueError):
                    q4.candidate(changed, TICKERS, proofs, TODAY)
            with self.assertRaises(ValueError):
                q4.candidate(doc, {**TICKERS, "data": TICKERS["data"] * 2}, proofs, TODAY)

    def test_default_preview_and_explicit_new_folder_only(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tickers.json").write_text(json.dumps(TICKERS))
            reviews = {}
            for key in ROWS:
                (root / f"{key}.json").write_text(json.dumps(history(key)))
                files = fixture(key)
                reviews[key] = reduced(key, files)
                for accession, data in files.items():
                    (root / f"{accession}.htm").write_text(data)
            argv = ["preview", "--financials", str(root), "--tickers", str(root / "tickers.json"),
                    "--exhibits", str(root)]
            with patch.dict(q4.REVIEWS, reviews), patch("sys.argv", argv), patch("builtins.print") as summary, \
                    patch.object(q4, "date", wraps=q4.date) as clock:
                clock.today.return_value = q4.date.fromisoformat(TODAY)
                before = {p: p.read_bytes() for p in root.iterdir()}
                q4.main()
                self.assertEqual(summary.call_count, 3)
                self.assertEqual(before, {p: p.read_bytes() for p in root.iterdir()})
                with TemporaryDirectory() as other:
                    target = Path(other) / "candidate"
                    with patch("sys.argv", [*argv, "--apply-to", str(target)]):
                        q4.main()
                        self.assertEqual({p.stem for p in target.iterdir()}, set(ROWS))
                        self.assertEqual(before, {p: p.read_bytes() for p in root.iterdir()})
                        with self.assertRaises(FileExistsError):
                            q4.main()
