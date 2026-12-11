import unittest
from scripts.build_company_overview_batch import issuer_batches, merge_verified

INDEX = {
    "fields": ["cik", "name", "ticker", "exchange"],
    "data": [
        [1652044, "Alphabet Inc.", "GOOG", "Nasdaq"],
        [1652044, "Alphabet Inc.", "GOOGL", "Nasdaq"],
        [100, "Wrong company", "DUP", "NYSE"],
        [101, "Different company", "DUP", "Nasdaq"],
        [102, "Off exchange", "OTHER", "OTC"],
    ],
}



REVIEWED = {
    "issuerName": "Alphabet Inc.",
    "href": "https://www.sec.gov/Archives/edgar/data/1652044/000165204426000018/alphabet.htm",
    "form": "10-K", "category": "網路服務", "summary": "提供網路搜尋和雲端服務。", "section": "Item 1 Business",
}


class CompanyOverviewBatchTests(unittest.TestCase):
    def test_exact_identity_duplicate_share_classes_and_ambiguity(self):
        result = issuer_batches(["DUP", "GOOG", "GOOGL", "GOOG", "OTHER", "GOOG.X"], INDEX)
        assert result["issuers"] == {
            "1652044": {"name": "Alphabet Inc.", "symbols": ["GOOG", "GOOGL"]},
        }
        assert result["unresolved"] == {
            "DUP": "ambiguous", "GOOG.X": "no-exact-issuer", "OTHER": "no-exact-issuer",
        }

    def test_only_reviewed_rows_and_aliases_reference_one_issuer(self):
        result = merge_verified(issuer_batches(["GOOG", "GOOGL", "DUP"], INDEX),
                                {"1652044": REVIEWED}, {})
        assert result["issuers"] == {"1652044": REVIEWED}
        assert result["symbols"] == {"GOOG": "1652044", "GOOGL": "1652044"}

    def test_reject_other_issuer_and_domain_and_keep_prior_verified(self):
        manifest = issuer_batches(["GOOG"], INDEX)
        for url in (
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm",
            "https://www.sec.gov.evil.example/Archives/edgar/data/1652044/000165204426000018/alphabet.htm",
        ):
            bad = {**REVIEWED, "href": url}
            empty = merge_verified(manifest, {"1652044": bad}, {})
            assert empty["issuers"] == {}
            assert empty["rejected"] == {"1652044": "identity-or-evidence-mismatch"}
            retained = merge_verified(manifest, {"1652044": bad}, {"1652044": REVIEWED})
            assert retained["issuers"] == {"1652044": REVIEWED}

    def test_missing_evidence_stays_missing_and_old_ticker_is_not_published(self):
        manifest = issuer_batches(["GOOGL"], INDEX)
        assert merge_verified(manifest, {}, {})["symbols"] == {}
        assert merge_verified(manifest, {}, {"1652044": REVIEWED})["symbols"] == {"GOOGL": "1652044"}
