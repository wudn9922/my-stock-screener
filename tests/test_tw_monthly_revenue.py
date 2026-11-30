import json
from datetime import datetime, timezone

import pytest

from scripts.build_tw_monthly_revenue import build, run, SOURCES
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


@pytest.mark.parametrize("failure", ["anchor", "empty", "duplicate", "negative", "nan", "month", "regress"])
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
    elif failure in {"negative", "nan"}:
        new["TW"][0]["營業收入-當月營收"] = "-1" if failure == "negative" else "NaN"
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
