"""Cover metadata absent in pre-inline XBRL; no synthetic economic values."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
from filed_quarter_cover import cover_facts  # noqa: E402


def cover(fragment, exchange=""):
    return (
        '<html><body><p>United States Securities and Exchange Commission Washington, D.C.</p>'
        '<p>FORM 10-K</p>' + exchange +
        '<p>Indicate by check mark whether the registrant is a shell company (as defined in Rule 12b-2 of'
        ' the Exchange Act).</p>' + fragment + '</body></html>'
    ).encode()


class Covers(unittest.TestCase):
    def test_yes_no_explicit_checkbox(self):
        for fragment in (
            'Yes [ ] No [X]',
            'Yes ☐ No ☒',
            'Yes ___ No _X_',
            '☐ Yes ☑ No',
            'Yes <font face="Wingdings">o</font> No <font face="Wingdings">&#xfe;</font>',
            # CPRT (2012-04-30) and ALNT (2016-12-31) use the same font-specific o/x pair.
            'YES <FONT style="font-family: WingDings; ">o</FONT> NO <FONT style="font-family: WingDings; ">x</FONT>',
            # Actual ADUS FY2013 (0001193125-14-102602): Wingdings numeric entities 168 and 120.
            'Yes <FONT STYLE="FONT-FAMILY:WINGDINGS">&#168;</FONT> No <FONT STYLE="FONT-FAMILY:WINGDINGS">&#120;</FONT>',
            # Actual AHR FY2015 cover places those same glyphs before their Yes/No labels.
            '<font style="font-family:Wingdings;">&#168;</font> Yes <font style="font-family:Wingdings;">x</font> No',
            'Yes <span style="font-family:Wingdings">&#xf06f;</span> No <span style="font-family:Wingdings">&#xf0fd;</span>',
        ):
            with self.subTest(fragment=fragment):
                self.assertEqual(cover_facts(cover(fragment)).get("EntityShellCompany"), "false")
        self.assertEqual(cover_facts(cover("Yes [X] No [ ]")).get("EntityShellCompany"), "true")

    def test_ambiguous_or_missing_or_not_registrant_not_proof(self):
        for fragment in ("Yes No [X]", "Yes ☒ No ☒", "Yes ☐ No ☐", "Yes maybe No clearly", "Yes &#168; No &#120;", ""):
            with self.subTest(fragment=fragment):
                self.assertNotIn("EntityShellCompany", cover_facts(cover(fragment)))
        self.assertFalse(cover_facts(b'<html>Yes [ ] No [X]</html>'))
        other = cover("Yes [ ] No [X]").replace(b"registrant", b"customer")
        self.assertFalse(cover_facts(other))

    def test_shell_cover_hidden_conflicting_tokens_not_proof(self):
        self.assertNotIn("EntityShellCompany", cover_facts(cover(
            'Yes <span style="display:none">[ ]</span> No [X]'
        )))
        duplicate = cover("Yes [ ] No [X]").replace(
            b"</body>", b"Indicate by check mark whether the registrant is a shell company "
            b"(as defined in Rule 12b-2). Yes [X] No [ ]</body>"
        )
        self.assertNotIn("EntityShellCompany", cover_facts(duplicate))

    def test_explicit_exchange_only_for_common_stock_in_registration_table(self):
        table = (
            "Securities registered pursuant to Section 12(b) of the Act: <table>"
            "<tr><td>Title of each class</td><td>Name of each exchange on which registered</td></tr>"
            "<tr><td>Common Stock, par value $.01</td><td>New York Stock Exchange</td></tr></table>"
            "<p>Securities registered pursuant to Section 12(g) of the Act: None</p>"
        )
        self.assertEqual(cover_facts(cover("Yes [ ] No [X]", table))["SecurityExchangeName"], "NYSE")
        for wrong in (
            table.replace("Common Stock", "Senior Notes"),
            table.replace("New York Stock Exchange", "NYSE and NASDAQ"),
            table.replace("Securities registered pursuant to Section 12(b)", "Other disclosures"),
        ):
            with self.subTest(wrong=wrong):
                self.assertNotIn("SecurityExchangeName", cover_facts(cover("Yes [ ] No [X]", wrong)))

    def test_exchange_table_stops_before_body(self):
        table = (
            "Securities registered pursuant to Section 12(b) of the Act: None "
            "Securities registered pursuant to Section 12(g) of the Act: None. "
            "Common Stock New York Stock Exchange"
        )
        self.assertNotIn("SecurityExchangeName", cover_facts(cover("Yes _X_ No ___", table)))


if __name__ == "__main__":
    unittest.main()
