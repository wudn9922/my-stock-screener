import json
from copy import deepcopy
from pathlib import Path

import pytest

from atlas.scripts.pe_profit_quality import (
    annotate,
    matches_denominator,
    profit_quality,
)

DAY = "2026-12-31"


def table(ends, years, quarters, revenue, income, pretax, operating):
    return {"end": ends, "fy": years, "fq": quarters, "src": ["finmind"] * len(ends),
            "values": {"revenue": revenue, "netIncome": income, "pretaxIncome": pretax, "operatingIncome": operating}}


def history():
    # Filed single quarters NT$ thousands; the official Q3 YTD total is not a single quarter.
    q = table(["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"], [2025, 2026, 2026, 2026], [4, 1, 2, 3],
              [24188705, 17199079, 20520914, 21853864], [1895955, 892046, 1566256, 2072522],
              [2392320, 1662544, 2587256, 3098058], [2240209, 1663896, 2297400, 2473177])
    a = table(["2025-12-31"], [2025], [4], [91848234], [1691361], [1999000], [1966647])
    return {"symbol": "9933.TW", "market": "TW", "currency": "TWD", "quarterly": q, "annual": a}


def test_9933_margin_jump_is_not_confirmed_high_nonoperating_share():
    result = profit_quality(history(), DAY)
    assert result == {"margin": {"period": "2026Q3", "percent": 9.48, "baseYear": 2025, "basePercent": 1.84}}


def test_2330_stable_margins():
    doc = history()
    # MOPS Q3 YTD parent income 2,042,106,112 (NT$ thousand); Q2 YTD 1,279,041,690.
    doc["quarterly"]["values"] = {
        "revenue": [1046090421, 1134103440, 1270380250, 1494243284],
        "netIncome": [505743990, 572479752, 706561938, 763064422],
        "pretaxIncome": [592363201, 687799687, 862430086, 911038770],
        "operatingIncome": [564902413, 658966142, 766602651, 876445164]}
    doc["annual"]["values"].update(revenue=[3809054272], netIncome=[1717882627])
    assert profit_quality(doc, DAY) is None


@pytest.mark.parametrize("op,expected", [(60, None), (59, 41)])
def test_strict_ratio_threshold(op, expected):
    d = history()
    d["quarterly"]["values"].update(pretaxIncome=[100]*4, operatingIncome=[op]*4, netIncome=[15]*4, revenue=[1000]*4)
    result = profit_quality(d, DAY)
    assert (result["nonOp"]["percent"] if result else None) == expected


@pytest.mark.parametrize("case", ["missing", "mixed", "duplicate", "not_consecutive", "financial",
                                  "negative", "zero_pretax", "stale", "ordinary_business", "unknown_legacy"])
def test_insufficient_or_inapplicable_evidence(case):
    d = history()
    q = d["quarterly"]
    if case == "missing":
        q["values"]["pretaxIncome"][2] = None
    elif case == "mixed":
        q["fieldSrc"] = [{}]*3 + [{"netIncome": "yahoo"}]
    elif case == "duplicate":
        q["end"][2] = q["end"][1]
    elif case == "not_consecutive":
        q["fq"][1] = 4
    elif case == "financial":
        d["quality"] = {"issues": ["financial-sector-format"]}
    elif case == "negative":
        q["values"]["netIncome"] = [-1]*4
    elif case == "zero_pretax":
        q["values"]["pretaxIncome"] = [0]*4
    elif case == "ordinary_business":
        d["annual"] = table([f"{y}-12-31" for y in range(2021, 2026)], list(range(2021, 2026)), [4]*5,
                            [1e7]*5, [1e5]*5, [1e6]*5, [100]*5)
    elif case == "unknown_legacy":
        q["yearBasis"] = [{}, {}, {}, {"netIncome": "unconfirmed"}]
    assert profit_quality(d, "2027-04-20" if case == "stale" else DAY) is None


def test_process_only_annotates_existing_record_idempotently_and_removes_outdated_evidence(tmp_path: Path):
    d = history()
    p = tmp_path / "market.json"
    f = tmp_path / "9933.TW.json"
    f.write_text(json.dumps(d))
    row = {"epsTtmCalculated": 6.92, "epsTtm": 6.69, "asOf": DAY, "epsAnnual": 1.91}
    p.write_text(json.dumps({"market": "TW", "items": {"9933.TW": deepcopy(row)}}))
    assert annotate(p, tmp_path) == 1
    snapshot = p.read_bytes()
    assert annotate(p, tmp_path) == 0 and p.read_bytes() == snapshot
    f.unlink()
    assert annotate(p, tmp_path) == 1
    assert json.loads(p.read_text())["items"]["9933.TW"] == row

def test_unknown_yahoo_ttm_does_not_borrow_evidence_from_other_periods():
    d = history()
    d.update(market="US", symbol="EXAMPLE", currency="USD")
    q = d["quarterly"]
    q["src"] = ["sec"] * 4
    q["values"]["epsDiluted"] = [1, 2, 3, 4]
    assert matches_denominator(d, {"epsTtm": 10.01})
    assert not matches_denominator(d, {"epsTtm": 12})
    q["fieldSrc"] = [{}, {}, {}, {"epsDiluted": "yahoo"}]
    assert not matches_denominator(d, {"epsTtm": 10})
