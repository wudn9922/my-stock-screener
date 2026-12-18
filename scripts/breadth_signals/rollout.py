"""Switch breadth calibration only from a trusted, current US publication."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import math
import os
import shutil
from pathlib import Path

from scripts import jsonio
from scripts.indicator_liquidity import RULE, coverage_universe
from scripts.market_sessions import latest_completed_session
from scripts.nightly_market_slices import UNIVERSE, UNIVERSE_WORKFLOW, bounded_run
from scripts.status_refresh_gate import timestamp
from . import daily, rules
from .provenance import PUBLICATION, file_digest, market_breadth, record_publication, valid_receipt

CALIBRATION = "breadth-us-calibration.json"
HISTORY = "breadth-us-history.csv"
SIGNALS = "breadth-signals.json"
MAX_INPUT_AGE = timedelta(hours=24)


def transition_plan(event, repository, breadth, calibration, now, *, receipt=None, source_hash=None,
                    history=None, previous_signal=None):
    run = bounded_run(event, repository, name=UNIVERSE, path=UNIVERSE_WORKFLOW)
    if run.get("event") != "workflow_run":
        return None, None, "不是每日報告的自然發布"
    prior_rule = calibration.get("liquidityRule")
    if prior_rule not in (None, RULE):
        return None, None, "已發布校準規則未知，不得以本次校準覆蓋"
    market = market_breadth(breadth)
    if not market or not valid_receipt(receipt, breadth, source_hash, run):
        return None, None, "尚無這次執行實際發布的新口徑美股寬度憑證"
    start, end = timestamp(run.get("run_started_at")), timestamp(run.get("updated_at"))
    generated = timestamp(breadth.get("generatedAt"))
    if not start <= generated <= end <= now or now - generated > MAX_INPUT_AGE:
        return None, None, "美股寬度不屬於本次成功發布，或已過期"
    day = market.get("asOf")
    if (day != latest_completed_session("us", generated, settle_minutes=15)
            or day != latest_completed_session("us", now, settle_minutes=15)):
        return None, None, "美股寬度不是產生時與目前都已完成的最新交易日"

    from scripts.build_full_market_breadth import verified_prior

    try:
        if not verified_prior("us", market):
            return None, None, "美股覆蓋或歷史欄位未通過驗證"
    except (TypeError, ValueError, IndexError, AttributeError, KeyError):
        return None, None, "美股覆蓋或歷史欄位未通過驗證"
    if prior_rule is None:
        return day, "full", "流動性規則改變，需要一併重建校準、長歷史及訊號"
    if history is None or not history.is_file():
        return None, None, "已有同口徑校準，但沒有可驗證的長歷史"
    h = daily.load_history(history)
    digest = file_digest(history)
    old_day = str(h.index[-1].date()) if not h.empty else ""
    sample_end = (calibration.get("sample") or {}).get("end")
    deployed = (previous_signal or {}).get("markets", {}).get("us") or {}
    evidence = deployed.get("calibration") or {}
    cal_time = timestamp(calibration.get("generatedAt"))
    if cal_time > now:
        return None, None, "校準時間晚於本次檢查，不可沿用"
    try:
        signal_time_valid = cal_time <= timestamp((previous_signal or {}).get("generatedAt")) <= now
    except ValueError:
        signal_time_valid = False
    signal_matches = (deployed.get("applicable") is True and signal_time_valid
                      and evidence.get("liquidityRule") == RULE
                      and evidence.get("generatedAt") == calibration.get("generatedAt")
                      and evidence.get("historySha256") == digest and deployed.get("asOf") == old_day)
    calibrated_matches = calibration.get("historySha256") == digest and sample_end == old_day
    if not sample_end or not sample_end <= old_day <= day or not (calibrated_matches or signal_matches):
        return None, None, "長歷史不能以當前校準或上次訊號憑證核對，保留上一組"
    validate_calibration(calibration, h, strict_warning=True)
    if signal_matches and day == old_day:
        return None, None, "校準、長歷史與當日訊號已同口徑"
    return day, "signals", "長歷史已核實，只補同日訊號，不重抓長歷史"


def validate_calibration(cal, hist, as_of=None, *, strict_warning=False):
    sample = cal.get("sample") or {}
    start = date.fromisoformat(sample.get("start", "9999-12-31"))
    if start > date(2004, 12, 31):
        raise ValueError("校準樣本開始晚於 2004 年；保持上一組輸出")
    for ticker in rules.INDICES:
        trades = (cal.get("indices", {}).get(ticker) or {}).get("trades")
        if type(trades) is not int or trades < 50:
            raise ValueError(f"{ticker} 校準交易不足 50 筆；保持上一組輸出")
    sp = cal["indices"]["^GSPC"]
    hit, base = sp.get("hitRate"), sp.get("baseRate")
    if (any(type(value) not in (int, float) or not math.isfinite(value) for value in (hit, base))
            or not .60 <= hit <= .70 or hit <= base):
        message = "S&P 500 calibration differs from the expected hit-rate range; review before interpreting."
        if as_of is not None or strict_warning:
            raise ValueError(message)
        print("::warning::" + message)
    if as_of is None:
        return  # Preserve the existing quarterly calibration floor.
    if (cal.get("liquidityRule") != RULE or cal.get("rulesVersion") != rules.RULES_VERSION
            or hist.empty or sample.get("end") != as_of
            or str(hist.index[-1].date()) != as_of or str(hist.index[0].date()) != str(start)
            or sample.get("days") != len(hist)):
        raise ValueError("校準、長歷史與當日美股寬度不屬於同一口徑")
    for n in (20, 60):
        cuts = [cal.get("thresholds", {}).get(f"ma{n}", {}).get(f"p{int(q * 100)}")
                for q in rules.ZONE_QUANTILES]
        if (any(type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 100 for x in cuts)
                or sorted(cuts) != cuts):
            raise ValueError("校準百分位缺失或無效")


def build_staged(output, breadth, as_of, *, run_daily=daily.main, reuse_from=None):
    calibration, history = output / CALIBRATION, output / HISTORY
    if reuse_from is not None:
        output.mkdir(parents=True, exist_ok=True)
        for path in (CALIBRATION, HISTORY):
            shutil.copyfile(reuse_from / path, output / path)
    hist = daily.load_history(history)
    cal = jsonio.read_json(calibration)
    validate_calibration(cal, hist, as_of if reuse_from is None else None, strict_warning=True)
    if reuse_from is None:
        snapshot = jsonio.read_json(breadth)["markets"]["us"]
        denominator = coverage_universe(snapshot, snapshot["universeCount"], "us",
                                       evaluated=snapshot["segments"]["all"]["count"])
        observed = float(hist["count"].iloc[-1])
        if (cal.get("historySha256") != file_digest(history)
                or not 0 < denominator or not math.isfinite(observed) or not .90 * denominator <= observed <= denominator):
            raise ValueError("長歷史重建未通過樣本指紋或同日美股 90% 覆蓋")
    target = output / SIGNALS
    if target.exists():
        raise ValueError("暫存目錄已包含舊訊號，不可覆蓋")
    args = ["--calibration", str(calibration), "--history", str(history),
            "--breadth", str(breadth), "--out", str(target)]
    if reuse_from is None:
        args += ["--bars-file", str(output / "index-bars.pkl")]
    code = run_daily(args)
    if code:
        raise ValueError("同口徑訊號驗證未通過；保持所有上一組輸出")
    built = jsonio.read_json(target)["markets"]["us"]
    if (built["asOf"] != as_of or built["calibration"].get("liquidityRule") != RULE
            or built["calibration"].get("historySha256") != file_digest(history)
            or built["calibration"].get("generatedAt") != cal.get("generatedAt")):
        raise ValueError("新訊號的日期或規則與本次校準不符")


def no_regression(report, as_of):
    calibration = jsonio.read_json(report / CALIBRATION, {}) or {}
    signals = jsonio.read_json(report / SIGNALS, {}) or {}
    old_stats = (signals.get("markets") or {}).get("us") or {}
    old_days = [(calibration.get("sample") or {}).get("end"), old_stats.get("asOf")]
    if (report / HISTORY).exists():
        prior = daily.load_history(report / HISTORY)
        if not prior.empty:
            old_days.append(str(prior.index[-1].date()))
    target = date.fromisoformat(as_of)
    if any(date.fromisoformat(value) > target for value in old_days if value is not None):
        raise ValueError("已發布的校準、長歷史或訊號比候選資料新")


def plan_from_environment(report):
    breadth = report / "breadth.json"
    return transition_plan(jsonio.read_json(os.environ["GITHUB_EVENT_PATH"]), os.environ["GITHUB_REPOSITORY"],
                           jsonio.read_json(breadth, {}), jsonio.read_json(report / CALIBRATION, {}),
                           datetime.now(timezone.utc), receipt=jsonio.read_json(report / PUBLICATION, {}),
                           source_hash=file_digest(breadth) if breadth.is_file() else None,
                           history=report / HISTORY, previous_signal=jsonio.read_json(report / SIGNALS, {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "stage", "stamp"))
    parser.add_argument("--report", type=Path, default=Path("docs/report"))
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--as-of")
    parser.add_argument("--mode", choices=("full", "signals"))
    args = parser.parse_args()
    try:
        if args.command == "stamp":
            stamped = record_publication(args.report, int(os.environ["GITHUB_RUN_ID"]),
                                         int(os.environ["GITHUB_RUN_ATTEMPT"]), os.environ["GITHUB_SHA"],
                                         datetime.now(timezone.utc))
            print("Stamped current US breadth output" if stamped else "No current US breadth output to stamp")
            return 0
        if args.command == "stage":
            if args.as_of:
                if plan_from_environment(args.report)[:2] != (args.as_of, args.mode):
                    raise ValueError("校準完畢時，原交易日已不適用")
                no_regression(args.report, args.as_of)
                build_staged(args.staging, args.report / "breadth.json", args.as_of,
                             reuse_from=args.report if args.mode == "signals" else None)
            else:
                validate_calibration(jsonio.read_json(args.staging / CALIBRATION), None)
            return 0
        then, mode, reason = plan_from_environment(args.report)
        print(f"美股寬度自動校準：{reason}")
        if os.environ.get("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
                print(f"day={then or ''}", file=stream)
                print(f"mode={mode or ''}", file=stream)
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        print(f"::warning::美股寬度自動校準未切換，保留上一組資料（{exc}）")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
