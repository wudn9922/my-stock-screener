"""Regressions for SEC cover vs. weighted EPS shares. All examples stay offline."""
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError

from scripts import us_market_cap_basis as b
from scripts import us_market_cap_covers as c

ASOF = "2026-12-30"
ACC = "0000012208-26-000058"
CIK = "0000012208"


def observation(classes, *, effective="2026-10-30", filed="2026-11-04", complete=True):
    return {"cik": CIK, "accession": ACC, "url": b.source(CIK, ACC), "date": effective,
            "filed": filed, "classes": classes, "complete": complete}


def run(quote, obs, **extra):
    return b.reconcile(quote, {"issuers": {str(int(CIK)): {"current": obs, **extra}}},
                       dict.fromkeys(quote, CIK))


class SecMarketCapEvidenceTest(unittest.TestCase):
    def test_class_total_from_two_differently_priced_classes_preserves_class_weight(self):
        # BIO's primary implied count includes both classes. BIO.B is only its own class.
        n, m = 21_832_130, 5_060_815
        q = {"BIO": (345.84, 9_300_656_099, ASOF), "BIO-B": (361.53, 1_829_636_447, ASOF)}
        d = run(q, observation({"BIO": n, "BIO-B": m}))
        total = round(n * 345.84) + round(m * 361.53)
        assert all(x["marketCap"] == total for x in d.values())
        assert sum(x["classCap"] for x in d.values()) == total
        assert d["BIO-B"]["sourceCap"] == q["BIO-B"][1]
        assert b.confirmed(d["BIO-B"], total, 361.53, ASOF)
        assert not b.confirmed(d["BIO-B"], total, 361.53, "2026-12-31")


    def test_both_class_only_prices_are_not_treated_as_two_whole_companies(self):
        n, m = 168_480_849, 290_383_416
        d = run({"BF-A": (28.04, 4_724_203_006, ASOF), "BF-B": (26.98, 7_834_544_564, ASOF)},
                observation({"BF-A": n, "BF-B": m}))
        assert d["BF-A"]["marketCap"] == d["BF-B"]["marketCap"] == round(n * 28.04) + round(m * 26.98)


    def test_primary_alone_or_different_session_or_conflicting_counts_never_promotes(self):
        obs = observation({"BIO": 100, "BIO-B": 30})
        q = {"BIO": (10, 1300, ASOF), "BIO-B": (12, 360, "2026-12-29")}
        for d in (run(q, obs), run({"BIO": q["BIO"]}, obs),
                  run({**q, "BIO-B": (12, 36000, ASOF)}, obs), run(q, obs, conflict=True)):
            assert all(x.get("marketCap") is None for x in d.values())


    def test_reject_dates_origin_and_stale_receipts(self):
        q, obs = {"A": (20, 200, ASOF)}, observation({"A": 10})
        assert run(q, obs)["A"]["status"] == "verified"
        assert not run(q, {**obs, "date": "2025-11-01"})
        assert not run(q, {**obs, "filed": "2027-01-02"})
        assert not run(q, {**obs, "url": "https://invalid.test/R1.htm"})
        assert not run(q, obs, lastFiling="2026-12-15")
        assert not b.confirmed(run(q, obs)["A"], 199, 20, ASOF)


    def test_split_after_stale_vendor_count_needs_exact_pre_post_cover_and_official_event(self):
        prev = observation({"A": 1_000}, effective="2026-08-01", filed="2026-08-08")
        obs = observation({"A": 100})
        q = {"A": (25, 25_000, ASOF)}
        action = {"factor": .1, "effective": "2026-09-23", "filed": "2026-09-23", "accession": ACC}
        assert run(q, obs, prior=prev, action=action)["A"]["marketCap"] == 2_500
        for kwargs in ({}, {"prior": prev}, {"action": action}, {"action": {**action, "factor": .2}, "prior": prev},
                       {"action": action, "prior": prev, "conflict": True}, {"action": action, "prior": prev, "pendingAction": "2026-12-01"}):
            assert "marketCap" not in run(q, obs, **kwargs)["A"]


    def test_official_split_evidence_never_uses_an_annual_period_end_as_effective_date(self):
        obs, ev = observation({"A": 100}), [["2026-09-23", .1]]
        f = {"end": "2026-09-23", "filed": "2026-10-03", "accn": ACC, "val": .1}
        def facts(item):
            return {"cik": int(CIK), "facts": {"us-gaap": {"StockholdersEquityNoteStockSplitConversionRatio1":
                                          {"units": {"pure": [item]}}}}}
        slot = {"current": obs}
        c.actions_from_facts(slot, facts({**f, "start": "2026-01-01"}), ev, ASOF)
        assert "action" not in slot
        c.actions_from_facts(slot, facts(f), ev, ASOF)
        assert slot["action"]["effective"] == "2026-09-23"


    def test_upc_only_exempts_explicit_same_issuer_one_for_one_economics(self):
        obs = {**observation({"RRR": 60}, complete=False), "unlisted": {"Class B common stock": 45}}
        q = {"RRR": (10, 1050, ASOF)}
        clause = ('<ix:nonNumeric name="dei:EntityCentralIndexKey">0000012208</ix:nonNumeric>'
                  '<p>Holders may exchange their LLC Units and an equal number of shares of Class B common stock '
                  'for shares of Class A common stock on a one-for-one basis.</p>')
        for bad in (clause.replace("one-for-one", "three-for-two"), clause.replace("Class B", "Class C"),
                    clause.replace("0000012208", "9999999999"), clause.replace("may exchange", "formerly exchanged"),
                        clause + "<p>LLC units are exchanged for Class A at a four-to-five conversion ratio.</p>",
                        clause + "<p>Units can be exchanged for Class A or Class B depending on the holder.</p>"):
            saved = deepcopy(obs)
            c.corroborate_exchange(saved, bad)
            assert run(q, saved)["RRR"]["status"] == "unconfirmed"
        c.corroborate_exchange(obs, clause)
        result = run(q, obs)["RRR"]
        assert result["status"] == "verified-fully-exchanged" and result["listedShares"] == 60
        assert result["marketCap"] == q["RRR"][1] and result["exchangeUrl"].endswith(ACC + ".txt")


    def test_cover_table_real_style_member_dates_title_and_cofiler_guard(self):
        rows = [["^", "Sep. 30, 2026", "Oct. 30, 2026"], ["Entity Central Index Key", CIK],
                ["Document Type", "10-Q"], ["Class A common stock", "", ""], ["Document Information [Line Items]", ""],
                ["Title of 12(b) Security", "Class A Common Stock"], ["Trading Symbol", "BIO"],
                ["Entity Common Stock, Shares Outstanding", "", "21,832,130"], ["Common Class B [Member]", "", ""],
                ["Document Information [Line Items]", ""], ["Title of 12(b) Security", "Class B Common Stock"],
                ["Trading Symbol", "BIO.B"], ["Entity Common Stock, Shares Outstanding", "", "5,060,815"]]
        meta = {"cik": CIK, "accession": ACC, "filed": "2026-11-04"}
        parser = c.CoverTable()
        parser.feed("<table>" + "".join("<tr>" + "".join("<td>" + v + "</td>" for v in row) + "</tr>" for row in rows) + "</table>")
        obs, err = c.cover_rows(parser.rows, meta, {"BIO", "BIO-B"})
        assert err is None and obs["date"] == "2026-10-30" and obs["classes"] == {"BIO": 21_832_130, "BIO-B": 5_060_815}
        assert c.cover_rows([*rows, ["Entity Central Index Key", "111111"]], meta, {"BIO", "BIO-B"})[0] is None
        assert c.cover_rows([*rows, ["Entity Common Stock, Shares Outstanding", "", "5,000,000"]], meta, {"BIO", "BIO-B"})[0] is None


    def test_sec_two_line_heading_puts_the_dates_one_column_late(self):
        """R1.htm of Williams 0000107263-26-000063: the title cell spans both heading lines."""
        html="""<table><tr><th rowspan="2">Cover - shares</th><th>9 Months Ended</th><th></th></tr>
          <tr><th>Sep. 30, 2026</th><th>Oct. 29, 2026</th></tr>
          <tr><td>Document Type</td><td>10-Q</td><td></td></tr>
          <tr><td>Entity Central Index Key</td><td>0000107263</td><td></td></tr>
          <tr><td>Title of 12(b) Security</td><td>Common Stock, $1.00 par value</td><td></td></tr>
          <tr><td>Trading Symbol</td><td>WMB</td><td></td></tr>
          <tr><td>Entity Common Stock, Shares Outstanding</td><td></td><td>1,250,202,516</td></tr></table>"""
        table=c.CoverTable()
        table.feed(html)
        obs, reason = c.cover_rows(table.rows, {"cik":"107263","accession":"0000107263-26-000063","filed":"2026-11-02"}, {"WMB"})
        assert reason is None and obs["date"] == "2026-10-29" and obs["classes"] == {"WMB": 1250202516} and obs["complete"]

    def test_valuation_binds_own_close_currency_and_date_without_generating_eps(self):
        q = {"A": (30, 300, ASOF)}
        receipt = run(q, observation({"A": 10}))["A"]
        universe = {"fields": ["symbol", "asOf", "close", "marketCap"], "markets":
                    {"US": {"rows": [["A", ASOF, 30, 300]], "marketCapReview": {"A": receipt}}}}
        passed = {"A": {"price": 30, "currency": "USD", "priceDate": ASOF, "eps": 2}}
        b.valuation_counts(universe, passed, ASOF)
        assert passed["A"]["filedClassShares"] == 10 and passed["A"]["eps"] == 2
        for extra in ({"price": 30.1}, {"currency": "EUR"}, {"priceDate": "2026-12-29"}):
            missed = {"A": {"price": 30, "priceDate": ASOF, "currency": "USD", **extra}}
            b.valuation_counts(universe, missed, ASOF)
            assert "filedClassShares" not in missed["A"]


    def test_original_inline_ties_share_unit_date_and_issuer_when_rendered_cover_is_split(self):
        from scripts import us_market_cap_inline as ix
        def ctx(id_, member, end, cik=CIK):
            dims = ("<xbrldi:explicitMember dimension='us-gaap:StatementClassOfStockAxis'>us-gaap:" + member
                    + "</xbrldi:explicitMember>") if member else ""
            return (f"<xbrli:context id='{id_}'><xbrli:entity><xbrli:identifier>{cik}</xbrli:identifier>"
                    f"<xbrli:segment>{dims}</xbrli:segment></xbrli:entity><xbrli:period>"
                    f"<xbrli:instant>{end}</xbrli:instant></xbrli:period></xbrli:context>")
        def field(metric, ref, value, unit=""):
            tag = "ix:nonfraction" if unit else "ix:nonnumeric"
            return f"<{tag} name='dei:{metric}' contextRef='{ref}' {unit}>{value}</{tag}>"
        raw = ctx("co", "", "2026-10-31") + field("DocumentType", "co", "10-K")
        raw += "<xbrli:unit id='share'><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>"
        for s, qty, member, label in (("HEI", "55,309,782", "CommonStockMember", "Common Stock"),
                                      ("HEI.A", "84,548,178", "CommonClassAMember", "Class A Common Stock")):
            raw += ctx(s, member, "2026-12-14") + field("TradingSymbol", s, s) + field("Security12bTitle", s, label)
            raw += field("EntityCommonStockSharesOutstanding", s, qty, "unitRef='share'")
        f = {"cik": CIK, "accession": ACC, "filed": "2026-12-17"}
        obs = ix.filed_issuer(raw, f, {"HEI", "HEI-A"})
        assert obs["classes"] == {"HEI": 55_309_782, "HEI-A": 84_548_178} and obs["complete"]
        assert b.admissible(obs, ASOF)
        assert ix.filed_issuer(raw.replace("xbrli:shares", "iso4217:USD"), f, {"HEI", "HEI-A"}) is None
        assert ix.filed_issuer(raw.replace(CIK, "999"), f, {"HEI", "HEI-A"}) is None


    def test_ads_title_without_proved_ordinary_and_depositary_pair_never_exempts(self):
        from scripts.us_market_cap_inline import ads_equivalent
        text = ("As of July 31, 2026, 1,478,124,405 ordinary shares were outstanding, of which "
                "752,892,166 ordinary shares were held in the form of 57,914,782 American Depositary Shares, each representing 13 ordinary shares")
        points = {("2026-07-31", 1_478_124_405)}
        assert ads_equivalent(text, points, "American Depositary Shares")[2] == 13
        assert ads_equivalent(text, points, "Common stock") is None
        assert ads_equivalent(text.replace("each representing 13", "each representing 10"), points, "American Depositary Shares") is None
        assert ads_equivalent(text, {("2026-07-31", 57_914_782)}, "American Depositary Shares") is None


    def test_unconfirmed_later_split_veto_even_when_bulk_unavailable(self):
        old = observation({"A": 10})
        slot = {"current": old}
        c.actions_from_facts(slot, None, [["2026-12-21", .1]], ASOF)
        assert slot.get("pendingAction") == "2026-12-21" and "action" not in slot
        assert run({"A": (20, 200, ASOF)}, old, pendingAction=slot["pendingAction"])["A"]["reason"] == "action-after-cover"

    def test_missing_inputs_and_rate_limit_preserve_all_cached_receipts(self):
        original={"issuers": {"999": {"seen": {"old": "known"}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            block=lambda _: (_ for _ in ()).throw(AssertionError("must not be read"))
            assert c.scan(path, deepcopy(original), ASOF, block, 8, block) == (0, 0)
            (path/"fundamentals").mkdir()
            (path/"financials").mkdir()
            (path/"fundamentals/us-market-progress.json").write_text(json.dumps({"tickerMap":{"FIRST":"1","SECOND":"2"}}))
            (path/"universe.json").write_text(json.dumps({"fields":["symbol","marketCap","close"],"markets":{"US":{"rows":[["FIRST",200,2],["SECOND",50,1]]}}}))
            for i,symbol in enumerate(("FIRST","SECOND"),1):
                filing={"cik":str(i),"accession":f"{i:010d}-26-000001","filed":"2026-12-20","form":"10-Q"}
                # Implied shares are far from the statement's: this is what earns a request.
                (path/"financials"/(symbol+".json")).write_text(json.dumps({"currency":"USD","quarterly":{
                    "end":["2026-09-30"],"values":{"dilutedShares":[10]},"epsFiling":[filing]}}))
            for code in (403,429):
                calls=[]
                def deny(f, code=code, calls=calls):
                    calls.append(f["cik"])
                    raise HTTPError("https://www.sec.gov",code,"denied",{},None)
                working=deepcopy(original)
                assert c.scan(path, working, ASOF, deny, 8, block) == (0, 0)
                assert len(calls) == 1 and working == original
            tried=[]
            def slow(f):
                tried.append(f["cik"])
                if f["cik"] == "1":
                    raise TimeoutError
                return b""  # unreadable page: reviewed, never retried
            working=deepcopy(original)
            c.scan(path, working, ASOF, slow, 8, lambda _: None)
            assert tried == ["1", "2"] and set(working["issuers"]) == {"999", "2"}
            c.scan(path, working, ASOF, slow, 8, lambda _: None)
            assert tried == ["1", "2", "1"]
            # A lone class that agrees with its statements has nothing to prove.
            agreed={"currency":"USD","quarterly":{"end":["2026-09-30"],"values":{"dilutedShares":[100]},"epsFiling":[
                {"cik":"1","accession":"0000000001-26-000001","filed":"2026-12-20","form":"10-Q"}]}}
            (path/"financials/FIRST.json").write_text(json.dumps(agreed))
            c.scan(path, working, ASOF, slow, 8, lambda _: None)
            assert tried == ["1", "2", "1"]

    def test_ticker_change_reuses_current_sec_directory_not_previous_company(self):
        old = {"USED": "0000012208", "LIVE": "4"}
        raw = {"0": {"ticker": "USED", "cik_str": 567}, "1": {"ticker": "LIVE", "cik_str": 4}}
        receipt = c.directory_changes(raw, {"USED", "LIVE"}, old, "2026-12-29")
        assert receipt["changes"] == {"USED": ["12208", "567", "2026-12-29"]}
        refreshed = c.directory_changes(raw, {"USED", "LIVE"}, old, "2026-12-31", receipt)
        assert b.issuer_on("USED", old, {"directory": refreshed}, "2026-12-30") == "567"
        assert b.issuer_on("USED", old, {"directory": receipt}, ASOF) == "567"
        assert b.issuer_on("USED", old, {"directory": receipt}, "2026-12-27") == "12208"
        assert not b.reconcile({"USED": (10, 100, ASOF)}, {"directory": receipt, "issuers": {
            "12208": {"current": observation({"USED": 10})}}}, old)
        assert c.directory_changes({"0": raw["0"]}, {"USED", "LIVE"}, old, ASOF) is None
        extra = {**raw, "2": {"ticker": "USED", "cik_str": 742}}
        ambiguous = c.directory_changes(extra, {"USED", "LIVE"}, old, ASOF)
        assert b.issuer_on("USED", old, {"directory": ambiguous}, ASOF) is None
