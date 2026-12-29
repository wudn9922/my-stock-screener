#!/usr/bin/env python3
"""Immutable public signal cohorts and split-consistent forward returns, offline."""
import argparse
from collections import defaultdict
from itertools import chain
from dataclasses import dataclass
from functools import cache as memoize
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import statistics
from zoneinfo import ZoneInfo
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from scripts.output_guard import require, finite, unique_keys
from scripts.market_sessions import exchange_sessions as calendar_sessions, verified_closures, read_policy
from scripts.kline_archive import symbol_rows, indexed_witness_rows, market_of, instrument_url_path, LOG
from scripts import tw_archive_split_basis as tw_split_basis
from scripts import archive_block_age, us_revision_evidence
import kline_integrity as ki
from scripts.build_screener_history import write
from scripts.signal_outcome_coverage import MAX_VERIFICATION_SHARE

MARKETS = {"TW": "^TWII", "US": "^GSPC"}
# Versioned configuration is also imported by the Atlas preset. Never change a published cohort.
AMBUSH_V2 = json.loads((ROOT / "config/ambush-v2.json").read_text())
DAILY_SCANS = ("daily-scan-v1", "daily-scan-v2")
# The 美股熱門 list (scripts/build_us_hot.py); US only and independent of the other cohorts.
US_HOT = "us-hot-v1"
TYPES = ("ambush-v1", "ambush-v2", *DAILY_SCANS, US_HOT)
RETIRED_TYPES = frozenset({"ambush-v1"})
MARKET_TZ = {"TW": "Asia/Taipei", "US": "America/New_York"}
HORIZONS = (1, 5, 20)
MIN_SAMPLE = 20
# Missing, quarantined or unknown-volume bars indicate an archive gap. Explicitly zero-volume
# stock bars are present but unusable; keep the two coverage gates distinct.
MAX_UNAVAILABLE_SHARE = .05
ZERO_VOLUME_WARN_SHARE = .05
MAX_ZERO_VOLUME_SHARE = .15
ZERO_VOLUME = object()
NAME = re.compile(r"(TW|US)-(\d{4}-\d{2}-\d{2})-(ambush-v[12]|daily-scan-v[12]|us-hot-v1)\.json")
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.^=-]{0,31}")
LABEL = "signal outcomes"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def day(value):
    require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value, LABEL, "invalid day")
    return date.fromisoformat(value)


def exchange_sessions(market, start, end):
    # The shared helper deliberately pads its requested interval for other callers.
    # Signal horizons and test fixtures require the exact inclusive interval.
    return {stamp for stamp in calendar_sessions(market, start, end) if start <= stamp <= end}


def valid_symbol(symbol, market):
    return isinstance(symbol, str) and SYMBOL.fullmatch(symbol) and market_of(symbol) == market.lower()


def positive(value):
    return finite(value) and value > 0


def snapshot_cohorts(snapshot, market, stamp, *, ambush_type="ambush-v1"):
    """Atlas preset uses full-market metrics. Daily scan uses actual observed public group."""
    require(snapshot["version"] == 1 and snapshot["market"] == market and snapshot["dataDate"] == stamp,
            LABEL, "snapshot identity mismatch")
    source = snapshot["universe"]["markets"][market]
    require(source["asOf"] == stamp, LABEL, "snapshot universe date mismatch")
    if source.get("scope") != "full":
        return {}  # liquid fallback is not full market
    fields = snapshot["universe"]["fields"]
    required = {"symbol", "close", "asOf", "ma20", "ma20Slope5"}
    require(ambush_type in ("ambush-v1", "ambush-v2"), LABEL, "unknown ambush version")
    if ambush_type == "ambush-v2":
        field, floor = (("volumeAvg20", AMBUSH_V2["twMinAverageShares"]) if market == "TW"
                        else ("turnover20", AMBUSH_V2["usMinAverageTurnoverUsd"]))
    else:
        field, floor = ("volumeAvg20", 1_000_000) if market == "TW" else (None, None)
    if field is not None:
        required.add(field)
    require(required <= set(fields), LABEL, "snapshot missing preset columns")
    # Packed snapshots can predate trailing fields, which remain absent.
    rows = [dict(zip(fields, row, strict=False)) for row in source["rows"]]
    require(bool(rows), LABEL, "empty full universe")
    counts = source.get("counts")
    if counts is not None:
        require(counts["rows"] == len(rows) and counts["listed"] >= len(rows)
                and len(rows) >= .5 * counts["listed"], LABEL, "full universe count mismatch or insufficient coverage")
    unique_keys((row.get("symbol") for row in rows), LABEL)
    current = {row["symbol"]: row for row in rows if row.get("asOf") == stamp
               and positive(row.get("close")) and valid_symbol(row["symbol"], market)}
    usable = [row for row in current.values() if finite(row.get("ma20")) and finite(row.get("ma20Slope5"))
              and (field is None or finite(row.get(field)))]
    # Newly listed and suspended stocks can lack a full 20-session window.
    require(len(usable) >= .5 * len(rows), LABEL, "preset input coverage below 50%")
    ambush = [(row["symbol"], row["close"]) for row in usable
              if -2 - 1e-9 <= row["ma20"] <= 1 + 1e-9 and row["ma20Slope5"] > 0
              and (field is None or row[field] >= floor)]
    result = {ambush_type: sorted(ambush)}
    scan = daily_scan_rows(snapshot["report"], market, stamp)
    if scan:
        result[daily_scan_type(snapshot["report"], market, stamp)] = scan
    return result


def daily_scan_group(report, market):
    groups = [g for g in report["groups"]
              if g.get("key") == market.lower() + "_all" and g.get("market") == market and g.get("kind") == "scan"]
    require(len(groups) <= 1, LABEL, "duplicate public scan group")
    return groups[0] if groups else None


def daily_scan_type(report, market, stamp):
    group = daily_scan_group(report, market)
    if group is None:
        return None
    rule = group.get("scanRule")
    if rule is None:
        return "daily-scan-v1"
    require(market == "US" and rule == "daily-scan-v2", LABEL, "unknown daily scan rule")
    return rule if day(group.get("scanRuleAsOf")).isoformat() == stamp else None


def daily_scan_rows(report, market, stamp, *, require_latest=False):
    """Extract observed public rows, never infer a zero-signal session."""
    if daily_scan_type(report, market, stamp) is None:
        return []
    group = daily_scan_group(report, market)
    items = group["items"]
    require(isinstance(items, list) and group.get("count") == len(items), LABEL, "scan count mismatch")
    # A newer report may contain a few old quotes for halted or stale names.
    # Its stale tail alone cannot establish the full older daily-scan cohort.
    if require_latest and any(isinstance(item.get("asOf"), str) and item["asOf"] > stamp for item in items):
        return []
    matching = [item for item in items if item.get("asOf") == stamp]
    unique_keys((item.get("symbol") for item in matching), LABEL)
    require(all(valid_symbol(item.get("symbol"), market) and positive(item.get("close"))
                for item in matching), LABEL, "invalid scan entry")
    return sorted((item["symbol"], item["close"]) for item in matching)


def rollout_dates(marker):
    starts = load(marker)
    require(isinstance(starts, dict) and set(starts) == set(MARKETS), LABEL, "invalid v2 rollout marker")
    for start in starts.values():
        day(start)
    return starts


def next_rollout_dates(ledger, now):
    starts = {market: now.astimezone(ZoneInfo(zone)).date() for market, zone in MARKET_TZ.items()}
    for path in ledger.glob("*-ambush-v1.json"):
        matched = NAME.fullmatch(path.name)
        require(matched is not None, LABEL, f"unexpected signal shard {path.name}")
        market, stamp, _ = matched.groups()
        # The old publisher may already have captured the current exchange-local day.
        # Keep that date (and its immutable v1 payload) out of the new cohort.
        starts[market] = max(starts[market], day(stamp) + timedelta(days=1))
    return {market: start.isoformat() for market, start in starts.items()}


def check_ambush_boundary(market, stamp, kind, starts):
    if kind == "ambush-v2":
        require(market in starts and stamp >= starts[market], LABEL, "v2 shard outside its rollout boundary")
    if kind == "ambush-v1" and market in starts:
        require(stamp < starts[market], LABEL, "v1 shard overlaps the v2 rollout boundary")


def us_hot_cohort(report, ledger):
    """The published hot list as an immutable cohort; returns None when there is nothing new."""
    source = report / "us-hot.json"
    if not source.is_file():
        return None
    document = load(source)
    require(document["version"] == 1 and document["market"] == "US", LABEL, "us-hot identity mismatch")
    stamp = document["asOf"]
    day(stamp)
    path = ledger / f"US-{stamp}-{US_HOT}.json"
    if path.exists() or stamp not in exchange_sessions("us", stamp, stamp) or stamp in verified_closures("us"):
        return None
    rows = sorted((row["symbol"], row["close"]) for row in document["rows"])
    unique_keys((symbol for symbol, _ in rows), LABEL)
    require(bool(rows) and all(valid_symbol(symbol, "US") and positive(close) for symbol, close in rows),
            LABEL, "invalid us-hot entry")
    return path, {"version": 1, "market": "US", "signalType": US_HOT, "triggerDate": stamp, "rows": rows,
                  "source": {"kind": "us-hot", "rules": document["rules"],
                             "generatedAt": document.get("generatedAt")}}


def capture(root, *, now=None):
    # A first deployment must not reinterpret the retained history as v2. Use the exchange's
    # actual date, not the newest snapshot (which may be stale after a holiday or outage).
    # Persist this boundary even if snapshots on the first run lag or the market is closed.
    now = now or datetime.now(timezone.utc)
    report = root / "docs/report"
    history = report / "screener-history"
    ledger = report / "signal-ledger"
    index = load(history / "index.json")
    require(index["version"] == 1, LABEL, "history index version")
    marker = report / "signal-ledger-meta/ambush-v2.json"
    new_marker = not marker.exists()
    if new_marker:
        require(not any(ledger.glob("*-ambush-v2.json")), LABEL, "v2 ledger missing rollout marker")
        starts = next_rollout_dates(ledger, now)
    else:
        starts = rollout_dates(marker)
        for path in ledger.glob("*-ambush-v?.json"):
            matched = NAME.fullmatch(path.name)
            require(matched is not None, LABEL, f"unexpected signal shard {path.name}")
            market, stamp, kind = matched.groups()
            day(stamp)
            check_ambush_boundary(market, stamp, kind, starts)
    latest = report / "latest.json"
    public_report = load(latest) if latest.is_file() else None
    staged = []
    for market in MARKETS:
        rollout = starts[market]
        for stamp in sorted(unique_keys(index["markets"][market], LABEL)):
            day(stamp)
            if stamp not in exchange_sessions(market.lower(), stamp, stamp):
                continue
            if stamp in verified_closures(market.lower()):
                continue
            ambush_type = "ambush-v2" if stamp >= rollout else "ambush-v1"
            paths = {kind: ledger / f"{market}-{stamp}-{kind}.json" for kind in (ambush_type, *DAILY_SCANS)}
            scan_exists = any(paths[kind].exists() for kind in DAILY_SCANS)
            if paths[ambush_type].exists() and scan_exists:
                continue
            cohorts = snapshot_cohorts(load(history / f"{market}-{stamp}.json"), market, stamp, ambush_type=ambush_type)
            for kind, rows in cohorts.items():
                if not paths[kind].exists() and not (kind in DAILY_SCANS and scan_exists):
                    staged.append((paths[kind], {"version": 1, "market": market, "signalType": kind,
                                                "triggerDate": stamp, "rows": rows}))
            if public_report and not any(kind in cohorts for kind in DAILY_SCANS) and not scan_exists:
                # A universe snapshot can be taken before the daily scan is published.
                # Keep that snapshot frozen; only the absent scan shard can be added.
                require(public_report.get("version") == 1, LABEL, "unsupported public report version")
                report_date = public_report.get("reportDate")
                day(report_date)
                scan_kind = daily_scan_type(public_report, market, stamp)
                rows = daily_scan_rows(public_report, market, stamp, require_latest=True)
                if scan_kind is not None and rows and report_date >= stamp:
                    staged.append((paths[scan_kind], {"version": 1, "market": market, "signalType": scan_kind,
                                               "triggerDate": stamp, "rows": rows,
                                               "source": {"kind": "public-report", "reportDate": report_date,
                                                          "generatedAt": public_report.get("generatedAt")}}))
    try:
        hot = us_hot_cohort(report, ledger)
        if hot:
            staged.append(hot)
    except Exception as error:  # a bad hot list must not cost the other cohorts their day
        print(f"::warning::{LABEL}: {US_HOT} not captured: {error}")
    if new_marker:
        require(not marker.exists(), LABEL, "v2 rollout marker already exists")
        write(marker, starts)
    for path, value in staged:
        require(not path.exists(), LABEL, f"signal shard already exists: {path.name}")
        write(path, value)
    return len(staged)


def read_ledger(folder, prior):
    paths = sorted(folder.glob("*.json"))
    names = {p.name for p in paths}
    require(set(prior.get("ledgerFiles", [])) <= names, LABEL, "previous signal shard missing")
    require(bool(paths), LABEL, "no signal records")
    cohorts = defaultdict(list)
    marker = folder.parent / "signal-ledger-meta/ambush-v2.json"
    starts = rollout_dates(marker) if marker.is_file() else {}
    daily_dates = set()
    for path in paths:
        match = NAME.fullmatch(path.name)
        require(match is not None, LABEL, f"unexpected signal shard {path.name}")
        market, stamp, kind = match.groups()
        day(stamp)
        check_ambush_boundary(market, stamp, kind, starts)
        require(kind != US_HOT or market == "US", LABEL, "the hot list is US-only")
        if kind in DAILY_SCANS:
            require(kind != "daily-scan-v2" or market == "US", LABEL, "v2 daily scan is US-only")
            require((market, stamp) not in daily_dates, LABEL, "overlapping daily scan versions")
            daily_dates.add((market, stamp))
        doc = load(path)
        require(doc["version"] == 1 and (doc["market"], doc["triggerDate"], doc["signalType"]) ==
                (market, stamp, kind), LABEL, "signal shard identity mismatch")
        rows = doc["rows"]
        require(isinstance(rows, list), LABEL, "invalid signal rows")
        unique_keys((row[0] for row in rows), LABEL)
        for symbol, entry in rows:
            require(valid_symbol(symbol, market) and positive(entry), LABEL, "invalid signal price/symbol")
        cohorts[market, kind].append((stamp, rows))
    return cohorts, sorted(names)


@dataclass(frozen=True)
class PendingVerification:
    symbol: str
    reasons: frozenset


# Only machine-readable, positive evidence of a rejected price/no bar.
# Arbitrary quarantine labels, transport exceptions and unknown volume are not exemptions.
JOURNAL_REASONS = frozenset({"nonpositive-or-nonfinite-price", "alpaca:no-bar"})


def rejected_dates(journal, start, end):
    evidence = {}
    for row in chain(journal["quarantined"], journal["events"]):
        key = row["symbol"], row["date"]
        if not start <= key[1] <= end:
            continue
        parts = set((row.get("reason") or "").split("; "))
        codes = JOURNAL_REASONS.intersection(parts) if "alpaca:retained-valid-bar" not in parts else frozenset()
        if row.get("status", "quarantined") in {"rejected", "quarantined"} and codes:
            evidence[key] = codes
        else:
            evidence[key] = frozenset()  # A correction or later unrelated rejection cancels this proof.
    return evidence


def current_adjustment_blocks(path):
    if not path.is_file():
        return {}  # No cache snapshot: no exemption.
    state = load(path)
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("symbols"), dict):
        return {}
    return {s: e for s, e in state["symbols"].items()
            if isinstance(e, dict) and e.get("archiveAdjustmentBlocked") is True}


def unverifiable_tails(blocks, market, now, closed):
    """Report only overdue failed comparisons; never clear a hold or stop its retries."""
    failed = {
        symbol: entry for symbol, entry in blocks.items()
        if valid_symbol(symbol, market)
        and entry.get("archiveAdjustmentBlockReason") in ("us-source-revision", "inconsistent-history", "incomplete-history")
        and type(entry.get("fails")) is int and entry["fails"] >= 2
        and not entry.get(us_revision_evidence.MARK) and not entry.get(us_revision_evidence.STATE_KEY)
    }
    overdue, _ = archive_block_age.overdue_entries(failed, market, now, closed)
    return {symbol for _, symbol, _ in overdue}


def pending_summary(results):
    symbols, reasons, count = set(), defaultdict(set), 0
    for _, result in results:
        if isinstance(result, PendingVerification):
            count += 1
            symbols.add(result.symbol)
            for reason in result.reasons:
                reasons[reason].add(result.symbol)
    return {"count": count, "symbols": sorted(symbols)[:30],
            "reasons": {key: len(items) for key, items in sorted(reasons.items())}}


def archive_reader(archive, start, end, *, factors_journal=None, adjustment_blocks=(), policy=None):
    """One coherent archive revision for all dates, including the trigger close."""
    journal = archive / LOG
    require(journal.is_file(), LABEL, "archive quarantine journal missing")
    blocked = defaultdict(set)
    archive_log = ki.read_log(journal)
    first, last = start.isoformat(), end.isoformat()
    evidence = rejected_dates(archive_log, first, last)
    if factors_journal is not None:
        # Neither branch may resurrect a closed or contradictory same-day proof.
        for key, reasons in rejected_dates(ki.read_log(factors_journal), first, last).items():
            evidence[key] = evidence[key] & reasons if key in evidence else reasons
    raw_ends, unknown_volume = {}, {}
    for row in archive_log["quarantined"]:
        blocked[row["symbol"]].add(row["date"])
    years = {str(y) for y in range(start.year, end.year + 1)}
    factors = ki.tw_price_factors(factors_journal) if factors_journal is not None else {}
    closed_tw = set(verified_closures("tw")) | set((policy or {}).get("tw", {}))
    cache = {}

    def bars(symbol):
        if symbol not in cache:
            archived = symbol_rows(archive, symbol, years=years)
            # Coverage and missing-volume classification use only the originally requested years.
            raw_ends[symbol] = archived[-1][0] if archived else None
            unknown_volume[symbol] = {row[0] for row in archived if row[5] == ""}
            raw = [row for row in archived if row[0] not in blocked[symbol]]
            proofs = factors.get(symbol)
            rows = raw
            if proofs:
                raw = [row for row in raw if row[0] not in closed_tw]
                first_day = next((row[0] for row in raw if first <= row[0] <= last), None)
                relevant = [f for f in proofs if first_day is not None and first_day <= f["throughDate"]]
                extra = {f[key][:4] for f in relevant for key in ("preDate", "effectiveDate")} - years
                witnesses = (row for row in indexed_witness_rows(archive, symbol, extra)
                             if row[0] not in blocked[symbol] and row[0] not in closed_tw) if extra else ()
                rows = tw_split_basis.apply_rows(raw, relevant, witness_rows=witnesses)
            # The archive preserves source-null volume as a blank, not a 0. An OHLC
            # bar alone is insufficient to establish trading in a stock. The market
            # benchmarks only supply a reference price, so their volume is immaterial.
            is_benchmark = symbol in MARKETS.values()
            cache[symbol] = {
                row[0]: ZERO_VOLUME if tw_split_basis.number(row[5]) == 0 and not is_benchmark
                else tuple(float(v) for v in row[1:5])
                for row in rows if is_benchmark or row[5] != ""
            }
        return cache[symbol]

    @memoize
    def tail_blocked(symbol):
        if symbol in adjustment_blocks:
            return True
        # Current archive indexes normally have no hold field. Never infer one from staleness.
        path = archive / "index" / (instrument_url_path(symbol) + ".json")
        index = load(path) if path.is_file() else {}
        return (index.get("version") == 1 and index.get("symbol") == symbol
                and index.get("lastDate") == raw_ends[symbol] and index.get("archiveAdjustmentBlocked") is True)

    def classify(symbol, missing):
        reasons = set()
        for stamp in missing:
            if stamp in unknown_volume[symbol]:
                return None
            if raw_ends[symbol] and stamp > raw_ends[symbol] and tail_blocked(symbol):
                reasons.add("archiveAdjustmentBlocked")
            elif evidence.get((symbol, stamp)):
                reasons.update(evidence[(symbol, stamp)])
            else:
                return None  # Never mask a second, unexplained gap in the same signal.
        return PendingVerification(symbol, frozenset(reasons))

    bars.classify = classify
    return bars


def evaluate(stamp, symbol, dates, through, bars, benchmark):
    """Mature at the exact session; distinguish missing from observed zero-volume-only bars."""
    future = dates[dates.index(stamp) + 1:][:20]
    due = [d for d in future if d <= through]
    if not due:
        return {}
    stock, index = bars(symbol), bars(benchmark)
    needed = [stamp, *due]
    require(all(d in index for d in needed), LABEL, f"{benchmark} missing bars for {stamp}")
    missing = [d for d in needed if d not in stock]
    if missing:
        return bars.classify(symbol, missing) if hasattr(bars, "classify") else None
    if any(stock[d] is ZERO_VOLUME for d in needed):
        return ZERO_VOLUME  # no outcome without trades at every needed session
    base, ref = stock[stamp][3], index[stamp][3]
    result = {}
    for n in HORIZONS:
        if len(due) >= n:
            target = due[n - 1]
            result[n] = ((stock[target][3] / base - 1) * 100, (index[target][3] / ref - 1) * 100)
    if 20 in result:
        # Include entry price in extrema, so favourable >=0 and adverse <=0.
        result["mfe"] = max(0., max(stock[d][1] / base - 1 for d in due[:20]) * 100)
        result["mae"] = min(0., min(stock[d][2] / base - 1 for d in due[:20]) * 100)
    return result


def check_availability(market, kind, results):
    """Keep retired history visible without pooling its defects into an active cohort."""
    total = len(results)
    pending = sum(isinstance(r, PendingVerification) for _, r in results)
    require(pending <= MAX_VERIFICATION_SHARE * total, LABEL,
            f"{market} {kind} {pending}/{total} pending verification over {MAX_VERIFICATION_SHARE:.0%}")
    evaluated = total - pending
    archive_missing = sum(r is None for _, r in results)
    zero_volume_only = sum(r is ZERO_VOLUME for _, r in results)
    if not (archive_missing or zero_volume_only):
        return
    detail = (f"{market} {kind} {archive_missing + zero_volume_only}/{evaluated} signals unavailable: "
              f"{archive_missing} missing or quarantined (includes unknown volume), "
              f"{zero_volume_only} zero-volume only")
    archive_evaluated = evaluated - zero_volume_only
    archive_over = archive_missing > MAX_UNAVAILABLE_SHARE * archive_evaluated
    zero_over = zero_volume_only > MAX_ZERO_VOLUME_SHARE * evaluated
    zero_warn = zero_volume_only > ZERO_VOLUME_WARN_SHARE * evaluated
    archive_message = f"{archive_missing}/{archive_evaluated} archive gaps over {MAX_UNAVAILABLE_SHARE:.0%}"
    zero_message = f"zero-volume-only signals over {MAX_ZERO_VOLUME_SHARE:.0%}"
    if kind in RETIRED_TYPES:
        reasons = [message for over, message in ((archive_over, archive_message), (zero_over, zero_message)) if over]
        if zero_warn and not zero_over:
            reasons.append(f"zero-volume-only signals over {ZERO_VOLUME_WARN_SHARE:.0%}")
        if reasons:
            print(f"::warning::{LABEL}: {detail} (retired cohort; diagnostic only: {', '.join(reasons)})")
        else:
            print(f"{detail} (retired cohort; diagnostic only)")
        return
    if total < MIN_SAMPLE:
        # A handful of signals cannot establish a source problem; one stale listing in a
        # small new cohort must not freeze every market's report.
        reasons = [message for over, message in ((archive_over, archive_message), (zero_over, zero_message)) if over]
        if reasons:
            print(f"::warning::{LABEL}: {detail} (below the {MIN_SAMPLE}-signal gate sample; "
                  f"reported only: {', '.join(reasons)})")
        else:
            print(detail)
        return
    print(detail)
    require(not archive_over, LABEL, f"{detail} ({archive_message})")
    require(not zero_over, LABEL, f"{detail} ({zero_message})")
    if zero_warn:
        print(f"::warning::{LABEL}: {detail} (zero-volume-only signals over "
              f"{ZERO_VOLUME_WARN_SHARE:.0%}, within the {MAX_ZERO_VOLUME_SHARE:.0%} limit; left out of outcomes)")


def summarize(records):
    total = len(records)
    horizons = {}
    for n in HORIZONS:
        pairs = [r[n] for r in records if n in r]
        values = [p[0] for p in pairs]
        benchmarks = [p[1] for p in pairs]
        count = len(values)
        horizons[str(n)] = {"mature": count, "pending": total - count,
                            "mean": statistics.mean(values) if count else None,
                            "median": statistics.median(values) if count else None,
                            "winRate": 100 * sum(v > 0 for v in values) / count if count >= MIN_SAMPLE else None,
                            "benchmarkMean": statistics.mean(benchmarks) if count else None,
                            "insufficient": count < MIN_SAMPLE}
    complete = [r for r in records if 20 in r]
    return {"samples": total, "horizons": horizons,
            "mfe": statistics.mean(r["mfe"] for r in complete) if complete else None,
            "mae": statistics.mean(r["mae"] for r in complete) if complete else None}


def window_summary(results, cutoff, *, unverifiable=()):
    """Use the same inclusive signal-date cutoff for scored and excluded signals."""
    rows = [(stamp, r) for stamp, r in results if stamp >= cutoff]
    # Partition only after check_availability; all verification exclusions still
    # count toward the same coverage guard, and mixed causes remain pending.
    pending, failed = [], []
    for stamp, result in rows:
        if isinstance(result, PendingVerification):
            excluded = result.reasons == {"archiveAdjustmentBlocked"} and result.symbol in unverifiable
            (failed if excluded else pending).append((stamp, result))
    return {**summarize([r for _, r in rows if isinstance(r, dict)]),
            "unavailable": sum(r is None or r is ZERO_VOLUME for _, r in rows),
            "pendingVerification": pending_summary(pending), "unverifiable": pending_summary(failed)}


def window_coverage(batches, cutoff):
    """Count captured ledger sessions, including confirmed empty lists, not calendar days or individual signals."""
    days = [stamp for stamp, _ in batches if stamp >= cutoff]
    return {"firstDate": min(days, default=None), "lastDate": max(days, default=None), "sessions": len(days)}


def months_before(value, months):
    # Calendar-month rolling cohort, not a fixed number of trading days.
    from calendar import monthrange
    number = value.year * 12 + value.month - 1 - months
    year, month = divmod(number, 12)
    return date(year, month + 1, min(value.day, monthrange(year, month + 1)[1]))


def missing_daily_scan_dates(dates, start, end, batches):
    observed = {stamp for stamp, _ in batches}
    return [d for d in dates if start <= d <= end and d not in observed]


def build(root, archive):
    report = root / "docs/report"
    path = report / "signal-outcomes.json"
    previous = load(path) if path.exists() else {}
    cohorts, names = read_ledger(report / "signal-ledger", previous)
    latest = max(day(stamp) for rows in cohorts.values() for stamp, _ in rows)
    start = min(day(stamp) for rows in cohorts.values() for stamp, _ in rows)
    # Limit archive reads to the rolling six-month report plus future horizon.
    earliest = max(start, months_before(latest, 6) - timedelta(days=14))
    end = datetime.now(timezone.utc).date() + timedelta(days=40)
    policy = read_policy(report / "market-closures.json")
    blocks = current_adjustment_blocks(root / ".cache/universe-full/state.json")
    bars = archive_reader(archive, earliest, end, factors_journal=root / LOG, policy=policy,
                          adjustment_blocks=blocks)
    markets = {}
    for market, benchmark in MARKETS.items():
        stamps = [stamp for (m, _), rows in cohorts.items() if m == market for stamp, _ in rows]
        if not stamps:
            continue
        closed = set(verified_closures(market.lower())) | set(policy.get(market.lower(), {}))
        dates = sorted(exchange_sessions(market.lower(), earliest.isoformat(), end.isoformat()) - closed)
        index = bars(benchmark)
        available = [d for d in dates if d in index]
        require(bool(available), LABEL, f"{market} benchmark missing")
        through = available[-1]
        old_through = previous.get("markets", {}).get(market, {}).get("observedThrough")
        require(not old_through or through >= old_through, LABEL, f"{market} archive date regressed")
        # Archive publishing follows the full-market build. One session of lag
        # is normal; larger lag means the report cannot safely claim freshness.
        latest_signal = max(stamps)
        require(latest_signal in dates and sum(through < d <= latest_signal for d in dates) <= 1,
                LABEL, f"{market} archive behind observed signals")
        anchor = max(latest_signal, through)
        require(anchor in dates, LABEL, "non-session report anchor")
        cutoffs = {str(m): months_before(day(anchor), m).isoformat() for m in (1, 3, 6)}
        unverifiable = unverifiable_tails(blocks, market, datetime.now(timezone.utc), closed)
        types = {}
        for kind in TYPES:
            batches = cohorts.get((market, kind), [])
            if not batches:
                continue
            results = []
            for stamp, rows in batches:
                if stamp < cutoffs["6"]:
                    continue
                require(stamp in dates, LABEL, "signal date is not a market session")
                for symbol, _observed_close in rows:
                    results.append((stamp, evaluate(stamp, symbol, dates, through, bars, benchmark)))
            try:
                check_availability(market, kind, results)
            except Exception as error:
                if kind != US_HOT:
                    raise
                # Omit only this cohort's figures; the ledger stays and is scored again next run.
                print(f"::warning::{LABEL}: {kind} outcomes withheld: {error}")
                continue
            windows = {m: {**window_summary(results, cutoff, unverifiable=unverifiable),
                           "coverage": window_coverage(batches, cutoff)} for m, cutoff in cutoffs.items()}
            types[kind] = {"startDate": batches[0][0], "lastSignalDate": batches[-1][0],
                           "capturedSessions": len(batches), "pendingVerification": windows["6"]["pendingVerification"],
                           "unverifiable": windows["6"]["unverifiable"], "windows": windows}
        markets[market] = {"observedThrough": through, "asOf": anchor, "benchmark": benchmark, "signals": types}
        markets[market]["missingDailyScanDates"] = missing_daily_scan_dates(
            dates, max(min(stamps), cutoffs["6"]), anchor,
            [entry for kind in DAILY_SCANS for entry in cohorts.get((market, kind), [])])
    require(bool(markets) and set(previous.get("markets", {})) <= set(markets), LABEL, "market coverage lost")
    document = {"version": 1, "generatedAt": datetime.now(timezone.utc).isoformat(), "minSample": MIN_SAMPLE,
                "ledgerFiles": names, "markets": markets}
    # Serialize before replacing anything, reject nonfinite aggregates.
    json.dumps(document, allow_nan=False)
    write(path, document)
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--archive-dir", type=Path, default=ROOT / ".cache/kline-archive")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture-only", action="store_true")
    mode.add_argument("--outcomes-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.outcomes_only:
        print(f"Signal shards added: {capture(args.root)}")
    if not args.capture_only:
        build(args.root, args.archive_dir)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"::error::Signal outcomes not updated: {error}", file=sys.stderr)
        raise SystemExit(1) from None
