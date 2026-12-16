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


def comparison_fixture(symbol):
    """Model the compact writer, including its omission of all-null diluted columns."""
    doc = fixture("3715.TW")
    doc["symbol"] = symbol
    for period in ("quarterly", "annual"):
        entries = [p for p in repair.comparisons.PAIRS if p.symbol == symbol and p.period == period]
        if not entries:
            continue
        assets = {p.end: p.asset_anchor for p in entries}
        ends = sorted(set(assets) | {p.comparative.report_end for p in entries})
        block = {"end": ends, "fy": [int(end[:4]) for end in ends], "src": ["finmind"] * len(ends),
                 "values": {"epsBasic": [None if end in assets else 1 for end in ends],
                            "totalAssets": [assets.get(end, 1) for end in ends]}}
        if period == "quarterly":
            block["fq"] = [int(end[5:7]) // 3 for end in ends]
        else:
            block["values"].update(revenue=[15_753_057_000, 2], netIncome=[470_454_000, 1])
        doc[period] = block
    return doc


def test_reviewed_comparison_batch_through_regular_builder(tmp_path):
    out = tmp_path / "financials"
    out.mkdir()
    symbols = ["3715.TW", "6962.TW", "6965.TW", "7794.TWO"]
    originals = {}
    for symbol in symbols:
        doc = comparison_fixture(symbol)
        originals[symbol] = doc
        (out / f"{symbol}.json").write_text(json.dumps(doc))
    (tmp_path / "universe.json").write_text(json.dumps({"markets": {"TW": {"rows": [[s, s] for s in symbols]}}}))
    args = builder.parse_args(["--report-dir", str(tmp_path), "--only-after-backfill", "--limit", "0"])
    assert builder.run(args, now=NOW) == 0
    snapshot = {s: json.loads((out / f"{s}.json").read_text()) for s in symbols}
    assert snapshot["7794.TWO"] == originals["7794.TWO"]
    assert sum(len(doc.get("sourceCorrections", [])) for doc in snapshot.values()) == 14
    for pair in repair.comparisons.PAIRS:
        new = snapshot[pair.symbol]
        row = new[pair.period]
        index = row["end"].index(pair.end)
        for field, value in zip(repair.FIELDS, pair.original.values, strict=True):
            assert repair.at(originals[pair.symbol][pair.period], field, index) is None
            assert repair.at(row, field, index) == value
            assert row["fieldSrc"][index][field] == "issuer"
            assert row["epsQuality"][index][field + "Filed"] == "2026-12-16"
            receipt, = [r for r in new["sourceCorrections"] if r["field"] == field and r["end"] == pair.end]
            assert receipt["old"] is None and receipt["start"] == pair.start and receipt["period"] == pair.period
            assert [f["column"] for f in receipt["filings"]] == [1, 2]
            assert all(f["values"] != f["ytd"] for f in receipt["filings"])
    assert builder.run(args, now=NOW.replace(day=17)) == 0
    assert snapshot == {s: json.loads((out / f"{s}.json").read_text()) for s in symbols}


def test_pair_rejects_wrong_column_dates_issuer_basis_and_modified_pdf(tmp_path):
    from dataclasses import replace

    pair = next(p for p in repair.comparisons.PAIRS if p.symbol == "6962.TW")
    assert pair.original.values == (.59, .55)
    assert pair.original.ytd == (4.48, 4.24)
    for change in (dict(start="2024-01-01"), dict(report_end=pair.end), dict(column=4), dict(code="7794"),
                   dict(values=(.55, .59)), dict(values=(4.48, 4.24)), dict(uploaded="2027-01-01"),
                   dict(shares_thousands=(393463, 424842)), dict(sha256=pair.original.sha256)):
        with pytest.raises(ValueError):
            replace(pair, comparative=replace(pair.comparative, **change)).validate()
    (tmp_path / "6962.TW-2024-09-30.pdf").write_bytes(b"changed PDF")
    with pytest.raises(ValueError, match="unreviewed PDF"):
        pair.validate(tmp_path)
    doc = comparison_fixture(pair.symbol)
    assert repair.materialize(doc, pair.symbol, NOW.replace(hour=16))[0] is doc
    doc["quarterly"]["values"]["epsDiluted"] = [0, None]
    assert repair.materialize(doc, pair.symbol, NOW)[0] is doc


def test_annual_comparison_never_writes_q4_or_moves_older_annual_forward():
    original = comparison_fixture("3715.TW")
    pair = next(p for p in repair.comparisons.PAIRS if p.period == "annual")
    q = original["quarterly"]
    q["end"].insert(1, "2021-12-31")
    q["fy"].insert(1, 2021)
    q["fq"].insert(1, 4)
    q["src"].insert(1, "finmind")
    for column in q["values"].values():
        column.insert(1, None)
    candidate, _ = repair.batch(original, pair.symbol, NOW, [pair])
    assert candidate["annual"]["values"]["epsBasic"][0] == 1.70
    assert candidate["annual"]["values"]["epsDiluted"][0] == 1.61
    assert candidate["quarterly"] == original["quarterly"]
    a = original["annual"]
    for key, item in (("end", "2020-12-31"), ("fy", 2020), ("src", "finmind")):
        a[key].insert(0, item)
    for column in a["values"].values():
        column.insert(0, 1)
    assert repair.batch(original, pair.symbol, NOW, [pair])[0] is original


@pytest.mark.parametrize("symbol", ["6962.TW", "3715.TW"])
def test_refresh_carries_availability_even_when_provider_omits_eps(symbol, tmp_path):
    doc, _ = repair.materialize(comparison_fixture(symbol), symbol, NOW)
    path = tmp_path / f"{symbol}.json"
    path.write_text(json.dumps(doc))
    refresh = {"annual": [], "quarterly": []}
    for pair in repair.comparisons.PAIRS:
        if pair.symbol == symbol:
            row = doc[pair.period]
            i = row["end"].index(pair.end)
            values = {k: v[i] for k, v in row["values"].items() if k not in repair.FIELDS}
            refresh[pair.period].append(fin.period(pair.end, values, "finmind"))
    later = NOW.replace(day=18)
    builder.write_stock(str(tmp_path), symbol, refresh["annual"], refresh["quarterly"], [], later, later.date())
    saved = json.loads(path.read_text())
    assert saved["sourceCorrections"] == doc["sourceCorrections"]
    for kind in refresh:
        for item in refresh[kind]:
            i = saved[kind]["end"].index(item["end"])
            assert saved[kind]["epsQuality"][i] == doc[kind]["epsQuality"][i]


def test_comparison_counts_separate_readability_from_write_eligibility(tmp_path):
    import audit_tw_financials as audit

    path = tmp_path / "financials"
    path.mkdir()
    doc = comparison_fixture("6962.TW")
    (path / "6962.TW.json").write_text(json.dumps(doc))
    result = audit.comparison_review(tmp_path, {
        "quarterly": {"6962.TW/2024Q3", "7794.TWO/2025Q2", "4581.TW/2018Q4", "9999.TW/2014Q1"},
    }, NOW)["quarterly"]
    assert (result["candidates"], result["sampled"], result["readable"], result["unreviewed"]) == (4, 3, 2, 1)
    assert result["eligible"] == ["6962.TW/2024Q3"]
    assert result["rejected"] == {"annual_not_q4": 1, "original_half_year_only": 1}
    assert json.loads((path / "6962.TW.json").read_text()) == doc
