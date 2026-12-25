"""Settlement gains in cached litigation notes: explicit quarter, recognized gain, no duplicated EPS benefit."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import conservative_pe_quantitative as q

TODAY = date(2026, 12, 25)
ENDS = ["2025-11-01", "2026-01-31", "2026-05-02", "2026-08-01", "2026-10-31"]
NET = [152050000, 125854000, 142726000, 173867000, 219509000]
PRETAX = [208042000, 167486000, 195546000, 239274000, 302481000]
BJ_URL = "https://www.sec.gov/Archives/edgar/data/1531152/000153115226000086/bj-20261031.htm"
# BJ Note 5, 2026-11-25, condensed test text plus the actual recognition and concurrent-quarter
# period wording. Real rendered filing text is replayed separately against the current financials.
BJ_NOTE = (
    "We settled credit-card litigation as plaintiff. "
    "The Company recognized a gain of approximately $240 million, net of legal expenses, "
    "in the thirteen and thirty-nine weeks ended October 31, 2026. "
)
BJ_ACCOUNTED = (
    "We settled credit-card litigation as plaintiff. "
    "The Company recognized a gain of approximately $240 million, net of legal expenses, "
    "in the thirteen and thirty-nine weeks ended October 31, 2026, recorded as a reduction of SG&A expenses."
)
DATE_TEXT = "in the three months ended October 31, 2026"
LEGAL_GAIN = f"We recognized a gain on litigation settlement of $240 million {DATE_TEXT}, recorded in other income (expense), net."


class SettlementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.public = {"symbol": "TEST", "market": "US", "baseline": {
            "eps": 5.15, "basis": "ttm", "currency": "USD", "end": ENDS[-1],
        }}
        self.write()

    def write(self, *, net=NET, pretax=PRETAX, sec_end=None):
        table = {"end": ENDS, "values": {"netIncome": net, "pretaxIncome": pretax}}
        if sec_end:
            table["secEnd"] = sec_end
        (self.folder / "TEST.json").write_text(json.dumps({"quarterly": table}), encoding="utf-8")

    def receipts(self, body, releases=(), **legal_fields):
        legal = {"url": BJ_URL, "date": "2026-11-25", "form": "10-Q", "body": body,
                 # An old ranked excerpt may omit precisely this gain; always read the body.
                 "excerpt": "A different case is pending."}
        legal.update(legal_fields)
        return q.one_off_receipts(self.public, TODAY, releases, legal=legal, financials=self.folder)

    def test_bj_recognized_gain_concurrent_quarter_and_ytd(self):
        row, = self.receipts(BJ_ACCOUNTED)
        self.assertEqual((row["kind"], row["number"], row["cap"], row["period"], row["date"]),
                         ("one-off", "26.5%", .265, "2026-10-31", "2026-11-25"))
        self.assertEqual(row["url"], BJ_URL)
        self.assertTrue(row["settlementGain"])
        self.assertIn("240 百萬美元", row["excerpt"])
        self.assertIn("列為銷售、一般及行政費用減少", row["excerpt"])
        self.assertIn("不一定會再發生", row["excerpt"])
        self.assertIn("未說明損益表科目", self.receipts(BJ_NOTE)[0]["excerpt"])

    def test_received_damages_already_recorded_as_gain(self):
        text = ("During the three months ended October 31, 2026, the Company received approximately "
                "$0.240 billion in damages from its adversary, which has been recorded as a gain on litigation "
                "in the consolidated income statement for the three and nine months ended October 31, 2026.")
        row, = self.receipts(text)
        self.assertEqual(row["cap"], .265)
        self.assertIn("240 百萬美元", row["excerpt"])
        # Cash received isn't yet a recognized gain if the recording is only prospective.
        self.assertEqual(self.receipts(text.replace("has been recorded", "will be recorded")), [])

    def test_recorded_amount_before_gain_and_other_recognition_spelling(self):
        for line in ("The Company recorded a $240 million gain",
                     "The Company recognized approximately $240 million in litigation settlement gains",
                     "We recognized a one-time litigation settlement gain of $240 million"):
            body = f"Litigation settlement. {line} {DATE_TEXT}, recorded in other income."
            self.assertEqual(self.receipts(body)[0]["cap"], .265)

    def test_no_company_recognized_quarterly_gain(self):
        valid = f"We recognized a gain of $240 million {DATE_TEXT} from the settlement."
        for body in (
            f"We paid $240 million {DATE_TEXT} to settle litigation.",
            f"We expect to recognize a gain of $240 million {DATE_TEXT} from the settlement.",
            f"We may recognize a gain of $240 million {DATE_TEXT} from the settlement.",
            f"We could recognize a gain of $240 million {DATE_TEXT} from the settlement.",
            f"We recognized a loss of $240 million {DATE_TEXT} from the settlement.",
            f"We recorded a settlement charge of $240 million {DATE_TEXT}.",
            f"We recorded an accrual of $240 million {DATE_TEXT} from litigation.",
            f"The plaintiff recognized a gain of $240 million {DATE_TEXT} from the settlement.",
            f"The Company did not recognize a gain of $240 million {DATE_TEXT} from the settlement.",
            f"We recognized a gain of $240 million {DATE_TEXT} on this settlement in the prior-year comparative.",
            f"We recognized a gain of $240 million {DATE_TEXT} from the settlement and an expense of $240 million.",
            f"We recognized a gain of $240 million {DATE_TEXT} in stockholders' equity from the settlement.",
            f"We recognized a gain of $240 million after tax {DATE_TEXT} from the settlement.",
            f"We recognized a gain of $240 million net of tax {DATE_TEXT} from the settlement.",
            "Litigation settlement. The Company recognized a gain of $240 million on the sale of property "
            "in the three months ended October 31, 2026.",
            "Litigation settlement. We recognized a gain of $240 million.",  # no explicit period
            f"Litigation settlement. We recognized a gain of $240 million {DATE_TEXT.replace('three', 'nine')}.",
            f"Litigation settlement. We recognized a gain of $240 million {DATE_TEXT.replace('October 31', 'October 30')}.",
            f"Litigation settlement. We recognized a gain of $240 million {DATE_TEXT.replace('2026', '2025')}.",
            f"Litigation settlement. We recognized a gain of $240 million on September 30, 2026.",
            "We were sued.\n" + valid.replace(" from the settlement", ""),
            "The Company paid the plaintiffs under the settlement. " + valid,
            "The Company made a $240 million payment to settle litigation. " + valid,
            valid.replace("million", "thousand"),
            valid.replace("October 31, 2026", "October 32, 2026"),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.receipts(body), [])

    def test_quarter_date_needs_exact_canonical_or_recorded_sec_end(self):
        body = LEGAL_GAIN.replace("October 31, 2026", "October 30, 2026")
        self.assertEqual(self.receipts(body), [])
        self.write(sec_end=[None, None, None, None, "2026-10-30"])
        row, = self.receipts(body)
        self.assertEqual((row["period"], row["cap"]), ("2026-10-30", .265))
        self.assertEqual(self.receipts(body.replace("October 30", "October 29")), [])

    def test_may_is_a_month_and_legal_dollars_do_not_need_eps(self):
        body = LEGAL_GAIN.replace("October 31, 2026", "May 2, 2026")
        self.public["baseline"]["eps"] = None
        row, = self.receipts(body)
        self.assertEqual((row["period"], row["cap"]), ("2026-05-02", .265))
        self.assertEqual(self.receipts(body.replace("We recognized", "We may recognize")), [])

    def test_bounds_and_missing_financials(self):
        self.write(net=[100e6] * 5, pretax=[200e6] * 5)  # 0.5 would be clipped up to 0.6
        self.assertEqual(self.receipts(LEGAL_GAIN)[0]["cap"], .36)
        self.write(net=[100e6] * 5, pretax=[50e6] * 5)  # 2.0 would be clipped down to 1.0
        self.assertEqual(self.receipts(LEGAL_GAIN)[0]["cap"], .5)
        self.assertEqual(self.receipts(LEGAL_GAIN.replace("$240", "$20"))[0]["cap"], .05)
        self.assertEqual(self.receipts(LEGAL_GAIN.replace("$240", "$19.99")), [])
        for net, pretax in (([None] * 5, PRETAX), (NET, [None] * 5), ([-1] * 5, PRETAX), (NET, [0] * 5)):
            self.write(net=net, pretax=pretax)
            self.assertEqual(self.receipts(LEGAL_GAIN), [])

    def test_duplicate_mentions_and_per_share_version_do_not_accumulate(self):
        self.write()
        release = {"form": "8-K", "url": BJ_URL, "date": "2026-11-25",
                   "body": "Net income included a non-recurring benefit of $1.37 per diluted share from litigation settlement."}
        row, = self.receipts(LEGAL_GAIN + "\n" + LEGAL_GAIN, [release])
        self.assertEqual(row["cap"], .265)
        ambiguous = dict(release, body="A one-time benefit of $1.37 per share.")
        row, = self.receipts(LEGAL_GAIN, [ambiguous])
        self.assertEqual(row["cap"], .265)
        distinct = dict(release, body="A discrete tax benefit of $0.20 per diluted share.")
        legal, tax = self.receipts(LEGAL_GAIN, [release, distinct])
        self.assertEqual(legal["cap"], .265)
        self.assertEqual(tax["cap"], .039)
        # No new settlement recognition changes the pre-existing press-release-only calculation.
        old, = self.receipts("", [release])
        self.assertAlmostEqual(old["cap"], .266)

    def test_provenance_baseline_and_filing_date(self):
        for fields in ({"url": "https://example.com/filing.htm"}, {"form": "8-K"},
                       {"date": "2026-12-26"}, {"date": "2026-10-30"}):
            self.assertEqual(self.receipts(LEGAL_GAIN, **fields), [])
        self.public["baseline"]["end"] = ENDS[-2]
        self.assertEqual(self.receipts(LEGAL_GAIN), [])
        self.public["baseline"]["end"] = ENDS[-1]
        self.public["baseline"]["basis"] = "annual"
        self.assertEqual(self.receipts(LEGAL_GAIN), [])


if __name__ == "__main__":
    unittest.main()
