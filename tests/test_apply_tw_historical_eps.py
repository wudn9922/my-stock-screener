from copy import deepcopy
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import apply_tw_historical_eps as repair
import build_financials as fin
import build_financials_tw_finmind as builder


NOW = datetime(2026, 12, 15, 18, tzinfo=timezone.utc)


def fixture(symbol):
    evidence = repair.RECEIPTS[symbol]
    y = int(evidence.end[:4])
    return {
        "version": 1, "symbol": symbol, "market": "TW", "currency": "TWD",
        "fyEndMonth": 12, "foreignReporter": False, "split": {"adjusted": False, "events": []},
        "stockDividends": {"events": []}, "capitalReductions": {"events": []}, "twSplits": {"events": []},
        "quality": {"issues": []},
        "annual": {
            "end": [f"{y-1}-12-31"], "src": ["finmind"], "fy": [y-1],
            "values": {"epsBasic": [3.1], "epsDiluted": [3.0]},
        },
        "quarterly": {
            "end": [f"{y-1}-03-31", evidence.end, f"{y+1}-09-30"], "src": ["finmind"] * 3, "fy": [y-1, y, y+1],
            "fq": [1, int(evidence.end[5:7])//3, 3],
            "values": {"epsBasic": [None, None, 0.44], "revenue": [5, None, 15],
                       "epsDiluted": [None, None, 0.43], "totalAssets": [4, evidence.asset_anchor, 20]},
            "fieldSrc": [{"revenue": "yahoo"}, {"interestExpense": "finmind"}, None],
        },
    }


@pytest.mark.parametrize("symbol", repair.RECEIPTS)
def test_only_exact_null_cells_change_and_repeat_is_noop(symbol):
    old = fixture(symbol)
    pre = deepcopy(old)
    new, result = repair.materialize(old, symbol, NOW)
    assert old == pre
    assert result == "filled"
    eps = repair.RECEIPTS[symbol].original.values
    new_basis, new_diluted = eps
    receipts = new["sourceCorrections"]
    assert len(receipts) == 2
    assert {r["concept"] for r in receipts} == {"9750", "9850"}
    assert all(r["firstUsable"] == "2026-12-16" and r["old"] is None and r["symbol"] == symbol
               and len({item["url"] for item in r["filings"]}) == 2 for r in receipts)
    q = pre["quarterly"]
    q["values"]["epsBasic"][1], q["values"]["epsDiluted"][1] = new_basis, new_diluted
    q["fieldSrc"][1].update(epsBasic="issuer", epsDiluted="issuer")
    q["epsQuality"] = [None, {"epsBasicFiled": "2026-12-16", "epsDilutedFiled": "2026-12-16"}, None]
    assert new == {**pre, "sourceCorrections": receipts}
    assert repair.materialize(new, symbol, NOW) == (new, "existing_eps")


@pytest.mark.parametrize("field,value", [
    ("epsBasic", 0), ("epsDiluted", -1), ("revenue", 4), ("netIncome", 3), ("totalAssets", 1),
])
def test_existing_numeric_values_and_changed_scope_are_not_overwritten(field, value):
    symbol = "6835.TW"
    old = fixture(symbol)
    old["quarterly"]["values"].setdefault(field, [None] * 3)[1] = value
    before = deepcopy(old)
    new, outcome = repair.materialize(old, symbol, NOW)
    assert outcome != "filled"
    assert new == before == old


def test_hold_if_early_window_scope_or_provenance_changes():
    symbol = "6835.TW"
    old = fixture(symbol)
    for key, changed in (("fyEndMonth", 1), ("currency", "USD"), ("twSplits", {"events": ["2025-01-02"]})):
        assert repair.materialize({**old, key: changed}, symbol, NOW)[1] != "filled"
    assert repair.materialize(old, "9999.TW", NOW)[1] != "filled"
    assert repair.materialize(old, symbol, NOW.replace(day=14))[1] != "filled"
    old["quarterly"]["values"]["epsBasic"][0] = 1.25
    assert repair.materialize(old, symbol, NOW)[1] == "earlier EPS window no longer matches"
    old["quarterly"]["values"]["epsBasic"][0] = None
    old["quarterly"]["epsQuality"] = [None, {"epsBasicFiled": "2024-11-01"}, None]
    assert repair.materialize(old, symbol, NOW)[1] == "prior EPS provenance"


def test_public_writer_traverses_existing_files_without_new_provider_requests(tmp_path):
    out = tmp_path / "financials"
    out.mkdir()
    symbol = "6835.TW"
    published = out / f"{symbol}.json"
    baseline = fixture(symbol)
    published.write_text(json.dumps(baseline))
    args = SimpleNamespace(report_dir=str(tmp_path), out_dir=str(out), dry_run=False,
                           probe=None, tickers=None, budget=1, limit=None, only_after_backfill=True)
    supply = {"markets": {"TW": {"rows": [[symbol, "圓裕"]]}}}
    (tmp_path / "universe.json").write_text(json.dumps(supply))
    lines = []
    def unavailable(*_, **__):
        raise AssertionError("provider must not be called by curated repairs")
    with patch.object(builder, "plan", return_value=[]), patch.object(builder, "interest_plan", return_value=[]):
        assert builder.run(args, http=unavailable, now=NOW, clock=lambda: 0, log=lines.append) == 0
        candidate = json.loads(published.read_text())
        assert candidate["quarterly"]["values"]["epsBasic"][1] == 1.15
        assert any("backfill not finished" in line for line in lines)
        assert any("Reviewed Taiwan issuer quarterly EPS" in line and '"filled": 1' in line for line in lines)
        assert builder.run(args, http=unavailable, now=NOW, clock=lambda: 0, log=lines.append) == 0
    assert json.loads(published.read_text()) == candidate
    fin.read_sections(candidate)


def test_builder_retains_verified_field_date_when_finmind_has_no_discrete_eps(tmp_path):
    symbol = "6835.TW"
    before, _ = repair.materialize(fixture(symbol), symbol, NOW)
    path = tmp_path / f"{symbol}.json"
    path.write_text(json.dumps(before))
    anchor = repair.RECEIPTS[symbol].asset_anchor
    q2 = fin.period("2022-06-30", {"epsBasic": None, "epsDiluted": None, "totalAssets": anchor}, "finmind")
    builder.write_stock(str(tmp_path), symbol, [], [q2], [], NOW.replace(day=17), NOW.replace(day=17).date())
    after = json.loads(path.read_text())
    index = after["quarterly"]["end"].index("2022-06-30")
    assert after["quarterly"]["values"]["epsBasic"][index] == 1.15
    assert after["quarterly"]["epsQuality"][index]["epsBasicFiled"] == "2026-12-16"
    assert after["quarterly"]["fieldSrc"][index]["epsBasic"] == "issuer"
    assert after["sourceCorrections"] == before["sourceCorrections"]


def test_builder_refresh_never_replaces_an_eps_finmind_now_supplies(tmp_path):
    symbol = "6835.TW"
    before, _ = repair.materialize(fixture(symbol), symbol, NOW)
    path = tmp_path / f"{symbol}.json"
    path.write_text(json.dumps(before))
    anchor = repair.RECEIPTS[symbol].asset_anchor
    q2 = fin.period("2022-06-30", {"epsBasic": 1.2, "epsDiluted": None, "totalAssets": anchor}, "finmind")
    builder.write_stock(str(tmp_path), symbol, [], [q2], [], NOW.replace(day=17), NOW.replace(day=17).date())
    after = json.loads(path.read_text())
    index = after["quarterly"]["end"].index("2022-06-30")
    assert after["quarterly"]["values"]["epsBasic"][index] == 1.2
    assert after["quarterly"]["fieldSrc"][index]["epsBasic"] == "finmind"
    assert after["quarterly"]["values"]["epsDiluted"][index] == 1.15
    assert after["quarterly"]["fieldSrc"][index]["epsDiluted"] == "issuer"
