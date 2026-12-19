"""Short-lived public-evidence deferrals; no report, token or provider data.

Shared by the daily Conservative PE analysis and the free-fill workflow. The
free fill has no native schedule since #915: only owner dispatches (including
`delivery`, deduplicated by the 37-minute slot in scheduled_workflow_guard)
read or write this cache. A hold never outlives HOLD_DAYS and is not tied to
any schedule end date, so it needs no separate expiry when dispatches stop.
"""
from datetime import date, timedelta
import json
from pathlib import Path
import re

from scripts import jsonio


CACHE = Path(".cache/conservative-pe-input-holds.json")
SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,19}$")
HOLD_DAYS = {"missing-name": 3, "empty-public-evidence": 3}


class InputHolds:
    def __init__(self, path, today):
        self.path, self.rows = path, {}
        if path is None:
            return
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if document["version"] != 1 or not isinstance(document["rows"], dict):
                return
            for symbol, item in document["rows"].items():
                try:
                    reason = item["reason"]
                    until = date.fromisoformat(item["retryAfter"])
                    if (SYMBOL.fullmatch(symbol) and reason in HOLD_DAYS
                            and today < until <= today + timedelta(days=max(HOLD_DAYS.values()))):
                        self.rows[symbol] = (reason, until)
                except (TypeError, KeyError, ValueError, AttributeError):
                    continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Cache loss cannot turn a potentially valid report into a permanent skip.
            pass

    def active(self, company, today, sec):
        prior = self.rows.get(company["symbol"])
        if not prior or prior[1] <= today:
            return None
        reason, _ = prior
        if reason == "missing-name" and (company.get("companyName") or sec.row(company)):
            # Same sources as SecSegments.company_name: a new directory name or
            # validated SEC filing row lifts the hold early.
            return None
        if reason == "empty-public-evidence":
            segments = sec.segments(company, today)
            if segments and segments.get("facts") and segments.get("riskFactors"):
                return None  # new verified filing can lift the hold early
        return prior

    def remember(self, symbol, reason, today):
        if self.path is None or not SYMBOL.fullmatch(symbol) or reason not in HOLD_DAYS:
            return
        self.rows[symbol] = (reason, today + timedelta(days=HOLD_DAYS[reason]))
        self.save(today)

    def clear(self, symbol, today):
        if self.path is not None and self.rows.pop(symbol, None):
            self.save(today)

    def save(self, today):
        rows = {symbol: {"reason": reason, "retryAfter": until.isoformat()}
                for symbol, (reason, until) in sorted(self.rows.items()) if until > today}
        try:
            jsonio.write_json_atomic(self.path, {"version": 1, "rows": rows}, newline=True, create_dirs=True)
        except OSError:
            print("Public-evidence cooldown cache unavailable", flush=True)
