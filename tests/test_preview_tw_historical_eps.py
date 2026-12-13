"""Read-only Taiwan historical EPS proof gate. Only synthetic files; no HTTP."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401
import preview_tw_historical_eps as tw

NOW = datetime(2026, 12, 13, 11, 40, tzinfo=timezone.utc)


class HistoricalEPS(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.symbol = "3716.TW"
        self.registry = [{"公司代號": "3716", "公司名稱": "中化控股股份有限公司", "營利事業統一編號": "00227087",
                          "上市日期": "20240902", "成立日期": "20240902"}]
        self.doc = dict(version=1, symbol=self.symbol, market="TW", currency="TWD", foreignReporter=False,
                        fyEndMonth=12, quality={"issues": []}, split={"adjusted": False, "events": []},
                        capitalReductions={"events": []}, twSplits={"events": []}, stockDividends={"events": []},
                        annual={"end": ["2024-12-31"], "values": {"epsBasic": [2.49]}},
                        quarterly=dict(end=["2024-09-30", "2024-12-31"], fy=[2024, 2024], fq=[3, 4],
                                       src=["finmind", "finmind"], fieldSrc=[{"interestExpense": "finmind"}, {}],
                                       values=dict(totalAssets=[12525171000, 12000000000], epsBasic=[None, 0.74],
                                                   epsDiluted=[None, 0.68], revenue=[None, 5], netIncome=[None, -1])))
        self.cache = dict(version=1, dataset=tw.fm.DATASET, source=tw.fm.SOURCE, fields=tw.fm.FIELDS, units=tw.fm.UNITS,
                          fetch={"3716": ["2026-11-17", "2024Q3", 2]}, seasons=["2024Q2", "2024Q3"],
                          data={"3716": [None, [6659323000, 0.49, 259600000]]})
        target = tw.REVIEWS[self.symbol]

        def fake(report, year):
            contents = f"{year},3716,Q3 2024,TWD,Consolidated,9750,0.49".encode()
            (self.path / f"3716-{year}Q3.pdf").write_bytes(contents)
            return replace(report, digest=hashlib.sha256(contents).hexdigest())
        test_pair = replace(target, current=fake(target.current, 2024), comparative=fake(target.comparative, 2025))
        # Only the binary pins are changed for synthetic PDFs. The same byte checks still run.
        guard = patch.dict(tw.REVIEWS, {self.symbol: test_pair})
        guard.start()
        self.addCleanup(guard.stop)

    def run_case(self, doc=None, now=NOW):
        return tw.preview(self.symbol, self.doc if doc is None else doc, self.registry,
                          tw.inspect_cache(self.cache), self.path, now)

    def test_only_basic_eps_has_a_new_value_no_lookahead_or_mutation(self):
        before = deepcopy(self.doc)
        after, receipt = self.run_case()
        self.assertEqual(before, self.doc)
        self.assertEqual(after["sourceCorrections"], [receipt])
        self.assertEqual([r["boardApproved"] for r in receipt["reports"]], ["2024-11-08", "2025-11-11"])
        self.assertEqual([r["column"] for r in receipt["reports"]], [1, 2])
        self.assertEqual((receipt["concept"], receipt["start"], receipt["end"]), ("9750", "2024-07-01", "2024-09-30"))
        before["quarterly"]["values"]["epsBasic"][0] = 0.49
        before["quarterly"]["fieldSrc"][0]["epsBasic"] = "finmind"
        before["quarterly"]["epsQuality"] = [{"epsBasicFiled": "2026-12-14"}, None]
        self.assertEqual(after, {**before, "sourceCorrections": [receipt]})
        self.assertEqual(self.run_case(after), (after, None))
        self.assertFalse(tw.fm.can_be_single_quarter(3, {3: 0.49}))

    def test_previous_quarter_restored_or_conflicting_cache_requires_reassessment(self):
        self.cache["data"]["3716"][0] = [500, 0.31, 30]
        with self.assertRaisesRegex(ValueError, "quarter coverage changed"):
            self.run_case()
        self.cache["seasons"] = ["2024Q3", "2024Q3"]
        with self.assertRaisesRegex(ValueError, "season axis"):
            self.run_case()

    def test_holds_foreign_owner_predecessor_or_duplicate_registry(self):
        for field, value in [("營利事業統一編號", "227087"), ("公司名稱", "中國化學製藥股份有限公司"),
                             ("成立日期", "20000101"), ("上市日期", "20240903")]:
            with self.subTest(field=field), patch.dict(self.registry[0], {field: value}), self.assertRaises(ValueError):
                self.run_case()
        self.registry *= 2
        with self.assertRaisesRegex(ValueError, "issuer identity"):
            self.run_case()

    def test_unreviewed_and_altered_documents(self):
        self.assertEqual(set(tw.REVIEWS), {"3715.TW", "3716.TW"})
        for key, value in [("currency", "USD"), ("symbol", "3712.TW"), ("fyEndMonth", 3),
                           ("twSplits", {"events": [["2025-01-01", 2]]}),
                           ("sourceCorrections", [dict(period="quarterly", field="epsBasic", end="2024-09-30")])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_case({**self.doc, key: value})
        for key, value in [("end", ["2024-09-29", "2024-12-31"]), ("fq", [2, 4]), ("fq", [3, 3]),
                           ("fy", [2023, 2024]), ("fieldSrc", [{"epsBasic": "mops"}, {}])]:
            with self.subTest(key=key), patch.dict(self.doc["quarterly"], {key: value}), self.assertRaises(ValueError):
                self.run_case()
        with self.assertRaisesRegex(ValueError, "not yet observed"):
            self.run_case(now=NOW - timedelta(days=1))

    def test_never_override_even_zero_or_negative(self):
        for eps in (0.0, -0.1, 1.75):
            self.doc["quarterly"]["values"]["epsBasic"][0] = eps
            with self.assertRaisesRegex(ValueError, "existing EPS differs"):
                self.run_case()
            self.assertEqual(self.doc["quarterly"]["values"]["epsBasic"][0], eps)

    def test_no_ytd_rounding_or_field_substitution(self):
        for value in [1.75, 0.491, None]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "not corroborated"):
                self.cache["data"]["3716"][1][1] = value
                self.run_case()
        self.cache["fields"] = ["rev", "epsDiluted", "ni"]
        with self.assertRaisesRegex(ValueError, "fields"):
            self.run_case()

    def test_rejects_changed_scope_even_when_number_matches(self):
        for year in (2024, 2025):
            pdf = self.path / f"3716-{year}Q3.pdf"
            original = pdf.read_bytes()
            for different in [b"2024-09-02 stub", b"9M", b"TTM", b"EPS", b"9850", b"predecessor restatement"]:
                with self.subTest(year=year, target=different), self.assertRaisesRegex(ValueError, "unreviewed issuer PDF"):
                    pdf.write_bytes(original.replace(b"9750", different))
                    self.run_case()
            pdf.write_bytes(original)
        record = tw.REVIEWS[self.symbol]
        restated = replace(record, comparative=replace(record.comparative, eps="0.48"))
        with patch.dict(tw.REVIEWS, {self.symbol: restated}), self.assertRaisesRegex(ValueError, "not corroborated"):
            self.run_case()
