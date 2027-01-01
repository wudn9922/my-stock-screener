import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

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


def check_ratio(op, expected):
    d = history()
    d["quarterly"]["values"].update(pretaxIncome=[100]*4, operatingIncome=[op]*4, netIncome=[15]*4, revenue=[1000]*4)
    result = profit_quality(d, DAY)
    assert (result["nonOp"]["percent"] if result else None) == expected


def check_inapplicable(case):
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


class ProfitQualityTests(unittest.TestCase):
    def test_9933_margin_jump_is_not_confirmed_high_nonoperating_share(self):
        result = profit_quality(history(), DAY)
        assert result == {"margin": {"period": "2026Q3", "percent": 9.48, "baseYear": 2025, "basePercent": 1.84}}

    def test_2330_stable_margins(self):
        doc = history()
        # MOPS Q3 YTD parent income 2,042,106,112 (NT$ thousand); Q2 YTD 1,279,041,690.
        doc["quarterly"]["values"] = {
            "revenue": [1046090421, 1134103440, 1270380250, 1494243284],
            "netIncome": [505743990, 572479752, 706561938, 763064422],
            "pretaxIncome": [592363201, 687799687, 862430086, 911038770],
            "operatingIncome": [564902413, 658966142, 766602651, 876445164]}
        doc["annual"]["values"].update(revenue=[3809054272], netIncome=[1717882627])
        assert profit_quality(doc, DAY) is None

    def test_strict_ratio_threshold_40_percent_does_not_flag(self):
        check_ratio(60, None)

    def test_above_40_percent_is_flagged(self):
        check_ratio(59, 41)

    def test_does_not_flag_missing(self):
        check_inapplicable("missing")

    def test_does_not_flag_mixed(self):
        check_inapplicable("mixed")

    def test_does_not_flag_duplicate(self):
        check_inapplicable("duplicate")

    def test_does_not_flag_not_consecutive(self):
        check_inapplicable("not_consecutive")

    def test_does_not_flag_financial(self):
        check_inapplicable("financial")

    def test_does_not_flag_negative(self):
        check_inapplicable("negative")

    def test_does_not_flag_zero_pretax(self):
        check_inapplicable("zero_pretax")

    def test_does_not_flag_stale(self):
        check_inapplicable("stale")

    def test_does_not_flag_ordinary_business(self):
        check_inapplicable("ordinary_business")

    def test_does_not_flag_unknown_legacy(self):
        check_inapplicable("unknown_legacy")

    def test_process_only_annotates_existing_record_idempotently_and_removes_outdated_evidence(self):
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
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

    def test_unknown_yahoo_ttm_does_not_borrow_evidence_from_other_periods(self):
        d = history()
        d.update(market="US", symbol="EXAMPLE", currency="USD")
        q = d["quarterly"]
        q["src"] = ["sec"] * 4
        q["values"]["epsDiluted"] = [1, 2, 3, 4]
        assert matches_denominator(d, {"epsTtm": 10.01})
        assert not matches_denominator(d, {"epsTtm": 12})
        q["fieldSrc"] = [{}, {}, {}, {"epsDiluted": "yahoo"}]
        assert not matches_denominator(d, {"epsTtm": 10})
