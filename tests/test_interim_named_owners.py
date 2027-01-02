"""Short parent and per-share label excerpts (by filing and period), not reports."""

from unittest import TestCase

import _test_paths  # noqa: F401
import filed_interim_owners as owners
import filed_interim_tables as t


def sample(eps_note=True, ordinary="ordinary", owner="Rio Tinto"):
    # 0001628280-26-050377: the two cents pairs must match the SAME two
    # statutory year columns. The adjusted/underlying row is a negative control.
    h = "<tr><td>Six months ended 30 June</td><td>2026</td><td>2025</td></tr>"
    data = (
        "<tr><td>Consolidated sales revenue</td><td>31,028</td><td>26,873</td></tr>"
        "<tr><td>Profit after tax for the period</td><td>7,194</td><td>4,536</td></tr>"
        f"<tr><td>– attributable to owners of {owner} (net earnings)</td><td>6,664</td><td>4,528</td></tr>"
        "<tr><td>– attributable to non-controlling interests</td><td>530</td><td>8</td></tr>"
        "<tr><td>Basic earnings per share</td><td>409.9c</td><td>278.8c</td></tr>"
        "<tr><td>Diluted earnings per share</td><td>406.3c</td><td>276.5c</td></tr>"
    )
    context = "<p>Half year ended 30 June 2026 compared with six months ended 30 June 2025.</p>"
    body = (
        context
        + "<h2>Consolidated income statement</h2><table>"
        + h.replace("2026", "2026US$m").replace("2025", "2025US$m")
        + data
        + "</table>"
    )
    if eps_note:
        body += (
            "<p>Alternative performance measures</p><table>"
            + h
            + "<tr><td>Net earnings (US$ million)</td><td>6,664</td><td>4,528</td></tr>"
            + f"<tr><td>Basic earnings per {ordinary} share (cents)</td><td>409.9</td><td>278.8</td></tr><tr><td>Basic underlying earnings per ordinary share (cents)</td><td>421.4</td><td>296.0</td></tr></table>"
        )
    return body


def read(body, names=("RIO TINTO PLC",)):
    return {
        (x["field"], x["end"]): x["value"]
        for x in t.read(
            body,
            "0001628280-26-050377",
            "rio-20260630_d2.htm",
            "2026-07-29",
            "USD",
            issuer_symbol="RIO",
            issuer_names=names,
        )
    }


class FiledOwnersTest(TestCase):
    def test_sec_identity_exact_except_punctuation_and_legal_suffix(self):
        self.assertEqual(
            owners.issuer_names({"cik": "0001234", "name": "Aegon Ltd."}, 1234),
            ("Aegon Ltd.",),
        )
        self.assertEqual(
            owners.issuer_names({"cik": "0001235", "name": "Aegon Ltd."}, 1234), ()
        )
        self.assertEqual(read(sample())[("netIncome", "2025-06-30")], 4528000000)
        self.assertEqual(read(sample())[("revenue", "2025-06-30")], 26873000000)
        for body, names in [
            (sample(), ()),
            (sample(owner="Rio Tinto Energy"), ("RIO TINTO PLC",)),
            (sample(), ("Rio Tinto Exploration Limited",)),
        ]:
            self.assertNotIn(("netIncome", "2025-06-30"), read(body, names))

    def test_exact_ordinary_cent_note_crosscheck_not_source_for_eps(self):
        self.assertEqual(read(sample())[("epsBasic", "2025-06-30")], 2.788)
        self.assertNotIn(("epsDiluted", "2025-06-30"), read(sample()))
        for body in [
            sample(False),
            sample(ordinary="depositary"),
            sample().replace("278.8</td>", "276.5</td>"),
            sample().replace(
                "Basic earnings per ordinary share (cents)",
                "Basic underlying earnings per ordinary share (cents)",
            ),
        ]:
            self.assertNotIn(("epsBasic", "2025-06-30"), read(body))

    def test_comprehensive_attribution_not_parent_income(self):
        for title in (
            "Consolidated statement of comprehensive income",
            "Consolidated statements of comprehensive income",
            "Consolidated statement of comprehensive loss",
            "Consolidated statements of comprehensive loss",
        ):
            with self.subTest(title=title):
                self.assertNotIn(
                    ("netIncome", "2025-06-30"),
                    read(sample().replace("Consolidated income statement", title)),
                )

    def test_direct_attached_loss_or_income_requires_the_exact_sec_parent(self):
        for label in (
            "Net loss attributable to Farmmi, Inc.",
            "Net (loss) income attributable to Farmmi, Inc.",
        ):
            self.assertTrue(owners.owner_label(label, False, "FAMI", ("Farmmi, Inc.",)))
            self.assertFalse(
                owners.owner_label(label, False, "FAMI", ("Farmmi Services, Inc.",))
            )
        self.assertFalse(
            owners.owner_label(
                "Net loss and comprehensive loss attributable to Farmmi, Inc.",
                False,
                "FAMI",
                ("Farmmi, Inc.",),
            )
        )
        self.assertTrue(
            owners.owner_label("Shareholders of the Parent Company", True, None, ())
        )
        self.assertFalse(
            owners.owner_label("Shareholders of the Parent Company", False, None, ())
        )
        for standalone in (True, False):
            self.assertEqual(
                owners.owner_label("– Owners of the Company", standalone, None, ()),
                standalone,
            )
