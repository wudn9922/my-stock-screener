"""Offline proof of the natural US breadth calibration switch; no data-provider calls."""
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from scripts.breadth_signals import calibrate, rollout, rules
from scripts.breadth_signals.provenance import file_digest, make_receipt, record_publication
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
        "head_branch": "main", "event": "workflow_run", "head_sha": "a" * 40,
        "created_at": "2026-12-18T00:30:00Z", "run_started_at": "2026-12-18T00:35:00Z",
        "updated_at": "2026-12-18T02:00:00Z",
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


SOURCE = "b" * 64


def plan(invocation, report, cal, now=NOW, *, receipt=None, **options):
    run = invocation["workflow_run"]
    signed = make_receipt(report, SOURCE, run["id"], run["run_attempt"], run["head_sha"])
    return rollout.transition_plan(invocation, REPO, report, cal, now, source_hash=SOURCE,
                                   receipt=signed if receipt is None else receipt, **options)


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
            plan(args, report, cal)
        return

    assert plan(args, report, cal)[0] is None


def test_breadth_claiming_an_incomplete_session_is_not_promoted_after_the_close():
    report, invocation = current(), event()
    report["generatedAt"] = "2026-12-17T20:50:00Z"
    invocation["workflow_run"]["created_at"] = "2026-12-17T20:00:00Z"
    invocation["workflow_run"]["run_started_at"] = "2026-12-17T20:05:00Z"
    invocation["workflow_run"]["updated_at"] = "2026-12-17T21:25:00Z"
    now = datetime(2026, 12, 17, 21, 30, tzinfo=timezone.utc)
    assert plan(invocation, report, {}, now)[0] is None


def write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def candidate(staged, *, trades=50, count=90):
    idx = pd.bdate_range("2003-03-28", DAY)
    h = pd.DataFrame({"pct20": 50.0, "pct60": 50.0, "total20": 90, "total60": 90, "count": count}, index=idx)
    h.rename_axis("date").to_csv(staged / rollout.HISTORY)
    cal = {"liquidityRule": rollout.RULE, "rulesVersion": rules.RULES_VERSION,
           "generatedAt": "2026-12-18T02:15:00Z",
           "sample": {"start": str(idx[0].date()), "end": DAY, "days": len(idx)},
           "thresholds": {f"ma{n}": {f"p{int(q * 100)}": round(q * 100, 1) for q in rules.ZONE_QUANTILES}
                          for n in (20, 60)},
           "indices": {s: {"trades": trades, "hitRate": .65, "baseRate": .55} for s in rules.INDICES},
           "historySha256": file_digest(staged / rollout.HISTORY)}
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
    assert plan(event(), current(), {})[0] == DAY
    cal = candidate(staged)
    rollout.build_staged(staged, breadth, DAY)
    result = json.loads((staged / rollout.SIGNALS).read_text())
    result["generatedAt"] = "2026-12-18T02:20:00Z"  # Replay the historical simulated clock.
    assert result["markets"]["us"]["asOf"] == DAY
    assert result["markets"]["us"]["calibration"]["liquidityRule"] == rollout.RULE
    assert plan(event(), current(), cal, history=staged / rollout.HISTORY, previous_signal=result)[:2] == (None, None)
    assert {key: (old / key).read_bytes() for key in original} == original


@pytest.mark.parametrize("failure", ["trades", "wrong-rule", "short-sample", "provider-coverage", "signals", "sp-warn"])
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
    if failure == "sp-warn":
        cal["indices"]["^GSPC"]["hitRate"] = .45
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
    assert "concurrency" not in run
    assert not workflow["concurrency"]["cancel-in-progress"]
    steps = {step["id"]: step for step in run["steps"] if "id" in step}
    assert "steps.rollout.outputs.mode == 'full'" in steps["outcome"]["if"]
    assert "steps.rollout.outputs.mode == 'signals'" in steps["validated"]["if"]
    assert "publish-breadth-rollout" in steps["publish_generated"]["run"]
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
    stage = tmp_path / ".cache" / "breadth-calibration-output"
    bars_path = stage / "index-bars.pkl"
    assert not stage.exists()
    assert calibrate.main(["--as-of", DAY, "--out-dir", str(stage), "--save-index-bars", str(bars_path)]) == 0
    assert calls == [("stocks", "2026-12-18"), ("indices", "2026-12-18")]
    saved_bars = pd.read_pickle(bars_path)
    assert set(saved_bars) == set(rules.INDICES)
    assert all(str(frame.index[-1].date()) == DAY for frame in saved_bars.values())
    assert (stage / rollout.CALIBRATION).is_file() and (stage / rollout.HISTORY).is_file()


def test_real_receipt_cannot_be_replayed_by_another_attempt_or_same_age_file(tmp_path):
    snapshot = current()
    path = tmp_path / "breadth.json"
    write_json(path, snapshot)
    assert record_publication(tmp_path, 123, 1, "a" * 40,
                              datetime(2026, 12, 18, 2, 1, tzinfo=timezone.utc))
    got = json.loads((tmp_path / "breadth-us-publication.json").read_text())
    assert got["sha256"] == file_digest(path)
    assert not record_publication(tmp_path, 124, 2, "a" * 40,
                                  datetime(2026, 12, 18, 2, 2, tzinfo=timezone.utc))
    assert json.loads((tmp_path / "breadth-us-publication.json").read_text()) == got
    assert rollout.transition_plan(event(), REPO, snapshot, {}, NOW, receipt=got,
                                   source_hash=file_digest(path))[:2] == (DAY, "full")
    assert rollout.transition_plan(event(), REPO, snapshot, {}, NOW, receipt=got | {"attempt": True},
                                   source_hash=file_digest(path))[:2] == (None, None)
    later = event()
    later["workflow_run"].update(id=124, run_attempt=2)
    assert rollout.transition_plan(later, REPO, snapshot, {}, NOW, receipt=got,
                                   source_hash=file_digest(path))[:2] == (None, None)
    assert plan(event(), snapshot, {}, receipt=got)[:2] == (None, None)
    record = make_receipt(snapshot, SOURCE, 123, 2, "a" * 40)
    assert plan(event(), snapshot, {}, receipt=record)[:2] == (None, None)
    snapshot["markets"]["us"]["update"] = {"status": "retained"}
    write_json(path, snapshot)
    assert not record_publication(tmp_path, 124, 1, "a" * 40, NOW)
    assert json.loads((tmp_path / "breadth-us-publication.json").read_text()) == got


def test_missing_signal_repairs_verified_pair_without_a_long_refetch(tmp_path):
    published, staged = tmp_path / "published", tmp_path / "staged"
    published.mkdir()
    cal = candidate(published)
    breadth = published / "breadth.json"
    write_json(breadth, current())
    hist = published / rollout.HISTORY
    assert plan(event(), current(), cal, history=hist,
                previous_signal={"markets": {"us": {"asOf": DAY}}})[:2] == (DAY, "signals")

    def no_long_fetch(args):
        assert "--bars-file" not in args  # Normal daily index reader only, never the long calibrator.
        return rollout.daily.main(args + ["--bars-file", str(published / "index-bars.pkl")])

    rollout.build_staged(staged, breadth, DAY, run_daily=no_long_fetch, reuse_from=published)
    result = json.loads((staged / rollout.SIGNALS).read_text())
    result["generatedAt"] = "2026-12-18T02:20:00Z"  # Replay the historical simulated clock.
    assert (staged / rollout.CALIBRATION).read_bytes() == (published / rollout.CALIBRATION).read_bytes()
    assert plan(event(), current(), cal, history=staged / rollout.HISTORY, previous_signal=result)[:2] == (None, None)
    with (staged / rollout.HISTORY).open("a", encoding="utf-8") as changed:
        changed.write("\n")
    assert plan(event(), current(), cal, history=staged / rollout.HISTORY,
                previous_signal=result)[:2] == (None, None)


def test_ordinary_daily_cannot_launder_a_changed_old_history_row(tmp_path):
    candidate(tmp_path)
    write_json(tmp_path / "breadth.json", current())
    history, signal = tmp_path / rollout.HISTORY, tmp_path / rollout.SIGNALS
    args = ["--calibration", str(tmp_path / rollout.CALIBRATION), "--history", str(history),
            "--breadth", str(tmp_path / "breadth.json"), "--out", str(signal),
            "--bars-file", str(tmp_path / "index-bars.pkl")]
    assert rollout.daily.main(args) == 0  # Initial history tied to the calibration receipt.
    assert rollout.daily.main(args) == 0  # Published daily signal now proves the saved history.
    old_signal = signal.read_bytes()
    rows = history.read_text().splitlines()
    fields = rows[1].split(",")
    fields[1] = "62.0"  # Older than the website overlap; matching today's points is not enough.
    rows[1] = ",".join(fields)
    changed = "\n".join(rows) + "\n"
    history.write_text(changed)
    assert rollout.daily.main(args) == 1
    assert signal.read_bytes() == old_signal
    assert history.read_text() == changed


def test_failed_daily_pair_encoding_leaves_inputs_safe_and_next_run_can_stage(tmp_path, monkeypatch):
    cal = candidate(tmp_path)
    write_json(tmp_path / "breadth.json", current())
    history, signals = tmp_path / rollout.HISTORY, tmp_path / rollout.SIGNALS
    write_json(signals, {"markets": {"us": {"asOf": "2026-12-16"}}})
    old = history.read_bytes(), signals.read_bytes()
    stage = tmp_path / "pair"
    args = ["--calibration", str(tmp_path / rollout.CALIBRATION), "--history", str(history),
            "--breadth", str(tmp_path / "breadth.json"), "--out", str(signals),
            "--bars-file", str(tmp_path / "index-bars.pkl"), "--stage-directory", str(stage)]

    def fail_second_file(path, payload):
        assert file_digest(path.with_name(rollout.HISTORY)) == payload["markets"]["us"]["calibration"]["historySha256"]
        raise OSError("simulated interruption after CSV serialization")

    with monkeypatch.context() as faults:
        faults.setattr(rollout.daily, "write_json_atomic", fail_second_file)
        assert rollout.daily.main(args) == 1
    assert (history.read_bytes(), signals.read_bytes()) == old
    assert not stage.exists() and not list(tmp_path.glob(".breadth-pair-*"))
    assert rollout.daily.main(args) == 0
    assert (history.read_bytes(), signals.read_bytes()) == old
    receipt = json.loads((stage / rollout.SIGNALS).read_text())["markets"]["us"]["calibration"]
    assert receipt["historySha256"] == file_digest(stage / rollout.HISTORY)
    assert receipt["generatedAt"] == cal["generatedAt"]


def test_universe_only_publishes_the_pair_after_the_staging_step_succeeds():
    jobs = yaml.safe_load((ROOT / ".github/workflows/universe-full.yml").read_text())["jobs"]
    steps = next(job["steps"] for job in jobs.values() if job.get("outputs", {}).get("archive_payload"))
    by_id = {step["id"]: step for step in steps if "id" in step}
    pair = by_id["breadth_daily_publish"]
    assert "--stage-directory" in by_id["notice_soft_05"]["run"]
    assert "steps.notice_soft_05.outcome == 'success'" in pair["if"]
    assert "steps.publish_generated.outcome == 'success' || steps.publish_legacy.outcome == 'success'" in pair["if"]
    assert pair["continue-on-error"] is True
    for name in (rollout.CALIBRATION, rollout.HISTORY, rollout.SIGNALS):
        assert f"--exclude-path docs/report/{name}" in by_id["publish_generated"]["run"]
        assert f"git add -f -- docs/report/{name}" not in by_id["publish_legacy"]["run"]
    assert "breadth_daily_publish" not in by_id["nightly_inputs"]["if"]
