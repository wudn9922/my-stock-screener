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
