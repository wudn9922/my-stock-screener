import csv
import io
import zipfile
from datetime import date
from email.message import Message
from urllib.error import HTTPError

import pytest

from scripts import taifex_retail_source as source


ANCHOR = date(2026, 12, 11)
PREVIOUS = date(2026, 12, 10)
EXPIRIES = ["202612", "202701", "202702", "202703", "202706", "202709"]
INTEREST = {
    "TMF": [67402, 19906, 1865, 2903, 1075, 1455],
    "MTX": [26841, 5823, 424, 596, 367, 226],
}
# Public TAIFEX 2026/12/11 source counts (自營商, 投信, 外資及陸資).
# https://www.taifex.com.tw/cht/3/futContractsDate?queryDate=2026%2F12%2F11
# https://www.taifex.com.tw/cht/3/futDailyMarketReport?queryDate=2026%2F12%2F11&commodity_id=TMF&MarketCode=0
INSTITUTIONAL = {
    "TMF": [(3648, 51448), (0, 0), (6136, 6123)],
    "MTX": [(4902, 3011), (95, 156), (6235, 4658)],
}


def _encode(cols, rows):
    buffer = io.StringIO(newline="")
    w = csv.writer(buffer)
    w.writerow(cols)
    w.writerows(rows)
    return buffer.getvalue().encode("cp950")


def _market_row(day, sym, expiry, oi, *, phase="一般", settlement=36522):
    return [
        day.strftime("%Y/%m/%d"), sym, expiry, "-", "-", "-", "-", "-", "-", "0",
        settlement, oi, "-", "-", "-", "-", "", phase, "999999", "",
    ]


def _market(sym, day=ANCHOR, *, expired=()):
    records = [
        _market_row(day, sym, expiry, oi, settlement=0 if expiry in expired else 36522)
        for expiry, oi in zip(EXPIRIES, INTEREST[sym], strict=True)
    ]
    if sym == "MTX":
        records += [_market_row(day, sym, "202612W4", 12, settlement=0 if "202612W4" in expired else 36522)]
    return records + [
        _market_row(day, sym, "202612", "-", phase="盤後", settlement="-"),
        _market_row(day, sym, "202612/202701", "-", settlement="-"),
    ]


def _institution(sym, day=ANCHOR):
    return [
        [
            day.strftime("%Y/%m/%d"), source.PRODUCTS[sym][1], actor, "123", "1", "999", "1", "-876", "0",
            long, "0", short, "0", long - short, "0",
        ]
        for actor, (long, short) in zip(
            ("自營商", "投信", "外資及陸資"), INSTITUTIONAL[sym], strict=True
        )
    ]


def _paired(day=ANCHOR, *, expired=()):
    market, inst = {}, {}
    for sym in source.PRODUCTS:
        market.update(source.parse_market_csv(
            _encode(source.MARKET_COLUMNS, _market(sym, day, expired=expired)), day, day, product=sym
        ))
        inst.update(source.parse_institution_csv(
            _encode(source.INSTITUTION_COLUMNS, _institution(sym, day)), day, day, sym
        ))
    return market, inst


def test_taifex_anchor_via_real_source_parsers_and_same_scopes(monkeypatch):
    """Exercise the ranged downloader, product codes and real 2026-12-11 counts."""
    calls = []

    def download(endpoint, params):
        calls.append((endpoint, params))
        assert params["queryStartDate"] == params["queryEndDate"] == "2026/12/11"
        if endpoint == "futDataDown":
            return _encode(source.MARKET_COLUMNS, _market(params["commodity_id"]))
        sym = {"TMF": "TMF", "MXF": "MTX"}[params["commodityId"]]
        return _encode(source.INSTITUTION_COLUMNS, _institution(sym))

    monkeypatch.setattr(source, "_fetch", download)
    positions = source.fetch_range(ANCHOR, ANCHOR, previous_session=PREVIOUS, today=ANCHOR)[ANCHOR]
    assert len(calls) == 4
    assert positions["TMF"] == {"totalOi": 94606, "institutionalLong": 9784, "institutionalShort": 57571}
    assert positions["MTX"] == {"totalOi": 34289, "institutionalLong": 11232, "institutionalShort": 7825}
    # Retain separately checked expectations rather than comparing production to itself.
    for sym, expected in (("TMF", 50.51), ("MTX", -9.94)):
        p = positions[sym]
        rl = p["totalOi"] - p["institutionalLong"]
        rs = p["totalOi"] - p["institutionalShort"]
        assert round(100 * (rl - rs) / p["totalOi"], 2) == expected


def test_final_settlement_excludes_only_expiring_contracts_from_matching_oi():
    expiry = date(2026, 12, 16)
    market, inst = _paired(expiry, expired=["202612"])
    # Smaller, arbitrary post-expiry institutional positions isolate denominator behavior.
    inst[expiry, "TMF"] = 2000, 9000
    inst[expiry, "MTX"] = 2000, 1000
    market[expiry, "MTX"]["202612W5"] = (36522, 0)
    positions = source.combine_positions(market, inst, previous_session=date(2026, 12, 15))[expiry]
    assert positions["TMF"]["totalOi"] == 94606 - 67402
    assert positions["MTX"]["totalOi"] == 34289 - 26841  # Still includes 12 MTXW4.

    weekly_expiry = date(2026, 12, 23)
    market, inst = _paired(weekly_expiry, expired=["202612W4"])
    # Next trading day after monthly expiry, the near month rolls forward.
    for sym in source.PRODUCTS:
        market[weekly_expiry, sym].pop("202612")
        market[weekly_expiry, sym]["202712"] = (36522, 1000)
        inst[weekly_expiry, sym] = (1000, 1000)
    market[weekly_expiry, "MTX"]["202612W5"] = (36522, 5)
    market[weekly_expiry, "MTX"]["202701W1"] = (36522, 0)
    result = source.combine_positions(market, inst, previous_session=date(2026, 12, 22))
    assert result[weekly_expiry]["MTX"]["totalOi"] == 34289 - 26841 + 1000 - 12 + 5


def test_zero_settlement_outside_expiry_window_does_not_discard_oi():
    market, inst = _paired(expired=["202612"])
    with pytest.raises(source.SourceError, match="Settlement marker disagrees"):
        source.combine_positions(market, inst, previous_session=PREVIOUS)


def test_partial_sources_and_impossible_oi_fail_closed():
    market, inst = _paired()
    inst[ANCHOR, "TMF"] = 100000, 0
    with pytest.raises(source.SourceError, match="impossible"):
        source.combine_positions(market, inst, previous_session=PREVIOUS)
    inst.pop((ANCHOR, "TMF"))
    with pytest.raises(source.SourceError, match="dates/products disagree"):
        source.combine_positions(market, inst, previous_session=PREVIOUS)
    market.pop((ANCHOR, "TMF"))
    with pytest.raises(source.SourceError, match="Missing futures product"):
        source.combine_positions(market, inst, previous_session=PREVIOUS)


def test_omitted_monthly_or_referenced_weekly_cannot_shrink_denominator():
    market, inst = _paired()
    market[ANCHOR, "MTX"].pop("202709")
    with pytest.raises(source.SourceError, match="unexpected MTX strip"):
        source.combine_positions(market, inst, previous_session=PREVIOUS)
    rows = _market("MTX")
    rows.remove(next(row for row in rows if row[2] == "202612W4"))
    rows.append(_market_row(ANCHOR, "MTX", "202612W4", "-", phase="盤後", settlement="-"))
    with pytest.raises(source.SourceError, match="referenced but missing"):
        source.parse_market_csv(_encode(source.MARKET_COLUMNS, rows), ANCHOR, ANCHOR, product="MTX")


@pytest.mark.parametrize(
    ("alter", "message"),
    [
        (lambda r: r.append(r[0][:]), "Duplicate"),
        (lambda r: r[0].__setitem__(17, "夜盤"), "Unknown TAIFEX trading phase"),
        (lambda r: r[0].__setitem__(11, "-"), "Invalid TAIFEX contract count"),
        (lambda r: r[0].__setitem__(2, "bad-expiry"), "Unexpected TMF expiry"),
        (lambda r: r[0].__setitem__(0, "2026/12/10"), "outside its download scope"),
        (lambda r: r[0].__setitem__(1, "MTX"), "Unexpected product"),
        (lambda r: r[-1].__setitem__(11, "100"), "Unexpected night/spread open interest"),
    ],
)
def test_malformed_and_duplicate_market_rows_rejected(alter, message):
    rows = _market("TMF")
    alter(rows)
    with pytest.raises(source.SourceError, match=message):
        source.parse_market_csv(_encode(source.MARKET_COLUMNS, rows), ANCHOR, ANCHOR, product="TMF")


def test_missing_institution_group_and_changed_header_rejected():
    with pytest.raises(source.SourceError, match="Incomplete institutional groups"):
        source.parse_institution_csv(
            _encode(source.INSTITUTION_COLUMNS, _institution("TMF")[:-1]), ANCHOR, ANCHOR, "TMF"
        )
    fields = list(source.MARKET_COLUMNS)
    fields[11] = "成交量"
    with pytest.raises(source.SourceError, match="CSV schema"):
        source.parse_market_csv(_encode(fields, _market("MTX")), ANCHOR, ANCHOR, product="MTX")


def test_explicit_non_trading_response_is_not_confused_with_unexpected_html():
    day = date(2026, 12, 12)
    assert source.parse_institution_csv(
        '<!DOCTYPE HTML><script>alert("查無資料");</script>'.encode(), day, day, "MTX"
    ) == {}
    assert source.parse_market_csv(_encode(source.MARKET_COLUMNS, []), day, day, product="MTX") == {}
    with pytest.raises(source.SourceError, match="CSV schema"):
        source.parse_institution_csv(b"<html>access denied</html>", day, day, "MTX")



def test_delayed_settlement_and_silent_omission_of_one_weekly_contract():
    # Lunar New Year closure: W5's nominal 1/29 expiry fell on a closed day.
    # TAIFEX delivery archive reports 202501W5 on 2/3, and W2 promptly lists
    # on the same session. There are 3 weeklies on that session, not 2.
    day, previous = date(2025, 2, 3), date(2025, 1, 22)
    months = ("202502", "202503", "202504", "202506", "202509", "202512")
    market = {(day, sym): {m: (20000, 100) for m in months} for sym in source.PRODUCTS}
    inst = {(day, sym): (90, 180) for sym in source.PRODUCTS}
    market[day, "MTX"].update({"202501W5": (0, 209), "202502W1": (20000, 30), "202502W2": (20000, 40)})
    result = source.combine_positions(market, inst, previous_session=previous)
    assert result[day]["MTX"]["totalOi"] == 670
    market[day, "MTX"]["202501W5"] = (20000, 209)
    with pytest.raises(source.SourceError, match="Settlement marker disagrees"):
        source.combine_positions(market, inst, previous_session=previous)
    market[day, "MTX"]["202501W5"] = (0, 209)
    # The absent W2 has no remaining spread/night reference; still reject.
    market[day, "MTX"].pop("202502W2")
    with pytest.raises(source.SourceError, match="missing .*202502W2"):
        source.combine_positions(market, inst, previous_session=previous)


def test_annual_archive_parsing_does_not_skip_taifex_legacy_eof_or_bad_archives():
    raw = _encode(source.MARKET_COLUMNS, _market("TMF")) + b"\x1a"
    zip_file = io.BytesIO()
    with zipfile.ZipFile(zip_file, "w") as z:
        z.writestr("2026_fut.csv", raw)
    body = source._archive_csv(zip_file.getvalue(), 2026)
    assert len(source.parse_market_csv(body, ANCHOR, ANCHOR, archive_year=2026)[ANCHOR, "TMF"]) == 6
    with pytest.raises(source.SourceError, match="Unexpected TAIFEX annual archive"):
        source._archive_csv(zip_file.getvalue(), 2025)



def test_source_retries_a_transient_timeout_but_not_rate_limit_or_denial(monkeypatch):
    class Response(io.BytesIO):
        def geturl(self):
            return source.BASE + "/futDataDown"

    calls, pauses = [], []

    def transient(request, **_opts):
        calls.append(request)
        if len(calls) == 1:
            raise TimeoutError("network timeout")
        return Response(b"sample")

    monkeypatch.setattr(source, "urlopen", transient)
    monkeypatch.setattr(source.time, "sleep", pauses.append)
    assert source._fetch("futDataDown", {}) == b"sample"
    assert len(calls) == 2 and pauses == [2]

    def refused(request, **_opts):
        calls.append(request)
        raise HTTPError(request.full_url, 429, "Too Many Requests", Message(), None)

    monkeypatch.setattr(source, "urlopen", refused)
    with pytest.raises(source.SourceError, match="429"):
        source._fetch("futDataDown", {})
    assert len(calls) == 3 and pauses == [2]


@pytest.mark.parametrize(("status", "retry_after"), [(403, None), (429, None), (503, "240")])
def test_no_immediate_retry_if_denied_rate_limited_or_server_requests_wait(monkeypatch, status, retry_after):
    calls = []

    def delay(request, **_opts):
        calls.append(request)
        headers = Message()
        if retry_after is not None:
            headers["Retry-After"] = retry_after
        raise HTTPError(request.full_url, status, "declined", headers, None)

    monkeypatch.setattr(source, "urlopen", delay)
    monkeypatch.setattr(source.time, "sleep", lambda *_: pytest.fail("Immediate retry isn't allowed"))
    with pytest.raises(source.SourceError, match=str(status)):
        source._fetch("futDataDown", {})
    assert len(calls) == 1


def test_source_one_503_recovers_and_unexpected_schema_does_not_retry(monkeypatch):
    class Response(io.BytesIO):
        def geturl(self):
            return source.BASE + "/futDataDown"

    calls, pauses = [], []

    def load(request, **_opts):
        calls.append(request)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 503, "temporarily unavailable", Message(), None)
        return Response(b"wrong,header")

    monkeypatch.setattr(source, "urlopen", load)
    monkeypatch.setattr(source.time, "sleep", pauses.append)
    with pytest.raises(source.SourceError, match="CSV schema"):
        source.fetch_range(ANCHOR, ANCHOR, previous_session=PREVIOUS, today=ANCHOR)
    assert len(calls) == 2 and pauses == [2]


def test_persistent_timeout_preserves_prior_bytes_with_production_fetch(monkeypatch, tmp_path):
    from scripts import build_taifex_retail as builder

    calls, pauses = [], []

    def timeout(request, **_opts):
        calls.append(request)
        raise TimeoutError("network timeout")

    monkeypatch.setattr(source, "urlopen", timeout)
    monkeypatch.setattr(source.time, "sleep", pauses.append)
    output = tmp_path / "report.json"
    first, next_day = date(2024, 7, 29), date(2024, 7, 30)
    prior = {first: {sym: {"totalOi": 10, "institutionalLong": 1, "institutionalShort": 3}
                     for sym in source.PRODUCTS}}
    assert builder.refresh(output, first, fetch=lambda *_: prior, calendar_sessions=lambda _: [first]) == "updated"
    original = output.read_bytes()
    with pytest.raises(source.SourceError, match="network timeout"):
        builder.refresh(output, next_day, calendar_sessions=lambda _: [first, next_day])
    assert output.read_bytes() == original
    assert len(calls) == 2 and pauses == [2]
