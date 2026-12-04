import json
from datetime import datetime, timezone

import pytest

from scripts.build_tw_monthly_revenue import build, mops_url, parse_mops_csv, run, MAX_SAFE_INTEGER, SOURCES
from scripts.output_guard import OutputRejected


def row(code, month="11510", revenue="120", prior="100", year="100"):
    return {
        "公司代號": code, "資料年月": month, "營業收入-當月營收": revenue,
        "營業收入-上月營收": prior, "營業收入-去年當月營收": year,
    }


def sources(month="11510"):
    return {
        "TW": [row("2330", month), row("2317", month)] + [
            row(str(3000 + i), month) for i in range(18)
        ],
        "TWO": [row("6488", month)],
    }


NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


def test_cold_start_and_monthly_merge():
    old = build(sources("11508"), now=NOW)
    assert old["asOf"] == "2026-08"
    assert old["items"]["2330.TW"]["yoy3"] is None
    rows = old["items"]["2330.TW"]["rows"]
    assert [r["month"] for r in rows] == ["2025-08", "2026-07", "2026-08"]
    assert rows[-1]["revenue"] == 120000
    assert rows[-1]["mom"] == rows[-1]["yoy"] == 20
    second = build(sources("11509"), old, now=NOW)
    third = build(sources(), second, now=NOW)
    assert third["items"]["2330.TW"]["yoy3"] == 20
    corrected = sources()
    corrected["TW"][0]["營業收入-當月營收"] = "150"
    revised = build(corrected, third, now=NOW)
    assert revised["items"]["2330.TW"]["rows"][-1]["revenue"] == 150000
    assert revised["items"]["2330.TW"]["yoy3"] == 30
    assert len({r["month"] for r in revised["items"]["2330.TW"]["rows"]}) == len(revised["items"]["2330.TW"]["rows"])


def test_threshold_inclusive_and_preserve_unreported_stock():
    old = build(sources("11509"), now=NOW)
    exact = sources()
    exact["TW"] = exact["TW"][:17]
    result = build(exact, old, now=NOW)
    assert result["items"]["3017.TW"]["rows"][-1]["month"] == "2026-09"
    exact["TW"].pop()
    # First appearance of a month is not compared to last month's complete cohort.
    assert build(exact, old, now=NOW)["coverageByMarket"]["TW"]["reported"] == 16
    # A same-month response may retain 85%, but may not drop below that.
    full = build(sources(), old, now=NOW)
    exact["TW"] = sources()["TW"][:17]
    build(exact, full, now=NOW)
    exact["TW"].pop()
    with pytest.raises(OutputRejected, match="retention"):
        build(exact, full, now=NOW)


@pytest.mark.parametrize("failure", [
    "anchor", "empty", "duplicate", "duplicate_malformed", "nan", "multiple_malformed",
    "all_malformed", "invalid_symbol", "month", "regress",
])
def test_rejected_publication_preserves_bytes(tmp_path, failure):
    output = tmp_path / "monthly.json"
    old = build(sources(), now=NOW)
    output.write_text(json.dumps(old))
    before = output.read_bytes()
    new = sources()
    if failure == "anchor":
        new["TW"].pop(0)
    elif failure == "empty":
        new["TWO"] = []
    elif failure == "duplicate":
        new["TW"].append(new["TW"][0])
    elif failure == "duplicate_malformed":
        new["TW"][2] = row("3000", revenue="bad")
        new["TW"].append(row("3000"))
    elif failure == "nan":
        new["TW"][0] = row("2330", revenue="NaN")
    elif failure == "multiple_malformed":
        new["TW"][2:4] = [row("3000", revenue="bad"), row("3001", prior="bad")]
    elif failure == "all_malformed":
        new["TWO"] = [row("6488", revenue="bad")]
    elif failure == "invalid_symbol":
        new["TW"][2] = row("bad", revenue="bad")
    elif failure == "month":
        new["TWO"][0]["資料年月"] = "11513"
    elif failure == "regress":
        new = sources("11508")
    with pytest.raises(OutputRejected):
        run(output, fetch=lambda url: new[next(k for k, v in SOURCES.items() if v == url)])
    assert output.read_bytes() == before


def test_zero_revenue_is_not_missing():
    data = sources()
    data["TW"][0] = row("2330", revenue="0", year="0")
    result = build(data, now=NOW)
    last = result["items"]["2330.TW"]["rows"][-1]
    assert last["revenue"] == 0
    assert last["yoy"] is None
    assert last["mom"] == -100


def test_official_signed_revenue_round_trips_through_workflow_output(tmp_path):
    data = sources()
    # Official 6901 October 2026 amounts; September/August comparison data below is synthetic.
    data["TW"].extend([
        row("6901", revenue="-689729", prior="341457", year="-125906"),
        row("6901", "11509", revenue="341457", prior="-1,000", year="100"),
    ])
    august = sources("11508")
    august["TW"].append(row("6901", "11508", revenue="-1000", year="100"))
    output = tmp_path / "monthly.json"
    output.write_text(json.dumps(build(august, now=NOW)), encoding="utf-8")

    def fetch(url):
        return data[next(k for k, v in SOURCES.items() if v == url)]

    item = run(output, fetch=fetch)["items"]["6901.TW"]
    assert item["rows"][-1] == {
        "month": "2026-10", "revenue": -689729000, "priorMonthRevenue": 341457000,
        "priorYearRevenue": -125906000, "reported": True, "mom": -301.995859, "yoy": None,
    }
    assert item["rows"][-2]["priorMonthRevenue"] == -1000000
    assert item["rows"][-2]["mom"] is None
    assert item["yoy3"] is None  # non-positive sum of prior-year comparisons
    assert next(r for r in item["rows"] if r["month"] == "2025-10")["revenue"] == -125906000
    assert json.loads(output.read_text(encoding="utf-8"))["items"]["6901.TW"] == item
    assert run(output, fetch=fetch)["items"]["6901.TW"] == item


def test_single_malformed_nonanchor_keeps_last_good_values_and_is_logged(capsys):
    original = build(sources(), now=NOW)
    data = sources()
    data["TW"][2] = row("3000", year="1,2")
    result = build(data, original, now=NOW)
    assert result["items"]["3000.TW"] == original["items"]["3000.TW"]
    assert result["coverageByMarket"]["TW"]["reported"] == 19
    log = capsys.readouterr().err
    assert "excluding 1/20 malformed rows" in log
    assert "3000.TW 2026-10 (營業收入-去年當月營收)" in log
    assert "3000.TW" not in build(data, now=NOW)["items"]


@pytest.mark.parametrize("sign", ["", "-"])
def test_source_amount_safe_integer_limits(sign):
    data = sources()
    data["TW"][0] = row("2330", revenue=sign + str(MAX_SAFE_INTEGER // 1000))
    result = build(data, now=NOW)
    assert abs(result["items"]["2330.TW"]["rows"][-1]["revenue"]) <= MAX_SAFE_INTEGER
    data["TW"][0] = row("2330", revenue=sign + str(MAX_SAFE_INTEGER // 1000 + 1))
    with pytest.raises(OutputRejected, match="safe integer"):
        build(data, now=NOW)


@pytest.mark.parametrize("key", ["revenue", "priorMonthRevenue", "priorYearRevenue"])
@pytest.mark.parametrize("value", [-MAX_SAFE_INTEGER - 1, MAX_SAFE_INTEGER + 1, True, 1.5])
def test_previous_snapshot_rejects_unsafe_amounts(key, value):
    data = sources()
    old = build(data, now=NOW)
    old["items"]["2330.TW"]["rows"][-1][key] = value
    with pytest.raises(OutputRejected, match="invalid comparison|invalid previous revenue"):
        build(data, old, now=NOW)


def test_rollover_partial_mixed_growing_and_shrink(capsys):
    old = build(sources("11509"), now=NOW)
    current = sources()
    old_rows = sources("11509")["TW"]
    # The anchors have not yet reported in the new month; old and new rows coexist.
    partial = {"TW": current["TW"][2:8] + old_rows[:2] + old_rows[8:],
               "TWO": sources("11509")["TWO"]}
    first = build(partial, old, now=NOW)
    assert first["asOf"] == "2026-10"
    assert first["coverage"] == {"month": "2026-10", "reported": 6, "expected": 21}
    assert first["coverageByMarket"]["TW"]["expected"] == 20
    assert first["items"]["2330.TW"]["rows"][-1]["month"] == "2026-09"
    assert first["items"]["2330.TW"]["yoy3"] is None
    assert first["items"]["3000.TW"]["rows"][-1]["month"] == "2026-10"
    # The same symbol can have both months in one response. Actual historical rows win.
    day2 = {"TW": current["TW"][:18] + old_rows[17:], "TWO": current["TWO"]}
    second = build(day2, first, now=NOW)
    assert second["coverageByMarket"]["TW"] == {"month": "2026-10", "reported": 18, "expected": 20}
    assert second["coverage"] == {"month": "2026-10", "reported": 19, "expected": 21}
    day3 = {"TW": current["TW"][:19] + old_rows[19:], "TWO": current["TWO"]}
    third = build(day3, second, now=NOW)
    assert third["coverageByMarket"]["TW"]["reported"] == 19
    with pytest.raises(OutputRejected, match="retention"):
        build({"TW": current["TW"][:10] + old_rows[10:], "TWO": current["TWO"]}, third, now=NOW)
    # Old rows (including stale invalid amounts) never overwrite the retained history.
    ancient = row("2330", "11508", revenue="invalid")
    with_old = {"TW": day3["TW"] + [ancient], "TWO": day3["TWO"]}
    assert build(with_old, third, now=NOW) == third
    assert "ignored 1 rows older than 2026-09" in capsys.readouterr().out


def test_new_month_first_row_without_anchors_and_legacy_coverage():
    old = build(sources("11509"), now=NOW)
    old.pop("coverage")
    old.pop("coverageByMarket")
    one = {"TW": [row("3000")], "TWO": sources()["TWO"]}
    result = build(one, old, now=NOW)
    assert result["coverageByMarket"]["TW"] == {"month": "2026-10", "reported": 1, "expected": 20}
    assert result["items"]["2330.TW"]["rows"][-1]["month"] == "2026-09"
    # Once reported in the same month, an anchor must remain even with enough other rows.
    full = build(sources(), result, now=NOW)
    no_anchor = sources()
    no_anchor["TW"].pop(0)
    with pytest.raises(OutputRejected, match="anchor"):
        build(no_anchor, full, now=NOW)


def test_next_month_preserves_baseline_if_previous_month_incomplete():
    old = build(sources("11509"), now=NOW)
    partial = build({"TW": sources()["TW"][:6], "TWO": sources()["TWO"]}, old, now=NOW)
    following = build(sources("11511"), partial, now=NOW)
    assert following["coverageByMarket"]["TW"]["expected"] == 20


DECEMBER = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)  # Dec 1 in Taipei
MOPS_HEADER = "資料年月,公司代號,公司名稱,營業收入-當月營收,營業收入-上月營收,營業收入-去年當月營收"


def mops_csv(*lines, encoding="utf-8-sig"):
    return ("\r\n".join([MOPS_HEADER, *lines]) + "\r\n").encode(encoding)


def test_mops_early_reports_advance_only_confirmed_issuers_and_preserve_true_zero():
    official = sources()
    tw = parse_mops_csv(mops_csv(
        '11511,2330,台積電,"1,200",100,110',
        "11511,2317,鴻海,尚未申報,--,--",
        "11511,3000,港灣,0,100,100", encoding="cp950"), "TW", "2026-11")
    otc = parse_mops_csv(mops_csv("11511,6488,環球晶,-2,100,---"), "TWO", "2026-11")
    old = build(official, now=NOW)
    new = build(official, old, now=DECEMBER, mops_by_market={"TW": tw, "TWO": otc})
    assert new["asOf"] == "2026-11"
    assert new["coverage"] == {"month": "2026-11", "reported": 3, "expected": 21}
    assert new["items"]["2330.TW"]["asOf"] == "2026-11"
    assert new["items"]["2330.TW"]["rows"][-1]["revenue"] == 1200000
    assert new["items"]["2330.TW"]["rows"][-1]["source"] == "MOPS"
    assert new["items"]["3000.TW"]["rows"][-1]["revenue"] == 0
    assert new["items"]["6488.TWO"]["rows"][-1]["revenue"] == -2000
    assert new["items"]["6488.TWO"]["rows"][-1]["priorYearRevenue"] is None
    assert new["items"]["2317.TW"]["asOf"] == "2026-10"
    assert not any(row["month"] == "2026-11" for row in new["items"]["2317.TW"]["rows"])
    assert new["items"]["2317.TW"]["yoy3"] is None

    # A failed/empty MOPS poll the next day cannot take away confirmed early rows.
    unchanged = build(official, new, now=DECEMBER)
    assert unchanged["items"] == new["items"]
    assert unchanged["coverage"] == new["coverage"]
    # As the exchange adopts that month, it wins on overlap; a missing same-month
    # official anchor should still fail under the old OpenAPI-only gate.
    mixed = {"TW": [row("2330", "11511", "1,250"), row("2317", "11511", "900")], "TWO": official["TWO"]}
    adopted = build(mixed, unchanged, now=DECEMBER, mops_by_market={"TW": tw})
    assert adopted["items"]["2330.TW"]["rows"][-1]["revenue"] == 1250000
    assert "source" not in adopted["items"]["2330.TW"]["rows"][-1]
    assert adopted["coverage"]["reported"] == 4
    with pytest.raises(OutputRejected, match="1/2 below 85% retention"):
        build({"TW": mixed["TW"][1:], "TWO": official["TWO"]}, adopted, now=DECEMBER, mops_by_market={"TW": tw})


def test_mops_fetch_uses_one_bulk_file_per_board_per_taipei_day(tmp_path, capsys):
    output = tmp_path / "monthly.json"
    old = sources()
    requested, pauses = [], []

    def fetch(url):
        return old[next(k for k, v in SOURCES.items() if v == url)]

    def fetch_mops(url):
        requested.append(url)
        return mops_csv("11511,2330,台積電,0,100,110") if "/sii/" in url else mops_csv()

    first = run(output, fetch, fetch_mops=fetch_mops, now=DECEMBER, sleep=pauses.append)
    tw_url, otc_url = (mops_url(suffix, "2026-11") for suffix in ("TW", "TWO"))
    assert requested == [tw_url, otc_url]
    assert pauses == [10]
    assert first["asOf"] == "2026-11"
    assert first["mopsChecksByMarket"]["TWO"]["status"] == "no-rows"
    again = run(output, fetch, fetch_mops=fetch_mops, now=DECEMBER, sleep=pauses.append)
    assert requested == [tw_url, otc_url]
    assert again == first

    def forbidden(url):
        requested.append(url)
        return b"<html>FOR SECURITY REASONS, THIS PAGE CAN NOT BE ACCESSED.</html>"

    next_day = datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)
    last = run(output, fetch, fetch_mops=forbidden, now=next_day, sleep=pauses.append)
    assert requested == [tw_url, otc_url, tw_url]  # no repeat or second-board request on refusal
    assert pauses == [10]
    assert last["asOf"] == "2026-11" and last["items"] == first["items"]
    assert {entry["status"] for entry in last["mopsChecksByMarket"].values()} == {"blocked"}
    assert "MOPS refused access" in capsys.readouterr().out


def test_mops_unconfirmed_or_wrong_month_does_not_promote_period(tmp_path):
    output = tmp_path / "monthly.json"
    old = sources()
    def fetch(url):
        return old[next(k for k, v in SOURCES.items() if v == url)]

    def unconfirmed(url):
        return mops_csv("11511,2330,台積電,--,100,110") if "/sii/" in url else mops_csv("11510,6488,環球晶,90,100,100")

    result = run(output, fetch, fetch_mops=unconfirmed, now=DECEMBER, sleep=lambda _: None)
    assert result["asOf"] == "2026-10"
    assert result["items"]["2330.TW"]["asOf"] == "2026-10"
    assert result["mopsChecksByMarket"]["TWO"]["status"] == "unavailable"
    assert result["mopsChecksByMarket"]["TW"]["status"] == "no-rows"
