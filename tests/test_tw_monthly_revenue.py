import json
from datetime import datetime, timezone

import pytest

from scripts.build_tw_monthly_revenue import build, run, MAX_SAFE_INTEGER, SOURCES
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
        "priorYearRevenue": -125906000, "reported": True, "mom": -301.995859, "yoy": None, "flags": ["negative-revenue"],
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


def monthly_csv(month, suffix):
    year, number = map(int, month.split("-"))
    market = sources()[suffix]
    return ("\ufeff資料年月,公司代號,營業收入-當月營收,營業收入-上月營收,營業收入-去年當月營收\r\n"
            + "".join(f"{year - 1911}/{number},{record['公司代號']},120,100,100\r\n"
                      for record in market)).encode()


def test_official_monthly_backfill_and_incremental_rollover():
    from scripts.build_tw_monthly_revenue import month_offset

    requested = []

    def historical(month, suffix):
        requested.append((month, suffix))
        return monthly_csv(month, suffix)

    old = build(sources("11509"), now=NOW)
    snapshot = build(sources(), old, now=NOW, fetch_history=historical, sleep=lambda _: None)
    assert len(requested) == 44  # 22 missing monthly reports x two markets
    assert requested[:2] == [("2026-08", "TW"), ("2026-08", "TWO")]
    assert snapshot["coverage"] == old["coverage"] | {"month": "2026-10"}
    for symbol in ("2330.TW", "6488.TWO"):
        item = snapshot["items"][symbol]
        assert [r["month"] for r in item["rows"]] == [month_offset("2026-10", i) for i in range(-23, 1)]
        assert all(r["reported"] and r["yoy"] == 20 for r in item["rows"])
        assert item["yoy3"] == 20
    requested.clear()
    next_month = build(sources("11511"), snapshot, now=NOW, fetch_history=historical, sleep=lambda _: None)
    assert not requested
    assert next_month["items"]["2330.TW"]["rows"][:-1] == snapshot["items"]["2330.TW"]["rows"][1:]
    assert next_month["items"]["2330.TW"]["yoy3"] == 20


@pytest.mark.parametrize("failure", ["timeout", "wrong-month", "truncated", "duplicate", "non-csv"])
def test_monthly_backfill_resumes_without_losing_current_or_confirmed_data(failure, capsys):
    import requests

    def partial(month, suffix):
        if suffix == "TW":
            return monthly_csv(month, suffix)
        if failure == "timeout":
            raise requests.Timeout()
        if failure == "wrong-month":
            return monthly_csv("2025-09", suffix)
        if failure == "non-csv":
            return b"<html>unavailable</html>"
        head, record = monthly_csv(month, suffix).splitlines(keepends=True)
        return head if failure == "truncated" else head + record * 2

    current = build(sources(), now=NOW, fetch_history=partial, sleep=lambda _: None)
    assert "backfill paused at TWO 2026-09" in capsys.readouterr().err
    assert current["items"]["6488.TWO"] == build(sources(), now=NOW)["items"]["6488.TWO"]
    assert current["items"]["2330.TW"]["rows"][-2]["reported"]
    calls = []

    def resumed(month, suffix):
        calls.append((month, suffix))
        return monthly_csv(month, suffix)

    result = build(sources(), current, now=NOW, fetch_history=resumed, sleep=lambda _: None)
    assert calls[0] == ("2026-09", "TWO")
    assert ("2026-09", "TW") not in calls
    assert result["items"]["6488.TWO"]["yoy3"] == 20


def test_history_uses_market_and_unpadded_roc_month(monkeypatch):
    from scripts.build_tw_monthly_revenue import fetch_mops

    def get(url, *, params, timeout):
        assert url == "https://mopsov.twse.com.tw/server-java/FileDownLoad"
        assert params == {"step": 9, "functionName": "show_file2", "filePath": "/t21/otc/",
                          "fileName": "t21sc03_115_1.csv"}
        assert 0 < timeout <= 45
        return type("Response", (), {"content": b"csv", "raise_for_status": lambda self: None})()

    monkeypatch.setattr("requests.get", get)
    assert fetch_mops("2026-01", "TWO") == b"csv"


def test_history_budget_keeps_completed_months_for_next_run(monkeypatch, capsys):
    ticks = iter([0, 0, 530])
    monkeypatch.setattr("scripts.build_tw_monthly_revenue.time.monotonic", lambda: next(ticks))
    result = build(sources(), now=NOW, fetch_history=monthly_csv, sleep=lambda _: None)
    assert result["items"]["2330.TW"]["rows"][-2]["reported"]
    assert not result["items"]["6488.TWO"]["rows"][-2]["reported"]
    assert "budget reached; resume at TWO 2026-09" in capsys.readouterr().out

def test_growing_cohort_never_exceeds_full_coverage():
    feed = sources()
    feed["TWO"] += [row(str(code)) for code in range(7000, 7897)]
    feed["TW"] += [row(str(code)) for code in range(4000, 5071)]
    baseline = build(feed, now=NOW)
    assert baseline["coverage"]["expected"] == 1989
    feed["TWO"] += [row("7897"), row("7898")]
    result = build(feed, baseline, now=NOW)
    for scope, count in [(result["coverageByMarket"]["TWO"], 900), (result["coverage"], 1991)]:
        assert scope["reported"] == scope["expected"] == count


def test_anomaly_flags_keep_the_amount_but_omit_growth_from_screening():
    previous = build(sources("11509"), build(sources("11508"), now=NOW), now=NOW)
    feed = sources()
    feed["TW"][0] = row("2330", revenue="-22")
    feed["TW"][1] = row("2317", prior="1", year="1")
    feed["TW"][2] = row("3000", revenue="1100")
    feed["TW"][3] = row("3001", revenue="-22", year="1")
    output = build(feed, previous, now=NOW)
    neg, jump, boundary = (output["items"][k + ".TW"] for k in ("2330", "2317", "3000"))
    assert output["items"]["3001.TW"]["rows"][-1]["flags"] == ["negative-revenue", "extreme-yoy"]
    assert neg["rows"][-1]["revenue"] == -22000
    assert neg["rows"][-1]["flags"] == ["negative-revenue"]
    assert jump["rows"][-1]["flags"] == ["extreme-mom", "extreme-yoy"]
    assert jump["rows"][-1]["mom"] is None
    for item in (neg, jump):
        assert item["rows"][-1]["yoy"] is None and item["yoy3"] is None
    assert boundary["rows"][-1]["yoy"] == 1000 and "flags" not in boundary["rows"][-1]
    assert "flags" not in build(sources(), output, now=NOW)["items"]["2330.TW"]["rows"][-1]
