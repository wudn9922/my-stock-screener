"""Permanent full-market daily bars; archive records never depend on Actions cache retention.

Only this module writes archive CSVs. Daily imports append; backfill inserts missing
dates with an audit event; a cache-proven adjustment may replace matching dates.
Ordinary imports retain all existing dates and unlisted symbols. The explicit TW
2026-10-23 repair and its exact Git-parent restoration are narrowly audited exceptions.
"""
import argparse
import csv
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import kline_integrity as ki
import universe_cache as uc
import market_sessions as sessions
import tw_archive_segment_limits as segment_limits

from scripts import held_kline_recovery as recovery
from scripts import us_revision_evidence as us_revision

BRANCH = "kline-archive"
OFFICIAL_TWII_VOLUME_REASON = "kline-archive/official-twii-volume"
FIELDS = ["Date", "Open", "High", "Low", "Close", "Volume"]
LOG = "docs/report/kline-corrections.json"
CONFLICTS = "state/conflicts.json"
PROGRESS = "state/backfill.json"
from kline_instruments import (
    bucket as instrument_bucket, url_path as instrument_url_path, INDEX_METADATA, INSTRUMENTS_STATE,
    SHANGHAI_INDEX, is_index as archive_index_symbol, session_market as archive_session_market,
)

SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.^=_-]{0,39}$")
README = """# Permanent full-market daily K-lines

This orphan branch is independent of main, generated and GitHub Pages.
Never delete symbols, squash history, force-push, or expire records.

Layout: tw/<YAHOO_SYMBOL>/<YEAR>.csv and us/<YAHOO_SYMBOL>/<YEAR>.csv.
Date,Open,High,Low,Close,Volume; Yahoo split-adjusted OHLC, NOT dividend-adjusted.
Prices have four decimals; volume is integer shares or empty when unknown.
Ordinary daily updates only append completed sessions accepted by universe-full.
Backfill inserts missing dates with audit records, never replaces disagreements.
Only a cache-proven history adjustment may correct existing dates; every change
has per-year old/new SHA-256 audits in docs/report/kline-corrections.json.
Dates are never removed, except an audited market-wide closed-session placeholder
(an unscheduled closure such as a typhoon day, where every stock has a flat zero-volume
bar at the previous close): status "removed", reason kline-archive/closed-session.
state/ retains resumable backfill progress and deduplicated conflicts.
manifest.json reports the actual symbols, market date bounds, rows and byte size.

Run the verification/publishing tools from main: scripts/kline_archive.py and
scripts/kline_archive_git.py. See docs/KLINE_ARCHIVE.md on main for operations.
"""


def digest(value):
    return hashlib.sha256(value).hexdigest()


def atomic(path, content):
    path = Path(path)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    uc.write_atomic(str(path), content)


def json_write(path, value):
    atomic(path, json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n")


def json_read(path, default):
    path = Path(path)
    return json.loads(path.read_text()) if path.exists() else default


def market_of(symbol):
    if not SYMBOL.fullmatch(symbol) or symbol in (".", ".."):
        raise ValueError(f"Unsafe symbol: {symbol!r}")
    return instrument_bucket(symbol)


def normalize(row):
    """Validate before rounding; missing volume stays empty, never becomes zero."""
    day = str(row[0])[:10]
    if date.fromisoformat(day).isoformat() != day or len(row) != 6:
        raise ValueError("Invalid bar date/column count")
    values = []
    for value in row[1:5]:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0:
            raise ValueError("Nonpositive/nonfinite OHLC")
        values.append(number)
    if not all(math.isfinite(float(v)) for v in values):
        raise ValueError("OHLC exceeds the cache's finite numeric range")
    o, h, l, c = values
    if not l <= min(o, c) <= max(o, c) <= h:
        raise ValueError("Invalid OHLC bounds")
    # Match universe_cache._price's existing Python round(..., 4) exactly; backfill
    # and daily cache must not manufacture a conflict at a binary half-way value.
    prices = [f"{round(float(v), 4):.4f}" for v in values]
    if any(Decimal(v) <= 0 for v in prices):
        raise ValueError("OHLC cannot be represented as positive four-decimal prices")
    volume = row[5]
    if volume is None or str(volume).lower() in ("", "nan", "<na>", "none"):
        volume = ""
    else:
        number = Decimal(str(volume))
        if not number.is_finite() or number < 0:
            raise ValueError("Invalid volume")
        volume = str(int(number.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN)))
    return (day, *prices, volume)


def csv_text(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)
    return stream.getvalue()


def frame_rows(frame):
    """Serialize source observations, not the calculation frame's zero fallback."""
    source = uc._volume_source_frame(frame)
    return [normalize((day.strftime("%Y-%m-%d"), *row))
            for day, row in zip(source.index, source.itertuples(index=False, name=None), strict=False)]


def read_rows(path, strict=False):
    with Path(path).open(newline="", encoding="utf-8") as stream:
        return _read_rows(stream, path, strict)


def _read_rows(stream, path, strict=False):
    reader = csv.reader(stream)
    if next(reader, None) != FIELDS:
        raise ValueError(f"Invalid CSV header: {path}")
    result = []
    for raw in reader:
        try:
            row = normalize(raw)
            if strict and tuple(raw) != row:
                raise ValueError("Noncanonical price/volume formatting")
            if result and row[0] <= result[-1][0]:
                raise ValueError("Dates are not strictly increasing")
            result.append(row)
        except (ValueError, InvalidOperation) as exc:
            raise ValueError(f"{path}: {raw[:1]}: {exc}") from exc
    if strict and not result:
        raise ValueError(f"Empty archive CSV: {path}")
    return result


def indexed_witness_rows(root, symbol, years):
    """Additional split evidence only: the strict parser sees the exact bytes that matched the pinned index."""
    if not years:
        return []
    market = market_of(symbol)
    try:
        index = json.loads((root / "index" / (instrument_url_path(symbol) + ".json")).read_bytes())
        if (not isinstance(index, dict) or index.get("version") != 1 or index.get("symbol") != symbol
                or index.get("market") != market or index.get("path") != instrument_url_path(symbol)
                or not isinstance(index.get("years"), dict)):
            return []
    except (OSError, ValueError):
        return []
    witnesses = []
    for year in sorted(years):
        try:
            meta = index["years"].get(year)
            if not isinstance(meta, dict):
                continue
            path = root / market / symbol / f"{year}.csv"
            body = path.read_bytes()
            if digest(body) != meta.get("sha256"):
                continue
            rows = _read_rows(io.StringIO(body.decode("utf-8")), path, strict=True)
            if all(row[0][:4] == year for row in rows):
                witnesses.extend(rows)
        except (OSError, ValueError, IndexError, csv.Error):
            # A damaged witness cannot authorize a projection or hide requested bars.
            continue
    return witnesses


def archive_files(root):
    root = Path(root)
    result = []
    for market in ("tw", "us", "global"):
        for path in sorted((root / market).rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Archive symlink forbidden: {path}")
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if len(relative.parts) != 3 or path.suffix != ".csv" or not re.fullmatch(r"\d{4}", path.stem):
                raise ValueError(f"Invalid archive path: {relative}")
            if market_of(relative.parts[1]) != market:
                raise ValueError(f"Wrong market: {relative}")
            result.append(path)
    return result


def symbol_rows(root, symbol, years=None):
    rows = []
    for path in sorted((Path(root) / market_of(symbol) / symbol).glob("*.csv")):
        if years is not None and path.stem not in years:
            continue
        part = read_rows(path, strict=True)
        if any(row[0][:4] != path.stem for row in part):
            raise ValueError(f"CSV year mismatch: {path}")
        rows.extend(part)
    return rows


def latest_rows(root, symbol, count):
    rows = []
    for path in sorted((Path(root) / market_of(symbol) / symbol).glob("*.csv"), reverse=True):
        part = read_rows(path, strict=True)
        if any(row[0][:4] != path.stem for row in part):
            raise ValueError(f"CSV year mismatch: {path}")
        rows = part + rows
        if len(rows) >= count:
            break
    return rows[-count:]


def first_date(root, symbol):
    paths = sorted((Path(root) / market_of(symbol) / symbol).glob("*.csv"))
    return read_rows(paths[0], strict=True)[0][0] if paths else None


# A market-wide closed session (e.g. an unscheduled typhoon closure that exchange calendars
# do not know) shows up as a flat, zero-volume bar at the previous close for nearly every stock.
CLOSED_SESSION_REASON = "kline-archive/closed-session"
CLOSED_SESSION_MIN_SYMBOLS = 50
CLOSED_SESSION_SHARE = sessions.CLOSURE_SHARE


def is_placeholder(row, previous_close):
    """Flat zero-volume bar repeating the previous close; unknown volume is never a placeholder."""
    return previous_close is not None and row[1] == row[2] == row[3] == row[4] == previous_close and row[5] == "0"


def closed_sessions(observations):
    """observations: {(market, date): [is_placeholder, ...]} -> market-wide closed (market, date) keys."""
    return set(closed_session_evidence(observations))


def closed_session_evidence(observations, positive=None, references=None, policy=None, reviews=None, trading=None, officials=None):
    """Use stock trading evidence to veto an index gap, including stale policy."""
    import pandas as pd
    result = {}
    for market in ('tw','us','global'):
        data = {pd.Timestamp(day):dict(observed=len(flags),flatZero=sum(flags),unknownVolume=0,
                                      positiveVolume=(positive or {}).get((market,day),0))
                for (key,day),flags in observations.items() if key == market}
        frame = pd.DataFrame.from_dict(data,orient='index',columns=['observed','flatZero','unknownVolume','positiveVolume']).sort_index()
        frame.index = pd.DatetimeIndex(frame.index)
        local_reviews = {}
        classified = sessions.classify_closures(frame,(references or {}).get(market),(policy or {}).get(market,{}),
            min_symbols=CLOSED_SESSION_MIN_SYMBOLS,trading=(trading or {}).get(market,{}),reviews=local_reviews,
            market=market,official=(officials or {}).get(market))
        result.update({(market,day):row for day,row in classified.items()})
        if reviews is not None:
            reviews.extend(dict(market=market,**row) for row in local_reviews.values())
    return result


def values(row):
    return {field: (None if value == "" else float(value)) for field, value in zip(FIELDS[1:], row[1:], strict=False)}


def event(symbol, row, old, status, reason, fetched_at=None):
    data = dict(symbol=symbol, date=row[0], status=status,
                old=values(old) if old else None, new=values(row),
                sourceUrl="https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                fetchedAt=fetched_at, reason=reason)
    data["id"] = digest(json.dumps(data, sort_keys=True).encode())
    data["loggedAt"] = ki.utcnow()
    return data


def add_events(root, events):
    if not events:
        return
    path = Path(root) / LOG
    current = ki.read_log(path)
    # Same schema and union mechanism as permanent data/*.csv correction records.
    merged = ki.merge_logs(current, {"version": 1, "events": events})
    json_write(path, merged)
    ki._load_log.cache_clear()


def merge_main_log(root, destination=None):
    source = Path(root) / LOG
    if not source.exists():
        return
    destination = Path(destination or ki.LOG_PATH)
    incoming = {"version": 1, "events": []}
    for record in ki.read_log(source)["events"]:
        if record["status"] == "corrected" and str(record.get("reason", "")).startswith("kline-archive/adjustment-year:"):
            validate_adjustment_audit(record)
            incoming["events"].append(record)
        elif ((record["status"], record.get("reason")) in {("quarantined", ki.TRANSIENT_SCALE_HOLD),
                                                           ("corrected", ki.TRANSIENT_SCALE_RELEASE)}
              and _valid_transient_status(record)):
            incoming["events"].append(record)
    current = ki.read_log(destination)
    known = {e["id"]: e for e in current["events"]}
    if not incoming["events"] or all(known.get(e["id"]) == e for e in incoming["events"]):
        return False
    merged = ki.merge_logs(current, incoming)
    if merged == current:
        return False
    # The main journal's retention and format; the archive's own journal is untouched.
    ki.write_log(destination, merged)
    return True


class _ConflictBatch:
    """One summary per symbol/reason; exact date dedup costs at most 366 bits/year.

    Counts mean distinct conflicting dates, not provider revisions or retries.
    Three deterministic samples retain examples, never every rejected row. Git
    retains previous versions, including the original v1 per-row observations.
    """
    SAMPLE_LIMIT = 3

    def __init__(self, root):
        self.path = Path(root) / CONFLICTS
        self.entries, self.dirty = {}, False
        self.new_dates = Counter()
        state = json_read(self.path, {"version": 2, "conflicts": {}})
        if state["version"] == 1:
            print(f"K-line apply: compact legacy conflicts start entries={len(state['conflicts'])}", flush=True)
            for index, entry in enumerate(state["conflicts"].values(), 1):
                self.add(entry["symbol"], entry["incoming"], entry["old"], entry["reason"], entry["firstObservedAt"])
                if index % 10000 == 0:
                    print(f"K-line apply: compact legacy conflicts {index}/{len(state['conflicts'])}", flush=True)
            self.dirty = True
            self.new_dates.clear()  # Migration is not an observation in this replay.
        elif state["version"] == 2:
            self.entries = state["conflicts"]
        else:
            raise ValueError("Unknown archive conflict schema")

    def add(self, symbol, row, old, reason, observed_at=None):
        key = digest(json.dumps([symbol, reason]).encode())
        entry = self.entries.get(key)
        if entry is None:
            entry = self.entries[key] = dict(symbol=symbol, reason=reason, count=0,
                firstDate=row[0], lastDate=row[0], dateBits={}, samples=[],
                firstObservedAt=observed_at or ki.utcnow())
            self.dirty = True
        day = date.fromisoformat(row[0])
        year = str(day.year)
        mask = 1 << (day - date(day.year, 1, 1)).days
        bits = int(entry["dateBits"].get(year, "0"), 16)
        if not bits & mask:
            entry["dateBits"][year] = format(bits | mask, "x")
            entry["count"] += 1
            self.new_dates[reason] += 1
            entry["firstDate"] = min(entry["firstDate"], row[0])
            entry["lastDate"] = max(entry["lastDate"], row[0])
            self.dirty = True
        # Lexical order makes migration and baseline/final replay independent of
        # traversal order, with bounded memory and byte-identical no-op retries.
        # "date" is the first sorted key. Once the three earliest samples are
        # selected, later dates cannot replace them; avoid serializing all four
        # candidates for every bar in a 320-session rolling window.
        if len(entry["samples"]) < self.SAMPLE_LIMIT or row[0] <= entry["samples"][-1]["date"]:
            sample = dict(date=row[0], old=list(old) if old else None, incoming=list(row))
            samples = sorted({json.dumps(s, sort_keys=True) for s in entry["samples"]} |
                             {json.dumps(sample, sort_keys=True)})[:self.SAMPLE_LIMIT]
            selected = [json.loads(s) for s in samples]
            if selected != entry["samples"]:
                entry["samples"] = selected
                self.dirty = True
        if observed_at and observed_at < entry["firstObservedAt"]:
            entry["firstObservedAt"] = observed_at
            self.dirty = True

    def commit(self):
        if self.dirty:
            json_write(self.path, {"version": 2, "conflicts": self.entries})


def conflict(root, symbol, row, old, reason):
    batch = _ConflictBatch(root)
    batch.add(symbol, row, old, reason)
    batch.commit()


def adjustment_comparison(witness):
    """Keep the cache witness explicit and finite in every compact receipt."""
    try:
        day = witness["date"]
        old, new = float(witness["oldClose"]), float(witness["newClose"])
        worst = float(witness.get("worst", round(abs(new / old - 1), 6)))
        if (date.fromisoformat(day).isoformat() != day or not all(math.isfinite(v) and v > 0 for v in (old, new, worst))
                or abs(new / old - 1) <= uc.PRICE_TOLERANCE or worst <= uc.PRICE_TOLERANCE):
            raise ValueError("Not a proven price adjustment")
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise ValueError("Adjustment lacks a cache comparison witness") from exc
    return {"date": day, "oldClose": old, "newClose": new, "worst": worst}


def validate_adjustment_audit(record):
    try:
        symbol, year = record["symbol"], str(record["year"])
        if (not re.fullmatch(r"\d{4}", year)
                or record["new"]["path"] != f"{market_of(symbol)}/{symbol}/{year}.csv"
                or date.fromisoformat(record["date"]).isoformat() != record["date"]
                or not record["date"].startswith(year + "-")
                or record["status"] != "corrected" or not record["adjustmentId"]
                or record["reason"] != "kline-archive/adjustment-year:" + record["adjustmentId"]
                or type(record["new"]["rowsChanged"]) is not int or record["new"]["rowsChanged"] <= 0
                or not all(re.fullmatch(r"[0-9a-f]{64}", record[key]["sha256"]) for key in ("old", "new"))
                or record["old"]["sha256"] == record["new"]["sha256"]
                or set(record["comparison"]) != {"date", "oldClose", "newClose", "worst"}):
            raise ValueError("Invalid year/hash/adjustment metadata")
        adjustment_comparison(record["comparison"])
        identity = digest(json.dumps({k: v for k, v in record.items() if k not in ("id", "loggedAt")}, sort_keys=True).encode())
        if record["id"] != identity:
            raise ValueError("Audit content does not match its identifier")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid adjustment-year audit") from exc


class _AdjustmentBatch:
    """Coalesce only unpublished work; committed audit events are never rewritten.

    A baseline may append before an adjustment, and the current cache may append
    after it. The receipt must cover that transaction's actual old -> final file,
    rather than an intermediate file that was never committed. Disk snapshots
    bound memory even if many symbols need adjustments in the same artifact.
    """
    def __init__(self, root, scratch):
        self.root, self.scratch = Path(root), Path(scratch)
        self.watched, self.snapshots, self.pending, self.events = set(), {}, {}, []
        self.applied_daily = {}
        self.split_symbols = set()
        self.conflicts = _ConflictBatch(root)
        self.validated = set()

    def record(self, path, symbol, adjustment):
        if symbol not in self.watched:
            return
        name = path.relative_to(self.root).as_posix()
        if name not in self.snapshots:
            snapshot = self.scratch / name
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                shutil.copyfile(path, snapshot)
            self.snapshots[name] = snapshot
        if adjustment:
            previous = self.pending.get(name)
            if previous and previous["adjustmentId"] != adjustment["adjustmentId"]:
                self.finish(name)
                shutil.copyfile(path, self.snapshots[name])
            self.pending[name] = adjustment

    def finish(self, name):
        record = self.pending.pop(name, None)
        if not record:
            return
        snapshot, path = self.snapshots[name], self.root / name
        before = read_rows(snapshot, strict=True) if snapshot.exists() else []
        after = {r[0]: r for r in read_rows(path, strict=True)}
        changed = [r[0] for r in before if after.get(r[0]) != r]
        if not changed:
            return  # A newly created file has no historical rows to correct.
        record = dict(record, date=min(changed), old={"sha256": digest(snapshot.read_bytes())},
                      new=dict(record["new"], sha256=digest(path.read_bytes()), rowsChanged=len(changed)))
        record["id"] = digest(json.dumps({k: v for k, v in record.items() if k not in ("id", "loggedAt")}, sort_keys=True).encode())
        self.events.append(record)

    def commit(self):
        for name in list(self.pending):
            self.finish(name)
        add_events(self.root, self.events)


@contextmanager
def backfill_batch(root):
    """Keep the existing per-year audit schema, flushing its journal once per repair."""
    conflicts, events = _ConflictBatch(root), []
    try:
        yield conflicts, events
    finally:
        add_events(root, events)
        conflicts.commit()


def put_symbol(root, symbol, incoming, mode="daily", correction=None, fetched_at=None, _audit=None, _conflicts=None, source_url=None, provenance=None, _events=None):
    """Plan first; this import path always retains the union of existing dates."""
    # Standalone imports also batch all disagreements, rather than doing JSON IO
    # for every row. Transport imports share one batch across the whole payload.
    if _conflicts is None:
        batch = _ConflictBatch(root)
        try:
            return put_symbol(root, symbol, incoming, mode, correction, fetched_at, _audit, batch, source_url, provenance, _events)
        finally:
            batch.commit()
    if mode not in ("daily", "backfill"):
        raise ValueError("Invalid import mode")
    incoming = [normalize(row) for row in incoming]
    # Compare adjacent incoming rows to check sort order.
    if any(b[0] <= a[0] for a, b in zip(incoming, incoming[1:], strict=False)):
        raise ValueError("Incoming dates must be sorted and unique")
    years = {r[0][:4] for r in incoming}
    paths = sorted((Path(root) / market_of(symbol) / symbol).glob("*.csv"))
    if paths:
        years.add(paths[-1].stem)  # global last date, even for a backfill of an old year
    current = symbol_rows(root, symbol, None if correction else years)
    by_date = {row[0]: row for row in current}
    last = current[-1][0] if current else None
    counts = {"added": 0, "corrected": 0, "conflicts": 0, "blocked": False}
    if correction:
        if "twOfficialRetainedSessions" in correction:
            if __package__:
                from . import tw_retained_official as official_gap
            else:
                import tw_retained_official as official_gap
            official_gap.verify_transport(root, symbol, correction[official_gap.ATTR], by_date, incoming, normalize)
        witness = adjustment_comparison(correction.get("comparison", {}))
        new_close = witness["newClose"]
        source = {row[0]: row for row in incoming}
        if (not correction.get("id")
                or witness.get("date") not in source
                or abs(float(source[witness["date"]][4]) / new_close - 1) > 0.0001):
            raise ValueError("Adjustment lacks a cache comparison witness")
        # A fresh max download must cover every archived earlier session. A short or
        # truncated provider response never mixes old/new split bases in one symbol.
        if recovery.SPLIT in correction:
            evidence = correction[recovery.SPLIT]
            if all(by_date.get(d) == r for d, r in source.items()):
                return counts
            when = datetime.fromisoformat(correction["fetchedAt"])
            if when.tzinfo is None or evidence["symbol"] != symbol:
                raise ValueError("Invalid split receipt")
            observed = {k: v for k, v in evidence.items() if k != "firstSeen"}
            event = (evidence["day"], evidence["new"], evidence["old"])
            first_seen = datetime.fromisoformat(evidence["firstSeen"])
            if (first_seen.tzinfo is None or (when - first_seen).days < 1
                    or recovery.split_evidence(symbol, current, incoming, event, when) != observed):
                raise ValueError("Unverified split adjustment")
        missing = by_date.keys() - source.keys()
        if missing:
            # A previously applied receipt can arrive again after later daily
            # appends. Allow that replay only if it would change nothing.
            if min(missing) > incoming[-1][0] and all(
                by_date.get(day) == bar for day, bar in source.items()
                if mode == "backfill" or day in by_date
            ):
                return counts
            _conflicts.add(symbol, incoming[0], None, "adjustment-source-does-not-cover-retained-history")
            return {"added": 0, "corrected": 0, "conflicts": 1, "blocked": True}
    changes = set()
    corrected_dates = {}
    past_insertions = {}
    events = []
    for row in incoming:
        old = by_date.get(row[0])
        if old == row:
            continue
        if old:
            if correction:
                by_date[row[0]] = row
                changes.add(row[0][:4])
                counts["corrected"] += 1
                corrected_dates.setdefault(row[0][:4], []).append(row[0])
            else:
                _conflicts.add(symbol, row, old, "existing-row-disagrees")
                counts["conflicts"] += 1
        elif not last or row[0] > last or mode == "backfill":
            by_date[row[0]] = row
            changes.add(row[0][:4])
            counts["added"] += 1
            if last and row[0] <= last:
                past_insertions.setdefault(row[0][:4], []).append(row[0])
        # Daily cache windows do not fill past holes. Only explicit backfill does.
    planned = {}
    for year in sorted(changes):
        rows = [by_date[day] for day in sorted(by_date) if day.startswith(year + "-")]
        path = Path(root) / market_of(symbol) / symbol / (year + ".csv")
        planned[path] = csv_text(rows)
        adjustment_event = None
        if year in corrected_dates:
            record = dict(symbol=symbol, year=int(year), date=min(corrected_dates[year]), status="corrected",
                          old={"sha256": digest(path.read_bytes())},
                          new={"path": path.relative_to(root).as_posix(), "sha256": digest(planned[path].encode()),
                               "rowsChanged": len(corrected_dates[year])},
                          comparison=witness, adjustmentId=correction["id"],
                          sourceUrl=correction.get("sourceUrl") or "https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                          fetchedAt=fetched_at or correction.get("fetchedAt"),
                          reason="kline-archive/adjustment-year:" + correction["id"])
            # The signed yearly audit names both sources instead of silently
            # presenting an official OHLCV observation as supplied by Yahoo.
            if recovery.SPLIT in correction:
                record[recovery.SPLIT] = correction[recovery.SPLIT]
            if "twOfficialRetainedSessions" in correction:
                record["twOfficialRetainedSessions"] = [p for p in correction["twOfficialRetainedSessions"]
                                                         if p["date"].startswith(year + "-")]
            record.update(id=digest(json.dumps(record, sort_keys=True).encode()), loggedAt=ki.utcnow())
            adjustment_event = record
            if _audit is None:
                events.append(record)
        if year in past_insertions:
            record = dict(symbol=symbol, date=min(past_insertions[year]), status="backfilled",
                          old={"sha256": digest(path.read_bytes())} if path.exists() else None,
                          new={"path": path.relative_to(root).as_posix(), "sha256": digest(planned[path].encode()), "rowsAdded": len(past_insertions[year])},
                          sourceUrl=source_url or "https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                          fetchedAt=fetched_at, reason="kline-archive/backfill-year")
            if provenance is not None:
                record['officialBasis'] = provenance
            record.update(id=digest(json.dumps(record, sort_keys=True).encode()), loggedAt=ki.utcnow())
            events.append(record)
        if _audit is not None:
            _audit.record(path, symbol, adjustment_event)
    if _events is None:
        add_events(root, events)
    else:
        _events.extend(events)
    for path, content in planned.items():
        atomic(path, content)
    return counts


def remove_closed_session(root, market, day):
    """Remove one market-wide closed-session placeholder date, with a per-file audit.

    Refuses unless every archived stock of the market has a flat zero-volume bar at
    the previous close on that date (at least CLOSED_SESSION_MIN_SYMBOLS of them).
    """
    root = Path(root)
    if market not in ("tw", "us") or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid market/date")
    planned, events, total = {}, [], 0
    for path in sorted((root / market).glob(f"*/{day[:4]}.csv")):
        rows = read_rows(path, strict=True)
        index = next((i for i, r in enumerate(rows) if r[0] == day), None)
        if index is None:
            continue
        total += 1
        symbol = path.parent.name
        if index:
            previous = rows[index - 1][4]
        else:
            earlier = sorted(p for p in path.parent.glob("*.csv") if p.stem < path.stem)
            previous = read_rows(earlier[-1], strict=True)[-1][4] if earlier else None
        if not is_placeholder(rows[index], previous):
            raise ValueError(f"Not a market-wide closed session: {symbol} {day} traded")
        kept = rows[:index] + rows[index + 1:]
        if not kept:
            raise ValueError(f"Removing {day} would empty {path.relative_to(root)}")
        content = csv_text(kept)
        planned[path] = content
        record = dict(symbol=symbol, date=day, status="removed",
                      old={"sha256": digest(path.read_bytes())},
                      new={"path": path.relative_to(root).as_posix(), "sha256": digest(content.encode()), "rowsRemoved": 1},
                      reason=CLOSED_SESSION_REASON)
        record.update(id=digest(json.dumps(record, sort_keys=True).encode()), loggedAt=ki.utcnow())
        events.append(record)
    if total < CLOSED_SESSION_MIN_SYMBOLS:
        raise ValueError(f"Not a market-wide session: only {total} {market} stocks have {day}")
    add_events(root, events)
    for path, content in planned.items():
        atomic(path, content)
    update_manifest(root)
    return {"market": market, "date": day, "removed": len(events)}


VERIFIED_PLACEHOLDER_DAY = '2026-10-23'
VERIFIED_PLACEHOLDER_REASON = 'kline-archive/verified-placeholder-20261023'


def placeholder_plan(root, expected=2214):
    """Select only TW 10/23 zero-volume flat bars. No previous-close assumption."""
    root, selected, preserved = Path(root), [], []
    for path in sorted((root / 'tw').glob('*/2026.csv')):
        rows = read_rows(path, strict=True)
        target = next((r for r in rows if r[0] == VERIFIED_PLACEHOLDER_DAY), None)
        if target is None:
            continue
        if target[5] != '0' or len(set(target[1:5])) != 1:
            preserved.append(path.parent.name)
            continue
        if len(rows) == 1:
            raise ValueError('Placeholder removal would empty an annual file')
        selected.append(dict(symbol=path.parent.name, ohlcv=list(target),
                             path=path.relative_to(root).as_posix(), beforeSha256=digest(path.read_bytes())))
    return dict(date=VERIFIED_PLACEHOLDER_DAY, market='TW', expected=expected, actual=len(selected),
                guardPassed=abs(len(selected)-expected) * 100 <= expected,
                preserved=preserved, rows=selected)


def remove_verified_placeholders(root, plan, rebuild_manifest=True):
    """Repair-only writer, used on an isolated staging checkout before backup/promotion."""
    if not plan['guardPassed'] or not plan['rows']:
        raise ValueError('Placeholder count differs from the #230 scan by more than 1%')
    root, planned, events = Path(root), {}, []
    for item in plan['rows']:
        relative = f"tw/{item['symbol']}/2026.csv"
        if market_of(item['symbol']) != 'tw' or item['path'] != relative:
            raise ValueError('Invalid placeholder path')
        path = root / relative
        if digest(path.read_bytes()) != item['beforeSha256']:
            raise ValueError('Archive changed after placeholder selection')
        rows = read_rows(path, strict=True)
        target = normalize(item['ohlcv'])
        if (target[0] != VERIFIED_PLACEHOLDER_DAY or target[5] != '0' or len(set(target[1:5])) != 1
                or target not in rows):
            raise ValueError('Invalid placeholder selection')
        kept = [r for r in rows if r[0] != VERIFIED_PLACEHOLDER_DAY]
        if not kept:
            raise ValueError('Placeholder removal would empty an annual file')
        content = csv_text(kept)
        planned[path] = content
        record = dict(symbol=item['symbol'], date=VERIFIED_PLACEHOLDER_DAY, status='removed',
            old={'sha256': item['beforeSha256']},
            new=dict(path=relative, sha256=digest(content.encode()), rowsRemoved=1),
            reason=VERIFIED_PLACEHOLDER_REASON, backupFile='removed-placeholders-20261023.json')
        record.update(id=digest(json.dumps(record, sort_keys=True).encode()), loggedAt=ki.utcnow())
        events.append(record)
    add_events(root, events)
    for path, content in planned.items():
        atomic(path, content)
    if rebuild_manifest:
        update_manifest(root)


def replace_repair_images(root, images, expected):
    """Promote/restore exact UTF-8 file images after checking every precondition first."""
    root = Path(root).resolve()
    for name, body in images.items():
        path = root / name
        if (path.resolve() != path or not path.is_relative_to(root) or not path.is_file()
                or not (name in (LOG, 'manifest.json') or re.fullmatch(r'tw/[^/]+/2026\.csv', name)
                        or re.fullmatch(r'index/tw/[^/]+\.json', name))):
            raise ValueError('Unsafe repair image path')
        if digest(path.read_bytes()) not in expected[name]:
            raise ValueError('Archive changed since backup/preparation: ' + name)
        body.decode('utf-8')
    for name, body in images.items():
        path = root / name
        # Binary atomic writes preserve original newline/Unicode/formatting bytes.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        temp.replace(path)


def _verified_placeholder_restoration(root, base):
    """Only an exact complete undo of the immediately preceding scoped removal.

    Its immutable Git parent independently witnesses every restored byte. Ordinary
    history rewrites still fail; metadata-only changes cannot authorize an undo.
    """
    try:
        parent = _git(root, 'rev-parse', base + '^').strip()
        before = json.loads(_git(root, 'show', f'{parent}:{LOG}'))
        after = json.loads(_git(root, 'show', f'{base}:{LOG}'))
        prior = {e['id']: e for e in before['events']}
        retained = {e['id']: e for e in after['events']}
        if any(retained.get(key) != value for key, value in prior.items()):
            return False
        added = [e for e in after['events'] if e['id'] not in prior]
        if not added or any(e.get('reason') != VERIFIED_PLACEHOLDER_REASON or e.get('status') != 'removed'
                            or e.get('date') != VERIFIED_PLACEHOLDER_DAY for e in added):
            return False
        trees = []
        for revision in (parent, base):
            tree = {}
            for item in _git(root, 'ls-tree', '-rz', revision).split('\0'):
                if item:
                    metadata, name = item.split('\t', 1)
                    if metadata.split()[1] != 'blob':
                        return False
                    tree[name] = metadata.split()[2]
            trees.append(tree)
        original, removed_tree = trees
        entries, allowed = {}, {LOG, 'manifest.json'}
        for record in added:
            name = record['new']['path']
            if name != f"tw/{record['symbol']}/2026.csv" or market_of(record['symbol']) != 'tw':
                return False
            entries['before:' + name], entries['after:' + name] = original[name], removed_tree[name]
            allowed.update((name, 'index/' + instrument_url_path(record['symbol']) + '.json'))
        with _baseline_blobs(root, entries) as read:
            for record in added:
                name = record['new']['path']
                rows, old_hash = read('before:' + name)
                _, new_hash = read('after:' + name)
                removed = [r for r in rows if r[0] == VERIFIED_PLACEHOLDER_DAY]
                if (len(removed) != 1 or removed[0][5] != '0' or len(set(removed[0][1:5])) != 1
                        or digest(csv_text([r for r in rows if r[0] != VERIFIED_PLACEHOLDER_DAY]).encode()) != new_hash
                        or old_hash != record['old']['sha256'] or new_hash != record['new']['sha256']):
                    return False
        if not set(_git(root, 'diff', '--name-only', parent, base).splitlines()) <= allowed:
            return False
        files = {p.relative_to(root).as_posix(): p for p in Path(root).rglob('*')
                 if p.is_file() and '.git' not in p.relative_to(root).parts}
        object_format = _git(root, 'rev-parse', '--show-object-format')
        return (files.keys() == original.keys()
                and all(_blob_hash(path.read_bytes(), object_format) == original[name] for name, path in files.items()))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError):
        return False


INDEX_README = """## Per-symbol indexes (v1)

manifest.json v3 contains small aggregate totals, not per-year bySymbol details.
index/{tw|us|global}/{URL-encoded-symbol}.json contains one symbol's metadata and
all annual rows/bytes/date bounds/SHA-256. Unchanged index files are not rewritten.
CSV directory names remain canonical Yahoo symbols; index filenames are percent
encoded on disk. Encode the filename again for HTTP (e.g. index/tw/%255ETWII.json).
Verification compares every index with validated CSVs and rejects missing/extra files.
"""


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def _metadata(stats, instruments=None):
    markets = {key: {"symbols": [], "firstDate": None, "lastDate": None, "rows": 0, "csvBytes": 0} for key in ("tw", "us")}
    details = {}
    for name, stat in stats.items():
        market, symbol, year_file = name.split("/")
        if market not in markets:
            markets[market] = {"symbols": [], "firstDate": None, "lastDate": None, "rows": 0, "csvBytes": 0}
        item = details.setdefault(symbol, {"market": market, "path": instrument_url_path(symbol), "kind": "index" if archive_index_symbol(symbol) else "stock", **{k: v for k, v in INDEX_METADATA.get(symbol, {}).items() if k not in ("symbol", "bucket")}, **(instruments or {}).get(symbol, {}), "firstDate": stat["firstDate"], "lastDate": stat["lastDate"], "rows": 0, "csvBytes": 0, "years": {}})
        item["firstDate"] = min(item["firstDate"], stat["firstDate"])
        item["lastDate"] = max(item["lastDate"], stat["lastDate"])
        item["rows"] += stat["rows"]
        item["csvBytes"] += stat["csvBytes"]
        item["years"][year_file[:4]] = dict(stat)
        part = markets[market]
        part["symbols"].append(symbol)
        part["firstDate"] = min(part["firstDate"] or stat["firstDate"], stat["firstDate"])
        part["lastDate"] = max(part["lastDate"] or stat["lastDate"], stat["lastDate"])
        part["rows"] += stat["rows"]
        part["csvBytes"] += stat["csvBytes"]
    for part in markets.values():
        part["symbols"] = sorted(set(part["symbols"]))
        part["symbolCount"] = len(part["symbols"])
    return markets, details


def _index_documents(stats, instruments=None):
    _, details = _metadata(stats, instruments)
    return {f"index/{instrument_url_path(symbol)}.json": {"version": 1, "symbol": symbol, **item}
            for symbol, item in details.items()}


def _sync_indexes(root, documents, write=False, required=True):
    actual = {p.relative_to(root).as_posix() for p in (root / "index").rglob("*") if p.is_file()}
    if actual - documents.keys():
        raise ValueError("Unexpected archive index file: " + sorted(actual - documents.keys())[0])
    if write:
        for name, document in documents.items():
            json_write(root / name, document)  # atomic() preserves bytes and mtime for unchanged symbols
    elif required or actual:
        if actual != documents.keys():
            raise ValueError("Archive index file missing")
        for name, document in documents.items():
            if json_read(root / name, None) != document:
                raise ValueError("Archive index does not match CSV: " + name)


def _index_readme(root):
    readme = (root / "README.md").read_text()
    if "## Per-symbol indexes (v1)" not in readme:
        atomic(root / "README.md", readme + "\n" + INDEX_README)


def update_manifest(root, write=True):
    root = Path(root)
    stats = {}
    for path in archive_files(root):
        rows = read_rows(path, strict=True)
        if any(row[0][:4] != path.stem for row in rows):
            raise ValueError(f"CSV year mismatch: {path}")
        stats[path.relative_to(root).as_posix()] = _row_stats(rows, path.stat().st_size, digest(path.read_bytes()))
    instruments = json_read(root / INSTRUMENTS_STATE, {}).get("symbols", {})
    indexes = _index_documents(stats, instruments)
    if write:
        _sync_indexes(root, indexes, write=True)
        _index_readme(root)
    other = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()
                and ".git" not in p.relative_to(root).parts and p.name != "manifest.json"
                and p.relative_to(root).parts[0] != "index") + sum(len(_json_bytes(v)) for v in indexes.values())
    manifest = _manifest(stats, other, instruments, indexes=indexes)
    if write:
        json_write(root / "manifest.json", manifest)
    return manifest


def _row_stats(rows, size, sha256=None):
    return {"firstDate": rows[0][0], "lastDate": rows[-1][0], "rows": len(rows), "csvBytes": size, "sha256": sha256}


def _manifest(stats, other, instruments=None, version=3, indexes=None):
    """Small current manifest; legacy v1/v2 computation is verification-only."""
    markets, details = _metadata(stats, instruments)
    manifest = {"version": version, "priceBasis": "Yahoo split-adjusted; not dividend-adjusted",
                "markets": markets, "csvBytes": sum(p["csvBytes"] for p in markets.values()), "totalBytes": 0}
    if version == 2:
        manifest["bySymbol"] = details
    elif version == 3:
        indexes = indexes if indexes is not None else _index_documents(stats, instruments)
        manifest.update({"indexFiles": len(indexes), "indexBytes": sum(len(_json_bytes(v)) for v in indexes.values()),
                         "indexTemplate": "index/{market}/{URL-encoded-symbol}.json"})
    for _ in range(10):
        size = other + len(_json_bytes(manifest))
        if manifest["totalBytes"] == size:
            break
        manifest["totalBytes"] = size
    return manifest


def initialize(root):
    root = Path(root)
    if any(root.glob("tw/*/*.csv")) or any(root.glob("us/*/*.csv")) or any(root.glob("global/*/*.csv")):
        raise ValueError("Initialization refuses an existing archive")
    atomic(root / "README.md", README)
    json_write(root / LOG, {"version": 1, "quarantined": [], "events": []})
    return update_manifest(root)


def stage_cache(cache, archive, output, now=None, previous=None):
    """Immutable transport: only accepted, complete cache entries; never current sessions."""
    now = now or datetime.now(timezone.utc)
    cache, output = Path(cache), Path(output)
    plan = {"version": 1, "mode": "daily", "symbols": [], "skipped": []}
    staged, observations, positive = [], {}, {}
    applied = [e for e in ki.read_log(Path(archive)/LOG)["events"] if e.get("reason") == us_revision.REASON]
    applied_ids = {e["proofSha256"]: e["symbol"] for e in applied}
    revisions, revision_locked = {}, {p.stem for p in (cache/us_revision.PROOF_DIR).glob("*.json")}
    policy = sessions.read_policy(cache / sessions.POLICY_FILE)
    references = {market:sessions.archive_primary(archive,market,now) for market in ('tw','us')}
    instrument_kinds = json_read(Path(archive)/INSTRUMENTS_STATE,{}).get('symbols',{})
    instrument_kinds = {**instrument_kinds,**json_read(cache/'scope.json',{}).get('symbols',{})}
    def observe(symbol, rows):
        market = market_of(symbol)
        for bar in rows:
            # Count the entire stock cohort, including already archived rows;
            # a changed-only denominator cannot identify legacy closures.
            if not archive_index_symbol(symbol) and instrument_kinds.get(symbol,{}).get('kind') != 'etf':
                observations.setdefault((market, bar[0]), []).append(bar[1] == bar[2] == bar[3] == bar[4] and bar[5] == '0')
                key = (market, bar[0])
                positive[key] = positive.get(key,0) + int(bool(bar[5]) and Decimal(bar[5]) > 0)

    entries = uc.load_state(str(cache))["symbols"]
    for symbol, entry in sorted(entries.items()):
        try:
            market_of(symbol)
        except ValueError as exc:
            plan["skipped"].append({"symbol": symbol, "reason": str(exc)})
            continue
        has_file = symbol in revision_locked
        claim_id = entry.get(us_revision.STATE_KEY)
        acknowledged = False
        if has_file or claim_id or entry.get(us_revision.MARK) or entry.get(us_revision.RECOVERY) is True:
            revision_locked.add(symbol)
            acknowledged = us_revision.acknowledged(cache, symbol, claim_id, has_file, applied_ids)
        if entry.get("archiveAdjustmentBlocked"):
            plan["skipped"].append({"symbol": symbol, "reason": "Pending verified daily adjustment source"})
            continue
        if symbol in revision_locked and not acknowledged and (not claim_id or claim_id in applied_ids):
            plan["skipped"].append({"symbol":symbol, "reason":"Pending US source revision proof/state reconciliation"})
            continue
        if not uc.is_complete(entry):
            continue
        path = Path(uc.bars_path(str(cache), symbol))
        if not path.exists():
            continue
        try:
            rows = read_rows(path)
            if not rows or rows[-1][0] != entry["last"]:
                raise ValueError("Cache CSV/state checkpoint disagree")
            if claim_id and not acknowledged:
                proof = json_read(us_revision.proof_path(cache,symbol), None)
                if not proof or us_revision.object_id(proof) != claim_id or proof.get("symbol") != symbol:
                    raise ValueError("Missing or changed US source revision proof")
                stamp = datetime.fromisoformat(proof["fetchedAt"])
                if stamp.tzinfo is None or stamp > now:
                    raise ValueError("Future US revision proof")
                verified, tail = us_revision.checked_candidate(
                    symbol, symbol_rows(archive,symbol), proof["packet"], stamp, version=proof.get("version")
                )
                if verified != proof or not tail:
                    raise ValueError("Archive changed since US source revision preview")
                seen = {r[0]: r for r in rows}
                if any(seen.get(r[0]) != r for r in tail if r[0] >= rows[0][0]) or rows[-1] != tail[-1]:
                    raise ValueError("Cache no longer matches proven revision tail")
                observe(symbol, rows)
                revisions[symbol] = proof
                staged.append((symbol, tail, None, {}))
                continue
            receipt_path = cache / "archive-adjustments" / (symbol + ".json")
            receipt = json_read(receipt_path, None)
            if receipt and not pending_adjustment(archive, cache, symbol):
                receipt = None
            if receipt:
                full = receipt_path.with_suffix(".csv")
                if digest(full.read_bytes()) != receipt["sha256"]:
                    raise ValueError("Adjustment payload digest mismatch")
                fresh = read_rows(full, strict=True)
                by_date = {r[0]: r for r in fresh}
                by_date.update({r[0]: r for r in rows if r[0] > fresh[-1][0]})
                rows = [by_date[day] for day in sorted(by_date)]
            if any(not uc.session_done(row[0], archive_session_market(symbol), now) for row in rows):
                raise ValueError("Cache includes an unfinished session")
            existing = symbol_rows(archive, symbol, {r[0][:4] for r in rows})
            known = {r[0]: r for r in existing}
            observe(symbol, rows)
            # Changed overlaps are retained so the publisher can report conflicts.
            rows = rows if receipt else [r for r in rows if known.get(r[0]) != r]
            if rows:
                staged.append((symbol, rows, receipt, known if receipt else {}))
        except (ValueError, InvalidOperation, KeyError, OSError) as exc:
            plan["skipped"].append({"symbol": symbol, "reason": str(exc)})
    # A market-wide closed session is never archived; isolated flat bars (a real day
    # without trades) still are. Corrections carry their own proven full history.
    reviews = []
    evidence = closed_session_evidence(observations,positive,references,policy,reviews,
        sessions.read_trading_policy(cache / sessions.POLICY_FILE),
        {m:sessions.archive_official_days(archive,m,now) for m in ('tw','us')})
    closed = set(evidence)
    plan["closedSessions"] = [{"market": market, "date": day, "symbols": len(observations.get((market, day),[]))}
                              for market, day in sorted(closed)]
    plan['closedSessionEvidence'] = [{**row,'reasons':evidence[(row['market'],row['date'])]['reasons']} for row in plan['closedSessions']]
    plan['indexGapsWithTrading'] = reviews
    for symbol, rows, receipt, old in staged:
        market = market_of(symbol)
        if receipt:
            by_date = {r[0]:r for r in rows}
            by_date.update({day:bar for day,bar in old.items() if (market,day) in closed})
            rows = [by_date[day] for day in sorted(by_date)]
        # An adjustment transport retains an existing closed-date row verbatim;
        # it may neither insert a new one nor remove/repair permanent history.
        rows = [old[r[0]] if (market,r[0]) in closed and r[0] in old else r
                for r in rows if (market,r[0]) not in closed or receipt and r[0] in old]
        revision = revisions.get(symbol)
        if not rows and not revision:
            continue
        if revision:
            if us_revision.policy._hash(rows) != revision["receipt"]["tailSha256"]:
                plan["skipped"].append({"symbol":symbol,"reason":"Closed-session filter changed revision tail"})
                continue
            json_write(us_revision.proof_path(output,symbol), revision)
        relative = f"{market}/{symbol}.csv"
        content = csv_text(rows)
        atomic(output / relative, content)
        plan["symbols"].append({"symbol": symbol, "file": relative, "sha256": digest(content.encode()), "correction": receipt,
                                **({"revisionProofId":us_revision.object_id(revision)} if revision else {})})
    if previous and (Path(previous) / "operations.json").exists():
        if (output / "baseline").exists():
            raise ValueError("Baseline transport destination must be fresh")
        shutil.copytree(previous, output / "baseline")
        # The pre-collection snapshot may carry prices on the now-unproven basis.
        # A hold blocks all writes for that symbol, both normal appends and corrections.
        # Keep ordinary accepted baseline appends for other symbols (rolling eviction/pruning).
        baseline_path = output / "baseline" / "operations.json"
        baseline = json_read(baseline_path, {})
        def superseded(item):
            proof = item.get("correction")
            entry = entries.get(item["symbol"], {})
            if entry.get("archiveAdjustmentBlocked") or item["symbol"] in revision_locked:
                return True
            if not proof:
                return False
            if entry.get("archiveAdjustmentChecked"):
                current = json_read(cache / "archive-adjustments" / (item["symbol"] + ".json"), {})
                return current.get("id") != proof.get("id")
            return False
        retained = []
        for item in baseline["symbols"]:
            if not superseded(item):
                retained.append(item)
            elif item.get("revisionProofId"):
                # Its superseded proof must not remain in the baseline's bound inventory.
                us_revision.proof_path(baseline_path.parent, item["symbol"]).unlink()
        baseline["symbols"] = retained
        json_write(baseline_path, baseline)
        plan["baseline"] = True
    plan["skippedByReason"] = dict(sorted(Counter(item["reason"] for item in plan["skipped"]).items()))
    json_write(output / "operations.json", plan)
    return plan


def apply_operations(archive, payload, main_log=None, now=None, rebuild_manifest=True):
    print(f"K-line apply: start payload={payload}", flush=True)
    with tempfile.TemporaryDirectory(prefix="kline-audit-") as scratch:
        with timed("apply.initialize_batches"):
            audit = _AdjustmentBatch(archive, scratch)
        try:
            totals = _apply_operations(archive, payload, now, audit)
            with timed("apply.adjustment_audits"):
                audit.commit()
        finally:
            # Preserve observed disagreements on a later failure, as v1 did,
            # without making each observation a full-file read/write.
            with timed("apply.conflicts_flush"):
                audit.conflicts.commit()
            print(f"K-line apply: conflictSummaries={len(audit.conflicts.entries)} "
                  f"newConflictDatesByReason={dict(sorted(audit.conflicts.new_dates.items()))}", flush=True)
    if rebuild_manifest:
        with timed("apply.manifest"):
            update_manifest(archive)
    if main_log:
        merge_main_log(archive, main_log)
    return totals


def _apply_operations(archive, payload, now, audit):
    archive, payload = Path(archive), Path(payload)
    plan = json_read(payload / "operations.json", None)
    if not plan or plan.get("version") != 1 or plan.get("mode") not in ("daily", "backfill"):
        raise ValueError("Invalid archive transport")
    instruments = plan.get('instruments', {})
    if not isinstance(instruments, dict):
        raise ValueError('Invalid instrument metadata')
    for symbol, metadata in instruments.items():
        market_of(symbol)
        if (not isinstance(metadata, dict) or metadata.get('kind') not in ('etf', 'index')
                or set(metadata) != {'kind', 'name', 'currency', 'timezone', 'source'}
                or any(not isinstance(v, str) or len(v) > 250 or any(ord(c) < 32 for c in v) for v in metadata.values())
                or (archive_index_symbol(symbol) != (metadata['kind'] == 'index'))):
            raise ValueError('Invalid instrument metadata')
        if symbol == SHANGHAI_INDEX and any(metadata[key] != INDEX_METADATA[symbol][key] for key in ('name', 'currency', 'timezone')):
            raise ValueError('Invalid Shanghai index venue metadata')
    claims = [item["symbol"] for item in plan["symbols"] if item.get("revisionProofId")]
    proof_dir = payload / us_revision.PROOF_DIR
    files = list(proof_dir.iterdir()) if proof_dir.exists() else []
    claim_symbols = set(claims)
    if (len(claims) != len(claim_symbols) or
            sum(item["symbol"] in claim_symbols for item in plan["symbols"]) != len(claims) or
            proof_dir.is_symlink() or any(p.is_symlink() or not p.is_file() for p in files)
            or sorted(p.name for p in files) != sorted(s + ".json" for s in claims)):
        raise ValueError("US revision proof/transport inventory mismatch")
    prepared = []
    now = now or datetime.now(timezone.utc)
    started = time.perf_counter()
    label = payload.name
    print(f"K-line apply: {label} validate start symbols={len(plan['symbols'])}", flush=True)
    for index, item in enumerate(plan["symbols"], 1):
        correction = item.get("correction") or {}
        if recovery.SPLIT in correction:
            audit.split_symbols.add(item["symbol"])
            if len(audit.split_symbols) > recovery.MAX_SPLITS:
                raise ValueError("Split recovery batch limit exceeded")
            stamp = datetime.fromisoformat(correction["fetchedAt"])
            if stamp.tzinfo is None or stamp > now:
                raise ValueError("Future split evidence")
        expected = f"{market_of(item['symbol'])}/{item['symbol']}.csv"
        if item["file"] != expected:
            raise ValueError("Unsafe payload path")
        path = payload / expected
        if path.is_symlink() or digest(path.read_bytes()) != item["sha256"]:
            raise ValueError("Transport CSV digest mismatch")
        if item["symbol"] == SHANGHAI_INDEX and SHANGHAI_INDEX not in instruments:
            accepted = json_read(archive / INSTRUMENTS_STATE, {}).get('symbols', {}).get(SHANGHAI_INDEX)
            if not accepted:
                raise ValueError('Initial Shanghai transport requires exact instrument metadata')
        identity = (item["symbol"], item["sha256"])
        if identity not in audit.validated:
            rows = read_rows(path, strict=True)
            market = archive_session_market(item["symbol"])
            if any(not uc.session_done(row[0], market, now) for row in rows):
                raise ValueError("Archive transport includes an unfinished session")
            audit.validated.add(identity)
        # Prevalidate before changing the archive, but do not retain all rolling
        # windows in RAM. Identical transports still have their bytes hashed.
        prepared.append((item, path))
        if index % 250 == 0 or index == len(plan["symbols"]):
            print(f"K-line apply: {label} validate {index}/{len(plan['symbols'])} elapsed={time.perf_counter() - started:.3f}s", flush=True)
    print(f"K-line timing: apply.{label}.validate: {time.perf_counter() - started:.3f}s", flush=True)
    audit.watched.update(item["symbol"] for item, _ in prepared if item.get("correction"))
    totals = {"added": 0, "corrected": 0, "conflicts": 0, "blocked": 0}
    inherited_conflicts = 0
    if plan.get("baseline"):
        # Retain already-accepted bars BEFORE rolling eviction / unlisted pruning,
        # then apply the latest source and any proven correction. No old date is lost.
        baseline = _apply_operations(archive, payload / "baseline", now, audit)
        inherited_conflicts = baseline["conflicts"]
        for key in totals:
            totals[key] += baseline[key]
    started = time.perf_counter()
    skipped = 0
    print(f"K-line apply: {label} merge start symbols={len(prepared)}", flush=True)
    for index, (item, path) in enumerate(prepared, 1):
        # The final snapshot often repeats the retained pre-rollover baseline.
        # Identical daily conflicts are already recorded and existing rows win.
        # A completed daily operation can be skipped even with disagreements;
        # any intervening correction invalidates this symbol's checkpoint.
        daily = plan["mode"] == "daily" and not item.get("correction")
        body = path.read_bytes()
        if path.is_symlink() or digest(body) != item["sha256"]:
            raise ValueError("Transport CSV changed during apply")
        if item.get("revisionProofId"):
            # This path never invokes correction mode or writes a historical row.
            if not daily:
                raise ValueError("Revision proof valid only for ordinary daily append")
            symbol = item["symbol"]
            proof = json_read(us_revision.proof_path(payload,symbol), None)
            if not proof or proof.get("symbol") != symbol or us_revision.object_id(proof) != item["revisionProofId"]:
                raise ValueError("US revision proof digest or identity mismatch")
            stamp = datetime.fromisoformat(proof["fetchedAt"])
            if stamp.tzinfo is None or stamp > now:
                raise ValueError("Future US revision proof")
            event = us_revision.make_record(proof)
            known = next((e for e in ki.read_log(archive/LOG)["events"] if e["id"] == event["id"]),None)
            if known is not None:
                if known != event:
                    raise ValueError("Existing revision receipt changed")
                skipped += 1
                continue
            prior = symbol_rows(archive,symbol)
            verified, tail = us_revision.checked_candidate(
                symbol, prior, proof["packet"], stamp, version=proof.get("version")
            )
            if (verified != proof or _read_rows(io.StringIO(body.decode()),path,strict=True) != tail):
                raise ValueError("US revision proof does not authorize this prefix and tail")
            mode = "backfill" if proof.get("version") == us_revision.GAP_PROOF else "daily"
            result = put_symbol(archive,symbol,tail,mode,fetched_at=stamp.isoformat(),
                                _audit=audit,_conflicts=audit.conflicts,_events=audit.events)
            if result != {"added":len(tail),"corrected":0,"conflicts":0,"blocked":False}:
                raise ValueError("US revision did not append the exact authorized tail")
            audit.events.append(event)
            totals["added"] += len(tail)
        elif daily and audit.applied_daily.get(item["symbol"]) == item["sha256"]:
            skipped += 1
        else:
            # Recheck bytes after baseline application, before trusting the
            # prevalidated transport. Never apply a mutated payload file.
            rows = _read_rows(io.StringIO(body.decode()), path, strict=True)
            result = put_symbol(archive, item["symbol"], rows, plan["mode"], item.get("correction"), item.get("fetchedAt"), _audit=audit, _conflicts=audit.conflicts)
            audit.applied_daily.pop(item["symbol"], None)
            if daily and not result["blocked"]:
                audit.applied_daily[item["symbol"]] = item["sha256"]
            for key in totals:
                totals[key] += result[key]
        if index % 250 == 0 or index == len(prepared):
            print(f"K-line apply: {label} merge {index}/{len(prepared)} duplicateOperations={skipped} counts={totals} elapsed={time.perf_counter() - started:.3f}s", flush=True)
    # Counts are mismatching row/operation observations, not blocked stocks or
    # newly recorded symbol/dates. Separate prior layers retained by this plan.
    print(f"K-line apply: {label} conflict rows in this layer={totals['conflicts'] - inherited_conflicts} "
          f"inherited rows={inherited_conflicts} blocked operations (cumulative)={totals['blocked']}", flush=True)
    print(f"K-line timing: apply.{label}.merge: {time.perf_counter() - started:.3f}s", flush=True)
    if "progress" in plan:
        # The serialized publisher is the sole progress writer. Never remove old entries.
        progress = json_read(archive / PROGRESS, {"version": 1, "symbols": {}})
        for symbol, entry in plan["progress"]["symbols"].items():
            current = progress["symbols"].get(symbol, {})
            if current.get("status") == "done" and current.get("targetStart", "9999") <= entry.get("targetStart", ""):
                continue
            progress["symbols"][symbol] = entry
        progress.update({k: v for k, v in plan["progress"].items() if k != "symbols"})
        json_write(archive / PROGRESS, progress)
    if instruments:
        catalog = json_read(archive / INSTRUMENTS_STATE, {'version': 1, 'symbols': {}})
        for symbol, metadata in instruments.items():
            catalog['symbols'].setdefault(symbol, metadata)
        json_write(archive / INSTRUMENTS_STATE, catalog)
        marker = '## ETFs and website indices (archive scope v1)'
        readme = (archive / 'README.md').read_text()
        if marker not in readme:
            atomic(archive / 'README.md', readme + '\n' + marker + '\n\n'
                   'tw/ contains Taiwan stocks, catalog ETFs and ^TWII/^TWOII.\n'
                   'us/ contains US stocks, selected public ETFs and US indices.\n'
                   'global/ contains the other website indices, separate from US date statistics.\n'
                   'Directories retain canonical Yahoo symbols (including ^); HTTP paths encode each\n'
                   'segment, e.g. tw/%5ETWII/2021.csv. Never interpolate symbols in shell commands.\n'
                   'Per-symbol index JSON gives exact dates, yearly SHA-256, encoded path, kind and venue.\n'
                   'state/instruments.json retains every previously public ETF/index; leaving a list\n'
                   'does not delete its history. Backfill inserts missing dates only; existing rows win.\n'
                   '^TWOII uses the existing website TPEx cash-index OHLC source (Yahoo has no history);\n'
                   'cash indices have no split/dividend adjustment. Missing source volume stays blank.\n'
                   'See docs/KLINE_ARCHIVE.md on main for the scope rule and resumable workflow.\n')
    return totals


def stage_adjustment(cache, symbol, frame, comparison, now):
    market_of(symbol)
    rows = frame_rows(frame)
    content = csv_text(rows)
    receipt = {"version": 1, "symbol": symbol, "comparison": comparison,
               "sha256": digest(content.encode()), "fetchedAt": now.isoformat(),
               "sourceUrl": "https://query1.finance.yahoo.com/v8/finance/chart/" + symbol}
    if recovery.SPLIT in frame.attrs:
        receipt[recovery.SPLIT] = frame.attrs[recovery.SPLIT]
    if "twOfficialRetainedSessions" in frame.attrs:
        receipt["twOfficialRetainedSessions"] = frame.attrs["twOfficialRetainedSessions"]
    receipt["id"] = digest(json.dumps(receipt, sort_keys=True).encode())
    path = Path(cache) / "archive-adjustments" / (symbol + ".csv")
    atomic(path, content)
    json_write(path.with_suffix(".json"), receipt)


def pending_adjustment(root, cache, symbol):
    path = Path(cache) / "archive-adjustments" / (symbol + ".csv")
    if not path.exists():
        return path.with_suffix(".json").exists()
    try:
        rows = read_rows(path, strict=True)
    except (ValueError, InvalidOperation):
        return True
    source = {row[0]: row for row in rows}
    current = symbol_rows(root, symbol)
    return any(source.get(row[0]) != row for row in current if row[0] <= rows[-1][0])


def bootstrap(archive, cache, now=None):
    import pandas as pd
    now = now or datetime.now(timezone.utc)
    state = uc.load_state(str(cache))
    verify(archive)
    symbols = sorted({p.parent.name for p in archive_files(archive)})
    policy = sessions.read_policy(Path(cache)/sessions.POLICY_FILE)
    closed = {m:set(policy.get(m,{})) for m in ('tw','us')}
    seeded = 0
    for symbol in symbols:
        target = Path(uc.bars_path(str(cache), symbol))
        if target.exists() and uc.is_complete(state["symbols"].get(symbol)):
            continue
        rows = latest_rows(archive, symbol, uc.KEEP_BARS)
        rows = [r for r in rows if uc.session_done(r[0], archive_session_market(symbol), now)
                and r[0] not in closed.get(market_of(symbol),set())]
        if not rows:
            continue
        frame = pd.DataFrame([[float(v) if v else float("nan") for v in row[1:]] for row in rows],
                             index=pd.to_datetime([row[0] for row in rows]), columns=uc.PRICE_COLUMNS)
        uc.write_bars(str(target), frame, now=now)
        uc.record_frame(state, symbol, frame, now.date().isoformat(), full=True, verified=True)
        state["symbols"][symbol]["seededFromArchive"] = True
        seeded += 1
    uc.save_state(str(cache), state)
    return seeded


def _git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@contextmanager
def timed(label):
    started = time.perf_counter()
    try:
        yield
    finally:
        print(f"K-line timing: {label}: {time.perf_counter() - started:.3f}s", flush=True)


def _blob_hash(body, object_format):
    return hashlib.new(object_format, b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()


@contextmanager
def _baseline_blobs(root, entries):
    """One Git batch, disk-backed framing; only one symbol/year lives in RAM.

    Temporary files avoid pipe deadlock on large responses. Identical object IDs
    are requested once, and offsets allow the latest year to be reused by a
    symbol's older changed years without another Git invocation or full scan.
    """
    objects = sorted(set(entries.values()))
    with tempfile.TemporaryFile() as requests, tempfile.TemporaryFile() as responses:
        offsets = {}
        if objects:
            requests.write(b"".join(sha.encode() + b"\n" for sha in objects))
            requests.seek(0)
            with timed(f"verify.baseline_git_batch ({len(objects)} blobs)"):
                subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                               stdin=requests, stdout=responses, check=True)
            responses.seek(0)
            for expected in objects:
                header = responses.readline().decode().split()
                if len(header) != 3 or header[:2] != [expected, "blob"]:
                    raise ValueError("Invalid baseline blob response: " + repr(header))
                size = int(header[2])
                if size < 0:
                    raise ValueError("Invalid baseline blob size")
                offsets[expected] = (responses.tell(), size)
                responses.seek(size, 1)
                if responses.read(1) != b"\n":
                    raise ValueError("Truncated baseline blob")

        def read(name):
            offset, size = offsets[entries[name]]
            responses.seek(offset)
            body = responses.read(size)
            if len(body) != size:
                raise ValueError("Truncated baseline blob: " + name)
            return _read_rows(io.StringIO(body.decode()), name, strict=True), digest(body)

        yield read


SCALE_REPAIR_REASON = "scale-outlier-corrected"


def _valid_transient_status(record):
    try:
        return (re.fullmatch(r"[0-9][A-Z0-9]{3,5}\.TW(?:O)?", record["symbol"])
                and date.fromisoformat(record["date"]).isoformat() == record["date"]
                and bool(record.get("fetchedAt")) and _valid_tw_source(record.get("sourceUrl")))
    except (KeyError, ValueError, TypeError):
        return False


def _valid_tw_source(source):
    from urllib.parse import urlparse
    parsed = urlparse(source or "")
    return parsed.scheme == "https" and parsed.netloc in ("www.twse.com.tw", "www.tpex.org.tw")


def _validate_scale_changes(symbol, baseline_rows, entries):
    versions = [item.get("segmentVersion") for item in entries]
    transient = any(version is not None for version in versions)
    if transient and (market_of(symbol) != "tw" or any(type(v) is not int or v not in (1, 2) for v in versions)):
        raise ValueError("Mixed or out-of-market transient scale evidence")
    groups = ki.validate_scale_run_groups([row[0] for row in baseline_rows], entries,
                                          max_rows=ki.TRANSIENT_SCALE_SESSIONS if transient else 3)
    replacements = {}
    from urllib.parse import urlparse
    for start, end, group in groups:
        previous, *currents, following = baseline_rows[start-1:end+2]
        a, b = values(previous), values(following)
        failure = ki.scale_run_original_reason(a, [values(row) for row in currents], b, transient=transient)
        if failure:
            raise ValueError("Scale correction rejected: " + failure)
        version = group[0].get("segmentVersion")
        if any(item.get("segmentVersion") != version for item in group):
            raise ValueError("Mixed transient scale evidence in one run")
        if version == 2:
            if any("ordinaryProof" in item for item in group[1:]):
                raise ValueError("Duplicate ordinary segment proof")
            proof = group[0].get("ordinaryProof")
            if isinstance(proof, dict) and "establishedOn" in proof:
                dates = segment_limits.established_dates(baseline_rows[:start-1])
                if len(dates) != 5 or proof["establishedOn"] != dates:
                    raise ValueError("Established trading history does not match positive-volume baseline rows")
            days, observations = segment_limits.checked_observations(
                symbol, previous, following, None, proof, normalize)
        for current, item in zip(currents, group, strict=False):
            day = item["date"]
            if tuple(item["old"]) != current:
                raise ValueError("Scale correction old row mismatch")
            new = normalize(item["new"])
            if new[0] != day or new == current:
                raise ValueError("Invalid scale correction replacement")
            if version == 2:
                if not segment_limits.valid_fetched_at(item.get("fetchedAt"), days[-1]):
                    raise ValueError("Invalid v2 scale correction collection date")
                failure = segment_limits.check_candidate(previous, following, days, observations, new, item["sourceUrl"])
            else:
                failure = ki.scale_source_reason(a, b, values(new))
            if failure:
                raise ValueError("Scale correction rejected: " + failure)
            host = urlparse(item["sourceUrl"]).hostname
            allowed = ("data.alpaca.markets",) if market_of(symbol) == "us" else ("www.twse.com.tw", "www.tpex.org.tw")
            if (market_of(symbol) not in ("us", "tw") or host not in allowed or not item.get("fetchedAt")
                    or transient and not _valid_tw_source(item["sourceUrl"])):
                raise ValueError("Invalid independent scale correction source")
            replacements[day] = new
    return replacements


def correct_scale_rows(root, symbol, entries):
    """Explicit isolated corrections only; do not use broad split adjustment authorization."""
    root = Path(root)
    baseline_rows = symbol_rows(root, symbol)
    replacements = _validate_scale_changes(symbol, baseline_rows, entries)
    events = []
    for year in sorted({day[:4] for day in replacements}):
        path = root / market_of(symbol) / symbol / (year + ".csv")
        before = read_rows(path, strict=True)
        after = [replacements.get(row[0], row) for row in before]
        content = csv_text(after)
        scoped = sorted((item for item in entries if item["date"][:4] == year), key=lambda x: x["date"])
        record = dict(symbol=symbol, date=scoped[0]["date"], status="corrected",
                      reason=SCALE_REPAIR_REASON, old={"sha256": digest(path.read_bytes())},
                      new={"path": path.relative_to(root).as_posix(), "sha256": digest(content.encode()),
                           "rowsChanged": len(scoped)}, entries=scoped)
        record.update(id=digest(json.dumps(record, sort_keys=True).encode()), loggedAt=ki.utcnow())
        events.append(record)
        atomic(path, content)
    add_events(root, events)
    return len(replacements)


TW_GAP_NO_BARS = "tw-gap-no-bars.json"


def verify(root, base=None, summary=None, refresh_manifest=False):
    """Validate all CSVs once; baseline diffs use one batch, never per-file Git.

    Default verification remains read-only. The publisher alone requests a fresh
    manifest, computed from these validated rows after all history checks pass.
    """
    started = time.perf_counter()
    root = Path(root)
    allowed = {"README.md", "manifest.json", LOG, CONFLICTS, PROGRESS, INSTRUMENTS_STATE,
               TW_GAP_NO_BARS}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink():
            raise ValueError(f"Archive symlink forbidden: {relative}")
        if path.is_file() and relative.as_posix() not in allowed and relative.parts[0] not in ("tw", "us", "global", "index"):
            raise ValueError(f"Unexpected archive file: {relative}")
    if not (root / "README.md").is_file() or not (root / LOG).is_file():
        raise ValueError("Archive not initialized")
    if (root / TW_GAP_NO_BARS).exists():
        if __package__:
            from .tw_gap_receipts import read as read_gap_receipts
        else:
            from tw_gap_receipts import read as read_gap_receipts
        read_gap_receipts(root, strict=True)
    files = archive_files(root)
    object_format = _git(root, "rev-parse", "--show-object-format") if base else "sha1"
    current = {}
    with timed("verify.current_blob_hashes"):
        for path in files:
            body = path.read_bytes()
            current[path.relative_to(root).as_posix()] = {
                "blob": _blob_hash(body, object_format), "sha256": digest(body)}
    log = ki.read_log(root / LOG)
    if len({e["id"] for e in log["events"]}) != len(log["events"]):
        raise ValueError("Duplicate correction event identifiers")
    for record in log["events"]:
        if record.get("reason") == us_revision.REASON:
            us_revision.verify_record(record)
        if str(record.get("reason", "")).startswith("kline-archive/adjustment-year:"):
            validate_adjustment_audit(record)
        if record.get("reason") == OFFICIAL_TWII_VOLUME_REASON:
            evidence = record.get("officialBasis") or {}
            dates = record.get("dates")
            sources = record.get("volumeSources")
            if sources is None:
                # Legacy PR #264 FMTQIK-only audit events stay valid and immutable.
                sources = {day: "fmtqik" for day in dates or []}
            yahoo = record.get("yahooV8", {})
            official_days = [day for day in sources if sources[day] == "fmtqik"]
            yahoo_days = [day for day in sources if sources[day] == "yahoo-v8"]
            if (record.get("symbol") != "^TWII" or record.get("status") != "corrected"
                    or not re.fullmatch(r"tw/\^TWII/20\d\d\.csv", record.get("new", {}).get("path", ""))
                    or not isinstance(dates, list) or not dates
                    or sorted(set(dates)) != dates
                    or any(day < "2026-11-05" for day in dates)
                    or any(day[:4] != record["new"]["path"].split("/")[-1][:4] for day in dates)
                    or record.get("date") != dates[0]
                    or record["new"].get("rowsChanged") != len(dates)
                    or not isinstance(sources, dict) or set(sources) != set(dates)
                    or any(v not in ("fmtqik", "yahoo-v8") for v in sources.values())
                    or not isinstance(yahoo, dict) or set(yahoo) != set(yahoo_days)
                    or record.get("mode") not in (None, "daily")
                    or not re.fullmatch("[a-f0-9]{64}", record.get("old", {}).get("sha256", ""))
                    or not re.fullmatch("[a-f0-9]{64}", record["new"].get("sha256", ""))):
                raise ValueError("Invalid official TWII volume audit")
            if official_days and (
                    evidence.get("reason") != "stable"
                    or type(evidence.get("overlap")) is not int or evidence["overlap"] < 20
                    or not isinstance(evidence.get("ratio"), (float, int))
                    or not 0 < evidence["ratio"] < 1
                    or not isinstance(evidence.get("medianRelativeDeviation"), (float, int))
                    or not isinstance(evidence.get("p90RelativeDeviation"), (float, int))
                    or evidence["medianRelativeDeviation"] > 0.06
                    or evidence["p90RelativeDeviation"] > 0.15):
                raise ValueError("Invalid FMTQIK TWII volume audit")
            for _day, witness in yahoo.items():
                if (not isinstance(witness, dict) or set(witness) != {"volume", "close"}
                        or type(witness["volume"]) is not int or witness["volume"] <= 0):
                    raise ValueError("Invalid Yahoo v8 TWII volume witness")
                try:
                    close = Decimal(str(witness["close"]))
                    if not close.is_finite() or close <= 0:
                        raise ValueError("Invalid Yahoo v8 TWII close")
                except (ValueError, InvalidOperation, TypeError) as exc:
                    raise ValueError("Invalid Yahoo v8 TWII close") from exc
    old_tree, old_last, changed, file_audit, removals, scale_audit = {}, {}, {}, {}, {}, {}
    if base:
        for item in _git(root, "ls-tree", "-rz", base, "--", "tw", "us", "global").split("\0"):
            if not item:
                continue
            metadata, name = item.split("\t", 1)
            if not re.fullmatch(r"(?:tw|us|global)/[^/]+/\d{4}\.csv", name) or metadata.split()[1] != "blob":
                raise ValueError(f"Invalid baseline archive path: {name}")
            old_tree[name] = metadata.split()[2]
        if any(name not in current for name in old_tree):
            raise ValueError("Archive file deleted")
        old_log = json.loads(_git(root, "show", f"{base}:{LOG}"))
        old_ids = {e["id"]: e for e in old_log["events"]}
        new_ids = {e["id"]: e for e in log["events"]}
        if any(new_ids.get(key) != value for key, value in old_ids.items()):
            if _verified_placeholder_restoration(root, base):
                return verify(root, summary=summary, refresh_manifest=refresh_manifest)
            raise ValueError("Correction history was removed or rewritten")
        audit = [e for e in log["events"] if e["id"] not in old_ids]
        for name in old_tree:
            symbol = name.split("/")[1]
            old_last[symbol] = max(old_last.get(symbol, name), name)
        for name, metadata in current.items():
            if old_tree.get(name) != metadata["blob"]:
                changed.setdefault(name.split("/")[1], []).append(name)
        for e in audit:
            if e.get("reason") == us_revision.REASON:
                us_revision.verify_new_record(root,base,e)
            if e.get("reason") == SCALE_REPAIR_REASON:
                name = e["new"]["path"]
                if e["status"] != "corrected" or name not in changed.get(e["symbol"], []) or name not in old_tree:
                    raise ValueError("Scale correction must target a changed existing file")
                scale_audit.setdefault(name, []).append(e)
            elif ((e["status"] == "backfilled" and e.get("reason") == "kline-archive/backfill-year")
                    or (e["status"] == "corrected" and (str(e.get("reason", "")).startswith("kline-archive/adjustment-year:")
                         or e.get("reason") == OFFICIAL_TWII_VOLUME_REASON))):
                file_audit.setdefault(e["new"]["path"], []).append(e)
            elif e["status"] == "removed" and (e.get("reason") == CLOSED_SESSION_REASON
                    or e.get("reason") == VERIFIED_PLACEHOLDER_REASON and e.get('date') == VERIFIED_PLACEHOLDER_DAY
                    and re.fullmatch(r'tw/[^/]+/2026\.csv', e['new']['path'])):
                removals.setdefault(e["new"]["path"], []).append(e)
    needed = {name: old_tree[name] for names in changed.values() for name in names if name in old_tree}
    needed.update({old_last[symbol]: old_tree[old_last[symbol]] for symbol in changed if symbol in old_last})
    scale_symbols = {name.split("/")[1] for name in scale_audit}
    scale_replacements = {}
    needed.update({name: blob for name, blob in old_tree.items() if name.split("/")[1] in scale_symbols})
    stats = {}
    active_symbol, last_name, last_rows, last_hash, last = None, None, [], None, ""
    with timed("verify.csv_rows_and_history"), _baseline_blobs(root, needed) as baseline:
        for path in files:
            name = path.relative_to(root).as_posix()
            body = path.read_bytes()
            if _blob_hash(body, object_format) != current[name]["blob"]:
                raise ValueError("Archive changed during verification: " + name)
            rows = _read_rows(io.StringIO(body.decode()), name, strict=True)
            if any(r[0][:4] != path.stem for r in rows):
                raise ValueError(f"Year/date mismatch: {path}")
            stats[name] = _row_stats(rows, len(body), current[name]["sha256"])
            symbol = name.split("/")[1]
            if symbol != active_symbol:
                active_symbol = symbol
                last_name = old_last.get(symbol) if symbol in changed else None
                last_rows, last_hash = baseline(last_name) if last_name else ([], None)
                last = last_rows[-1][0] if last_rows else ""
            # Byte-identical files need no baseline history diff; their schema,
            # dates, OHLC and manifest contribution are still checked above.
            if not base or name not in changed.get(symbol, []):
                continue
            old_rows, old_hash = (last_rows, last_hash) if name == last_name else baseline(name) if name in old_tree else ([], None)
            old = {r[0]: r for r in old_rows}
            if name in scale_audit:
                edges = scale_audit[name]
                if len(edges) != 1:
                    raise ValueError("Multiple scale correction audits for one file")
                edge = edges[0]
                entries = edge["entries"]
                if (edge["old"]["sha256"] != old_hash or edge["new"]["sha256"] != current[name]["sha256"]
                        or not entries or edge["new"]["rowsChanged"] != len(entries)
                        or any(item["date"][:4] != path.stem for item in entries)):
                    raise ValueError("Scale correction audit does not match exact file transition")
                # Validate a cross-year run once against the original symbol,
                # including every annual audit entry, not one year's fragment.
                if symbol not in scale_replacements:
                    full = [row for other in sorted(old_tree) if other.split("/")[1] == symbol
                            for row in baseline(other)[0]]
                    all_entries = [item for other, audits in scale_audit.items()
                                   if other.split("/")[1] == symbol
                                   for audit in audits for item in audit["entries"]]
                    scale_replacements[symbol] = _validate_scale_changes(symbol, full, all_entries)
                replacements = scale_replacements[symbol]
                if rows != [replacements.get(row[0], row) for row in old_rows]:
                    raise ValueError("Scale correction touched unlisted dates or values")
                continue
            # The official repair exception never licenses arbitrary history changes:
            # dates/OHLC are byte-identical and ONLY 0/empty TWII volumes become positive.
            official_edges = [e for e in file_audit.get(name, [])
                if e.get("reason") == OFFICIAL_TWII_VOLUME_REASON
                and e["old"]["sha256"] == old_hash and e["new"]["sha256"] == current[name]["sha256"]]
            if official_edges:
                if len(official_edges) != 1 or not re.fullmatch(r"tw/\^TWII/20\d\d\.csv", name):
                    raise ValueError("Invalid scoped official TWII correction transition")
                edge = official_edges[0]
                before_by_day, after_by_day = old, {r[0]: r for r in rows}
                if not before_by_day.keys() <= after_by_day.keys():
                    raise ValueError("Official TWII volume repair cannot delete days")
                added = after_by_day.keys() - before_by_day.keys()
                if added and (edge.get("mode") != "daily"
                              or any(day <= max(before_by_day) for day in added)):
                    raise ValueError("Only daily TWII repair may accompany new appended days")
                modified = []
                for day, before in before_by_day.items():
                    after = after_by_day[day]
                    if before == after:
                        continue
                    if (day < "2026-11-05" or before[:5] != after[:5]
                            or before[5] not in ("", "0") or not after[5].isdigit() or int(after[5]) <= 0):
                        raise ValueError("Official TWII repair touched nonzero volume or OHLC")
                    modified.append(day)
                    witness = edge.get("yahooV8", {}).get(day)
                    if witness is not None:
                        original_close = Decimal(before[4])
                        if (int(after[5]) != witness["volume"] or original_close <= 0
                                or abs(Decimal(str(witness["close"])) / original_close - 1)
                                > Decimal("0.005")):
                            raise ValueError("Yahoo v8 source evidence disagrees with archive")
                if sorted(modified) != edge["dates"]:
                    raise ValueError("Official TWII audit dates do not match modified rows")
            missing = old.keys() - {r[0] for r in rows}
            # Only an audited closed-session removal of exactly this file transition may drop
            # a date, and only a flat zero-volume bar repeating the previous close.
            removed = {e["date"] for e in removals.get(name, [])
                       if e["old"]["sha256"] == old_hash and e["new"]["sha256"] == current[name]["sha256"]}
            ordered = sorted(old)
            for day in missing:
                index = ordered.index(day)
                previous = old[ordered[index - 1]][4] if index else None
                specifically_verified = (day == VERIFIED_PLACEHOLDER_DAY and name.startswith('tw/')
                    and any(e.get('reason') == VERIFIED_PLACEHOLDER_REASON and e['date'] == day
                            and e['old']['sha256'] == old_hash and e['new']['sha256'] == current[name]['sha256']
                            for e in removals.get(name, [])))
                flat = old[day][1] == old[day][2] == old[day][3] == old[day][4] and old[day][5] == '0'
                if day not in removed or not flat or not (specifically_verified or old[day][4] == (previous or old[day][4])):
                    raise ValueError(f"Archive dates deleted: {symbol}")
            # Journal union ordering can differ for events with the same
            # clock timestamp. Follow exact hash edges, never log order.
            reachable = {(old_hash, False, False)}
            pending = list(reachable)
            while pending:
                state, adjusted, backfilled = pending.pop()
                for e in file_audit.get(name, []):
                    before = e.get("old")
                    if (before.get("sha256") if before else None) != state or e["symbol"] != symbol:
                        continue
                    is_adjustment = e["status"] == "corrected"
                    target = (e["new"]["sha256"], adjusted or is_adjustment, backfilled or not is_adjustment)
                    if target not in reachable:
                        reachable.add(target)
                        pending.append(target)
            covered = [r for r in reachable if r[0] == current[name]["sha256"] and r[0] != old_hash]
            adjusted = any(r[1] for r in covered)
            backfilled = any(r[2] for r in covered)
            for row in rows:
                day = row[0]
                before = old.get(day)
                if before == row or (before is None and (day > last or backfilled)) or (before is not None and adjusted):
                    continue
                raise ValueError(f"Unlogged historical modification: {symbol} {day}")
    stored = json_read(root / "manifest.json", None)
    version = 3 if refresh_manifest else (stored or {}).get('version', 3)
    if version not in (1, 2, 3):
        raise ValueError('Unsupported archive manifest version')
    instruments = json_read(root / INSTRUMENTS_STATE, {}).get('symbols', {})
    indexes = _index_documents(stats, instruments)
    # History checks above finish before any derived metadata is refreshed.
    with timed("verify.symbol_indexes"):
        _sync_indexes(root, indexes, write=refresh_manifest, required=version == 3)
        if refresh_manifest:
            _index_readme(root)
    sizes = {p.relative_to(root).as_posix(): p.stat().st_size for p in root.rglob("*")
             if p.is_file() and ".git" not in p.relative_to(root).parts}
    other = sum(size for name, size in sizes.items() if name != "manifest.json")
    expected = _manifest(stats, other, instruments, version, indexes)
    if refresh_manifest:
        json_write(root / "manifest.json", expected)
        stored = json_read(root / "manifest.json", None)
        sizes["manifest.json"] = (root / "manifest.json").stat().st_size
    actual_bytes = sum(sizes.values())
    csv_bytes = sum(stat["csvBytes"] for stat in stats.values())
    if not stored or stored != expected or stored["totalBytes"] != actual_bytes or stored["csvBytes"] != csv_bytes:
        raise ValueError("Archive manifest size does not match files")
    result = {"files": len(files), "rows": sum(stat["rows"] for stat in stats.values()),
              "totalBytes": actual_bytes, "csvBytes": csv_bytes}
    text = "### Permanent K-line archive\n\n" + "\n".join(f"- {k}: {v:,}" for k, v in result.items()) + "\n"
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(text)
    print(f"K-line timing: verify.total: {time.perf_counter() - started:.3f}s", flush=True)
    print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["init", "stage", "apply", "bootstrap", "verify", "remove-closed-session"])
    parser.add_argument("--archive-dir", required=True)
    parser.add_argument("--cache-dir", default=".cache/universe-full")
    parser.add_argument("--payload-dir", default=".cache/kline-payload")
    parser.add_argument("--previous-payload")
    parser.add_argument("--base")
    parser.add_argument("--main-log")
    parser.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    parser.add_argument("--market", choices=["tw", "us"])
    parser.add_argument("--date")
    args = parser.parse_args()
    if args.operation == "init":
        initialize(args.archive_dir)
    elif args.operation == "stage":
        plan = stage_cache(args.cache_dir, args.archive_dir, args.payload_dir, previous=args.previous_payload)
        print(json.dumps({"staged": len(plan["symbols"]), "skippedByReason": plan["skippedByReason"], "skipped": plan["skipped"]}))
    elif args.operation == "apply":
        print(json.dumps(apply_operations(args.archive_dir, args.payload_dir, args.main_log)))
    elif args.operation == "bootstrap":
        print(json.dumps({"seeded": bootstrap(args.archive_dir, args.cache_dir)}))
    elif args.operation == "remove-closed-session":
        if not args.market or not args.date:
            parser.error("remove-closed-session needs --market and --date")
        print(json.dumps(remove_closed_session(args.archive_dir, args.market, args.date)))
    else:
        verify(args.archive_dir, args.base, args.summary)


if __name__ == "__main__":
    main()
