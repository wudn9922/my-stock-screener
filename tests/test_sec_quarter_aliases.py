from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401
import build_financials as fin
from repair_sec_quarter_aliases import candidates, cleaned, main
from sec_quarter_aliases import CURATED, alias_evidence


def make_doc(symbol):
    (_, reported, pseudo), (fy, fq, revenue, income, eps, _) = next(
        (key, fields) for key, fields in CURATED.items() if key[0] == symbol
    )
    quarterly = {"end": [reported, pseudo], "fy": [fy, fy], "fq": [fq, fq],
                 "src": ["sec", "yahoo"],
                 "values": {"revenue": [revenue, revenue], "netIncome": [income, income],
                            "epsDiluted": [eps, 12.8 if symbol == "DPZ" else eps]},
                 "epsFiling": [{"end": reported, "form": "10-Q",
                                "accession": "0001286681-26-000040" if symbol == "DPZ" else "0000077476-26-000048",
                                "start": "2026-06-15" if symbol == "DPZ" else "2026-06-14"}, None]}
    return {"version": 1, "symbol": symbol, "market": "US", "currency": "USD",
            "annual": {}, "quarterly": quarterly, "quality": {"quarters": 2},
            "q4EpsSources": {"2025-12-28": {"archived": True}}}


class QuarterAliasTests(unittest.TestCase):
    def test_near_week_or_curated_filing_never_folds_other_quarter_or_ytd_receipt(self):
        document = make_doc("DPZ")
        actual, pseudo = fin.read_sections(document)["quarterly"]
        self.assertTrue(alias_evidence("DPZ", actual, pseudo, (2026, 3), (2026, 3)))
        self.assertIsNone(alias_evidence("OTHER", actual, pseudo, (2026, 3), (2026, 3)))
        pseudo["end"] = "2026-08-31"  # 6 days before the actual SEC close.
        self.assertEqual(alias_evidence("OTHER", actual, pseudo, (2026, 3), (2026, 3)), "same-quarter-flow")
        self.assertIsNone(alias_evidence("OTHER", actual, pseudo, (2026, 3), (2026, 2)))
        pseudo["values"]["netIncome"] += 1
        self.assertIsNone(alias_evidence("OTHER", actual, pseudo, (2026, 3)))
        pseudo["values"]["netIncome"] -= 1
        actual["extra"]["epsFiling"]["start"] = "2026-01-01"
        self.assertIsNone(alias_evidence("OTHER", actual, pseudo, (2026, 3)))

    def test_yahoo_refresh_cannot_reintroduce_reviewed_alias_or_ytd_eps(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        for symbol in ("DPZ", "PEP"):
            original = make_doc(symbol)
            placements = candidates(original)
            before = cleaned(original, placements)
            quarter = original["quarterly"]
            values = {k: v[-1] for k, v in quarter["values"].items()}
            payload = {"currency": "USD", "detected": "USD", "skipped": 0, "capexSign": False,
                       "annual": {}, "quarterly": {quarter["end"][-1]: values}}
            with patch.object(fin, "parse_timeseries", return_value=payload):
                after, _ = fin.update_document(before, {}, symbol, now)
            self.assertEqual(after["quarterly"]["end"], before["quarterly"]["end"])
            self.assertEqual(after["quarterly"]["values"]["epsDiluted"], before["quarterly"]["values"]["epsDiluted"])
            self.assertEqual(after["quarterly"]["epsFiling"], before["quarterly"]["epsFiling"])

    def test_default_read_only_stage_is_reversible_and_idempotent(self):
        symbol = "DPZ"
        original = make_doc(symbol)
        prior = deepcopy(original)
        rows = candidates(original)
        self.assertEqual([row["approved"] for row in rows], [True])
        result = cleaned(original, rows)
        self.assertEqual(result["annual"], original["annual"])
        self.assertEqual(result["q4EpsSources"], original["q4EpsSources"])
        self.assertEqual(result["quarterly"]["epsFiling"][0], original["quarterly"]["epsFiling"][0])
        self.assertEqual(result["quarterly"]["values"]["epsDiluted"], [4.6])
        self.assertEqual(candidates(result), [])
        fake = lambda _, **kwargs: "/pinned-repo\n" if kwargs.get("text") else json.dumps(prior).encode()
        with TemporaryDirectory() as tmp, patch("repair_sec_quarter_aliases.subprocess.check_output", side_effect=fake):
            staged = Path(tmp) / "out"
            main(["--commit", "a"*40, symbol])
            self.assertFalse(staged.exists())
            args = ["--commit", "a"*40, symbol, "--apply", str(staged)]
            main(args)
            first = (staged / "DPZ.json").read_bytes()
            main(args)
            self.assertEqual((staged / "DPZ.json").read_bytes(), first)
            self.assertEqual(json.loads(first), result)
            self.assertEqual(original, prior)  # Original bytes in the pinned tree are the reversal.
        original["quarterly"]["values"]["inventory"] = [None, 100]
        self.assertFalse(candidates(original)[0]["approved"])
        original["quarterly"]["values"].pop("inventory")
        original["quarterly"]["epsFiling"][-1] = {"original": "preserve"}
        self.assertFalse(candidates(original)[0]["approved"])
