"""Same-accession audit, actual reported examples and the daily stored-file path. Never fetch SEC in tests."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import _test_paths  # noqa: F401
import filed_eps_sign as f
from financial_basis_evidence import BASIC, COMMON, EPS, SH


TODAY = "2026-12-26"
ACC = "0001213900-26-036974"


def doc(symbol, end, eps, income, shares, period="annual", split=None):
    return {
        "symbol": symbol,
        "market": "US",
        "currency": "USD",
        "quality": {"revisions": []},
        "split": split or {},
        period: {
            "end": [end],
            "values": {
                "epsDiluted": [eps],
                "epsBasic": [eps],
                "netIncome": [income],
                "dilutedShares": [shares],
            },
        },
    }


def payload(
    cik,
    start,
    end,
    raw,
    income,
    shares,
    common=None,
    acc=ACC,
    form="10-K",
    filed="2026-04-01",
):
    v = {EPS: raw, BASIC: raw, SH: shares, "NetIncomeLoss": income}
    if common is not None:
        v[COMMON[0]] = common
    return {
        "cik": cik,
        "facts": {
            "us-gaap": {
                t: {
                    "units": {
                        ("USD/shares" if t in (EPS, BASIC) else "shares" if t == SH else "USD"): [
                            {
                                "start": start,
                                "end": end,
                                "accn": acc,
                                "filed": filed,
                                "form": form,
                                "val": x,
                            }
                        ]
                    }
                }
                for t, x in v.items()
            }
        },
    }


def note(cik, gross, sh, raw, dimension="", label="", positive=False):
    """Only markup/structure is synthetic. Financial figures/row headings used in the cases below are from the original notes."""
    segment = (
        f'<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">{dimension}</xbrldi:explicitMember></xbrli:segment>'
        if dimension
        else ""
    )
    head = f'<xbrli:context id="c"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{cik}</xbrli:identifier>{segment}</xbrli:entity><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>'
    head += '<xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit><xbrli:unit id="s"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit><xbrli:unit id="e"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>'

    def row(t, unit, lab, number, negative):
        sg = ' sign="-"' if negative else ""
        return f'<tr><td>{lab}</td><td><ix:nonFraction contextRef="c" name="us-gaap:{t}" unitRef="{unit}" format="ixt:num-dot-decimal"{sg}>{number}</ix:nonFraction></td></tr>'

    return (
        head
        + row(
            "NetIncomeLoss" if dimension else "UndistributedEarnings",
            "u",
            label,
            gross,
            bool(dimension) and not positive,
        )
        + row(SH, "s", "Weighted-average shares outstanding", sh, False)
        + row(
            EPS,
            "e",
            "Basic and diluted net loss per common stock",
            raw,
            bool(dimension) and not positive,
        )
    )


class FiledSignTests(TestCase):
    def test_prpl_three_fiscal_years_original_split_and_audit_no_other_field_changes(
        self,
    ):
        for year, old, stored_n, filed_sh, numerator in (
            (2023, 29.25, -120757000, 103936000, -121215000),
            (2024, 22.75, -97897000, 107324000, -98098000),
            (2025, 12.00, -51414000, 108245000, -51511000),
        ):
            with self.subTest(year):
                end = f"{year}-12-31"
                d = doc(
                    "PRPL",
                    end,
                    old,
                    stored_n,
                    round(filed_sh * 0.04),
                    split={"adjusted": True, "events": [["2026-07-20", 0.04]]},
                )
                facts = payload(
                    1643953,
                    f"{year}-01-01",
                    end,
                    round(old * 0.04, 2),
                    stored_n,
                    filed_sh,
                    numerator,
                )
                fixed, rows = f.inspect(d, 1643953, facts, TODAY)
                self.assertEqual(rows[0]["reason"], "verified-common-loss")
                self.assertEqual(
                    fixed["annual"]["values"],
                    {**d["annual"]["values"], "epsDiluted": [-old]},
                )
                self.assertEqual(fixed["quality"]["revisions"][0]["evidence"]["accession"], ACC)
                self.assertEqual(f.inspect(fixed, 1643953, facts, TODAY), (None, []))
                self.assertEqual(d["annual"]["values"]["epsDiluted"], [old])
                stale = deepcopy(fixed)
                stale["annual"]["values"]["epsDiluted"] = [old]
                self.assertEqual(f.restore_document(stale, TODAY), fixed)
                stale["annual"]["values"]["dilutedShares"][0] += 100
                self.assertIsNone(f.restore_document(stale, TODAY))

    def test_drio_labelled_common_allocation_not_consolidated_or_preferred_loss(self):
        cinc, sh, val, cik = 40309577, 3982956, 10.12, 1533998
        acc, end = "0001104659-26-031621", "2025-12-31"
        body = note(
            cik,
            cinc,
            sh,
            val,
            label="Net loss attributable to common stock shareholders used in computing basic net loss per share",
        )
        raw = payload(cik, "2025-01-01", end, val, -41714000, sh, acc=acc)
        d = doc("DRIO", end, val, -41714000, sh)
        self.assertIsNone(f.inspect(d, cik, raw, TODAY)[0])
        notes = {acc: f.notes_from_html(body, acc, cik, "drio-20251231x10k.htm")}
        corrected, _ = f.inspect(d, cik, raw, TODAY, notes)
        self.assertEqual(corrected["annual"]["values"]["epsDiluted"], [-10.12])
        self.assertEqual(corrected["quality"]["revisions"][0]["evidence"]["numerator"], -40309577)
        self.assertEqual(
            f.notes_from_html(
                body.replace("Net loss attributable", "Earnings attributable"),
                acc,
                cik,
                "a.htm",
            ),
            [],
        )

    def test_dmra_common_member_only_not_preferred_or_other_period(self):
        cik, acc, end = 1800315, "0001193125-26-115922", "2025-12-31"
        body = note(cik, 5420000, 1363005, 3.98, "us-gaap:CommonStockMember")
        raw = payload(cik, "2025-01-01", end, 3.98, -209839000, 1363005, acc=acc)
        d = doc("DMRA", end, 3.98, -209839000, 1363005)
        notes = {acc: f.notes_from_html(body, acc, cik, "dmra-20251231.htm")}
        self.assertEqual(
            f.inspect(d, cik, raw, TODAY, notes)[0]["annual"]["values"]["epsDiluted"],
            [-3.98],
        )
        for other in (
            "us-gaap:PreferredStockMember",
            "us-gaap:SeriesBPreferredStockMember",
        ):
            self.assertEqual(
                f.notes_from_html(body.replace("us-gaap:CommonStockMember", other), acc, cik, "a.htm"),
                [],
            )
        for change in (
            {"start": "2024-01-01"},
            {"end": "2025-09-30"},
            {"shares": 1000},
            {"cik": "0000000001"},
        ):
            self.assertIsNone(f.inspect(d, cik, raw, TODAY, {acc: [{**notes[acc][0], **change}]})[0])
        self.assertIsNone(f.inspect(d, cik, raw, TODAY, {"0001193125-25-000001": notes[acc]})[0])

    def test_akr_and_positive_net_loss_to_common_cohr_lyv_unchanged(self):
        cik, acc = 899629, "0000950170-25-061198"
        d = doc("AKR", "2025-03-31", 0.01, -61000, 121328731, "quarterly")
        raw = payload(
            cik,
            "2025-01-01",
            "2025-03-31",
            0.01,
            -61000,
            121328731,
            1608000,
            acc=acc,
            form="10-Q",
            filed="2025-05-02",
        )
        fixed, rows = f.inspect(d, cik, raw, TODAY)
        self.assertIsNone(fixed)
        self.assertEqual(rows[0]["reason"], "positive-common-allocation")
        for sym, ni, eps, common in (
            ("COHR", 49364000, -0.52, -80562000),
            ("LYV", 495972000, -0.24, -54829000),
        ):
            d = doc(sym, "2025-12-31", eps, ni, 100000000)
            p = payload(1, "2025-01-01", "2025-12-31", eps, ni, 100000000, common)
            self.assertEqual(f.inspect(d, 1, p, TODAY), (None, []))

    def test_group_income_division_alone_is_not_proof_and_fail_closed(self):
        d = doc("X", "2025-12-31", 0.51, -5100000, 10000000)
        raw = payload(12, "2025-01-01", "2025-12-31", 0.51, -5100000, 10000000)
        self.assertIsNone(f.inspect(d, 12, raw, TODAY)[0])
        self.assertIsNone(f.restore_document(d, TODAY))
        with_common = payload(12, "2025-01-01", "2025-12-31", 0.51, -5100000, 10000000, -5100000)
        for fct in ("CAD", "ADR", "different issuer", "shared", "outside cutoff"):
            bad = deepcopy(d)
            if fct == "CAD":
                bad["currency"] = "CAD"
            if fct == "ADR":
                bad["adrRatio"] = {"epsFactor": 20}
            self.assertIsNone(
                f.inspect(
                    bad,
                    13 if fct == "different issuer" else 12,
                    with_common,
                    "2025-12-31" if fct == "outside cutoff" else TODAY,
                    shared=fct == "shared",
                )[0]
            )

    def test_existing_non_rotation_file_repaired_without_network_or_report_side_effects_on_replay(
        self,
    ):
        with TemporaryDirectory() as tmp:
            out, arc, now = (
                Path(tmp),
                Mock(),
                datetime(2026, 12, 26, tzinfo=timezone.utc),
            )
            d = doc("OLD", "2025-12-31", 1.50, -15000000, 10000000)
            p = out / "OLD.json"
            p.write_text(json.dumps(d))
            src = p.read_bytes()
            arc.company_facts.return_value = payload(
                123, "2025-01-01", "2025-12-31", 1.5, -15000000, 10000000, -15000000
            )
            self.assertEqual(
                f.audit_files(out, {"OLD": "0000000123"}, arc, now, {})["OLD"][0]["reason"],
                "verified-common-loss",
            )
            self.assertEqual(p.read_bytes(), src)
            f.audit_files(
                out,
                {"OLD": "0000000123"},
                arc,
                now,
                {},
                write=lambda path, x: Path(path).write_text(json.dumps(x)),
            )
            after = json.loads(p.read_bytes())
            self.assertEqual(after["annual"]["values"]["epsDiluted"], [-1.5])
            self.assertEqual(after["quality"]["revisions"][0]["old"], 1.5)
            self.assertEqual(f.audit_files(out, {"OLD": "0000000123"}, arc, now, {}), {})

    def test_a_comparative_signed_loss_with_unsigned_numerator_is_not_positive_earnings(self):
        d = doc(
            "PRPL", "2024-12-31", 22.75, -97897000, 4292960, split={"adjusted": True, "events": [["2026-07-20", 0.04]]}
        )
        a = payload(
            1643953,
            "2024-01-01",
            "2024-12-31",
            -0.91,
            -97897000,
            107324000,
            98098000,
            acc="0001213900-25-023815",
            filed="2025-03-14",
        )
        b = payload(1643953, "2024-01-01", "2024-12-31", 0.91, -97897000, 107324000, -98098000)
        for tag, t in b["facts"]["us-gaap"].items():
            for unit, raw in t["units"].items():
                a["facts"]["us-gaap"][tag]["units"][unit].extend(raw)
        self.assertEqual(f.inspect(d, 1643953, a, TODAY)[0]["annual"]["values"]["epsDiluted"], [-22.75])
        # A bona fide positive EPS AND positive common allocation veto a competing loss version.
        a["facts"]["us-gaap"][EPS]["units"]["USD/shares"][0]["val"] = 0.91
        self.assertEqual(f.inspect(d, 1643953, a, TODAY)[1][0]["reason"], "conflicting-common-allocation")

    def test_missing_archived_shares_do_not_synthesize_eps_or_override_a_post_filing_split(self):
        d = doc("X", "2025-12-31", 1.5, -15000000, None)
        raw = payload(12, "2025-01-01", "2025-12-31", -1.5, -15000000, 10000000)
        self.assertEqual(f.inspect(d, 12, raw, TODAY)[0]["annual"]["values"]["epsDiluted"], [-1.5])
        d["split"] = {"adjusted": True, "events": [["2026-07-20", 0.04]]}
        self.assertIsNone(f.inspect(d, 12, raw, TODAY)[0])

    def test_note_discovery_limited_resumable_and_no_request_to_external_host(self):
        cik, acc = "0001800315", "0001193125-26-115922"
        base = f.filing_url(cik, acc)
        index = f'<tr><td>1</td><td>Annual</td><td><a href="/ix?doc={base.removeprefix("https://www.sec.gov")}a.htm">a.htm</a></td><td>10-K</td></tr>'
        self.assertEqual(f.primary_name(index, cik, acc), "a.htm")
        self.assertIsNone(f.primary_name(index.replace("/ix?doc=", "https://example.invalid/"), cik, acc))
        self.assertIsNone(f.primary_name(index.replace("a.htm", "../a.htm"), cik, acc))
        cache = {}
        fetch = Mock(side_effect=f.FetchError("unavailable", 403))
        self.assertEqual(f.load_notes(fetch, cache), {})
        self.assertEqual(fetch.call_count, 1)
        first = fetch.call_args.args[0]
        self.assertEqual(f.load_notes(fetch, cache), {})
        self.assertNotEqual(fetch.call_args.args[0], first)  # an unavailable accession cannot starve the next one
        self.assertEqual(fetch.call_count, 2)

    def test_fresh_source_cannot_erase_a_preexisting_signed_value_without_new_evidence(self):
        import build_financials as fin

        before = doc("TMC", "2025-12-31", -0.83, -319844000, 384512470)
        before["quality"]["revisions"] = [
            {
                "kind": "sign-corrected",
                "period": "annual",
                "end": "2025-12-31",
                "field": "epsDiluted",
                "old": 0.83,
                "new": -0.83,
            }
        ]
        raw = deepcopy(before)
        raw["annual"]["values"].update(epsDiluted=[0.83], epsBasic=[0.83])
        fixed = fin.keep_filed_loss_signs(raw, TODAY, before)
        self.assertEqual(fixed, before)
        self.assertEqual(raw["annual"]["values"]["epsDiluted"], [0.83])  # raw input untouched
        for key, change in (("netIncome", -300000000), ("dilutedShares", 400000000)):
            new = deepcopy(raw)
            new["annual"]["values"][key] = [change]
            self.assertEqual(fin.keep_filed_loss_signs(new, TODAY, before), new)
        changed_filing = deepcopy(raw)
        changed_filing["annual"]["epsFiling"] = [{"accession": "0000000001-26-000001"}]
        self.assertEqual(fin.keep_filed_loss_signs(changed_filing, TODAY, before), changed_filing)
        self.assertEqual(fin.keep_filed_loss_signs(raw, TODAY, None), raw)
