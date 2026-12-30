"""Parent profit is not the profit available to ordinary shareholders. No company-specific sign/scale rule."""
import unittest

import _test_paths  # noqa: F401
import foreign_attribution as allocation


class AttributionTest(unittest.TestCase):
    def test_common_is_not_necessarily_parent(self):
        fields = {"ProfitLoss": 1961, "NetIncomeLossAttributableToNoncontrollingInterest": 162,
                  "NetIncomeLossAvailableToCommonStockholdersBasic": 1714}
        self.assertIsNone(allocation.income(fields, 1961, "us-gaap")[0])
        fields["NetIncomeLoss"] = 1799
        self.assertEqual(allocation.income(fields, 1961, "us-gaap")[0], (1799, "NetIncomeLoss"))

    def test_reported_amount_allowed_only_with_exact_allocation(self):
        fields = {"ProfitLoss": 23142, "NetIncomeLossAttributableToNoncontrollingInterest": 3511,
                  "NetIncomeLossAvailableToCommonStockholdersBasic": 19631}
        self.assertEqual(allocation.income(fields, 23142, "us-gaap")[0][0], 19631)
        fields.pop("NetIncomeLossAttributableToNoncontrollingInterest")
        self.assertIsNone(allocation.income(fields, 23142, "us-gaap")[0])

    def test_negative_tag_and_thousandfold_disagreement_are_not_evidence(self):
        for target in (-100, .1, 100000):
            with self.subTest(target=target):
                self.assertIsNone(allocation.income({"ProfitLoss": 100,
                    "ProfitLossAttributableToOwnersOfParent": target}, 100, "ifrs-full")[0])

    def test_total_only_when_both_disclosed(self):
        self.assertIsNone(allocation.revenue({"Revenue": 6115}, 5565, "ifrs-full")[0])
        self.assertEqual(allocation.revenue({"RevenueFromSaleOfGoods": 5565, "Revenue": 6115},
                                            5565, "ifrs-full")[0], (6115, "Revenue"))


class FilingBoundaryTest(unittest.TestCase):
    start, end = "2025-01-01", "2025-12-31"

    def inputs(self):
        from test_foreign_filing_basis import doc, facts
        return facts(12345), doc(self.end, {"netIncome": 100, "epsDiluted": 2.50})

    def put(self, payload, tag, val, **options):
        from test_foreign_filing_basis import put
        start = options.pop("start", self.start)
        put(payload, tag, val, start, self.end, **options)

    @staticmethod
    def apply(d, p, **kw):
        import foreign_filing_basis as guard
        import sec_ifrs as sec
        return guard.apply(d, p, sec.US_GAAP_FOREIGN_BASIS, 12345, "2026-12-27", **kw)

    def test_same_accession_currency_exact_duration_and_consolidation_are_mandatory(self):
        from copy import deepcopy
        for bad in ({"a": "other"}, {"unit": "CAD"}, {"start": "2025-02-01"},
                    {"segment": "A"}, {"dimensions": ["a"]}, {"scenario": "x"}, {"form": "6-K"}):
            p, d = self.inputs()
            with self.subTest(bad=bad):
                self.put(p, "ProfitLoss", 100)
                self.put(p, "NetIncomeLoss", 95, **bad)
                before = deepcopy(d)
                self.assertFalse(self.apply(d, p))
                self.assertEqual(before, d)
        p, d = self.inputs()
        self.put(p, "ProfitLoss", 100)
        self.put(p, "NetIncomeLoss", 95)
        p["cik"] = 12346
        self.assertEqual(self.apply(d, p), [])

    def test_newer_restated_allocation_and_ambiguous_same_filing_not_cherrypicked(self):
        p, d = self.inputs()
        for a, total, parent, filed in [("1", 100, 95, "2026-01-15"), ("2", 101, 96, "2026-04-15")]:
            self.put(p, "ProfitLoss", total, a=a, filed=filed)
            self.put(p, "NetIncomeLoss", parent, a=a, filed=filed)
        self.assertFalse(self.apply(d, p))
        p, d = self.inputs()
        self.put(p, "ProfitLoss", 100)
        self.put(p, "NetIncomeLoss", 95)
        self.put(p, "NetIncomeLoss", 90)  # identical context with conflicting explicit parent values
        self.assertFalse(self.apply(d, p))

    def test_later_partial_comparative_can_veto_an_earlier_full_pair(self):
        for tag, amount, expected in (("NetIncomeLoss", 90, 100), ("ProfitLoss", 101, 100),
                                      ("NetIncomeLoss", 95, 95), ("ProfitLoss", 100, 95)):
            p, d = self.inputs()
            with self.subTest(tag=tag, amount=amount):
                for n, v in [("ProfitLoss", 100), ("NetIncomeLoss", 95)]:
                    self.put(p, n, v, a="1", filed="2026-01-15")
                self.put(p, tag, amount, a="2", filed="2026-04-15")
                self.apply(d, p)
                self.assertEqual(d["annual"]["values"]["netIncome"], [expected])

    def test_ambiguous_parent_is_not_cleared_by_a_common_eps_numerator(self):
        p, d = self.inputs()
        for tag, v in (("ProfitLoss", 100), ("NetIncomeLoss", 95), ("NetIncomeLoss", 91),
                       ("NetIncomeLossAvailableToCommonStockholdersBasic", 95),
                       ("NetIncomeLossAttributableToNoncontrollingInterest", 5)):
            self.put(p, tag, v)
        self.assertFalse(self.apply(d, p))
        self.assertEqual(d["annual"]["values"]["netIncome"], [100])

    def test_same_filing_source_audit_and_second_pass_immutable(self):
        from copy import deepcopy

        import build_financials as financials
        import foreign_filing_basis
        p, d = self.inputs()
        self.put(p, "ProfitLoss", 100)
        self.put(p, "NetIncomeLoss", 95)
        self.put(p, "NetIncomeLossAttributableToNoncontrollingInterest", 5)
        change, = self.apply(d, p)
        self.assertEqual((change["accn"], change["old"], change["new"], change["period"], change["currency"]),
                         ("1", 100, 95, "annual", "USD"))
        self.assertIn(change["kind"], financials.PROVEN_KINDS)
        self.assertEqual(d["annual"]["values"]["epsDiluted"], [2.5])
        before = deepcopy(d)
        self.assertEqual(self.apply(d, p), [])
        self.assertEqual(before, d)
        d["annual"]["values"]["netIncome"][0] = 100
        foreign_filing_basis.retain(d)
        self.assertEqual(before, d)
        d["annual"]["values"]["netIncome"][0] = 93
        foreign_filing_basis.retain(d)
        self.assertEqual(d["annual"]["values"]["netIncome"], [93])

    def test_new_sec_seed_does_not_publish_a_refuted_positive_tag(self):
        p, d = self.inputs()
        self.put(p, "ProfitLoss", -100)
        self.put(p, "NetIncomeLossAttributableToNoncontrollingInterest", 5)
        self.put(p, "NetIncomeLoss", 100)
        self.apply(d, p, fresh_seed=True)
        self.assertIsNone(d["annual"]["values"]["netIncome"][0])
        self.assertEqual(d["quality"]["attributionPending"][0]["accessions"], ["1"])

    def test_no_minority_or_equal_never_rewrites_the_old_number(self):
        p, d = self.inputs()
        for n, v in [("ProfitLoss", 100), ("NetIncomeLoss", 100), ("NetIncomeLossAttributableToNoncontrollingInterest", 0),
                     ("NetIncomeLossAvailableToCommonStockholdersBasic", 90)]:
            self.put(p, n, v)
        self.assertFalse(self.apply(d, p, fresh_seed=True))
        self.assertEqual(d["annual"]["values"]["netIncome"], [100])
        self.assertNotIn("attributionPending", d["quality"])

    def test_reviewed_azn_original_quarter_and_not_ytd_or_currency(self):
        import foreign_filing_basis
        import sec_ifrs
        from test_foreign_filing_basis import doc, facts
        end = "2016-03-31"
        p = facts(901832)
        for unit, old, expected in (("USD", 5_565_000_000, 6_115_000_000),
                                    ("EUR", 5_565_000_000, 5_565_000_000), ("USD", 5_565, 5_565)):
            d = doc(end, {"revenue": old, "epsDiluted": 1.25}, frequency="quarterly", currency=unit)
            changes = foreign_filing_basis.apply(d, p, sec_ifrs.IFRS_BASIS, 901832, "2026-12-27")
            self.assertEqual(d["quarterly"]["values"]["revenue"], [expected])
            self.assertEqual(d["quarterly"]["values"]["epsDiluted"], [1.25])
            if changes:
                self.assertEqual(changes[0]["accn"], "0001191638-16-002009")
                self.assertIn("/Archives/edgar/data/901832/", changes[0]["source"])
                self.assertEqual(changes[0]["sourceEnd"], end)

    def test_full_seed_and_daily_check_share_allocation(self):
        import refresh_financials_foreign as job
        import sec_ifrs
        from test_refresh_financials_foreign import NOW, company
        p = company()
        ns = p["facts"]["ifrs-full"]
        points = ns["ProfitLossAttributableToOwnersOfParent"]["units"]["USD"]
        last = next(x for x in points if x["end"] == self.end and x["form"] == "20-F")
        held = last["val"] + 1000
        ns["ProfitLoss"] = {"units": {"USD": [{**last, "val": held}]}}
        ns["ProfitLossAttributableToNoncontrollingInterests"] = {"units": {"USD": [{**last, "val": 1000}]}}
        seeded, why = sec_ifrs.build_document(p, "FPI", NOW)
        self.assertIsNone(why)
        idx = seeded["annual"]["end"].index(self.end)
        self.assertEqual(seeded["annual"]["values"]["netIncome"][idx], last["val"])
        seeded["annual"]["values"]["netIncome"][idx] = held  # historical fallback on next normal rotation
        restored, revisions = job.apply_basis(seeded, p, p["cik"], NOW.date())
        self.assertEqual(restored["annual"]["values"]["netIncome"][idx], last["val"])
        self.assertEqual(len([x for x in revisions if x["kind"] == allocation.KIND]), 1)
        self.assertIsNone(job.apply_basis(restored, p, p["cik"], NOW.date()))

    def test_new_known_product_only_series_waits_for_same_period_total(self):
        import foreign_filing_basis
        import sec_ifrs
        from test_foreign_filing_basis import doc, facts, put
        end, start = "2026-03-31", "2026-01-01"
        p = facts(901832)
        put(p, "RevenueFromContractsWithCustomers", 5000, start, end, ns="ifrs-full", form="6-K")
        d = doc(end, {"revenue": 5000}, frequency="quarterly")
        foreign_filing_basis.apply(d, p, sec_ifrs.IFRS_BASIS, 901832, end, fresh_seed=True)
        self.assertEqual(d["quarterly"]["values"]["revenue"], [None])
        self.assertEqual(d["quality"]["attributionPending"][0]["field"], "revenue")
        d = doc(end, {"revenue": 5000}, frequency="quarterly")
        put(p, "RevenueFromSaleOfGoods", 5000, start, end, ns="ifrs-full", form="6-K")
        put(p, "Revenue", 5100, start, end, ns="ifrs-full", form="6-K")
        foreign_filing_basis.apply(d, p, sec_ifrs.IFRS_BASIS, 901832, end, fresh_seed=True)
        self.assertEqual(d["quarterly"]["values"]["revenue"], [5100])

    def test_signed_primary_overrides_tag_error_only_for_exact_audited_period(self):
        import foreign_filing_basis as guard
        import sec_ifrs
        from test_foreign_filing_basis import doc, facts
        p = facts(1161125)
        d = doc("2021-12-31", {"netIncome": 1_056_317_000_000}, currency="CLP")
        change, = guard.apply(d, p, sec_ifrs.IFRS_BASIS, 1161125, "2026-12-27")
        self.assertEqual((change["old"], change["new"]), (1_056_317_000_000, 1_056_316_000_000))
        d = doc("2021-12-31", {"netIncome": 1_056_316_000_000}, currency="CLP")
        self.assertEqual(guard.apply(d, p, sec_ifrs.IFRS_BASIS, 1161125, "2026-12-27"), [])

    def test_whole_and_ordinary_are_distinct_in_reviewed_primary_receipts(self):
        import foreign_filing_basis as guard
        import sec_ifrs
        from test_foreign_filing_basis import doc, facts
        for cik, currency, old, expected in ((1666175, "CAD", 1_961_000_000, 1_799_000_000),
                (1736541, "CNY", -14_942_601_000, -14_960_821_000),
                (913353, "USD", 224_553_000, 103_100_000)):
            with self.subTest(cik=cik):
                d = doc("2025-12-31", {"netIncome": old}, currency=currency)
                change, = guard.apply(d, facts(cik), sec_ifrs.US_GAAP_FOREIGN_BASIS, cik, "2026-12-27")
                self.assertEqual(change["new"], expected)
                self.assertIn("SEC".lower(), change["source"].lower())

    def test_pending_seed_does_not_resurrect_on_ordinary_vendor_merge(self):
        from copy import deepcopy

        import foreign_filing_basis
        p, d = self.inputs()
        self.put(p, "ProfitLoss", 100)
        self.put(p, "NetIncomeLossAvailableToCommonStockholdersBasic", 85)
        self.put(p, "NetIncomeLossAttributableToNoncontrollingInterest", 5)
        self.apply(d, p, fresh_seed=True)
        self.assertEqual(d["annual"]["values"]["netIncome"], [None])
        later = deepcopy(d)
        later["quality"].pop("attributionPending")
        later["annual"]["values"]["netIncome"][0] = 100
        foreign_filing_basis.retain(later, d)
        self.assertEqual(later["annual"]["values"]["netIncome"], [None])
        self.assertEqual(later["quality"]["attributionPending"], d["quality"]["attributionPending"])
        later["annual"]["values"]["netIncome"][0] = 95
        later["quality"].pop("attributionPending")
        foreign_filing_basis.retain(later, d)
        self.assertEqual(later["annual"]["values"]["netIncome"], [95])
        self.assertNotIn("attributionPending", later["quality"])

    def test_newer_comparative_that_omits_parent_must_reconfirm_total_and_minority(self):
        for new_minority, expected in ((5, 95), (7, 100), (None, 100)):
            with self.subTest(new_minority=new_minority):
                p, d = self.inputs()
                self.put(p, "ProfitLoss", 100, a="A", filed="2026-01-01")
                self.put(p, "NetIncomeLoss", 95, a="A", filed="2026-01-01")
                self.put(p, "ProfitLoss", 100, a="B", filed="2026-06-01")
                # An incomplete ordinary-share-only numerator never suffices.
                self.put(p, "NetIncomeLossAvailableToCommonStockholdersBasic", 90, a="B", filed="2026-06-01")
                if new_minority is not None:
                    self.put(p, "NetIncomeLossAttributableToNoncontrollingInterest", new_minority, a="B", filed="2026-06-01")
                changes = self.apply(d, p)
                self.assertEqual(d["annual"]["values"]["netIncome"], [expected])
                if changes:
                    self.assertEqual(changes[0]["accn"], "A")

class ArchivedAttributionTest(unittest.TestCase):
    def test_off_roster_not_relisted_local_only_and_same_clock_budget(self):
        import json
        from copy import deepcopy
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock

        import build_financials as fin
        import refresh_financials_foreign as job
        from test_refresh_financials_foreign import CIK, NOW, company, stored

        facts = company()
        document = stored(facts)
        ns = facts["facts"]["ifrs-full"]
        owners = ns["ProfitLossAttributableToOwnersOfParent"]["units"]["USD"]
        orig = next(x for x in owners if x["end"] == "2025-12-31" and x["form"] == "20-F")
        group = orig["val"] + 12345
        ns["ProfitLoss"] = {"units": {"USD": [{**orig, "val": group}]}}
        ns["ProfitLossAttributableToNoncontrollingInterests"] = {"units": {"USD": [{**orig, "val": 12345}]}}
        i = document["annual"]["end"].index(orig["end"])
        document["annual"]["values"]["netIncome"][i] = group
        doc_b = deepcopy(document)
        # A reused ticker can match the one suspicious value, but none of its independent equity/earnings anchors.
        for name, values in doc_b["annual"]["values"].items():
            if name != "netIncome":
                doc_b["annual"]["values"][name] = [None] * len(values)
        with TemporaryDirectory() as directory:
            out = Path(directory)
            keys = {"AA": document, "BB": doc_b, "CURRENT": document}
            index = {"items": {k: {**fin.index_item(d), "lastListed": "2019-01-01"} for k, d in keys.items()}}
            for key, d in keys.items():
                (out / (key + ".json")).write_text(json.dumps({**d, "symbol": key}))
            original_index, b_bytes = deepcopy(index), (out / "BB.json").read_bytes()
            archive = Mock()
            archive.company_facts.return_value = facts
            calls = {k: CIK for k in keys}
            state = {}
            def run(clock):
                return job.audit_off_roster(index, ["CURRENT"], out, calls, archive, NOW, clock, 5, state)
            # Checkpoint at the exact time budget after writing AA; no fetching BB through an HTTP client.
            first = run(iter([0, 10]).__next__)
            self.assertEqual(first, {"examined": 1, "issuers": 1, "cells": 1})
            self.assertEqual(state, {"after": "AA"})
            repaired = json.loads((out / "AA.json").read_text())
            self.assertEqual(repaired["annual"]["values"]["netIncome"][i], orig["val"])
            self.assertEqual(repaired["quality"]["revisions"][-1]["accn"], orig["accn"])
            self.assertEqual(repaired["annual"]["values"]["epsDiluted"], document["annual"]["values"]["epsDiluted"])
            self.assertEqual(run(lambda: 0), {"examined": 1, "issuers": 0, "cells": 0})
            self.assertEqual(state, {"doneOn": NOW.date().isoformat()})
            written = (out / "AA.json").read_bytes()
            self.assertIsNone(run(lambda: 0))
            self.assertEqual((out / "AA.json").read_bytes(), written)
            self.assertEqual((out / "BB.json").read_bytes(), b_bytes)
            self.assertEqual(index, original_index)
            self.assertEqual(archive.company_facts.call_count, 2)

    def test_off_roster_archive_read_error_does_not_advance_cursor(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock

        import refresh_financials_foreign as job
        from test_refresh_financials_foreign import CIK, NOW, stored
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "AA.json").write_text(json.dumps({**stored(), "symbol": "AA"}))
            original, state = (path / "AA.json").read_bytes(), {}
            archive = Mock()
            archive.company_facts.side_effect = OSError("disk unavailable")
            stat = job.audit_off_roster({"items": {"AA": {"market": "US"}}}, [], path, {"AA": CIK},
                                        archive, NOW, lambda: 0, 5, state)
            self.assertEqual(stat["cells"], 0)
            self.assertEqual(state, {})
            self.assertEqual((path / "AA.json").read_bytes(), original)
