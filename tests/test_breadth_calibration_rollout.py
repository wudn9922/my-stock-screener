"""Offline proof of the natural US breadth calibration switch; no data-provider calls."""
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from scripts.breadth_signals import calibrate, rollout, rules
from scripts.build_full_market_breadth import full
from scripts.indicator_liquidity import coverage

ROOT = Path(__file__).resolve().parents[1]
REPO = "owner/atlas"
NOW = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)
DAY = "2026-12-17"


def event():
    return {"action": "completed", "workflow_run": {
        "id": 123, "run_attempt": 1, "status": "completed", "conclusion": "success",
        "name": "Full-Market Universe", "path": ".github/workflows/universe-full.yml",
        "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
        "head_branch": "main", "event": "workflow_run",
        "created_at": "2026-12-18T00:30:00Z", "updated_at": "2026-12-18T02:00:00Z",
    }}


def current():
    return {"version": 1, "generatedAt": "2026-12-18T01:59:00Z", "markets": {
        "tw": {"scope": "full", "update": {"status": "retained"}, "universeCount": 1900},
        "us": {
            "scope": "full", "asOf": DAY, "universe": full.LABELS["us"], "universeCount": 100,
            "liquidity": coverage(pd.Series([1] * 90 + [-1] + [0] * 9), 100, "us", DAY),
            "rawPresent": 95, "coverage": {"missing": 4, "loaded": 96, "notTraded": 1},
            "segments": {"all": {"count": 90, "ma20": {"pct": 50, "above": 45, "total": 90},
                                 "ma60": {"pct": 50, "above": 45, "total": 90}}},
            "history": {"dates": [DAY], "ma20Pct": [50], "ma60Pct": [50]},
        },
    }}


@pytest.mark.parametrize("condition", [
    "compatible", "unknown-prior", "tw-only", "unknown", "old-snapshot", "future-snapshot", "stale", "future-session",
    "retained", "insufficient-coverage", "manual", "outside-repo",
])
def test_rollout_only_for_fresh_new_rule_verified_market(condition):
    args, cal, report = event(), {}, current()
    us = report["markets"]["us"]
    if condition == "compatible":
        cal["liquidityRule"] = rollout.RULE
    elif condition == "unknown-prior":
        cal["liquidityRule"] = "later-rule"
    elif condition == "tw-only":
        del report["markets"]["us"]
    elif condition == "unknown":
        us["liquidity"]["rule"] = "unknown"
    elif condition == "old-snapshot":
        report["generatedAt"] = "2026-12-18T00:00:00Z"
    elif condition == "future-snapshot":
        report["generatedAt"] = "2026-12-18T03:01:00Z"
    elif condition == "stale":
        us["asOf"] = "2026-12-16"
    elif condition == "future-session":
        us["asOf"] = "2026-12-18"
    elif condition == "retained":
        us["update"] = {"status": "retained"}
    elif condition == "insufficient-coverage":
        us["segments"]["all"]["count"] = 89
    elif condition == "manual":
        args["workflow_run"]["event"] = "workflow_dispatch"
    elif condition == "outside-repo":
        args["workflow_run"]["head_repository"]["full_name"] = "someone/fork"
        with pytest.raises(ValueError, match="Unsupported upstream"):
            rollout.transition_plan(args, REPO, report, cal, NOW)
        return

    assert rollout.transition_plan(args, REPO, report, cal, NOW)[0] is None


def test_breadth_claiming_an_incomplete_session_is_not_promoted_after_the_close():
    report, invocation = current(), event()
    report["generatedAt"] = "2026-12-17T20:50:00Z"
    invocation["workflow_run"]["created_at"] = "2026-12-17T20:00:00Z"
    invocation["workflow_run"]["updated_at"] = "2026-12-17T21:25:00Z"
    now = datetime(2026, 12, 17, 21, 30, tzinfo=timezone.utc)
    assert rollout.transition_plan(invocation, REPO, report, {}, now)[0] is None


def write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def candidate(staged, *, trades=50, count=90):
    idx = pd.bdate_range("2003-03-28", DAY)
    h = pd.DataFrame({"pct20": 50.0, "pct60": 50.0, "total20": 90, "total60": 90, "count": count}, index=idx)
    h.rename_axis("date").to_csv(staged / rollout.HISTORY)
    cal = {"liquidityRule": rollout.RULE, "rulesVersion": rules.RULES_VERSION,
           "generatedAt": "2026-12-18T03:02:00Z",
           "sample": {"start": str(idx[0].date()), "end": DAY, "days": len(idx)},
           "thresholds": {f"ma{n}": {f"p{int(q * 100)}": round(q * 100, 1) for q in rules.ZONE_QUANTILES}
                          for n in (20, 60)},
           "indices": {s: {"trades": trades} for s in rules.INDICES}}
    write_json(staged / rollout.CALIBRATION, cal)
    b = pd.DataFrame({"Open": np.linspace(90, 110, len(idx)), "High": 120, "Low": 80,
                      "Close": np.linspace(90, 110, len(idx))}, index=idx)
    pd.to_pickle({s: b for s in rules.INDICES}, staged / "index-bars.pkl")
    return cal


def test_real_daily_signal_switches_only_valid_staged_artifacts(tmp_path):
    old, staged = tmp_path / "live", tmp_path / "staged"
    old.mkdir()
    staged.mkdir()
    original = {key: b"last verified output" for key in (rollout.CALIBRATION, rollout.HISTORY, rollout.SIGNALS)}
    for key, value in original.items():
        (old / key).write_bytes(value)
    breadth = old / "breadth.json"
    write_json(breadth, current())
    assert rollout.transition_plan(event(), REPO, current(), {}, NOW)[0] == DAY
    cal = candidate(staged)
    rollout.build_staged(staged, breadth, DAY)
    result = json.loads((staged / rollout.SIGNALS).read_text())
    assert result["markets"]["us"]["asOf"] == DAY
    assert result["markets"]["us"]["calibration"]["liquidityRule"] == rollout.RULE
    assert rollout.transition_plan(event(), REPO, current(), cal, NOW)[0] is None
    assert {key: (old / key).read_bytes() for key in original} == original


@pytest.mark.parametrize("failure", ["trades", "wrong-rule", "short-sample", "provider-coverage", "signals"])
def test_incomplete_calibration_or_signals_leave_prior_bundle_untouched(tmp_path, failure):
    old, staged = tmp_path / "live", tmp_path / "staged"
    old.mkdir()
    staged.mkdir()
    original = {key: b"preserve both versions" for key in (rollout.CALIBRATION, rollout.HISTORY, rollout.SIGNALS)}
    for key, value in original.items():
        (old / key).write_bytes(value)
    breadth = old / "breadth.json"
    write_json(breadth, current())
    cal = candidate(staged, trades=49 if failure == "trades" else 50,
                    count=89 if failure == "provider-coverage" else 90)
    if failure == "wrong-rule":
        cal["liquidityRule"] = "legacy"
    if failure == "short-sample":
        cal["sample"]["start"] = "2021-01-04"
    write_json(staged / rollout.CALIBRATION, cal)

    def fake_daily(args):
        assert failure == "signals"
        return 1

    with pytest.raises(ValueError):
        rollout.build_staged(staged, breadth, DAY, run_daily=fake_daily)
    assert {key: (old / key).read_bytes() for key in original} == original


def test_automatic_rollout_reuses_scoped_proof_and_publishes_only_complete_bundle():
    workflow = yaml.safe_load((ROOT / ".github/workflows/breadth-calibration.yml").read_text())
    triggers = workflow[True]
    assert triggers["schedule"] == [{"cron": "0 8 1 1,4,7,10 *"}]
    assert triggers["workflow_run"] == {
        "workflows": ["Full-Market Universe"], "types": ["completed"], "branches": ["main"],
    }
    jobs = workflow["jobs"]
    assert jobs["upstream-rollout"]["with"]["require-verification"] is True
    assert "github.event.workflow_run.event == 'workflow_run'" in jobs["upstream-rollout"]["if"]
    assert jobs["plan-rollout"]["permissions"] == {"contents": "read"}
    run = jobs["calibrate"]
    assert "&& 'breadth-calibration-rollout' || 'universe-full'" in workflow["concurrency"]["group"]
    assert "&& 'universe-full'" in run["concurrency"]["group"]
    assert not workflow["concurrency"]["cancel-in-progress"] and not run["concurrency"]["cancel-in-progress"]
    steps = {step["id"]: step for step in run["steps"] if "id" in step}
    assert "steps.rollout.outputs.day != ''" in steps["outcome"]["if"]
    assert steps["install"]["if"] == "steps.validated.outcome == 'success'"
    assert all("steps.install.outcome == 'success'" in steps[key]["if"]
               for key in ("publish_generated", "publish_legacy"))
    assert "breadth-signals.json" in steps["install"]["run"]
    assert "breadth-signals.json" in steps["publish_legacy"]["run"]


def test_never_switches_older_bundle(tmp_path):
    write_json(tmp_path / rollout.CALIBRATION, {"sample": {"end": DAY}})
    write_json(tmp_path / rollout.SIGNALS, {"markets": {"us": {"asOf": "2026-12-18"}}})
    with pytest.raises(ValueError, match="比候選資料新"):
        rollout.no_regression(tmp_path, DAY)


def test_long_calibration_clips_both_provider_inputs_to_verified_session(tmp_path, monkeypatch):
    idx = pd.bdate_range("2003-03-28", "2026-12-18")
    stocks = pd.DataFrame({"ABC": 100.0}, index=idx)
    bars = pd.DataFrame({key: 100.0 for key in ("Open", "High", "Low", "Close")}, index=idx)
    calls = []
    monkeypatch.setattr(calibrate, "site_universe", lambda: ["ABC"])

    def stock_data(symbols, *, end):
        calls.append(("stocks", end))
        return stocks, stocks * 10_000

    def index_data(symbols, *, end):
        calls.append(("indices", end))
        return {t: bars.copy() for t in symbols}

    def breadth(close, volume, *, liquidity_market):
        assert liquidity_market == "us"
        assert str(close.index[-1].date()) == str(volume.index[-1].date()) == DAY
        return pd.DataFrame({"pct20": 50.0, "pct60": 50.0, "total20": 90, "total60": 90, "count": 90}, index=close.index)

    def statistics(hist, indices):
        assert all(str(b.index[-1].date()) == DAY for b in indices.values())
        return {"sample": {"start": "2003-03-28", "end": DAY}, "thresholds": {},
                "indices": {ticker: {"name": ticker, "trades": 60, "hitRate": .65, "hitRateEarly": .65,
                                     "hitRateLate": .65, "baseRate": .5} for ticker in indices}}

    monkeypatch.setattr(calibrate, "download", stock_data)
    monkeypatch.setattr(calibrate, "index_bars", index_data)
    monkeypatch.setattr(calibrate, "breadth_history", breadth)
    monkeypatch.setattr(calibrate, "calibrate", statistics)
    assert calibrate.main(["--as-of", DAY, "--out-dir", str(tmp_path)]) == 0
    assert calls == [("stocks", "2026-12-18"), ("indices", "2026-12-18")]
