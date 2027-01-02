"""Filed common-share checks, denominator, source class and loss labels via the actual annual reviewer."""
import unittest
from copy import deepcopy

import _test_paths  # noqa: F401
from foreign_annual_eps_gaps import gap_fill
from foreign_filed_eps import TAGS
from test_foreign_annual_eps_gaps import ACC, DAY, sample

from scripts.foreign_eps_covers import printed_units


class VerifiedComponents(unittest.TestCase):
    def test_combined_preserves_basic_and_checks_diluted_shares(self):
        d,f = sample()
        b = f["facts"]["us-gaap"]
        b["EarningsPerShareBasicAndDiluted"] = b.pop("EarningsPerShareDiluted")
        for existing in (None,10):
            d["annual"]["values"]["epsBasic"][1] = existing
            u,_ = gap_fill(d,f,777,{},DAY,TAGS)
            self.assertEqual(u["annual"]["values"]["epsBasic"][1],10)
            self.assertEqual(u["annual"]["values"]["epsDiluted"][1],10)
            check = u["annual"]["filedEps"][1]["epsDiluted"]
            self.assertEqual((check["check"],check["sourceTag"]),(2,"EarningsPerShareBasicAndDiluted"))
            self.assertEqual(len(u["quality"]["revisions"]),2 if existing is None else 1)
            self.assertIsNone(gap_fill(u,f,777,{},DAY,TAGS)[0])
        d["annual"]["values"]["epsBasic"][1] = 200
        self.assertIsNone(gap_fill(d,f,777,{},DAY,TAGS)[0])
        d["annual"]["values"]["epsBasic"][1] = None
        b["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"][1]["val"] *= 2
        self.assertIn("outside-tolerance",gap_fill(d,f,777,{},DAY,TAGS)[1]["2024-12-31"])

    def test_vendor_anchor_does_not_attest_ratio_and_period_end_shares_never_qualify(self):
        d,f = sample()
        d["annual"]["fieldSrc"] = [{"epsDiluted":"yahoo"},None,{"epsDiluted":"sec"}]
        self.assertIsNone(gap_fill(d,f,777,{},DAY,TAGS)[0])
        del d["annual"]["fieldSrc"]
        blk = f["facts"]["us-gaap"]
        blk["CommonStockSharesOutstanding"] = blk.pop("WeightedAverageNumberOfDilutedSharesOutstanding")
        self.assertIsNone(gap_fill(d,f,777,{},DAY,TAGS)[0])

    def test_derived_receipt_can_never_self_verify_or_hide_later_filed_value(self):
        d,f = sample(basis="Yahoo",factor=1,raw=(1,2,3),stored=(1,None,3))
        b = f["facts"]["us-gaap"]
        raw = b.pop("EarningsPerShareDiluted")
        cover = {"accession":ACC,"symbol":"ZZZ","cik":"777","factor":1,"underlying":"direct",
                 "end":"2025-12-31","filed":"2026-02-10","printedUnits":{}}
        self.assertIsNone(gap_fill(d,f,777,{ACC:cover},DAY,TAGS)[0])
        cover["printedUnits"]["us-gaap|2024-01-01|2024-12-31|epsNotReported"] = "explicit"
        u,_ = gap_fill(d,f,777,{ACC:cover},DAY,TAGS)
        stamp = u["annual"]["estimatedEps"][1]["epsDiluted"]
        self.assertEqual((stamp["value"],stamp["method"],stamp["check"]),(2,"derived",None))
        self.assertNotIn("filedEps",u["annual"])
        self.assertEqual(u["annual"]["fieldSrc"][1],{"epsDiluted":"estimated"})
        self.assertIsNone(gap_fill(u,f,777,{ACC:cover},DAY,TAGS)[0])
        b["EarningsPerShareDiluted"] = raw
        final,_ = gap_fill(u,f,777,{ACC:cover},DAY,TAGS)
        self.assertIsNone(final["annual"]["estimatedEps"][1])
        self.assertEqual(final["annual"]["filedEps"][1]["epsDiluted"]["method"],"reported")
        self.assertEqual(final["annual"]["yearBasis"][1],None)
        self.assertIsNone(gap_fill(final,f,777,{ACC:cover},DAY,TAGS)[0])

    def test_loss_basic_equals_diluted_only_with_same_period_filing_label(self):
        d,f = sample(raw=(1,-2,3),stored=(5,None,15))
        b = f["facts"]["us-gaap"]
        b["NetIncomeLossAvailableToCommonStockholdersDiluted"]["units"]["USD"][1]["val"] = -2000
        b["EarningsPerShareBasic"] = deepcopy(b["EarningsPerShareDiluted"])
        b["EarningsPerShareDiluted"]["units"]["USD/shares"].pop(1)
        d["annual"]["values"]["netIncome"][1] = 2000 # parent total can exceed common after prefs
        self.assertIsNone(gap_fill(d,f,777,{},DAY,TAGS)[0])
        cover = {"accession":ACC,"symbol":"ZZZ","cik":"777","factor":5,"underlying":"ordinary",
                 "end":"2025-12-31","filed":"2026-02-10","printedUnits":{}}
        for y in (2023,2025):
            cover["printedUnits"][f"us-gaap:earningspersharediluted|{y}-01-01|{y}-12-31"] = "ordinary"
        key = "us-gaap:earningspersharebasic|2024-01-01|2024-12-31"
        cover["printedUnits"].update({key:"ordinary",key+"|basicEqualsDiluted":"ordinary"})
        u,_ = gap_fill(d,f,777,{ACC:cover},DAY,TAGS)
        self.assertEqual(u["annual"]["values"]["epsDiluted"][1],-10)

    def test_form_reader_omission_and_joint_label_are_issuer_and_period_scoped(self):
        ctx = """<xbrli:context id="y"><xbrli:entity><xbrli:identifier>0000777</xbrli:identifier></xbrli:entity>
          <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period></xbrli:context>"""
        def row(label, tag):
            return f'<tr><td>{label}</td><td><ix:nonfraction name="us-gaap:{tag}" contextref="y">12</ix:nonfraction></td></tr>'
        missing = row("Diluted weighted-average ordinary shares (earnings per share not presented)",
                      "WeightedAverageNumberOfDilutedSharesOutstanding")
        filed = row("Basic and diluted earnings per ordinary share","EarningsPerShareBasic")
        key = "us-gaap|2024-01-01|2024-12-31|epsNotReported"
        self.assertEqual(printed_units(ctx+missing,777)[key],"explicit")
        self.assertNotIn(key,printed_units(ctx+missing+filed,777))
        self.assertEqual(printed_units(ctx+filed,777)["us-gaap:earningspersharebasic|2024-01-01|2024-12-31|basicEqualsDiluted"],"ordinary")
        self.assertEqual(printed_units(ctx+missing,778),{})
