"""Literal preparation declarations and their non-statutory counterexamples."""

from collections import Counter
from datetime import date
from unittest import TestCase

import _test_paths  # noqa: F401
import filed_cadence_release as cadence
import filed_interim_evidence as gate
from test_filed_halfyear_cadence import fixture
from test_filed_interim_tables import YD, A, B, sample
from test_interim_document_selection import Transport, page


class StandardWordOrderTest(TestCase):
    def test_proved_us_gaap_word_order_and_abbreviations(self):
        phrases = (
            "accounting principles generally accepted in the United States of America",
            "United States generally accepted accounting principles",
            'United States ("U.S.") GAAP',
            "generally accepted accounting principles in the United States",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                declaration = (
                    "These unaudited condensed consolidated financial statements "
                    "have been prepared in accordance with " + phrase + "."
                )
                self.assertEqual(gate.standard(declaration), "US GAAP")
                self.assertNotEqual(
                    gate.standard(
                        declaration.replace(
                            "have been prepared", "have not been prepared"
                        )
                    ),
                    "US GAAP",
                )

    def test_ifrs_iasb_without_standards_word(self):
        self.assertEqual(
            gate.standard(
                "The interim consolidated financial statements have been prepared in accordance "
                "with IFRS as issued by the IASB."
            ),
            "IFRS",
        )
        self.assertNotEqual(
            gate.standard(
                "The interim consolidated financial statements have been prepared in accordance "
                "with IFRS-related management guidance."
            ),
            "IFRS",
        )

    def test_quoted_ias_34_not_other_ias_number(self):
        for declaration in (
            (
                "The consolidated condensed interim unaudited financial statements for the interim "
                "half-year reporting period ended June 30, 2025, have been prepared in accordance with "
                "International Accounting Standards (“IAS”) 34 “Interim Financial Reporting” as issued "
                "by the International Accounting Standards Board (“IASB”)."
            ),  # MOB 2025-08-12 Exhibit 99.1
            (
                "The Company’s unaudited condensed consolidated financial statements have been prepared "
                "in accordance with International Accounting Standard (“IAS”) 34, “Interim Financial Reporting”."
            ),  # SPRC 2024-11-04 Exhibit 99.1
        ):
            with self.subTest(declaration=declaration):
                self.assertEqual(gate.standard(declaration), "IFRS")
                self.assertNotEqual(
                    gate.standard(declaration.replace("34", "39")), "IFRS"
                )
                self.assertNotEqual(
                    gate.standard(declaration.replace("prepared", "not prepared")),
                    "IFRS",
                )

    def test_actual_source_preparation_declarations(self):
        # SEC excerpts from the supplied pack, not synthetic standards hints.
        for declaration, basis in (
            (
                (
                    "The accompanying unaudited condensed consolidated financial statements "
                    "have been prepared in accordance with accounting principles generally accepted "
                    "in the United States of America (“US GAAP”) and have been consistently applied."
                ),
                "US GAAP",  # AHG 0001213900-26-014261, Exhibit 99.1
            ),
            (
                (
                    "The consolidated financial statements of the Company are prepared in "
                    "accordance with IFRS as issued by the International Accounting Standard Board (IASB)."
                ),
                "IFRS",  # ANL 2024-08-08, Exhibit 99.1
            ),
            (
                (
                    "2. BASIS OF PREPARATION The interim condensed consolidated financial "
                    "information for the six months ended June 30, 2025 has been prepared in accordance "
                    "with IAS 34 Interim Financial Reporting."
                ),
                "IFRS",  # AAPG 2025-08-21, Exhibit 99.2
            ),
            (
                (
                    "The unaudited condensed consolidated financial statements of ARB IOT Group Limited "
                    "and its subsidiaries have been prepared on a going concern basis and in accordance "
                    "with International Financial Reporting Standards (“IFRS”) and interpretations "
                    "issued by the IFRS Interpretations Committee (“IFRS IC”)."
                ),
                "IFRS",  # ARBB 2025-04-29, Exhibit 99.1 (clipped)
            ),
            (
                (
                    "The unaudited interim condensed consolidated financial statements and footnotes "
                    "have been prepared in conformity with United States (“U.S.”) generally accepted "
                    "accounting principles (“GAAP”)."
                ),
                "US GAAP",  # FEBO, 2026-10-19, Exhibit 99.2
            ),
            (
                (
                    "These Semi-Annual Condensed Consolidated Financial Statements have been "
                    "prepared in accordance with IAS 34 — Interim Financial Reporting (“IAS 34”) "
                    "as issued by the International Accounting Standards Board (the “IASB”) "
                    "and as adopted by the European Union."
                ),
                "IFRS",  # ZGN, 2025-09-05, zgn-20250630.htm
            ),
        ):
            with self.subTest(declaration=declaration):
                self.assertEqual(gate.standard(declaration), basis)
                self.assertNotEqual(
                    gate.standard(declaration.replace("prepared", "not prepared")),
                    basis,
                )

    def test_explicit_joint_interim_and_annual_declaration(self):
        declaration = (
            "Our condensed consolidated financial statements for the half year ended December 31, 2025 "
            "and our audited financial statements for the year ended June 30, 2025 were prepared in "
            "accordance with International Financial Reporting Standards (IFRS) as issued by the "
            "International Accounting Standards Board (IASB)."
        )  # CRML 2026-03-13 Exhibit 99.1
        self.assertEqual(gate.standard(declaration), "IFRS")
        self.assertNotEqual(
            gate.standard(
                "Our audited consolidated financial statements for the year ended June 30, 2025 "
                "were prepared in accordance with International Financial Reporting Standards (IFRS)."
            ),
            "IFRS",
        )

    def test_actual_us_gaap_caption_is_bound_to_six_month_statutory_statement(self):
        caption = (
            "ADDITIONAL UNAUDITED US GAAP FINANCIAL & OPERATIONAL DATA "
            "Condensed Consolidated Statements of Comprehensive Income / (Loss) "
            "[as reported] Unaudited 6 months ended June 30"
        )  # LAES 2026-09-11 Exhibit 99.1
        self.assertEqual(gate.standard(caption), "US GAAP")
        self.assertNotEqual(
            gate.standard(caption.replace("6 months", "12 months")), "US GAAP"
        )
        self.assertNotEqual(
            gate.standard(caption.replace("US GAAP", "non-US GAAP")), "US GAAP"
        )
        self.assertNotEqual(
            gate.standard(
                caption.replace(
                    "Condensed Consolidated Statements of Comprehensive Income / (Loss)",
                    "Adjusted Income / (Loss)",
                )
            ),
            "US GAAP",
        )

    def test_annual_nonstatutory_and_local_basis_not_a_substitute(self):
        for fragment in (
            "Our non-GAAP measures differ from accounting principles generally accepted in the United States of America.",
            "The annual consolidated financial statements have been prepared in accordance with US GAAP.",
            (
                "In the annual report, the consolidated financial statements were prepared in accordance "
                "with generally accepted accounting principles in the United States. "
                "The interim statement is reproduced below."
            ),
            (
                "These consolidated financial statements for the year ending June 30, 2026 have been "
                "prepared in accordance with generally accepted accounting principles in the United States. "
                "Interim results are shown below."
            ),
            "The consolidated financial statements for the year ended December 31, 2025 have been prepared in accordance with US GAAP.",
            (
                "The interim consolidated financial statements have been prepared in accordance with Indian Accounting Standards, "
                "which differ from United States generally accepted accounting principles."
            ),
            (
                "These unaudited condensed consolidated financial statements have not been prepared "
                'in accordance with United States ("U.S.") GAAP.'
            ),
        ):
            with self.subTest(fragment=fragment):
                self.assertNotEqual(gate.standard(fragment), "US GAAP")


class SameAccessionCompanionTest(TestCase):
    def setUp(self):
        self.accession = "0000012345-26-000012"
        self.filed = "2026-08-15"
        self.declaration = (
            "The accompanying unaudited condensed consolidated financial statements "
            "for the six months ended June 30, 2026 have been prepared in accordance "
            "with accounting principles generally accepted in the United States of America."
        )
        self.cell = {
            "accession": self.accession,
            "file": "interim.htm",
            "kind": "halfYear",
            "end": "2026-06-30",
            "field": "netIncome",
            "value": 1200,
        }

    def test_only_explicit_link_and_single_current_table(self):
        proofs = gate.companion_basis(
            self.declaration, self.accession, "notes.htm", self.filed
        )
        self.assertEqual(len(proofs), 1)
        self.assertEqual(proofs[0]["standard"], "US GAAP")
        result = gate.resolve_companion(
            self.accession, [self.cell], proofs, [], "US GAAP"
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["value"], 1200)
        self.assertEqual(result[0]["file"], "interim.htm")
        self.assertEqual(result[0]["standardEvidence"]["file"], "notes.htm")

    def test_unlinked_annual_or_wrong_period_is_not_evidence(self):
        for declaration in (
            self.declaration.replace("accompanying", "annual"),
            self.declaration.replace(
                "consolidated financial statements", "financial statements"
            ),
            self.declaration.replace(
                "financial statements for",
                "financial statements of the acquired subsidiary for",
            ),
            self.declaration.replace(
                "2026 have", "2026 and our subsidiary's financial statements have"
            ),
            self.declaration.replace("six months", "twelve months"),
            self.declaration.replace("2026 have", "2025 have"),
            self.declaration.replace("have been prepared", "have not been prepared"),
        ):
            self.assertFalse(
                gate.companion_basis(
                    declaration, self.accession, "notes.htm", self.filed
                )
            )

    def test_no_ambiguous_target_or_other_accounting_basis(self):
        proofs = gate.companion_basis(
            self.declaration, self.accession, "notes.htm", self.filed
        )
        self.assertFalse(
            gate.resolve_companion(
                self.accession,
                [self.cell, dict(self.cell, file="interim2.htm")],
                proofs,
                [],
                "US GAAP",
            )
        )
        self.assertFalse(
            gate.resolve_companion(
                self.accession,
                [self.cell],
                proofs,
                [],
                "IFRS",
            )
        )
        self.assertFalse(
            gate.resolve_companion(
                self.accession,
                [self.cell],
                proofs,
                [dict(self.cell, file="notes.htm", standard="US GAAP")],
                "US GAAP",
            )
        )
        self.assertFalse(
            gate.resolve_companion(
                "0000012345-26-000013",
                [self.cell],
                proofs,
                [],
                "US GAAP",
            )
        )

    def test_reader_continuation_and_two_originals_required(self):
        doc, _ = fixture()
        doc["annual"]["values"]["revenue"][0] = 100_000_000
        raw = [("2025-07-20", A, 300000), ("2026-07-20", B, 250000)]
        bodies = {}
        for year, acc, values in (
            (2025, A, (21, 3, 2, "0.5", 90)),
            (2026, B, (30, 6, 4, "0.8", 100)),
        ):
            base = (
                f"https://www.sec.gov/Archives/edgar/data/777/{acc.replace('-', '')}/"
            )
            bodies[base + acc + "-index.htm"] = page(
                acc,
                [
                    ("interim.htm", "Interim financial statements", 300000),
                    (
                        "notes.htm",
                        "Preparation of accompanying interim statements",
                        50000,
                    ),
                ],
            )
            bodies[base + "interim.htm"] = sample(year, values).replace(
                "<p>Prepared in accordance with IAS 34.</p>", ""
            )
            bodies[base + "notes.htm"] = (
                "The accompanying unaudited condensed consolidated financial statements "
                f"for the six months ended June 30, {year} have been prepared "
                "in accordance with IAS 34."
            )
        state, events = {}, []
        for _ in range(6):
            revised, state = cadence.review_issuer(
                Transport(bodies, events, 2),
                777,
                raw,
                doc,
                {YD: A},
                date(2027, 1, 2),
                state,
            )
            if state["complete"]:
                break
            self.assertIsNone(revised)
        else:
            self.fail("reader did not advance")
        self.assertEqual(set(Counter(events).values()), {1})
        self.assertEqual(
            revised["halfYear"]["values"]["revenue"], [21_000_000, 30_000_000]
        )
        proof = revised["halfYear"]["filedInterim"][1]["revenue"]
        self.assertEqual(proof["standardEvidence"]["file"], "notes.htm")
        self.assertEqual(proof["comparison"]["standardEvidence"]["file"], "notes.htm")
        self.assertIsNone(
            cadence.review_issuer(
                Transport(bodies, [], 8),
                777,
                raw,
                revised,
                {YD: A},
                date(2027, 1, 2),
                {},
            )[0]
        )

        # If either exhibit was unavailable, neither year has two independent
        # qualified statutory originals. A different accession cannot lend proof.
        missing = {
            url: body
            for url, body in bodies.items()
            if B.replace("-", "") not in url or not url.endswith("notes.htm")
        }
        self.assertIsNone(
            cadence.review_issuer(
                Transport(missing, [], 8),
                777,
                raw,
                doc,
                {YD: A},
                date(2027, 1, 2),
                {},
            )[0]
        )
