"""A recorded denominator, an independent share count and a co-filed EPS/numerator are all necessary."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import build_financials as fin
import correct_us_eps as daily
import filed_share_units as units
from financial_basis_evidence import COMMON, EPS, SH

CIK, A = "0000354190", "0001628280-26-070650"
START, END, FILED = "2026-07-01", "2026-09-30", "2026-11-05"
NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
CUTOFF = NOW.date().isoformat()
TAG = "ajg:" + units.EXTENSION
URL = units.filing_url(CIK, A, "ajg-20260930.htm")
INDEX = f'<tr><td>1</td><td>10-Q</td><td><a href="{URL.removeprefix("https://www.sec.gov")}">filing</a></td><td>10-Q</td></tr>'


def stock(symbol="AJG", end=END, eps=1.55, net=403000000, shares=259400, period="quarterly"):
    return {"version": 1, "symbol": symbol, "market": "US", "currency": "USD", "annual": {"end": [], "values": {}},
            period: {"end": [end], "values": {"epsDiluted": [eps], "netIncome": [net], units.FIELD: [shares]}}}


def fact(v, a=A, start=START, end=END):
    return {"start": start, "end": end, "accn": a, "filed": FILED, "form": "10-Q", "val": v}


def raw(diluted=None):
    def tag(u, p):
        return {"units": {u: [p]}}
    g = {EPS: tag("USD/shares", fact(1.55)), "NetIncomeLoss": tag("USD", fact(403000000)),
         units.BASIC_SH: tag("shares", fact(256700000))}
    if diluted is not None:
        g[SH] = tag("shares", fact(diluted))
    return {"cik": int(CIK), "facts": {"us-gaap": g, "dei": {units.COVER: tag("shares",
            {k: v for k, v in fact(256400000, end="2026-10-30").items() if k != "start"})}}}


def extension(ctx=CIK, tag=TAG, dim="", unit="xbrli:shares", scale="6", value="259.4"):
    return f'''<xbrli:context id="c"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{ctx}</xbrli:identifier>
{dim}</xbrli:entity><xbrli:period><xbrli:startDate>{START}</xbrli:startDate><xbrli:endDate>{END}</xbrli:endDate>
</xbrli:period></xbrli:context><xbrli:unit id="s"><xbrli:measure>{unit}</xbrli:measure></xbrli:unit>
<tr><td>Weighted average number of common and common equivalent shares outstanding</td>
<td><ix:nonFraction name="{tag}" contextRef="c" unitRef="s" scale="{scale}">{value}</ix:nonFraction></td></tr>'''


def check(doc, facts, originals=None):
    return [units.evidence(doc, c, facts, CIK, CUTOFF, originals) for c in units.candidates(doc)]


class FiledShareTests(TestCase):
    def test_ajg_explicit_diluted_total_not_income_divided_by_eps(self):
        doc, f = stock(), raw()
        original = units.Originals(lambda url: INDEX if url.endswith("-index.htm") else extension(), {})
        p, = check(doc, f, original)
        self.assertEqual((p["reportedShares"], p["reportedTag"], p["numerator"], p["secEnd"], p["url"], p["context"]),
                         (259400000, TAG, 403000000, END, URL, "c"))
        self.assertNotEqual(p["reportedShares"], round(403000000 / 1.55))
        self.assertEqual(list(doc["quarterly"]["values"].values()), [[1.55], [403000000], [259400]])

    def test_bulk_standard_tag_alone_is_not_proof_and_no_original_needed_when_supported(self):
        doc, f = stock(), raw(259400000)
        callback = Mock(side_effect=AssertionError("no original request needed"))
        self.assertEqual(check(doc, f, callback)[0]["reportedShares"], 259400000)
        del f["facts"]["us-gaap"][units.BASIC_SH]
        del f["facts"]["dei"][units.COVER]
        self.assertEqual(check(doc, f, callback), [None])
        self.assertFalse(callback.called)

    def test_numerator_and_independent_counts_do_not_invent_a_diluted_total(self):
        self.assertEqual(check(stock(), raw()), [None])
        f = raw(259400000)
        f["facts"]["us-gaap"][COMMON[0]] = {"units": {"USD": [fact(300000000)]}}
        self.assertEqual(check(stock(), f), [None])

    def test_do_not_mix_accns_or_ytd_ends_and_currency_or_accept_ambiguous_counts(self):
        for tag, c, field, value in [(EPS, "USD/shares", "accn", "0001111111-26-000005"),
                                     (SH, "shares", "start", "2026-01-01"),
                                     ("NetIncomeLoss", "USD", "end", "2026-12-31")]:
            f = raw(259400000)
            f["facts"]["us-gaap"][tag]["units"][c][0][field] = value
            with self.subTest(tag=tag):
                self.assertEqual(check(stock(), f), [None])
        f = raw(259400000)
        f["facts"]["us-gaap"][SH]["units"]["shares"].append(fact(259400))
        self.assertEqual(check(stock(), f), [None])
        f = raw(259400000)
        f["facts"]["us-gaap"][EPS]["units"]["EUR/shares"] = f["facts"]["us-gaap"][EPS]["units"].pop("USD/shares")
        self.assertEqual(check(stock(), f), [None])
        self.assertEqual(check(stock(), {**raw(259400000), "cik": 40}), [None])

    def test_original_context_issuer_tag_dimensions_units_scale_and_stopped_fetch(self):
        for html in [extension(ctx="12345"), extension(unit="iso4217:USD"), extension(tag="demo:OptionsOutstanding"),
                     extension(dim='<xbrldi:explicitMember dimension="Class">A</xbrldi:explicitMember>'),
                     extension(scale="3"), extension(value="1,000")]:
            org = units.Originals(lambda u, body=html: INDEX if u.endswith("-index.htm") else body, {})
            self.assertEqual(check(stock(), raw(), org), [None])
        bad = Mock(side_effect=units.FetchError("SEC declined", 429))
        org = units.Originals(bad, {})
        self.assertEqual(check(stock(), raw(), org), [None])
        self.assertEqual(check(stock(), raw(), org), [None])
        self.assertEqual(bad.call_count, 1)
        self.assertEqual(check(stock(), raw(259400000), org)[0]["reportedShares"], 259400000)

    def test_real_counterexamples_and_accidental_1000_to_one_split_are_unchanged(self):
        # ALLY had a 310:1 IPO split and a common numerator distinct from consolidated net income;
        # ABTC's comparative comes from a different accounting acquirer; BNC 222,782,404 / 1,800.
        for sym, end, eps, ni, shares, period in [
                ("ALLY", "2010-12-31", -1039, 1029000000, 800597, "annual"),
                ("ABTC", "2022-12-31", -546.56, -79057610, 146393, "annual"),
                ("BNC", "2018-09-30", -5.4, -643562, 123768, "quarterly"),
                ("BNC", "2019-09-30", 0, 222023, 237028377, "quarterly"),
                ("BURU", "2025-06-30", -36.81, -12224975, 332087, "quarterly"),
                ("BURU", "2025-09-30", -.20, -22421596, 109741345, "quarterly"),
                ("BIAF", "2023-12-31", -.91, -7937011, 8747509, "annual"),
                ("BIAF", "2024-12-31", -337.4983, -9039831, 26944.6014, "annual"),
                ("CENN", "2021-12-31", -.09, -16421807, 175090266, "annual"),
                ("CENN", "2022-12-31", -250.795, -110088241, 438880.8441, "annual")]:
            d = stock(sym, end, eps, ni, shares, period)
            self.assertEqual(list(units.candidates(d)), [])
        for sym, splits in [("BURU", [["2026-09-02", .025]]), ("BIAF", [["2026-08-24", 1/15]]),
                            ("SPLIT", [["2026-10-01", 1000]])]:
            # Deliberately make all other evidence look like AJG; the basis guard must still win.
            d = stock(sym)
            d["split"] = {"adjusted": True, "events": splits}
            self.assertEqual(check(d, raw(259400000)), [None])
        for k, val in [("foreignReporter", True), ("adrRatio", {"epsFactor": 10}), ("market", "TW"), ("currency", "EUR")]:
            self.assertFalse(list(units.candidates({**stock(), k: val})))

    def test_daily_entry_old_file_no_other_values_changed_idempotent_and_refresh_uses_receipt(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "financials"
            out.mkdir()
            path, d = out / "AJG.json", stock()
            path.write_text(json.dumps(d))
            arc, client = Mock(), Mock()
            arc.company_facts.return_value = raw()
            client.ticker_map.return_value = {"AJG": CIK}
            calls = []
            def fetch(_client, url):
                calls.append(url)
                return INDEX if url.endswith("-index.htm") else extension()
            env = {"ATLAS_FINANCIALS_DIR": str(out), "US_EPS_LEDGER": str(Path(tmp)/"ledger.json")}
            with (patch.object(daily.sec_client, "facts_archive", return_value=arc), patch.object(daily, "load_store", return_value={}),
                  patch.object(daily, "complete", return_value=True), patch.object(daily.sec_client, "SecClient", return_value=client),
                  patch.object(daily, "correct_files", return_value=[]), patch.object(daily.sign, "load_notes", return_value={}),
                  patch.object(daily.sign, "audit_files", return_value={}), patch.object(daily, "fetch_text", side_effect=fetch)):
                daily.main(env)
                corrected = json.loads(path.read_bytes())
                self.assertEqual(len(calls), 2)
                self.assertEqual(corrected["quarterly"]["values"], {**d["quarterly"]["values"], units.FIELD: [259400000]})
                self.assertEqual(corrected["quality"]["revisions"][0]["evidence"]["accession"], A)
                one = path.read_bytes()
                daily.main(env)
                self.assertEqual((path.read_bytes(), len(calls)), (one, 2))
            reverted = deepcopy(corrected)
            reverted["quarterly"]["values"][units.FIELD] = [259400]
            self.assertEqual(fin.keep_filed_loss_signs(reverted, CUTOFF), corrected)
            reverted["quarterly"]["values"]["netIncome"] = [404000000]
            self.assertEqual(fin.keep_filed_loss_signs(reverted, CUTOFF)["quarterly"]["values"][units.FIELD], [259400])

    def test_no_multiclass_or_cross_symbol_double_application(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "AJG.json"
            p.write_text(json.dumps(stock()))
            arc = Mock()
            self.assertEqual(units.audit_files(p.parent, {"AJG": CIK, "AJG-B": CIK}, arc, NOW), [])
            arc.company_facts.assert_not_called()
