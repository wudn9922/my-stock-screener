"""Private Yahoo decision windows in the existing Actions cache, outside all publish paths."""

from __future__ import annotations

from datetime import date, datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path

from breakout_alert import yahoo_cash

NAME = "us-decision-windows-v1.json"
MAX_EXTRA = 80
MAX_SECONDS = 100


@lru_cache(maxsize=2)
def load(directory):
    try:
        data = json.loads((Path(directory) / NAME).read_bytes())
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, ValueError):
        pass
    return {}


def lookup(symbol):
    root = os.environ.get("UNIVERSE_CACHE_DIR", ".cache/universe-full")
    return load(root).get(symbol)


def attach(frame, symbol, directory):
    if directory and yahoo_cash.ATTR not in frame.attrs:
        frame.attrs[yahoo_cash.ATTR] = load(str(directory)).get(symbol)


def hint_day(value):
    # v7 reports an ex-date as UTC midnight, not the exchange opening timestamp.
    if isinstance(value, dict):
        value = value.get("raw")
    if type(value) is int and value > 0:
        try:
            return datetime.fromtimestamp(value, timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    return None


class Update:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.records = load(str(directory)).copy()
        self.hints = {}
        self.received = set()

    def quotes(self, response):
        for row in response["quoteResponse"]["result"]:
            if isinstance(row, dict):
                day = hint_day(row.get("exDividendDate"))
                if day:
                    self.hints[row.get("symbol")] = day

    def check_hint(self, symbol, record):
        hint = self.hints.get(symbol)
        if hint and record["start"] <= hint <= record["through"] and hint not in record["factors"]:
            # A snapshot can announce an ex-day before v8 supplies its amount.
            # Never treat this disagreement as a zero payment.
            record = dict(record, factors={**record["factors"], hint: None})
        self.records[symbol] = record
        return record

    def chart(self, symbol, payload, *, full):
        try:
            new = yahoo_cash.from_chart(payload, symbol)
            if not new:
                return False
            old = self.records.get(symbol, {})
            if old.get("through", "") > new["through"]:
                return False
            if old.get("through", "") >= new["start"] and old.get("start", "") < new["start"]:
                # Replacing the overlap also removes cancelled and corrected entries.
                # Keep its first day if this packet lacked the preceding close.
                prior = {d: v for d, v in old["factors"].items() if d < new["start"]}
                if new["start"] in old["factors"] and new["start"] in new["factors"]:
                    prior[new["start"]] = old["factors"][new["start"]]
                    new["factors"].pop(new["start"], None)
                new["factors"] = {**prior, **new["factors"]}
                new["start"] = min(new["start"], old["start"])
                new["full"] = full or old.get("full", False)
            else:
                new["full"] = full
            new["checked"] = new["through"]
            new["hint"] = self.hints.get(symbol)
            self.check_hint(symbol, new)
            self.received.add(symbol)
            return True
        except (ArithmeticError, ValueError, KeyError, IndexError, TypeError, OSError, AttributeError):
            return False

    def plan(self, bars):
        queue = []
        for symbol, bar in bars.items():
            day = bar["date"]
            hint = self.hints.get(symbol)
            record = self.records.get(symbol, {})
            try:
                checked = record.get("checked")
                age = (date.fromisoformat(day) - date.fromisoformat(checked)).days if checked else None
                if not checked and record.get("attempt"):
                    if (
                        date.fromisoformat(day) - date.fromisoformat(record["attempt"])
                    ).days < 7 and hint != day:
                        continue
                    record = {}
                if record and (not isinstance(record["factors"], dict) or age is None):
                    raise ValueError
                if record:
                    record = self.check_hint(symbol, record)
                unresolved = (
                    hint and hint <= day and hint in record.get("factors", {}) and not record["factors"][hint]
                )
                if record and record["through"] >= day and record.get("full") and not unresolved:
                    continue
                due = hint and hint <= day and (not checked or hint > checked)
                # A quote can advance an existing window only when the latest known
                # ex-date is covered or the same announced date is still in the future.
                covered = hint and checked and (hint <= checked or (day < hint == record.get("hint")))
                if covered and not unresolved and age <= 30:
                    self.records[symbol] = dict(record, through=max(day, record["through"]))
                    if record.get("full"):
                        continue
                if not hint and not record:
                    continue
                queue.append(
                    (
                        0 if (due and checked) or unresolved else 1 if hint == day else 2,
                        record.get("attempt", ""),
                        checked or "",
                        symbol,
                    )
                )
            except (KeyError, TypeError, ValueError):
                self.records.pop(symbol, None)
        return [item[-1] for item in sorted(queue)]

    def finish(self, job, delay, limited):
        started = job.clock()
        bars = job.snapshots.get("US", {}).get("bars", {})
        count = 0
        for symbol in self.plan(bars):
            if (
                job.chart_stopped
                or count >= MAX_EXTRA
                or job.time_left() <= 65
                or job.clock() - started >= MAX_SECONDS - 31
            ):
                break
            old = self.records.get(symbol, {})
            if old.get("attempt") == job.today:
                continue
            count += 1
            job.sleep(delay)
            try:
                # One request, no fallback/retry. No writes to the bars or adjustment queues.
                payload = job.net.cash_chart(symbol)
                self.chart(symbol, payload, full=True)
            except limited:
                break
            except Exception as exc:
                job.log(f"US cash unavailable: {symbol} ({type(exc).__name__})")
            self.records.setdefault(symbol, {})["attempt"] = job.today
        if job.listing.get("US"):
            self.records = {s: v for s, v in self.records.items() if s in job.listing["US"] or s == "SPY"}
        path = self.directory / NAME
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.records, separators=(",", ":"), allow_nan=False))
        tmp.replace(path)
        load.cache_clear()
        job.log(
            f"US cash: {count} extra requests in {job.clock() - started:.2f}s, "
            f"{len(self.received)} charts with actions"
        )
