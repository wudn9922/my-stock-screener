"""Export only the public cooldown fields of currently blocked archive symbols."""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sys

from scripts import kline_archive_hold_diagnostics as hold_diag
from scripts import jsonio, kline_instruments, market_holds, universe_cache, us_revision_evidence


def safe_date(value, *, with_time=False):
    if not isinstance(value, str):
        return None
    try:
        if with_time:
            stamp = datetime.fromisoformat(value)
            return stamp.isoformat() if stamp.utcoffset() is not None else None
        day = date.fromisoformat(value)
        return value if day.isoformat() == value else None
    except ValueError:
        return None


def snapshot(state):
    if (not isinstance(state, dict) or type(state.get("version")) is not int
            or state["version"] != universe_cache.STATE_VERSION
            or not isinstance(state.get("symbols"), dict)):
        raise ValueError("invalid state")
    rows = []
    for symbol, entry in sorted(state["symbols"].items()):
        if not isinstance(entry, dict):
            raise ValueError("invalid entry")
        blocked = entry.get("archiveAdjustmentBlocked", False)
        if type(blocked) is not bool:
            raise ValueError("invalid blocked flag")
        if not blocked:
            continue
        if not (market_holds.SYMBOL.fullmatch(symbol) or symbol in kline_instruments.INDEX_METADATA):
            raise ValueError("unexpected blocked identifier")
        code = entry.get("archiveAdjustmentBlockReason")
        known = isinstance(code, str) and (code in market_holds.ARCHIVE_REASONS or code == "us-source-revision")
        fails = entry.get("fails")
        detail = hold_diag.project(entry.get(hold_diag.KEY), code)
        rows.append({**({"holdDiagnostic": detail} if detail is not None else {}),
                     "symbol": symbol, "fails": fails if type(fails) is int and fails >= 0 else None,
                     "retryAfter": safe_date(entry.get("retryAfter")),
                     "blockReason": code if known else "unclassified",
                     "blockedAt": safe_date(entry.get("archiveAdjustmentBlockedAt"), with_time=True),
                     "hasMark": us_revision_evidence.MARK in entry,
                     "hasStateKey": us_revision_evidence.STATE_KEY in entry})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.destination.resolve() == args.state.resolve():
            raise ValueError("separate destination required")
        # Do not let a stale phase masquerade as today's state after an input error.
        args.destination.unlink(missing_ok=True)
        rows = snapshot(json.loads(args.state.read_text(encoding="utf-8")))
        args.destination.parent.mkdir(parents=True, exist_ok=True)
        # Atomic replacement prevents partial JSON from being picked up by the uploader.
        jsonio.write_json_atomic(args.destination, rows, compact=True)
    except (OSError, TypeError, ValueError, OverflowError, RecursionError):
        # Never echo exceptions, unchecked state, rejected values, or credential-bearing fields.
        print("::warning::Blocked-state audit snapshot unavailable; no verified snapshot for this phase.", file=sys.stderr)
        return 1
    print(f"Blocked-state audit: {len(rows)} symbols")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
