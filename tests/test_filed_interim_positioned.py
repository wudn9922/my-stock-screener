"""Small snippets of the real image-text layouts; no entire original attachment."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))
import filed_interim_positioned as positioned


def slide(text, n=1):
    return f'<img title="slide{n}"><div><font size="1" style="font-size:1pt;color:white">{text}</font></div>'


HMY = (
    "20 Harmony Gold Mining Company Limited | Interim results FY25 for the six-month period ended 31 December 2024 "
    "CONDENSED CONSOLIDATED INCOME STATEMENT (RAND) Six months ended Year ended Figures in million Notes "
    "31 December 2024 (Reviewed) 31 December 2023 (Reviewed) 30 June 2024 (Audited) "
    "Revenue 2 37 141 31 415 61 379 Cost of sales 3 (25 111) (22 793) (47 233) "
    "Operating profit 10 003 7 569 11 676 Profit before taxation 10 349 7 516 11 770 "
    "Net profit for the period 7 929 5 960 8 688 Attributable to: "
    "Non-controlling interest 72 40 101 Owners of the parent 7 857 5 920 8 587 "
    "Earnings per ordinary share (cents) 6 Basic earnings 1 265 956 1 386 "
    "Diluted earnings 1 257 953 1 364 "
    "The accompanying notes are an integral part of these condensed consolidated financial statements."
)
GFI = (
    "The financial statements are presented on a condensed consolidated basis. Income statement "
    "CONTINUING OPERATIONS Revenue 1  2,123.9  2,266.3  "
    "Cost of sales 2  (1,344.5)  (1,362.7)  Profit before taxation  649.1  731.9  "
    "Profit attributable to owners of the parent 13.1  389.0  457.8  "
    "Profit attributable to owners of the parent - continuing operations 13.2  389.0  440.5  "
    "Diluted profit attributable to owners of the parent 13.4  386.3  453.5  "
    "Non-IFRS measures and other disclosures United States Dollars Six months ended "
    "Figures in millions unless otherwise stated Notes June 2024 June 2023 Gold Fields H1 Results 2024 "
)


class TestPositioned(unittest.TestCase):
    def read(self, t, symbol, currency):
        return positioned.read(
            t,
            "0000000000-25-000001",
            "test.htm",
            "2025-06-01",
            currency,
            issuer_symbol=symbol,
        )

    def test_hmy_literal_half_year_rows_only(self):
        cells = self.read(slide(HMY), "HMY", "ZAR")
        correct = {(c["field"], c["end"]): c["value"] for c in cells}
        self.assertEqual(correct["revenue", "2024-12-31"], 37_141_000_000)
        self.assertEqual(correct["netIncome", "2024-12-31"], 7_857_000_000)
        self.assertEqual(correct["operatingIncome", "2023-12-31"], 7_569_000_000)
        self.assertEqual({c["end"] for c in cells}, {"2024-12-31", "2023-12-31"})
        self.assertFalse(
            any(c["field"].startswith("eps") for c in cells)
        )  # ambiguous thousands

    def test_hmy_reject_convenience_translation_and_wrong_period(self):
        for text in (
            HMY.replace("(RAND)", "(US$) (CONVENIENCE TRANSLATION)"),
            HMY.replace("Six months ended Year ended", "Three months ended Year ended"),
            HMY.replace("Owners of the parent 7 857", "Owners of the parent 7 858 123"),
        ):
            self.assertEqual(self.read(slide(text), "HMY", "ZAR"), [])
        self.assertEqual(self.read(slide(HMY), "HMY", "USD"), [])

    def test_hmy_previous_slide_title_does_not_cross_wrong_currency(self):
        title = "CONDENSED CONSOLIDATED INCOME STATEMENT (RAND)"
        t = HMY.replace(title + " ", "")
        self.assertTrue(self.read(slide(title) + slide(t, 2), "HMY", "ZAR"))
        self.assertFalse(
            self.read(
                slide("CONDENSED CONSOLIDATED INCOME STATEMENT (US$)") + slide(t, 2),
                "HMY",
                "ZAR",
            )
        )

    def test_gfi_only_full_parent_profit_continuing_operations(self):
        dates = slide(
            "financial statements for the six months ended 30 June 2024; 30 June 2023."
        )
        cells = self.read(dates + slide(GFI, 2), "GFI", "USD")
        self.assertEqual(
            [(c["field"], c["end"], c["value"]) for c in cells],
            [
                ("netIncome", "2024-06-30", 389_000_000),
                ("netIncome", "2023-06-30", 457_800_000),
            ],
        )

    def test_gfi_plain_text_adjusted_or_date_missing_rejected(self):
        self.assertEqual(self.read(GFI, "GFI", "USD"), [])
        self.assertEqual(self.read(slide(GFI), "GFI", "USD"), [])
        t = GFI.replace("Income statement ", "Adjusted income statement ")
        self.assertFalse(
            self.read(
                slide("six months ended 30 June 2024; 30 June 2023") + slide(t, 2),
                "GFI",
                "USD",
            )
        )
        self.assertFalse(positioned.amounts("1 265 956 1 386", 3))
        self.assertEqual(
            positioned.amounts("37 141 31 415 61 379", 3),
            ["37 141", "31 415", "61 379"],
        )
        self.assertEqual(
            positioned.amounts("1\xa0265 956 1\xa0386", 3),
            ["1\xa0265", "956", "1\xa0386"],
        )

    def test_puk_half_year_image_table_not_annual_or_component_revenue(self):
        meta = (
            "presentation currency of the Group, US dollars (USD) "
            "USD : local currency 30 Jun 2025 30 Jun 2024 31 Dec 2024 Half year 2025 Half year 2024 Full year 2024 "
            "interim financial statements for the period ended 30 June 2025"
        )
        text = (
            "Condensed consolidated income statement\n2025 $m 2024 $m\n"
            "Note Half year Half year Full year\nInsurance revenue B1.4 5,326 4,961 10,358\n"
            "Attributable to:\nEquity holders of the Company 1,284 120 2,285\n"
            "Non-controlling interests 75 62 130\nProfit for the period 1,359 182 2,415\n"
            "Earnings per share (in cents) 2025 2024"
        )

        def read(t, md=meta):
            return positioned.read(
                slide(md)
                + '<img src="tm_6kimg072.jpg" alt="GRAPHIC"><font size="1" color="white" style="color:white;font-size:1.0pt;">'
                + t
                + "</font>",
                "0000000000-25-000001",
                "test.htm",
                "2025-08-27",
                "USD",
                issuer_symbol="PUK",
            )

        self.assertEqual(
            [(c["field"], c["end"], c["value"]) for c in read(text)],
            [
                ("netIncome", "2025-06-30", 1_284_000_000),
                ("netIncome", "2024-06-30", 120_000_000),
            ],
        )
        self.assertFalse(
            read(
                text.replace(
                    "Half year Half year Full year", "Quarter Half year Full year"
                )
            )
        )
        self.assertFalse(
            read(text, meta.replace("US dollars (USD)", "HK dollars (HKD)"))
        )
        self.assertFalse(
            read(
                text.replace("1,284 120 2,285", "1,284 121 2,285").replace(
                    "75 62 130", "1 62 130"
                )
            )
        )

        eps = text + (
            "\nNote Half year Half year Full year\n"
            "Based on profit attributable to equity holders of the Company: B3\n"
            "Basic 49.2¢ 4.4¢ 84.1¢\nDiluted 49.1¢ 4.4¢ 84.0¢\n"
        )
        notes = (
            meta
            + " weighted average number of ordinary shares outstanding during the period, excluding those held in employee share trusts, which are treated as cancelled. See note B3 to the IFRS financial results "
            "C7 Share capital, share premium and own shares\nIssued shares of 5p\neach fully paid Number of\nordinary shares "
            "B3 Earnings per share\nHalf year 2025\nBased on profit for the period 1,700 (341) (75) 1,284 49.2¢ 49.1¢\n"
            "Half year 2024\nBased on profit for the period 394 (212) (62) 120 4.4¢ 4.4¢\nFull year 2024\n"
            "For half year 2025, the weighted average number of shares for calculating basic earnings per share ... weighted average number of shares for calculating diluted earnings per share"
        )
        self.assertEqual(
            [c["value"] for c in read(eps, notes) if c["field"].startswith("eps")],
            [0.492, 0.044, 0.491, 0.044],
        )
        self.assertFalse(
            any(
                c["field"].startswith("eps")
                for c in read(eps, notes.replace("ordinary shares", "shares"))
            )
        )
        self.assertFalse(
            any(
                c["field"].startswith("eps")
                for c in read(
                    eps,
                    notes.replace(
                        "Based on profit for the period",
                        "Based on adjusted operating profit",
                    ),
                )
            )
        )

    def test_gfi_eps_requires_matching_statutory_note_and_ordinary_share_basis(self):
        primary = GFI.replace(
            "Non-IFRS measures",
            "Profit per share (cents) attributable to owners of the parent 13.1  43  51  Diluted profit per share (cents) attributable to owners of the parent 13.4  43  51  Non-IFRS measures",
        )
        notes = (
            "six months ended 30 June 2024; 30 June 2023. "
            "Basic earnings per share – cents  43  51  Basic earnings per share is calculated by dividing the profit attributable to owners of the parent of US$389.0m by the weighted average number of ordinary shares. "
            "Diluted earnings per share – cents  43  51  Diluted earnings per share is calculated by dividing the diluted profit attributable to owners of the parent of US$386.3m by the diluted weighted average number of ordinary shares."
        )
        actual = self.read(slide(notes) + slide(primary, 2), "GFI", "USD")
        self.assertEqual(
            [c["value"] for c in actual if c["field"] == "epsDiluted"], [0.43, 0.51]
        )
        self.assertEqual(
            [c["value"] for c in actual if c["field"] == "epsBasic"], [0.43, 0.51]
        )
        wrong = self.read(
            slide(notes.replace("ordinary shares", "ADS")) + slide(primary, 2),
            "GFI",
            "USD",
        )
        self.assertFalse(any(c["field"].startswith("eps") for c in wrong))
        adjusted = self.read(
            slide(
                notes.replace(
                    "Diluted earnings per share – cents",
                    "Diluted headline earnings per share – cents",
                )
            )
            + slide(primary, 2),
            "GFI",
            "USD",
        )
        self.assertFalse(any(c["field"] == "epsDiluted" for c in adjusted))


if __name__ == "__main__":
    unittest.main()
