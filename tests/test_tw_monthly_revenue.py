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
    with pytest.raises(OutputRejected, match="retention"):
        build(exact, old, now=NOW)


@pytest.mark.parametrize("failure", ["anchor", "empty", "duplicate", "negative", "nan", "month", "regress"])
def test_rejected_publication_preserves_bytes(tmp_path, failure):
    output = tmp_path / "monthly.json"
    old = build(sources("11509"), now=NOW)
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
        new["TWO"][0]["資料年月"] = "11509"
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
