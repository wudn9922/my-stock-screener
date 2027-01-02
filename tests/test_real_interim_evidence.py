from unittest import TestCase

import _test_paths  # noqa: F401
import filed_interim_evidence as gate
from test_filed_halfyear_cadence import fixture
from test_filed_interim_tables import A, B, receipts


class PreparationBasisTest(TestCase):
    def test_woodside_dual_basis_and_local_only_negative(self):
        declaration = (
            "The condensed consolidated half-year financial statements are condensed general purpose financial "
            "statements, which have been prepared in accordance with Australian Accounting Standard (AASB) 134 "
            "Interim Financial Reporting as issued by the Australian Accounting Standards Board and the Australian "
            "Corporations Act 2001. These condensed consolidated half-year financial statements also comply with "
            "International Accounting Standard (IAS) 34 Interim Financial Reporting as issued by the International "
            "Accounting Standards Board."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(gate.standard(declaration.split(" These")[0]), "IFRS")
        self.assertNotEqual(
            gate.standard(
                declaration.replace("also comply with", "do not comply with")
            ),
            "IFRS",
        )

    def test_sibanye_jse_ifrs_and_ias34_requirement(self):
        declaration = (
            "The consolidated interim financial statements are prepared in accordance with the requirements of "
            "the JSE Listings Requirements for interim results and the requirements of the Companies Act of South "
            "Africa. The JSE Listings Requirements require interim results to be prepared in accordance with "
            "framework concepts, and the measurement and recognition requirements of International Financial "
            "Reporting Standards Accounting Standards (IFRS Accounting Standards), as issued by the International "
            "Accounting Standards Board (IASB), and to also, as a minimum, contain the information required by IAS 34."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(
            gate.standard(declaration.replace("IAS 34", "local standards")), "IFRS"
        )

    def test_rio_tinto_plural_international_accounting_standards_34(self):
        declaration = (
            "The condensed consolidated interim financial statements have been prepared in accordance with "
            "International Accounting Standards (IAS) 34 'Interim Financial Reporting' as issued by the "
            "International Accounting Standards Board."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(
            gate.standard(declaration.replace("have been prepared", "have not been prepared")), "IFRS"
        )

    def test_bhp_general_purpose_financial_report(self):
        declaration = (
            "This general purpose Financial Report for the half year ended 31 December 2025 is unaudited "
            "and has been prepared in accordance with IAS 34 ‘Interim Financial Reporting’ as issued by "
            "the International Accounting Standards Board (IASB) and AASB 134 ‘Interim Financial Reporting’."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(
            gate.standard(
                declaration.replace("has been prepared", "has not been prepared")
            ),
            "IFRS",
        )

    def test_hdb_annual_interim_basis_does_not_use_indian_gaap_reconciliation(self):
        # Actual pack 29 July 2026 lists differences with Indian GAAP;
        # U.S. GAAP is explicitly the statement basis in this document.
        declaration = (
            "These consolidated financial statements have been prepared in accordance with the Generally "
            "Accepted Accounting Principles in the United States of America (“U.S. GAAP”). U.S. GAAP "
            "differs in certain material respects from Generally Accepted Accounting Principles in India."
        )
        self.assertEqual(gate.standard(declaration), "US GAAP")
        self.assertNotEqual(
            gate.standard(
                "These condensed interim financial statements have been prepared in accordance "
                "with Indian Accounting Standards. The annual consolidated financial statements have "
                "been prepared in accordance with US GAAP."
            ),
            "US GAAP",
        )

    def test_ihg_adopted_ias34_links_annual_20f(self):
        declaration = (
            "These condensed interim financial statements have been prepared in accordance with the "
            "Disclosure Guidance and Transparency Rules of the United Kingdom's Financial Conduct "
            "Authority and UK-adopted IAS 34 'Interim Financial Reporting'. They have been prepared "
            "on a consistent basis using the same accounting policies and methods of computation set "
            "out in the InterContinental Hotels Group PLC Annual Report and Form 20-F."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(gate.standard(declaration.split(" They")[0]), "IFRS")

    def test_snn_nonstatutory_measures_dont_veto_statutory_basis(self):
        declaration = (
            "These Interim Financial Statements have been prepared in accordance with IAS 34 "
            "Interim Financial Reporting as adopted for use in the UK and as issued by the "
            "International Accounting Standards Board (IASB). These Interim Financial Statements "
            "include financial measures that are not prepared in accordance with IFRS Accounting Standards."
        )
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(gate.standard(declaration.split(" These")[1]), "IFRS")

    def test_non_ifrs_measure_reconciliation_alone_is_not_a_standard(self):
        self.assertIsNone(
            gate.standard(
                "Non-IFRS measures should not be substituted for measures of financial performance "
                "prepared in accordance with IFRS Accounting Standards."
            )
        )


class IndependentComparisonTest(TestCase):
    def setUp(self):
        self.doc, _ = fixture()
        self.doc["annual"]["values"]["revenue"][0] = 100_000_000
        self.cells = receipts(self.doc)
        self.annual = {"2025-12-31": A}
        self.asof = "2027-01-01"

    def restatement(self, marked):
        cell = next(
            c
            for c in self.cells
            if c["accession"] == B
            and c["end"] == "2025-06-30"
            and c["field"] == "revenue"
        )
        cell["value"] = 23_000_000
        if marked:
            cell["restated"] = True

    def test_explicit_restated_prior_retains_literal_first_reported_and_proves_new(
        self,
    ):
        self.restatement(True)
        result, why = gate.project(self.doc, self.cells, self.annual, self.asof)
        self.assertEqual(
            result["halfYear"]["values"]["revenue"], [21_000_000, 30_000_000]
        )
        first, later = result["halfYear"]["filedInterim"]
        self.assertEqual(first["revenue"]["restatedComparative"]["value"], 23_000_000)
        self.assertEqual(first["revenue"]["restatedComparative"]["accession"], B)
        self.assertEqual(later["revenue"]["restatedComparative"]["value"], 23_000_000)
        self.assertEqual(later["revenue"]["comparison"]["accession"], A)
        self.assertEqual(why["explicit-restatement-first-reported-retained"], 2)
        self.assertIsNone(gate.project(result, self.cells, self.annual, self.asof)[0])

    def test_tagged_copy_in_same_filing_inherits_only_explicit_column_restatement(self):
        self.restatement(True)
        comparator = next(
            c
            for c in self.cells
            if c["accession"] == B
            and c["end"] == "2025-06-30"
            and c["field"] == "revenue"
        )
        tagged = {
            k: v
            for k, v in comparator.items()
            if k not in ("restated", "label", "title")
        }
        tagged.update(taggedOnly=True, concept="ifrs-full:Revenue")
        result, _ = gate.project(
            self.doc, [*self.cells, tagged], self.annual, self.asof
        )
        self.assertEqual(
            result["halfYear"]["values"]["revenue"], [21_000_000, 30_000_000]
        )
        self.assertTrue(
            result["halfYear"]["filedInterim"][0]["revenue"]["restatedComparative"][
                "restated"
            ]
        )

    def test_unexplained_difference_rejects_one_field_not_company(self):
        self.restatement(False)
        result, why = gate.project(self.doc, self.cells, self.annual, self.asof)
        self.assertNotIn("revenue", result["halfYear"]["values"])
        self.assertEqual(
            result["halfYear"]["values"]["netIncome"], [2_000_000, 4_000_000]
        )
        self.assertIn("comparative-differs-or-no-original", why)

    def test_explicit_marker_does_not_override_a_same_filing_conflict(self):
        self.restatement(True)
        wrong = dict(
            next(
                c
                for c in self.cells
                if c["accession"] == B
                and c["end"] == "2025-06-30"
                and c["field"] == "revenue"
            ),
            value=99_000_000,
            file="second.htm",
        )
        result, why = gate.project(
            self.doc, [*self.cells, wrong], self.annual, self.asof
        )
        self.assertNotIn("revenue", result["halfYear"]["values"])
        self.assertIn("comparative-differs-or-no-original", why)

    def test_marked_restatement_without_original_does_not_establish_first_report(self):
        for cell in self.cells:
            if cell["accession"] == A and cell["field"] == "revenue":
                cell["restated"] = True
        result, why = gate.project(self.doc, self.cells, self.annual, self.asof)
        self.assertNotIn("revenue", result["halfYear"]["values"])
        self.assertIn("comparative-differs-or-no-original", why)

    def test_shifted_fiscal_year_and_nonhalf_dates(self):
        anchors = {"2024-12-31": A, "2025-12-31": B}
        self.assertEqual(gate.fiscal_key("2024-06-29", "halfYear", anchors), (2024, 1))
        self.assertEqual(gate.fiscal_key("2026-06-27", "halfYear", anchors), (2026, 1))
        self.assertIsNone(gate.fiscal_key("2026-09-30", "halfYear", anchors))


class TaggedComparisonTest(TestCase):
    def setUp(self):
        self.doc, _ = fixture()
        self.doc["annual"]["values"]["revenue"][0] = 100_000_000
        self.cells = receipts(self.doc)
        self.asof = "2027-01-01"

    def point(self, value, **extra):
        return {
            "start": "2025-01-01",
            "end": "2025-06-30",
            "accn": A,
            "filed": "2025-07-20",
            "form": "6-K",
            "val": value,
            **extra,
        }

    def from_packet(self, concepts, body="Prepared in accordance with IAS 34."):
        return gate.tagged_cells(
            body,
            "777",
            A,
            "report.htm",
            "2025-07-20",
            self.doc,
            {"ifrs-full": concepts},
        )

    def test_only_consolidated_exact_unit_direct_duration_concepts(self):
        data = {
            "Revenue": {
                "units": {
                    "USD": [
                        self.point(21_000_000),
                        self.point(12_000_000, start="2025-04-01"),
                        self.point(123_000_000, start="2024-07-01"),
                        self.point(123_000_000, segment="Region"),
                        self.point(123_000_000, accn=B),
                    ],
                    "EUR": [self.point(77_000_000)],
                }
            },
            "ProfitLoss": {"units": {"USD": [self.point(9_000_000)]}},
            "DilutedEarningsLossPerShare": {"units": {"USD/shares": [self.point(1.3)]}},
        }
        converted = self.from_packet(data)
        self.assertEqual(
            {(c["kind"], c["value"]) for c in converted},
            {("halfYear", 21_000_000), ("quarterly", 12_000_000)},
        )
        self.assertEqual({c["field"] for c in converted}, {"revenue"})
        self.assertFalse(
            self.from_packet(
                data, "Prepared in accordance with Indian Accounting Standards."
            )
        )
        self.assertEqual(
            [],
            self.from_packet(
                {
                    "Revenue": {
                        "units": {
                            "USD": [self.point(21_000_000), self.point(99_000_000)]
                        }
                    }
                }
            ),
        )

    def test_tagged_original_context_corroborates_only_printed_new_period(self):
        tags = self.from_packet(
            {
                "Revenue": {"units": {"USD": [self.point(21_000_000)]}},
                "ProfitLossAttributableToOwnersOfParent": {
                    "units": {"USD": [self.point(2_000_000)]}
                },
            }
        )
        latest = [c for c in self.cells if c["accession"] == B]
        result, why = gate.project(
            self.doc, [*tags, *latest], {"2025-12-31": A}, self.asof
        )
        self.assertEqual(result["halfYear"]["end"], ["2026-06-30"])
        self.assertEqual(result["halfYear"]["values"]["netIncome"], [4_000_000])
        proof = result["halfYear"]["filedInterim"][0]["netIncome"]
        self.assertEqual(
            proof["comparison"]["concept"],
            "ifrs-full:ProfitLossAttributableToOwnersOfParent",
        )
        self.assertTrue(proof["comparison"]["taggedOnly"])
        self.assertNotIn("label", proof["comparison"])
        self.assertEqual(
            why["comparative-differs-or-no-original"], 4
        )  # no timely literal original
        self.assertIsNone(gate.project(self.doc, tags, {"2025-12-31": A}, self.asof)[0])
