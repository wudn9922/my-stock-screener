"""Shared K-line acceptance, quarantine and append-only correction history.

Permanent CSVs retain every existing date, including quarantined evidence. Readers
use usable_frame(); writers validate fresh inputs before merging with retained rows.
"""
from contextlib import contextmanager
from datetime import datetime, time, timezone
from functools import lru_cache
import csv
import io
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import urllib.parse
from zoneinfo import ZoneInfo

import pandas as pd

import alpaca_bars
from scripts import http_fetch, kline_journal

from scripts.kline_instruments import INDEX_METADATA, SHANGHAI_INDEX, SYDNEY_INDEX, shanghai_session_done, sydney_session_done
from scripts.kline_journal import dump_journal, fact, prune_main_journal
from scripts import tw_archive_split_basis as tw_split_basis
from scripts.kline_journal import merge_logs  # noqa: F401 - documented public compatibility export

ROOT = Path(__file__).resolve().parent
LOG_PATH = Path(os.environ.get("KLINE_CORRECTIONS_LOG", ROOT / "docs/report/kline-corrections.json"))
# pandas 3.1+ parses floats round-trip by default and deprecates float_precision. Older pandas (the
# Python 3.10 workflows install 2.x; 3.0.x differs too) must still ask for it, or the last bit of a
# price can change when a K-line CSV is read and written back.
ROUND_TRIP = {} if tuple(int(part) for part in pd.__version__.split(".")[:2]) >= (3, 1) else {"float_precision": "round_trip"}
FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def _json_value(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (int, float)) or hasattr(value, "item"):
        value = float(value)
        return value if math.isfinite(value) else None
    return str(value)


def bar_values(row):
    return {key: _json_value(row.get(key)) for key in FIELDS}


def violation(row):
    try:
        o, h, l, c = (float(row[k]) for k in FIELDS[:4])
    except (KeyError, TypeError, ValueError):
        return "missing-or-nonnumeric-OHLC"
    if not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)):
        return "nonpositive-or-nonfinite-price"
    if not l <= min(o, c) <= max(o, c) <= h:
        return "invalid-OHLC-bounds"
    volume = row.get("Volume")
    if volume is not None and not pd.isna(volume):
        try:
            if not math.isfinite(float(volume)) or float(volume) < 0:
                return "invalid-volume"
        except (ValueError, TypeError):
            return "invalid-volume"
    return None


@lru_cache(maxsize=8)
def _load_log(path, mtime):
    if mtime is None:
        return {"version": 1, "quarantined": [], "events": []}
    data = kline_journal.read_path(path)
    if data.get("version") != 1 or not isinstance(data.get("quarantined"), list) or not isinstance(data.get("events"), list):
        raise ValueError("Invalid K-line correction log; refusing to ignore quarantine")
    return data


# While batched_journal() is active: path -> _Journal held in memory, written once.
_batch = None


class _Journal:
    """A loaded journal plus the indexes log_event needs per call."""
    def __init__(self, data):
        self.data, self.dirty = data, False
        self.ids = {e["id"] for e in data["events"]}
        self.last = {(e["symbol"], e["date"]): e for e in data["events"]}


def read_log(path=None):
    path = Path(path or LOG_PATH)
    if _batch is not None and str(path) in _batch:
        return _batch[str(path)].data
    return _load_log(str(path), path.stat().st_mtime_ns if path.exists() else None)


def write_log(path, data):
    """Every main-journal writer: retention/dedup (kline_journal) and the line-per-event format."""
    target = Path(path)
    if target.name == kline_journal.HEAD and target.parent.name == "report":
        # Do not run legacy age/cap pruning over archived audits. Collector
        # retries already deduplicate; migration must preserve the complete prior history.
        kline_journal.write_path(target, data, force=True)
    else:
        _atomic(path, dump_journal(prune_main_journal(data)))
    _load_log.cache_clear()
    _tw_price_factors.cache_clear()


@contextmanager
def batched_journal():
    """Hold correction-journal writes in memory for one run and write each file once.

    Without it, every event rewrote the whole journal. Call flush_journal() before
    anything outside this process (git add, a subprocess) reads the file.
    """
    global _batch
    if _batch is not None:
        yield
        return
    _batch = {}
    try:
        yield
    finally:
        try:
            flush_journal()
        finally:
            _batch = None


def flush_journal():
    for path, journal in list((_batch or {}).items()):
        if journal.dirty:
            write_log(Path(path), journal.data)
        del _batch[path]


def quarantined_dates(symbol, log_path=None):
    return {row["date"] for row in read_log(log_path)["quarantined"] if row["symbol"] == symbol}


def log_event(symbol, day, status, old=None, new=None, source_url=None,
              fetched_at=None, reason=None, log_path=None):
    if status == "deferred":
        # An unfinished session is simply not written yet; recording each sighting
        # was a quarter of the journal and is never read.
        return
    path = Path(log_path or LOG_PATH)
    if _batch is not None and str(path) in _batch:
        journal = _batch[str(path)]
    else:
        journal = _Journal(json.loads(json.dumps(read_log(path))))
    data = journal.data
    event = dict(symbol=symbol, date=str(day)[:10], status=status, old=old, new=new,
                 sourceUrl=source_url, fetchedAt=fetched_at, reason=reason)
    identity = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
    key = (symbol, event["date"])
    # Retries/no-op replays must not manufacture correction events; neither may a
    # later fetch reporting the same bad or revised bar as the previous event.
    if identity in journal.ids or (key in journal.last and fact(journal.last[key]) == fact(event)):
        return
    event.update(id=identity, loggedAt=utcnow())
    data["events"].append(event)
    journal.ids.add(identity)
    journal.last[key] = event
    if status == "quarantined" and not any((q["symbol"], q["date"]) == key for q in data["quarantined"]):
        data["quarantined"].append(dict(symbol=symbol, date=event["date"], reason=reason))
        data["quarantined"].sort(key=lambda q: (q["symbol"], q["date"]))
    elif status == "corrected":
        # Same rule as kline_journal.merge_logs: a transient-scale release only lifts its own hold.
        data["quarantined"] = [q for q in data["quarantined"] if (q["symbol"], q["date"]) != key
                               or (reason == TRANSIENT_SCALE_RELEASE and q.get("reason") != TRANSIENT_SCALE_HOLD)]
    if _batch is not None:
        journal.dirty = True
        _batch[str(path)] = journal
        return
    write_log(path, data)


def _atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".kline-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as file:
            file.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def usable_frame(frame, symbol=None, log_path=None):
    """Computation-only view. Never write this view over a permanent record directly."""
    if frame is None or frame.empty:
        return frame
    symbol = symbol or frame.attrs.get("symbol")
    frame = frame.copy()
    mask = pd.Series(True, index=frame.index)
    if all(k in frame for k in FIELDS[:4]):
        p = frame[FIELDS[:4]].apply(pd.to_numeric, errors="coerce")
        mask &= p.notna().all(axis=1) & (p > 0).all(axis=1) & (p < math.inf).all(axis=1)
        mask &= (p.Low <= p[["Open", "Close"]].min(axis=1)) & (p.High >= p[["Open", "Close"]].max(axis=1))
    if symbol:
        excluded = quarantined_dates(symbol, log_path)
        mask &= ~pd.Index(frame.index).map(lambda d: str(d)[:10]).isin(excluded)
        frame.attrs["symbol"] = symbol
    return frame.loc[mask]


@lru_cache(maxsize=8)
def _tw_price_factors(path, mtime):
    return tw_split_basis.factors_of(_load_log(path, mtime))


def tw_price_factors(path=None):
    path = Path(path or LOG_PATH)
    return _tw_price_factors(str(path), path.stat().st_mtime_ns if path.exists() else None)


TW_OUTLIER_DATES = "twTransientOutlierDates"
TW_NEW_LISTING_SESSIONS = 5  # no daily price limit yet
TW_NEW_LISTING_MAX_ROWS = 200  # a longer file starts at a cache boundary, not at the listing


def tw_transient_outliers(closes):
    """Positions on a foreign price basis: a split-sized jump that fully reverses within ten rows.

    A 10% daily limit cannot produce either edge. Real splits, capital reductions and
    resumptions keep the new level, so they never match; an unreversed jump stays untouched.
    """
    values = pd.to_numeric(pd.Series(closes), errors="coerce").tolist()
    if not any(a > 0 and b > 0 and max(a, b) / min(a, b) >= 1.8 for a, b in zip(values, values[1:], strict=False)):
        return []
    first = TW_NEW_LISTING_SESSIONS + 1 if len(values) <= TW_NEW_LISTING_MAX_ROWS else 1
    runs = [*transient_scale_bounds(values), *scale_run_bounds(values)]
    return sorted({i for start, end in runs if start >= first for i in range(start, end + 1)})


def tw_adjusted_analysis(frame, symbol, path=None):
    """Analysis-only OHLCV view; raw overlap checks and archive writers never call it."""
    if (not tw_split_basis.SYMBOL.fullmatch(symbol) or frame is None or frame.empty
            or not set(FIELDS).issubset(frame.columns)):
        return frame
    view = _tw_split_adjusted(frame, symbol, path)
    outliers = tw_transient_outliers(view["Close"])
    if not outliers:
        return view
    # Same effect as a quarantined bar: absent from highs, lows, averages and returns, kept in every file.
    days = tuple(str(view.index[i])[:10] for i in outliers)
    view = view.drop(index=view.index[outliers])
    view.attrs[TW_OUTLIER_DATES] = days
    return view


def _tw_split_adjusted(frame, symbol, path):
    factors = tw_price_factors(path).get(symbol)
    if not factors:
        return frame
    raw = [(str(day)[:10], *values) for day, *values in frame[FIELDS].itertuples(name=None)]
    adjusted = tw_split_basis.apply_rows(raw, factors, analysis_placeholders=True)
    if adjusted is raw:
        return frame
    result = frame.copy()
    result[FIELDS] = [list(row[1:]) for row in adjusted]
    return result


def read_csv(path, **kwargs):
    frame = pd.read_csv(path, **{**ROUND_TRIP, **kwargs})
    frame.attrs["symbol"] = Path(path).stem
    return usable_frame(frame, Path(path).stem)


_ASIA_INDEX_CALENDARS = {"^N225": "XTKS", "^KS11": "XKRX", "^HSI": "XHKG"}


@lru_cache(maxsize=16)
def _index_cutoff(exchange, day):
    # Only the current session needs a calendar lookup. Keep the same half-hour
    # settlement buffer as for New York, including half-days and DST changes.
    import exchange_calendars as xcals

    calendar = xcals.get_calendar(exchange, start=f"{day.year - 1}-12-01", end=f"{day.year + 1}-01-31")
    if not calendar.is_session(day.isoformat()):
        return None
    return calendar.session_close(day.isoformat()) + pd.Timedelta(minutes=30)


def session_complete(day, symbol, now=None, zone=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Session validation requires a timezone-aware clock")
    if symbol == SHANGHAI_INDEX:
        return shanghai_session_done(day, now)
    if symbol == SYDNEY_INDEX:
        return sydney_session_done(pd.Timestamp(day).date().isoformat(), now)
    if not zone and symbol in _ASIA_INDEX_CALENDARS:
        session_day = pd.Timestamp(day).date()
        today = now.astimezone(ZoneInfo(INDEX_METADATA[symbol]["timezone"])).date()
        if session_day != today:
            return session_day < today
        cutoff = _index_cutoff(_ASIA_INDEX_CALENDARS[symbol], today)
        return cutoff is not None and now >= cutoff
    tw = symbol.endswith((".TW", ".TWO")) or symbol in ("^TWII", "^TWOII")
    local = now.astimezone(ZoneInfo(zone or ("Asia/Taipei" if tw else "America/New_York")))
    day = pd.Timestamp(day).date()
    if day < local.date():
        return True
    if day > local.date():
        return False
    # FX/futures daily sessions can span midnight; only a previous source date is
    # accepted. Equal volumes on adjacent dates are not evidence of a partial bar.
    if zone or symbol.startswith(("CMD-", "FX-")):
        return False
    return local.weekday() < 5 and local.time() >= (time(14, 45) if tw else time(16, 30))


_OFFICIAL_DAILY_MAX_BYTES = 64 * 1024 * 1024


@lru_cache(maxsize=16)
def _official_payload(market, day):
    if market == "TW":
        url = "https://www.twse.com.tw/exchangeReport/MI_INDEX?" + urllib.parse.urlencode(
            dict(response="json", date=day.replace("-", ""), type="ALLBUT0999"))
    else:
        url = "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?" + urllib.parse.urlencode(
            dict(date=day.replace("-", "/"), id="", response="json"))
    body = http_fetch.get_bytes(url, timeout=30, max_bytes=_OFFICIAL_DAILY_MAX_BYTES,
                                user_agent="Mozilla/5.0")
    return json.loads(body), url, utcnow()


def official_bar(symbol, day):
    """Dated whole-market source; one cached request per market/date, exact identity."""
    market = "TWO" if symbol.endswith(".TWO") else "TW" if symbol.endswith(".TW") else None
    if market is None:
        return None
    payload, url, fetched = _official_payload(market, day)
    reported = str(payload.get("date", "")).replace("/", "").replace("-", "")
    expected = day.replace("-", "")
    if len(reported) == 7:
        reported = str(int(reported[:3]) + 1911) + reported[3:]
    if reported != expected:
        raise ValueError("Official quote report date mismatch")
    names = ["證券代號", "開盤價", "最高價", "最低價", "收盤價", "成交股數"] if market == "TW" else ["代號", "開盤", "最高", "最低", "收盤", "成交股數"]
    for table in payload.get("tables", []):
        fields = table.get("fields", [])
        if not all(k in fields for k in names):
            continue
        for values in table.get("data", []):
            # Provider rows can omit unrelated trailing columns or add metadata.
            row = dict(zip(fields, values, strict=False))
            if str(row[names[0]]).strip() == symbol.split(".")[0]:
                bar = {f: float(str(row[name]).replace(",", "")) for f, name in zip(FIELDS, names[1:], strict=False)}
                if violation(bar):
                    raise ValueError("Official quote also has invalid OHLC")
                return bar, url, fetched
    return None


def alpaca_replacement_reason(values, old, frame, day):
    """Check a fallback bar against its original or closest usable close."""
    invalid = violation(values)
    if invalid:
        return invalid
    try:
        close = float(old.get("Close")) if old is not None else math.nan
    except (TypeError, ValueError):
        close = math.nan
    if math.isfinite(close) and close > 0:
        return "close-mismatch-3pct" if abs(float(values["Close"]) / close - 1) > 0.03 + 1e-12 else None
    target = pd.Timestamp(day)
    neighbors = sorted(((abs(pd.Timestamp(stamp) - target), pd.Timestamp(stamp), row)
                        for stamp, row in frame.iterrows() if pd.Timestamp(stamp) != target and not violation(row)),
                       key=lambda item: (item[0], item[1]))
    if not neighbors:
        return "no-valid-reference-close"
    close = float(neighbors[0][2]["Close"])
    return "close-mismatch-25pct" if abs(float(values["Close"]) / close - 1) > 0.25 + 1e-12 else None


def retained_bar(path, stamp):
    """Only consulted on an enabled fallback; a good existing date takes precedence."""
    if path is None or not Path(path).exists():
        return None
    retained = pd.read_csv(path, index_col=0, parse_dates=True, **ROUND_TRIP)
    if stamp in retained.index:
        row = retained.loc[stamp]
        if not isinstance(row, pd.Series):
            raise ValueError("Duplicate permanent date")
        if not violation(row):
            return bar_values(row)
    return None


def accept_frame(frame, symbol, *, refetch=None, official=official_bar, us_source=alpaca_bars.alpaca_bar, source_url=None,
                 fetched_at=None, now=None, zone=None, log_path=None, retained_path=None):
    """Validate raw new inputs; refetch the latest invalid session at most once.

    A known quarantine is never silently released by an unrelated new download.
    Explicit, verifiable repairs use correct_bar() instead.
    """
    if frame is None or frame.empty:
        return pd.DataFrame(columns=FIELDS)
    frame = frame.copy()
    frame.index = pd.to_datetime(frame.index).tz_localize(None).normalize()
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    blocked = quarantined_dates(symbol, log_path)
    completed = [d for d in frame.index if session_complete(d, symbol, now, zone)]
    latest_completed = completed[-1] if completed else None
    retry = None
    rows = []
    for stamp, row in frame.iterrows():
        day = stamp.date().isoformat()
        old = bar_values(row)
        if day in blocked:
            continue
        if not session_complete(day, symbol, now, zone):
            log_event(symbol, day, "deferred", old=old, source_url=source_url,
                      fetched_at=fetched_at, reason="unfinished-session", log_path=log_path)
            continue
        reason = violation(row)
        if reason:
            candidate = None
            if stamp == latest_completed:
                if refetch:
                    try:
                        response = refetch()
                        retry, retry_url, retry_at = response if isinstance(response, tuple) else (response, source_url, utcnow())
                        retry.index = pd.to_datetime(retry.index).tz_localize(None).normalize()
                        if stamp in retry.index and not violation(retry.loc[stamp]):
                            candidate = (bar_values(retry.loc[stamp]), retry_url, retry_at)
                    except Exception as exc:
                        reason += "; refetch:" + type(exc).__name__
                if candidate is None and official and symbol.endswith((".TW", ".TWO")):
                    try:
                        candidate = official(symbol, day)
                    except Exception as exc:
                        reason += "; official:" + type(exc).__name__
                if (candidate is None and us_source and alpaca_bars.alpaca_symbol(symbol)
                        and (us_source is not alpaca_bars.alpaca_bar or alpaca_bars.enabled())):
                    try:
                        preserved = retained_bar(retained_path, stamp)
                        if preserved is not None:
                            # The raw observation was rejected, but there is no
                            # reason to replace previously accepted evidence.
                            log_event(symbol, day, "rejected", old=old, source_url=source_url,
                                      fetched_at=fetched_at, reason=reason + "; alpaca:retained-valid-bar",
                                      log_path=log_path)
                            rows.append((stamp, pd.Series(preserved)))
                            continue
                        alternative = us_source(symbol, day)
                        if alternative is None:
                            reason += "; alpaca:no-bar"
                        else:
                            reference = frame.loc[[d for d in completed if str(d.date()) not in blocked]]
                            failure = alpaca_replacement_reason(alternative[0], old, reference, stamp)
                            if failure:
                                reason += "; alpaca:" + failure
                            else:
                                candidate = alternative
                    except Exception as exc:
                        reason += "; alpaca:" + type(exc).__name__
            if candidate is None:
                log_event(symbol, day, "rejected", old=old, source_url=source_url,
                          fetched_at=fetched_at, reason=reason, log_path=log_path)
                continue
            values, url, fetched = candidate
            log_event(symbol, day, "corrected", old=old, new=values, source_url=url,
                      fetched_at=fetched, reason="invalid-source-bar-replaced", log_path=log_path)
            row = pd.Series(values)
        rows.append((stamp, row))
    result = pd.DataFrame([r for _, r in rows], index=[d for d, _ in rows], columns=frame.columns)
    result.index.name = "Date"
    result.attrs["symbol"] = symbol
    return result


def write_csv(path, frame, *, symbol=None, source_url=None, fetched_at=None, log_path=None, **kwargs):
    """Permanent union merge, validated writes, atomic file and correction audit."""
    path = Path(path)
    symbol = symbol or path.stem
    kwargs.setdefault('retained_path', path)
    accepted = accept_frame(frame[FIELDS], symbol, source_url=source_url,
                            fetched_at=fetched_at, log_path=log_path, **kwargs)
    retained = pd.read_csv(path, index_col=0, parse_dates=True, **ROUND_TRIP) if path.exists() else pd.DataFrame(columns=FIELDS)
    for day, row in accepted.iterrows():
        if day in retained.index:
            old, new = bar_values(retained.loc[day]), bar_values(row)
            if old != new:
                log_event(symbol, day.date().isoformat(), "corrected", old=old, new=new,
                          source_url=source_url, fetched_at=fetched_at or utcnow(),
                          reason="source-refresh", log_path=log_path)
    merged = pd.concat([retained, accepted])
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    merged.index.name = "Date"
    # Existing invalid rows are evidence, never silently dropped on a filtered rewrite.
    for day, row in retained.iterrows():
        if violation(row) and day not in accepted.index:
            log_event(symbol, day.date().isoformat(), "quarantined", old=bar_values(row),
                      reason=violation(row), log_path=log_path)
    _write_preserving_lines(path, accepted)
    return usable_frame(merged, symbol, log_path)


def _write_preserving_lines(path, updates):
    """Preserve unmodified permanent rows byte-for-byte, including source precision."""
    path = Path(path)
    lines = path.read_text().splitlines(keepends=True) if path.exists() else ["Date," + ",".join(FIELDS) + "\n"]
    records = {}
    for line in lines[1:]:
        day = next(csv.reader([line]))[0]
        if day in records:
            raise ValueError("Refusing to collapse duplicate permanent records")
        records[day] = line
    for stamp, row in updates.iterrows():
        day = stamp.date().isoformat()
        old = records.get(day)
        if old is not None:
            values = next(csv.reader([old]))
            # An older CSV can lack a trailing volume field; preserve the existing comparison.
            if bar_values(dict(zip(FIELDS, map(lambda v: float(v) if v else None, values[1:]), strict=False))) == bar_values(row):
                continue
        buffer = io.StringIO(newline="")
        csv.writer(buffer, lineterminator="\n").writerow([day] + [bar_values(row)[f] for f in FIELDS])
        records[day] = buffer.getvalue()
    _atomic(path, lines[0] + "".join(records[d] for d in sorted(records)))


SCALE_FACTORS = tuple(f for n in (2, 3, 4, 5, 8, 10) for f in (n, 1 / n))


def scale_run(previous, currents, following):
    """One to three consecutive bars at one common split-like scale."""
    if not 1 <= len(currents) <= 3:
        return False
    try:
        a, *xs, z = map(float, (previous, *currents, following))
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(v) and v > 0 for v in (a, *xs, z)):
        return False
    if max(a, z) / min(a, z) > 1.08 + 1e-12:
        return False
    return any(all(abs(x / a / factor - 1) <= .08 + 1e-12 and
                   abs(x / z / factor - 1) <= .08 + 1e-12 for x in xs)
               for factor in SCALE_FACTORS)


def isolated_scale(previous, current, following):
    """Preserve the single-bar predicate as a special case."""
    return scale_run(previous, [current], following)


def scale_run_bounds(closes):
    """Inclusive positional bounds, preferring a multi-bar run over its inverse edge.

    A return to A immediately before a real split can look like a singleton
    in the opposite direction (e.g. 611, 63, 63, 635, 65).
    The return is a witness of the longer run, not an independent candidate.
    Other competing runs are retained for the ambiguity guard.
    """
    runs = []
    for start in range(1, len(closes) - 1):
        try:
            a, x = float(closes[start-1]), float(closes[start])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(a) and math.isfinite(x) and a > 0 and x > 0):
            continue
        if not any(abs(x / a / factor - 1) <= .08 + 1e-12 for factor in SCALE_FACTORS):
            continue
        for end in range(start, min(start + 3, len(closes) - 1)):
            if scale_run(a, closes[start:end+1], closes[end+1]):
                runs.append((start, end))
    inverse_edges = {edge for start, end in runs if start < end
                     for edge in (start-1, end+1)}
    return [(start, end) for start, end in runs
            if start != end or start not in inverse_edges]


TRANSIENT_SCALE_SESSIONS = 10
TRANSIENT_SCALE_HOLD = kline_journal.TRANSIENT_SCALE_HOLD
TRANSIENT_SCALE_RELEASE = kline_journal.TRANSIENT_SCALE_RELEASE


def transient_scale_run(previous, currents, following):
    """True range violation, not merely a close resembling an integer multiple."""
    if not 1 <= len(currents) <= TRANSIENT_SCALE_SESSIONS:
        return False
    try:
        a, *middle, b = map(float, (previous, *currents, following))
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(v) and v > 0 for v in (a, *middle, b)):
        return False
    if max(a, b) / min(a, b) > 1.08:
        return False
    return all(x >= 3 * a for x in middle) or all(x * 3 <= a for x in middle)


def transient_scale_bounds(closes):
    """Max ten recorded rows on an excursion; caller must also check exchange session distance."""
    for start in range(1, len(closes) - 1):
        try:
            before, value = float(closes[start - 1]), float(closes[start])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(before) and math.isfinite(value) and min(before, value) > 0
                and max(before, value) >= 3 * min(before, value)):
            continue
        for end in range(start, min(start + TRANSIENT_SCALE_SESSIONS, len(closes) - 1)):
            if transient_scale_run(before, closes[start:end + 1], closes[end + 1]):
                yield start, end
                break


def validate_scale_run_groups(dates, entries, *, max_rows=3):
    """Require complete contiguous runs and unchanged independent boundaries.

    Legacy archive entries without run metadata are singletons. New runs
    must name both endpoints, including when their rows span two years.
    """
    positions = {day: i for i, day in enumerate(dates)}
    grouped = {}
    seen = set()
    for item in entries:
        day = item["date"]
        if day in seen or ("runStart" in item) != ("runEnd" in item):
            raise ValueError("Duplicate scale date or incomplete run metadata")
        seen.add(day)
        key = (item.get("runStart", day), item.get("runEnd", day))
        grouped.setdefault(key, []).append(item)
    runs = []
    for (first, last), group in grouped.items():
        start, end = positions.get(first, -1), positions.get(last, -1)
        if not (0 < start <= end < len(dates)-1 and end-start < max_rows):
            raise ValueError("Invalid scale correction run bounds")
        group = sorted(group, key=lambda item: item["date"])
        if [item["date"] for item in group] != list(dates[start:end+1]):
            raise ValueError("Incomplete or noncontiguous scale correction run")
        runs.append((start, end, group))
    runs.sort(key=lambda run: (run[0], run[1]))
    # Compare consecutive correction runs; the last run has no successor.
    if any(right[0] <= left[1] + 1 for left, right in zip(runs, runs[1:], strict=False)):
        raise ValueError("Adjacent or overlapping scale correction runs")
    return runs


def scale_run_original_reason(previous, currents, following, *, transient=False):
    if any(violation(row) for row in (previous, *currents, following)):
        return "invalid-original-or-neighbor"
    predicate = transient_scale_run if transient else scale_run
    if not predicate(previous["Close"], [row["Close"] for row in currents], following["Close"]):
        return "not-isolated-scale"
    return None


def scale_source_reason(previous, following, new):
    if violation(new):
        return "invalid-source-bar"
    if any(abs(float(new["Close"]) / float(row["Close"]) - 1) > .25 + 1e-12
           for row in (previous, following)):
        return "neighbor-close-mismatch-25pct"
    return None


def scale_replacement_reason(previous, current, following, new):
    return (scale_run_original_reason(previous, [current], following)
            or scale_source_reason(previous, following, new))


def correct_bar(path, symbol, day, values, source_url, fetched_at, log_path=None,
                reason="verified-official-correction"):
    if violation(values):
        raise ValueError("Refusing an invalid replacement")
    frame = pd.read_csv(path, index_col=0, parse_dates=True, **ROUND_TRIP)
    target = pd.Timestamp(day)
    if target not in frame.index:
        raise ValueError("Correction must target an existing date")
    old = bar_values(frame.loc[target])
    new = bar_values(values)
    if old != new:
        log_event(symbol, day, "corrected", old=old, new=new, source_url=source_url,
                  fetched_at=fetched_at, reason=reason, log_path=log_path)
        for field in FIELDS:
            frame.loc[target, field] = values[field]
        _write_preserving_lines(path, frame.loc[[target]])


def fill_missing_bar(path, symbol, day, values, source_url, fetched_at, log_path=None):
    """Insert a verified missing date without changing any existing CSV record."""
    if violation(values):
        raise ValueError("Refusing an invalid insertion")
    path = Path(path)
    target = pd.Timestamp(day).normalize()
    if path.exists():
        frame = pd.read_csv(path, index_col=0, parse_dates=True, **ROUND_TRIP)
        if target in frame.index:
            raise ValueError("Insertion must target a missing date")
    update = pd.DataFrame([bar_values(values)], index=[target], columns=FIELDS)
    update.index.name = "Date"
    _write_preserving_lines(path, update)
    log_event(symbol, target.date().isoformat(), "corrected", old=None,
              new=bar_values(values), source_url=source_url, fetched_at=fetched_at,
              reason="missing-bar-filled-alpaca", log_path=log_path)
