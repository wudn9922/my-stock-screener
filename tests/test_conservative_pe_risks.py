"""Offline contracts for cited 10-K risks and mechanical stress."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from test_conservative_pe_ai import ANSWER, BASELINE, NEWS, NOW, PUBLIC, SEGMENTS, cached_row, configured, m, response

RISK = "Loss of key customers could materially reduce demand for our products."
SOURCES = dict(SEGMENTS, riskFactors=[RISK], metric="operating-income")


class RiskTests(unittest.TestCase):
    def test_risk_headings_in_three_filing_shapes(self):
        for section, risk in [
            ("<h2>ITEM 1A. RISK FACTORS</h2>", f"<p><b>{RISK}</b> Follow-up prose.</p>"),
            ("<p>Item 1A.</p><p>Risk Factors</p>", f"<div><em>{RISK}</em><br/>Explanatory text.</div>"),
            ("<div>ITEM 1A: Risk Factors</div>", f"<p><span style='font-weight:700'>{RISK}</span> Prose.</p>"),
        ]:
            with self.subTest(section=section):
                body = "<html><body><table><tr><td>Item 1A. Risk Factors</td></tr></table>" + section
                body += "<p><strong>Risks Related to Our Common Stock</strong></p>" + risk
                body += "<h2>Item 1B. Unresolved Staff Comments</h2></body></html>"
                self.assertEqual(m.risk_factors(body.encode()), ([RISK], None))

    def test_dash_boundary_and_split_heading_from_public_filing_patterns(self):
        body = ("<div>Item 1A—Risk Factors</div><div><b>Our third parties may be subject to incidents,</b></div>"
                "<div><b>and operational breaches that harm results.</b></div>"
                f"<div><b>{RISK}</b></div><div>Item 1B—Unresolved Staff Comments</div>"
                "<div><b>Unrelated business information should not be quoted.</b></div>")
        self.assertEqual(m.risk_factors(body), ([RISK], None))

    def test_risk_limits_and_failure_are_independent_of_segments(self):
        titles = [f"Our supplier number {i} could disrupt access to critical production inputs " + "x" * 150
                  for i in range(25)]
        titles.insert(0, "Our operating costs and expenses may increase " + "y" * 251)
        body = "<h1>Item 1A. Risk Factors</h1>" + "".join(f"<p><b>{x}</b></p>" for x in titles) + "<h1>Item 2. Properties</h1>"
        risks, reason = m.risk_factors(body)
        self.assertIsNone(reason)
        self.assertEqual(risks, titles[1:1 + len(risks)])
        self.assertTrue(m.valid_risk_factors(risks))
        self.assertLess(len(risks), 15)
        self.assertLessEqual(sum(map(len, risks)), 3000)
        self.assertEqual(m.risk_factors(b"<p>Item 2. Properties</p>"), ([], "risk-section-not-found"))
        for version in (1, 2):
            self.assertTrue(m.valid_segment_row(cached_row(parser=version, **({"metric": "operating-income"} if version == 2 else {}))))
        self.assertTrue(m.valid_segment_row(cached_row(parser=3, metric="operating-income", riskFactors=[], riskReason="risk-section-not-found")))

    def test_exact_risk_and_segment_when_news_is_empty(self):
        answer = dict(ANSWER, riskEvidence=RISK, news=[], affectedEarningsRatio=0.2)
        result = m.validate_answer(json.dumps(answer), [], SOURCES)
        self.assertEqual((result["riskEvidence"], result["affectedEarningsRatio"], result["confidence"]), (RISK, 0.2, "low"))
        for changes, code in [
            (dict(riskEvidence=RISK[:-1]), "risk-not-in-input"),
            (dict(segmentEvidence=None), "news-count"),
            (dict(affectedEarningsRatio=0.200001), "ratio-exceeds-filing-cap"),
            (dict(affectedEarningsRatio=0.41), "ratio-exceeds-filing-cap"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(m.ProviderInvalid, code):
                m.validate_answer(json.dumps(answer | changes), [], SOURCES)
        self.assertEqual(m.validate_answer(json.dumps(ANSWER | {"riskEvidence": RISK}), NEWS, SOURCES)["confidence"], "medium")

    def test_filing_only_cap_is_half_of_the_cited_segment_not_the_company(self):
        self.assertEqual(m.FILING_ONLY_MAX_SHARE, 0.5)
        answer = dict(ANSWER, riskEvidence=RISK, news=[], affectedEarningsRatio=0.5)
        sole = SOURCES | {"facts": {ANSWER["segmentEvidence"]: 1.0}}
        result = m.validate_answer(json.dumps(answer), NEWS, sole)
        self.assertEqual((result["affectedEarningsRatio"], result["news"], result["confidence"]), (0.5, [], "low"))
        with self.assertRaisesRegex(m.ProviderInvalid, "validation:ratio-exceeds-filing-cap"):
            m.validate_answer(json.dumps(answer | {"affectedEarningsRatio": 0.50001}), NEWS, sole)
        cited = ANSWER | {"affectedEarningsRatio": 0.4}
        self.assertEqual(m.validate_answer(json.dumps(cited), NEWS, SOURCES)["affectedEarningsRatio"], 0.4)
        with self.assertRaisesRegex(m.ProviderInvalid, "validation:ratio-exceeds-segment"):
            m.validate_answer(json.dumps(cited | {"affectedEarningsRatio": 0.40001}), NEWS, SOURCES)
        with self.assertRaisesRegex(m.ProviderInvalid, "validation:citation-not-in-input"):
            m.validate_answer(json.dumps(cited | {"news": [{"url": NEWS[0]["url"], "date": "2026-11-26"}]}),
                              NEWS, SOURCES)

    def test_prompt_clarifies_filing_cap_and_exact_news_copying(self):
        prompt, _, _ = m.build_prompt(PUBLIC, NEWS, SOURCES)
        for rule in ("cannot exceed 50%", "assumed segment profit decline", "SAME input news item",
                     "Use news: [] ONLY with BOTH", "Omit title"):
            self.assertIn(rule, prompt)

    def test_trims_news_before_risks_and_preserves_evidence_order(self):
        news = NEWS + [dict(NEWS[0], title="長" * 8000, url="https://example.net/headline")]
        self.assertEqual(m.build_prompt(PUBLIC, news, SOURCES)[1:], (NEWS, SOURCES))
        risks = [RISK, "財" * 220, "產" * 240]
        with patch.object(m, "MAX_PROMPT_BYTES", len(m.build_prompt(PUBLIC, [], SOURCES)[0].encode()) + 1):
            prompt, kept_news, kept_segments = m.build_prompt(PUBLIC, NEWS, SOURCES | {"riskFactors": risks})
        self.assertEqual(kept_news, [])
        self.assertEqual(kept_segments["riskFactors"], [RISK])
        self.assertEqual(kept_segments["facts"], SOURCES["facts"])
        self.assertNotIn(risks[1], prompt)

    def test_old_prompt_versions_are_prioritized_over_new_coverage(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            answer = m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS) | dict(provider="groq-qwen", model="mock")
            self.assertEqual(m.PROMPT_VERSION, 3)
            symbols = ("CURRENT", "OLD", "ONE", "TWO", "UNREPORTED")
            for symbol in symbols[:-1]:
                m.write_report(out / f"{symbol}.json", PUBLIC | {"symbol": symbol}, answer, NOW)
            for symbol, version in [("OLD", None), ("ONE", 1), ("TWO", 2)]:
                path = out / f"{symbol}.json"
                report = json.loads(path.read_text())
                if version is None:
                    del report["promptVersion"]
                else:
                    report["promptVersion"] = version
                m.write_json(path, report)
            self.assertEqual([x["symbol"] for x in m.plan_reports(
                {x: PUBLIC | {"symbol": x} for x in symbols}, m.empty_budget(NOW), 3, out, NOW
            )], ["OLD", "ONE", "TWO"])

    def test_news_noise_bilingual_preserves_material_news(self):
        for title, reason in [
            ("Fund acquires shares of TEST", "institutional"), ("基金增持測試公司持股", "institutional"),
            ("TEST stock forecast for December", "forecast"), ("TEST 股價預測：十二月", "forecast"),
            ("TEST options flow", "options"), ("TEST 選擇權走勢圖", "options"),
            ("TEST shares falls 3%", "price-move"), ("TEST 股價下跌 3%", "price-move"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(m.news_noise_reason(title), reason)
        for title in ("TEST shares slide after cutting revenue guidance", "Analyst downgrades TEST",
                      "法說會下調營收指引，股價下跌", "股價上漲，分析師調升評等"):
            with self.subTest(title=title):
                self.assertIsNone(m.news_noise_reason(title))

    def test_max_segment_stress_uses_period_gate(self):
        us = PUBLIC | {"symbol": "ONE"}
        cache = Mock()
        cache.segments.side_effect = lambda company, today: {
            "ONE": SOURCES | {"facts": {"Only segment; profit": 1}},
            "MULTI": SOURCES | {"facts": {"Smaller": 0.2, "Largest: operating income": 0.6}},
        }.get(company["symbol"])
        selected = {s: us | {"symbol": s, "market": "TW" if s.endswith(".TW") else "US"}
                    for s in ("ONE", "MULTI", "MISSING", "OLD", "2330.TW")}
        report = m.stress_report(selected, cache, NOW)
        self.assertEqual(set(report["rows"]), {"ONE", "MULTI"})
        self.assertEqual(report["rows"]["ONE"]["stressRatio"], 0.30)
        self.assertAlmostEqual(report["rows"]["MULTI"]["stressEps"], BASELINE["eps"] * 0.82)
        self.assertEqual(report["rows"]["MULTI"]["segment"]["name"], "Largest")
        self.assertTrue(all(arguments.args[1] == NOW.date() for arguments in cache.segments.call_args_list))

    def test_real_cache_date_gate_and_probe_does_not_build_stress(self):
        public = {symbol: PUBLIC | {"symbol": symbol}
                  for symbol in ("FRESH", "OLD")}
        with TemporaryDirectory() as directory:
            cache = Path(directory) / "segments.json"
            output = Path(directory) / "stress.json"
            m.write_json(cache, {"version": 1, "rows": {
                "FRESH": cached_row(metric="operating-income", parser=3, riskFactors=[RISK]),
                "OLD": cached_row(filed="2025-02-05", periodEnd="2024-12-31"),
            }})
            sec = m.SecSegments(cache)
            self.assertEqual(set(m.stress_report(public, sec, NOW)["rows"]), {"FRESH"})
            env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1"}
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "mock", "--mode", "probe"]),
                  patch.object(m, "now", return_value=NOW),
                  patch.object(m, "select_public", return_value=public),
                  patch.object(m, "SecSegments", return_value=sec),
                  patch.object(m, "STRESS_OUTPUT", output),
                  patch.object(m, "budget_state", return_value=m.empty_budget(NOW)),
                  patch.object(m.requests, "Session"),
                  patch.object(m, "Providers"),
                  patch.object(m, "probe", return_value="mock"),
                  patch.object(m, "stress_report", wraps=m.stress_report) as calculate):
                m.main()
            calculate.assert_not_called()
            self.assertFalse(output.exists())

    def test_cloudflare_408_and_three_distinct_failures(self):
        cloudflare = configured("cloudflare-qwen")[0]
        session = Mock()
        session.post.return_value = response(408)
        provider = m.Providers(session, {"CLOUDFLARE_API_TOKEN": "fake", "CLOUDFLARE_ACCOUNT_ID": "a" * 32},
                               config=[cloudflare], current=lambda: NOW, sleep=Mock(), clock=lambda: 0)
        with self.assertRaisesRegex(m.ProviderTransient, "http-408"):
            provider.call(cloudflare["id"], "supplied evidence", "ABC")
        session.post.assert_called_once()
        self.assertEqual(provider.state["providers"][cloudflare["id"]], 0)
        self.assertEqual(m.provider_usage(provider.state, cloudflare, NOW)["attempts"], 1)
        self.assertIn(cloudflare["id"], provider.cooling)
        self.assertNotIn(cloudflare["id"], provider.disabled)

        stamp = [0.]
        session = Mock()
        session.post.side_effect = requests.Timeout("never logged")
        row = configured("gemini-hydrogen")[0]
        provider = m.Providers(session, {"GEMINI_API_KEY": "fake"}, config=[row], current=lambda: NOW,
                               sleep=lambda seconds: stamp.__setitem__(0, stamp[0] + seconds), clock=lambda: stamp[0])
        for n, symbol in enumerate(("AAA", "BBB", "CCC"), 1):
            with self.assertRaisesRegex(m.ProviderTransient, "timeout"):
                provider.call(row["id"], "supplied evidence", symbol)
            self.assertEqual(provider.transient_streak[row["id"]], n)
            self.assertEqual(provider.state["providers"][row["id"]], n * 3)
            self.assertEqual(row["id"] in provider.disabled, n == 3)
            self.assertNotIn(row["id"], provider.available())
            stamp[0] += m.PROVIDER_COOLDOWN
            self.assertEqual(row["id"] in provider.available(), n < 3)
