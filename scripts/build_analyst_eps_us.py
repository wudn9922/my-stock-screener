"""Collect analyst (not GAAP) EPS on an independent, bounded daily lane. Run from the repo root."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from zoneinfo import ZoneInfo

from atlas.scripts.build_valuation_us import Yahoo
from scripts import analyst_eps_us as eps
from scripts import jsonio

# One symbol = one quoteSummary GET for both modules (+ identity and latest split metadata).
MAX_SYMBOLS = 80
PRIORITY_SLOTS = 16
HTTP_LIMIT = (
    MAX_SYMBOLS + 2
)  # original Yahoo cookie and crumb requests, across the whole job
WALL_SECONDS = 180
RIGHTS = "automated-collection+permanent-history+public-redistribution"
OUTPUT = Path("docs/report/analyst-eps/us.json")
CONTROL = Path(
    ".cache/analyst-eps-control.json"
)  # tiny Actions checkpoint; never public data
URL = "https://query1.finance.yahoo.com/v10/finance/quoteSummary/{}"


class StopSource(RuntimeError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_until(value, now):
    if not isinstance(value, str):
        return 0
    if re.fullmatch(r"[0-9]{1,12}", value):
        return int(now.timestamp()) + int(value)
    try:
        when = parsedate_to_datetime(value)
        return int(when.timestamp()) if when and when.tzinfo else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def due(root, now):
    f = root / CONTROL
    if not f.exists():
        return True
    marker = read(f)
    return (
        marker["runOn"]
        < now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        and marker.get("retryAfter", 0) <= now.timestamp()
    )


class CountedSession:
    """Same Yahoo transport as valuation. Avoid redirects/retries consuming uncounted calls;
    a 429 even on the initial cookie request stops *before* contacting the crumb endpoint."""

    def __init__(self, session, deadline, clock):
        self.session, self.deadline, self.clock = session, deadline, clock
        self.calls = 0

    def get(self, url, **kwargs):
        left = self.deadline - self.clock()
        if self.calls >= HTTP_LIMIT or left < 1:
            raise StopSource("budget")
        self.calls += 1
        response = self.session.get(
            url,
            **{
                **kwargs,
                "allow_redirects": False,
                "timeout": min(kwargs["timeout"], left),
            },
        )
        if response.status_code in (401, 403, 429):
            raise StopSource(
                f"HTTP {response.status_code}",
                getattr(response, "headers", {}).get("Retry-After"),
            )
        if 300 <= response.status_code < 400:
            raise StopSource("redirect not followed")
        return response


def licensed():
    return os.getenv("ATLAS_ANALYST_EPS_RIGHTS_SCOPE") == RIGHTS and bool(
        os.getenv("ATLAS_ANALYST_EPS_LICENSE_REF", "").strip()
    )


def live_client(deadline, clock):
    if not licensed():
        raise StopSource("missing data rights")
    from curl_cffi import requests  # already used by the valuation job

    return Yahoo(
        session=CountedSession(requests.Session(impersonate="chrome"), deadline, clock)
    )


def read(path):
    # Corrupt is never "missing": do not bootstrap a new four-quarter archive over the old one.
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def load_old(path):
    if not path.exists():
        return {"version": 1, "items": {}}
    doc = read(path)
    if (
        doc.get("version") != 1
        or not isinstance(doc.get("items"), dict)
        or not doc.get("asOf")
    ):
        raise ValueError("invalid previous analyst EPS archive; retained")
    for symbol, item in doc["items"].items():
        if not eps.US_SYMBOL.fullmatch(symbol) or not isinstance(item, dict):
            raise ValueError("invalid archived entry")
        rows = item.get("quarters")
        if not isinstance(rows, list) or not isinstance(item.get("next"), list):
            raise ValueError("missing archived history")
        if len({q.get("sourceEnd") for q in rows}) != len(rows) or any(
            not eps.iso(q.get("sourceEnd"))
            or not isinstance(q.get("observations"), dict)
            for q in rows
        ):
            raise ValueError("invalid archived observation; retained")
    return doc


def read_inputs(root):
    directory = read(root / "docs/atlas/symbols/directory.json")
    # The directory excludes ETFs/funds and is broader than the full-market metric rows.
    rows = directory.get("items")
    if not isinstance(rows, list):
        raise ValueError("invalid directory")
    names = {
        r[0]: r[1]
        for r in rows
        if isinstance(r, list)
        and len(r) >= 3
        and isinstance(r[1], str)
        and isinstance(r[0], str)
        and eps.US_SYMBOL.fullmatch(r[0])
        and r[2] not in ("TWSE", "TPEx")
        and not r[0].endswith((".TW", ".TWO"))
    }
    universe = read(root / "docs/report/universe.json")
    fields = universe["fields"]
    c, s = fields.index("marketCap"), fields.index("symbol")
    caps = {
        r[s]: eps.num(r[c]) or 0
        for r in universe["markets"]["US"]["rows"]
        if len(r) > max(c, s)
    }
    history = read(root / "docs/atlas/valuation/us-events.json").get("history", {})
    if not names or not caps or not isinstance(history, dict):
        raise ValueError(
            "missing current directory, market caps, or confirmed earnings calendar"
        )
    return names, caps, history


def doc_for(root, symbol):
    p = root / "docs/report/financials" / (symbol + ".json")
    return read(p) if p.is_file() else {}


def meta(doc):
    quarter = doc.get("quarterly") or {}
    return {
        **{
            k: doc[k]
            for k in (
                "market",
                "symbol",
                "currency",
                "foreignReporter",
                "adrRatio",
                "split",
            )
            if k in doc
        },
        "quarterly": {
            k: quarter[k]
            for k in ("end", "secEnd", "epsFiling", "secIncomeFiling")
            if k in quarter
        },
    }


def release_day(doc, observed):
    dates = {k for k, sess in observed.items() if eps.iso(k) and sess in ("bmo", "amc")}
    quarter = doc.get("quarterly") or {}
    # Only latest-quarter filing dates, never a cache checked/generated timestamp or future forecast.
    for name in ("epsFiling", "secIncomeFiling"):
        values = quarter.get(name) or []
        row = values[-1] if values and isinstance(values[-1], dict) else {}
        if eps.iso(row.get("filed")) and row.get("form") in (
            "10-Q",
            "10-K",
            "20-F",
            "40-F",
        ):
            dates.add(row["filed"])
    return max(dates, default="")


def queue(eligible, caps, releases, items, today):
    def stamp(s):
        return (
            items.get(s, {}).get("lastAttemptOn")
            or items.get(s, {}).get("checkedOn")
            or ""
        )

    available = {s for s in eligible if stamp(s) < today}
    recent = sorted(
        (
            s
            for s in available
            if releases[s]
            and 0 <= eps.gap(today, releases[s]) <= 7
            and stamp(s) < releases[s]
        ),
        key=lambda s: (-int(releases[s].replace("-", "")), -caps.get(s, 0), s),
    )
    urgent = recent[:PRIORITY_SLOTS]
    # Publish-day names go first; reserve the rest for oldest checked, cap-descending inside each cohort.
    normal = sorted(
        available - set(urgent), key=lambda s: (stamp(s), -caps.get(s, 0), s)
    )
    return (urgent + normal)[:MAX_SYMBOLS]


def collect(
    root, make_client=live_client, now=None, clock=time.monotonic, pause=time.sleep
):
    root = Path(root)
    moment = now or datetime.now(timezone.utc)
    today = moment.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    out = root / OUTPUT
    old = load_old(out)
    if not due(root, moment):
        return {"result": "already-checked-or-cooling", "attempts": 0}
    if old.get("runOn") == today:
        return {"result": "already-checked", "attempts": 0}
    items = copy.deepcopy(old["items"])
    names, caps, history = read_inputs(root)
    docs, releases = {}, {}
    # Recheck archived split/currency bases even when this ticker is not in today's HTTP batch.
    # Stream financial files; do not hold the full US financial archive in memory.
    for sym in sorted(names.keys() | items.keys()):
        doc = meta(doc_for(root, sym))
        blocked = eps.qualify(sym, names.get(sym, ""), doc) or (
            None if sym in names else "not-current-listed-US"
        )
        if sym in items:
            eps.present(items[sym], doc, today, blocked)
        if not blocked:
            docs[sym] = doc
            releases[sym] = release_day(doc, history.get(sym, {}))
    order = queue(docs, caps, releases, items, today)
    deadline = clock() + WALL_SECONDS
    attempted, failures, result = 0, 0, "complete"
    wait_until = 0
    try:
        provider = make_client(deadline, clock) if order else None
        for sym in order:
            if clock() + 1 >= deadline:
                result = "time-budget"
                break
            entry = items.get(sym) or {"quarters": [], "next": []}
            attempted += 1
            try:
                response = provider.get_json(
                    URL.format(sym),
                    {
                        "modules": "earningsHistory,earningsTrend,price,defaultKeyStatistics"
                    },
                )
                eps.apply(entry, docs[sym], response, today)
                entry.pop("lastAttemptResult", None)
                failures = 0
            except StopSource:
                raise
            except (ValueError, KeyError, TypeError, RuntimeError) as error:
                # Backstop the shared client's HTTP errors as well as CountedSession's typed stops.
                if re.search(r"HTTP (?:401|403|429)\b", str(error)):
                    raise StopSource("source denied/throttled") from None
                entry["lastAttemptResult"] = (
                    "unavailable"  # never log response bodies or credentials
                )
                failures += 1
            entry["lastAttemptOn"] = today
            items[sym] = entry
            if failures >= 3:
                result = "consecutive-unavailable"
                break
            pause(0.5)
    except StopSource as error:
        wait_until = retry_until(error.retry_after, moment)
        result = (
            str(error)
            if str(error) in ("HTTP 429", "HTTP 401", "HTTP 403", "budget")
            else "source-stopped"
        )
    except Exception:
        # Bootstrap/connection/JSON issues: return saved work; do not invent zero EPS or retry.
        result = "connection-unavailable"
    # First-call 429 must leave the public JSON byte-identical, but subsequent naturally
    # triggered runs today (or before Retry-After) must not hit the source again.
    if order:
        jsonio.write_json_atomic(
            root / CONTROL, {"runOn": today, "retryAfter": wait_until}, compact=True
        )
    if items != old["items"]:
        doc = {
            "version": 1,
            "asOf": moment.astimezone(timezone.utc).isoformat(),
            "runOn": today,
            "source": "Yahoo quoteSummary (analyst basis, not filed GAAP)",
            "items": items,
        }
        jsonio.write_json_atomic(str(out), doc, compact=True, newline=True)
    return {
        "result": result,
        "attempts": attempted,
        "eligible": len(docs),
        "idealDays": math.ceil(len(docs) / MAX_SYMBOLS),
        "rotationDaysAtReservedCapacity": math.ceil(
            len(docs) / (MAX_SYMBOLS - PRIORITY_SLOTS)
        ),
    }


def main():
    # A granted licence must cover both the automated archive and PUBLIC redistribution.
    # Presence of a Yahoo cookie / API key, or Atlas being noncommercial, is not a grant.
    if not licensed():
        print(
            "Disabled: no recorded data rights for this analyst EPS use; no requests or file changes."
        )
        return 0
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--due":
            with Path(sys.argv[2]).open("a", encoding="utf-8") as f:
                print(
                    "due=" + str(due(Path.cwd(), datetime.now(timezone.utc))).lower(),
                    file=f,
                )
            return 0
        print(json.dumps(collect(Path.cwd()), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError):
        print("Analyst EPS inputs invalid; keeping previous output.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
