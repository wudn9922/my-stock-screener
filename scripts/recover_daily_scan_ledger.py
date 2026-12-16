#!/usr/bin/env python3
"""Recover verified missing daily scans from local copies of published Git commits.

Dry-run by default. Read the exact report object from each commit, not the rolling
generated tip. Git history must already be available in the supplied source repo.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from . import build_signal_outcomes as signals
else:
    import build_signal_outcomes as signals

# (market, session, published daily output commit, matching row count)
# These commits are pinned from successful Daily Stock Screener publish logs, not
# inferred from a later quote dump or the generated branch's squashed history.
# Taiwan Dec 2 had no matching dated scan in its retained/published inputs and is
# deliberately absent. Its gap remains visible in signal-outcomes.json.
PUBLISHED = (
    ("US", "2026-11-13", "b838da632d58a291242f1df85ab88e5584d6f8fc", 106),
    ("US", "2026-11-20", "af7a959824fc0956075a7daf8bbc9802c9d2c103", 112),
    ("US", "2026-11-27", "e7ddf1205e7e599ecbfc44e255ea21207604e255", 164),
    ("US", "2026-11-30", "55670bdf35229c62beb4c34ef4ec72443477b1e1", 207),
    ("US", "2026-12-02", "56b4206d74fcdaadfb32aa84acb08ca61475a5d5", 164),
    ("US", "2026-12-03", "757528e3c1185bb20e55067b09efea0c1104b1f9", 169),
)


def read_published(repo, commit):
    signals.require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, signals.LABEL, "invalid source commit")
    # Disable implicit fetch in a partial clone; the operation does not access any
    # network source or resolve a moving branch.
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:docs/report/latest.json"],
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}, text=True, capture_output=True, check=False,
    )
    signals.require(proc.returncode == 0, signals.LABEL,
                    f"missing published report at {commit}; fetch/cache that exact revision separately")
    return json.loads(proc.stdout)


def plan(root, repo, records=PUBLISHED):
    """Preflight every source before creating any new immutable shard."""
    signals.unique_keys((f"{market}:{stamp}" for market, stamp, _, _ in records), signals.LABEL)
    ledger = root / "docs/report/signal-ledger"
    staged = []
    for market, stamp, commit, expected in records:
        if any((ledger / f"{market}-{stamp}-{kind}.json").exists()
               for kind in ("daily-scan-v1", "daily-scan-v2")):
            continue
        signals.day(stamp)
        signals.require(stamp in signals.exchange_sessions(market.lower(), stamp, stamp)
                        and stamp not in signals.verified_closures(market.lower()),
                        signals.LABEL, "recovery date is not a trading session")
        report = read_published(repo, commit)
        signals.require(report.get("version") == 1, signals.LABEL, "unsupported public report version")
        report_date = report.get("reportDate")
        signals.day(report_date)
        kind = signals.daily_scan_type(report, market, stamp)
        signals.require(kind is not None, signals.LABEL, "unverified scan rule or session")
        path = ledger / f"{market}-{stamp}-{kind}.json"
        rows = signals.daily_scan_rows(report, market, stamp, require_latest=True)
        signals.require(bool(rows) and len(rows) == expected and report_date >= stamp,
                        signals.LABEL, f"{market} {stamp}: published scan count or date mismatch")
        staged.append((path, {"version": 1, "market": market, "signalType": kind,
                              "triggerDate": stamp, "rows": rows,
                              "source": {"kind": "published-git-report", "commit": commit,
                                         "reportDate": report_date, "generatedAt": report.get("generatedAt")}}))
    return staged


def recover(root, repo, *, apply=False, records=PUBLISHED):
    staged = plan(root, repo, records)
    for path, doc in staged:
        if apply:
            signals.require(not path.exists(), signals.LABEL, f"signal shard already exists: {path.name}")
            signals.write(path, doc)
        print(f"{'Added' if apply else 'Would add'} {path.name}: {len(doc['rows'])} rows from {doc['source']['commit']}")
    return len(staged)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Root of the explicitly selected output workspace")
    parser.add_argument("--source-repo", type=Path, default=signals.ROOT)
    parser.add_argument("--apply", action="store_true", help="Write only new shards to the selected workspace")
    args = parser.parse_args(argv)
    try:
        count = recover(args.root, args.source_repo, apply=args.apply)
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print(f"::error::Daily scan recovery rejected: {exc}", file=sys.stderr)
        return 1
    print(f"Daily scan recovery: {count} new shards{' (preview)' if not args.apply else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
