"""Offline integration for the cached legal note, bounded prompt and public citation schema."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q
from scripts import conservative_pe_sec_releases as releases

NOW = dt.datetime(2026, 12, 25, tzinfo=dt.timezone.utc)
COMPANY = dict(symbol="ZZTEST", market="US", companyName="Example", baseline=dict(
    eps=2, basis="ttm", end="2026-09-30", annualEnd="2025-12-31", currency="USD", shareBasis="sec", adrRatio=None))
URL = "https://www.sec.gov/Archives/edgar/data/123/example.htm"


def gain():
    return q.source_row("one-off", "official-quarterly-one-off", URL, "2026-10-28",
                        "和解收益已於第三季入帳，假設利益消失，淨利約少 26.5%。", "26.5%", .265) | {"settlementGain": True}


class SettlementPipelineTests(unittest.TestCase):
    def test_the_note_already_loaded_is_passed_whole_not_just_its_news_excerpt(self):
        note = dict(form="10-Q", url=URL, date="2026-10-28", excerpt="Litigation note.",
                    body="Litigation note. The rest of the cached text contains the qualifying gain.")
        sec = Mock()
        sec.company_name.return_value, sec.segments.return_value = "Example", None
        with patch.object(releases, "load_legal", return_value=note) as load, \
             patch.object(q, "one_off_receipts", return_value=[gain()]) as size, \
             patch.object(pe, "news_items", return_value=[]), \
             patch("scripts.conservative_pe_research.research_for_repository", return_value=[]):
            public, news, segments = pe.evidence_for(COMPANY, Mock(), sec, NOW)
        load.assert_called_once()
        self.assertIs(size.call_args.kwargs["legal"], note)
        prompt, bounded, _ = pe.build_prompt(public, news, segments)
        self.assertIn("Even if a different risk is primary", prompt)
        self.assertIn("Never add the one-off", prompt)
        self.assertEqual([(r["number"], r["url"]) for r in bounded.quantitative if r.get("settlementGain")],
                         [("26.5%", URL)])

    def test_required_context_survives_count_and_bytes_without_changing_public_schema_or_ratio(self):
        filler = [q.source_row("revenue-proxy", "article", f"https://example.org/{i}", "2026-10-28",
                               "9.0%" + "營運資料" * 150 + str(i), "9.0%", .09)
                  for i in range(q.MAX_FACTS + 2)]
        sources = q.EvidenceNews([], [*filler, gain()])
        count_limited = q.prompt_facts(sources, None)
        self.assertEqual(len(count_limited), q.MAX_FACTS)
        self.assertEqual(sum(bool(row.get("settlementGain")) for row in count_limited), 1)
        prompt, bounded, _ = pe.build_prompt(COMPANY, sources, None)
        self.assertLess(len(bounded.quantitative), q.MAX_FACTS)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        self.assertEqual([row["id"] for row in bounded.quantitative], [f"Q{i+1}" for i in range(len(bounded.quantitative))])
        receipt = next(row for row in bounded.quantitative if row.get("settlementGain"))
        answer = {"concern": "一次性利益不再發生", "evidence": "假設這筆和解利益不再發生，淨利約少 26.5%[" + receipt["id"] + "]。",
                  "affectedEarningsRatio": .265, "confidence": "low", "news": [],
                  "quantitativeEvidence": [{"id": receipt["id"], "number": "26.5%"}]}
        saved = pe.validate_answer(json.dumps(answer), bounded, None)
        self.assertEqual(saved["affectedEarningsRatio"], .265)
        self.assertEqual(len(saved["quantitativeCitations"]), 1)
        self.assertNotIn("settlementGain", saved["quantitativeCitations"][0])
        primary = q.source_row("earnings-history", "official-financial-history", URL, "2026-09-30",
                               "假設淨利像公司過去壞年份那樣減少，淨利約少 12.0%。", "12.0%", .12)
        _, bounded, _ = pe.build_prompt(COMPANY, q.EvidenceNews([], [primary, gain()]), None)
        cue = next(row["id"] for row in bounded.quantitative if row["kind"] == "earnings-history")
        answer.update(evidence=f"近四季含有和解收益，不一定再有。假設淨利像過去壞年份減少 12.0%[{cue}]。",
                      affectedEarningsRatio=.12, quantitativeEvidence=[{"id": cue, "number": "12.0%"}])
        saved = pe.validate_answer(json.dumps(answer), bounded, None)
        self.assertEqual(saved["affectedEarningsRatio"], .12)
        self.assertEqual([row["kind"] for row in saved["quantitativeCitations"]], ["earnings-history"])
