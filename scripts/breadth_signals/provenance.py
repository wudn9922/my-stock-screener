"""Receipts for the trusted inputs of the automatic US breadth rule switch."""
from datetime import timedelta
import hashlib
import re

from scripts import jsonio
from scripts.indicator_liquidity import RULE
from scripts.status_refresh_gate import timestamp

PUBLICATION = "breadth-us-publication.json"
MAX_LEAF = 8 * 1024 * 1024


def file_digest(path):
    if path.is_symlink() or path.stat().st_size > MAX_LEAF:
        raise ValueError("Invalid breadth input file")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def market_breadth(document):
    market = (document.get("markets") or {}).get("us") or {}
    if (document.get("version") == 1 and market.get("scope") == "full"
            and (market.get("liquidity") or {}).get("rule") == RULE
            and market.get("update") is None):
        return market
    return {}


def make_receipt(breadth, digest, run_id, attempt, head_sha):
    return {"version": 1, "market": "us", "runId": run_id, "attempt": attempt, "headSha": head_sha,
            "rule": RULE, "asOf": market_breadth(breadth).get("asOf"),
            "generatedAt": breadth.get("generatedAt"), "sha256": digest}


def record_publication(report, run_id, attempt, head_sha, now):
    source = report / "breadth.json"
    digest = file_digest(source)
    document = jsonio.read_json(source, {})
    market = market_breadth(document)
    if not market:
        return False
    if (type(run_id) is not int or run_id <= 0 or type(attempt) is not int or attempt <= 0
            or not re.fullmatch(r"[a-f0-9]{40}", head_sha)):
        raise ValueError("Invalid universe producer identity")
    stamp = timestamp(document.get("generatedAt"))
    if not timedelta(0) <= now - stamp <= timedelta(minutes=15):
        return False
    previous = jsonio.read_json(report / PUBLICATION, {}) or {}
    if (previous.get("sha256") == digest
            or (previous.get("generatedAt") and timestamp(previous["generatedAt"]) >= stamp)):
        return False  # A later attempt must not relabel an unchanged/older output.
    from scripts.build_full_market_breadth import verified_prior

    if not verified_prior("us", market):
        return False
    receipt = make_receipt(document, digest, run_id, attempt, head_sha)
    jsonio.write_json_atomic(report / PUBLICATION, receipt, compact=True)
    return True


def valid_receipt(receipt, document, source_hash, upstream):
    head = upstream.get("head_sha")
    if not isinstance(receipt, dict) or any(type(receipt.get(k)) is not int for k in ("version", "runId", "attempt")):
        return False
    if not (isinstance(head, str) and re.fullmatch(r"[a-f0-9]{40}", head)
            and isinstance(source_hash, str) and re.fullmatch(r"[a-f0-9]{64}", source_hash)):
        return False
    return receipt == make_receipt(document, source_hash, upstream["id"], upstream["run_attempt"], head)


def history_lineage(calibration, history_sha, history_day, signals, now):
    """The initial CSV is pinned by calibration, each append by its US signal receipt."""
    cal_time = timestamp(calibration.get("generatedAt"))
    sample_end = (calibration.get("sample") or {}).get("end")
    if (calibration.get("liquidityRule") != RULE or cal_time > now
            or not sample_end or not sample_end <= history_day):
        return False, False
    established = calibration.get("historySha256") == history_sha and sample_end == history_day
    signals = signals or {}
    market = (signals.get("markets") or {}).get("us") or {}
    evidence = market.get("calibration") or {}
    try:
        signal_time_valid = cal_time <= timestamp(signals.get("generatedAt")) <= now
    except ValueError:
        signal_time_valid = False
    appended = (market.get("applicable") is True and signal_time_valid and market.get("asOf") == history_day
                and evidence.get("liquidityRule") == RULE and evidence.get("historySha256") == history_sha
                and evidence.get("generatedAt") == calibration.get("generatedAt"))
    return established, appended
