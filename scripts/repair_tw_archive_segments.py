"""Re-fetch transient Taiwan archive segments and repair only verified ordinary Taiwan sessions."""
from __future__ import annotations

import argparse
import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import kline_integrity as ki  # noqa: E402
from scripts import kline_archive as archive, market_sessions as sessions  # noqa: E402
from scripts import tw_archive_segment_limits as limits  # noqa: E402
from scripts.official_tw_quotes import OfficialClient  # noqa: E402

SYMBOL = re.compile(r"[0-9][A-Z0-9]{3,5}\.TW(?:O)?")
PRICE_DRIFT = Decimal(".005")
REQUEST_LIMIT = 96  # Up to six disjoint 10-day segments and their basis witnesses; shared dates cost once.


def traded(row):
    return bool(row[5]) and Decimal(row[5]) > 0


def flat_no_trade(row):
    return row[5] == "0" and len(set(row[1:5])) == 1


class UnverifiedCollectionTime(ValueError):
    """A dated report lacks proof it was obtained after its market cutoff."""


class Official:
    """One exact official report per market/day through the bounded existing client."""
    def __init__(self, client, limit):
        self.client = client
        self.left = limit
        self.fetched = {}

    def row(self, symbol, day):
        market = "tpex" if symbol.endswith(".TWO") else "twse"
        key = (market, day)
        if key not in self.fetched:
            if self.left <= 0:
                raise RuntimeError("official-report-budget-exhausted")
            self.left -= 1
            try:
                values, _, _ = self.client.get(market, day)
                record = self.client.records[f"{market}-{day}"]
                fetched_at = self.client.collection_times.get(f"{market}-{day}")
                if not limits.valid_fetched_at(fetched_at, day):
                    raise UnverifiedCollectionTime("Official report was obtained before close or has no recorded fetch time")
                self.fetched[key] = (values, record["url"], fetched_at)
            except (OSError, ValueError, KeyError) as exc:
                # One failed report costs one request; later candidates reuse the failure.
                self.fetched[key] = exc
        if isinstance(self.fetched[key], UnverifiedCollectionTime):
            raise self.fetched[key]
        if isinstance(self.fetched[key], Exception):
            raise ValueError("official-report-unavailable") from self.fetched[key]
        values, url, _ = self.fetched[key]
        return values.get(symbol), url

    def collection_time(self, symbol, days):
        market = "tpex" if symbol.endswith(".TWO") else "twse"
        return max(datetime.fromisoformat(self.fetched[market, day][2]) for day in days).isoformat()

    def cached_twse(self):
        # An unclassified TWSE product may use explicit bands already fetched
        # for other stocks, but must never spend a shared market/date request.
        cached = Official(self.client, 0)
        cached.fetched = self.fetched
        return cached

    def ordinary_receipt(self, symbol, days, scale, history):
        if days is None:
            return None
        market = "tpex" if symbol.endswith(".TWO") else "twse"
        receipts = []
        for day in days:
            native, url = self.row(symbol, day)
            rule = getattr(self.client, "ordinary_rules", {}).get(day, {}).get(symbol)
            if native is None or native[0] != day or rule is None:
                return None
            change, next_limits = rule
            receipts.append({"native": [str(v) for v in native], "sourceUrl": url,
                             "sha256": self.client.records[f"{market}-{day}"].get("sha256"),
                             "change": change, "nextLimits": next_limits})
        proof = {"symbol": symbol, "factor": str(scale), "rows": receipts, "sessions": list(days)}
        if market == "twse" and limits.TWSE_COMMON.fullmatch(symbol) and any(
                session["nextLimits"] is None for session in receipts[:-1]):
            proof["establishedOn"] = limits.established_dates(history)
        return proof


UNRESOLVED = frozenset({"unproven-neighbor-basis", "official-session-observation-missing",
                        "source-unavailable-or-budget-exhausted", "unresolved-transient-segment",
                        "unproven-ordinary-price-limits", "outside-compounded-price-envelope", "unverified-official-collection-time"})


def near(x, y):
    return y > 0 and abs(x / y - 1) <= PRICE_DRIFT


def factor(official, symbol, past, future):
    """Find the surrounding archive's price basis before considering replacement rows."""
    def ratios(rows):
        result, witness_day = [], None
        for row in rows:
            if not traded(row):
                continue
            day = date.fromisoformat(row[0])
            if witness_day is not None and abs(day - witness_day).days > 7:
                break  # Do not use a new share basis after a separate suspension.
            other, _ = official.row(symbol, row[0])
            if other:
                witness_day = day
                result.append(Decimal(row[4]) / Decimal(other[4]))
            if len(result) == 2:
                break
        return result

    # A flat zero-volume first return (halt) is a candidate boundary, never an official trade.
    # In that case exact old-basis left closes can still prove the old nominal unit.
    before = ratios(past)
    if not before:
        return None
    if flat_no_trade(future[0]):
        absent, _ = official.row(symbol, future[0][0])
        if absent is None and len(before) == 2 and all(near(r, Decimal(1)) for r in before):
            return Decimal(1)
    after = ratios(future)
    witnesses = before + after
    if not after or any(not near(x, witnesses[0]) for x in witnesses):
        return None
    if all(near(r, Decimal(1)) for r in witnesses):
        return Decimal(1)
    if len(before) != 2:
        return None
    if len(after) == 1:
        # Three near-exact witnesses may establish an integral unit conversion;
        # an estimated adjustment or an arbitrary name-based guess never does.
        ratio = witnesses[0]
        magnitude = max(ratio, 1 / ratio)
        multiple = int(magnitude.to_integral_value())
        if not 2 <= multiple <= 50:
            return None
        exact = Decimal(multiple) if ratio > 1 else 1 / Decimal(multiple)
        return exact if all(abs(r / exact - 1) <= Decimal(".0001") for r in witnesses) else None
    ordered = sorted(witnesses)
    return (ordered[1] + ordered[2]) / 2


def plan_symbol(symbol, rows, calendar, official, blocked, start, end):
    closes = [r[4] for r in rows]
    plans = []
    for begin, finish in ki.transient_scale_bounds(closes):
        affected = rows[begin:finish + 1]
        first, last = affected[0][0], affected[-1][0]
        before, after = rows[begin - 1], rows[finish + 1]
        # Missing CSV rows don't shorten real passage of time.
        distance = sum(first <= day < after[0] for day in calendar)
        if not (start.isoformat() <= first <= last <= end.isoformat() and after[0] in calendar
                and 1 <= distance <= ki.TRANSIENT_SCALE_SESSIONS):
            continue
        item = {"symbol": symbol, "runStart": first, "runEnd": last, "sessions": distance,
                "status": "pending", "reason": None, "rows": []}
        plans.append(item)
        if (any(blocked.get(r[0]) not in (None, ki.TRANSIENT_SCALE_HOLD) for r in [before, *affected, after])
                or ki.scale_run_original_reason(archive.values(before), [archive.values(r) for r in affected],
                                                archive.values(after), transient=True)):
            item["reason"] = "unusable-original-or-boundary"
            continue
        # Halt placeholders are not real source prints. Their separate archive
        # policy determines how to display them; never authorize an opposite repair.
        if not all(map(traded, affected)):
            item["reason"] = "nontrading-row-in-excursion"
            continue
        source = official
        days = limits.session_window(calendar, before[0], after[0])
        if symbol.endswith(".TW") and not limits.TWSE_COMMON.fullmatch(symbol):
            if not days or not all(("twse", d) in official.fetched for d in days):
                item["reason"] = "unproven-ordinary-price-limits"
                continue
            source = official.cached_twse()
        try:
            scale = factor(source, symbol, rows[max(0, begin - 8):begin][::-1], rows[finish + 1:finish + 9])
            if scale is None:
                item["reason"] = "unproven-neighbor-basis"
                continue
            receipt = source.ordinary_receipt(symbol, days, scale, rows[:begin - 1])
        except UnverifiedCollectionTime:
            item["reason"] = "unverified-official-collection-time"
            continue
        except (OSError, ValueError, RuntimeError, ArithmeticError):
            item["reason"] = "source-unavailable-or-budget-exhausted"
            continue
        try:
            breaches = set()
            days, observations = limits.checked_observations(symbol, before, after, calendar, receipt, archive.normalize, breaches=breaches)
            originals = []
            for old in affected:
                if old[0] not in observations:
                    raise ValueError("Replacement is not a verified trading session")
                new, url = observations[old[0]]
                failure = limits.check_candidate(before, after, days, observations, new, url)
                if failure:
                    breaches.add(old[0])
                originals.append({"date": old[0], "old": list(old), "new": list(new),
                                  "sourceUrl": url, "runStart": first, "runEnd": last, "segmentVersion": 2})
            if len(originals) != len(affected):
                continue
        except (ValueError, ArithmeticError):
            item["reason"] = "unproven-ordinary-price-limits"
            continue
        source_fetched_at = source.collection_time(symbol, days)
        if breaches:
            # A missing report, ex-date, no-limit or uncertain basis never reaches
            # here. Isolate only when the dated refetch independently reproduces
            # the entire excursion; a broken source is not a replacement price.
            if (all(r["new"][4] == r["old"][4] for r in originals)
                    and set(r["date"] for r in originals) & breaches):
                item.update(status="quarantined", reason="refetched-segment-still-off-basis", rows=originals, rightAnchor=after[0],
                            sourceFetchedAt=source_fetched_at)
            else:
                item["reason"] = "outside-compounded-price-envelope"
            continue
        originals[0]["ordinaryProof"] = receipt
        item["rows"] = originals
        if any(row["new"] == row["old"] for row in originals):
            item.update(reason="unresolved-transient-segment")
        else:
            item.update(status="corrected", factor=str(scale), rightAnchor=after[0], sourceFetchedAt=source_fetched_at)
    # If two real hypotheses would touch or overlap, never select arbitrarily.
    # A neighbor left unresolved by budget, source or basis proof is still a competing
    # hypothesis; halt placeholders and unusable boundaries are not scale hypotheses.
    competing = [item for item in plans if item["status"] != "pending" or item["reason"] in UNRESOLVED]
    conflicted = set()
    positions = {row[0]: i for i, row in enumerate(rows)}
    for i, left in enumerate(competing):
        for j, right in enumerate(competing[i + 1:], i + 1):
            a, b = sorted((left, right), key=lambda item: positions[item["runStart"]])
            if positions[b["runStart"]] <= positions[a["runEnd"]] + 1:
                conflicted.update((i, j))
    for i in conflicted:
        if competing[i]["status"] != "pending":
            competing[i].update(status="pending", reason="ambiguous-transient-segments")
    return plans


def apply(archive_dir, plans, now):
    """Validate the full repair plan before writing to the isolated archive checkout."""
    grouped = defaultdict(list)
    saved = defaultdict(dict)
    path = archive_dir / archive.LOG
    for row in ki.read_log(path)["quarantined"]:
        saved[row["symbol"]][row["date"]] = row["reason"]
    terminal = []
    for item in plans:
        if item["status"] == "pending":
            continue
        symbol = item["symbol"]
        modern = any(row.get("segmentVersion") == 2 for row in item["rows"])
        checked = item.get("sourceFetchedAt") if modern else now.isoformat()
        if modern and (not limits.valid_fetched_at(checked, item.get("rightAnchor"))
                       or datetime.fromisoformat(checked) > now):
            raise ValueError("Segment refetch precedes market close or lacks valid source collection time")
        if not modern and item["status"] == "quarantined" and not limits.valid_fetched_at(checked, item.get("rightAnchor")):
            raise ValueError("Quarantine refetch precedes market close")
        terminal.append((item, checked))
        baseline = {r[0]: r for r in archive.symbol_rows(archive_dir, symbol, {r["date"][:4] for r in item["rows"]})}
        for row in item["rows"]:
            if baseline.get(row["date"]) != tuple(row["old"]) or not archive._valid_tw_source(row["sourceUrl"]):
                raise ValueError("Transient segment changed after planning")
        if item["status"] == "corrected":
            grouped[symbol].extend({**row, "fetchedAt": checked} for row in item["rows"])
    for symbol, entries in grouped.items():
        archive._validate_scale_changes(symbol, archive.symbol_rows(archive_dir, symbol), entries)
    for symbol, entries in grouped.items():
        archive.correct_scale_rows(archive_dir, symbol, entries)
    # The archive journal is permanent: write through the same union as other
    # archive audits, never through the main journal's retention/pruning.
    events = []
    for item, checked in terminal:
        symbol = item["symbol"]
        quarantine = item["status"] == "quarantined"
        for row in item["rows"]:
            prior = saved[symbol].get(row["date"])
            if (quarantine and prior is not None) or (not quarantine and prior != ki.TRANSIENT_SCALE_HOLD):
                continue
            event = dict(symbol=symbol, date=row["date"], status=item["status"], old=archive.values(row["old"]),
                         new=archive.values(row["new"]), sourceUrl=row["sourceUrl"], fetchedAt=checked,
                         reason=ki.TRANSIENT_SCALE_HOLD if quarantine else ki.TRANSIENT_SCALE_RELEASE)
            event.update(id=hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest(),
                         loggedAt=ki.utcnow())
            events.append(event)
    archive.add_events(archive_dir, events)
    if grouped:
        archive.update_manifest(archive_dir)


def run(archive_dir, start, end, client, *, write=False, now=None, limit=REQUEST_LIMIT, log=print):
    closed = sessions.verified_closures("tw", strict=True)
    calendar = sessions.exchange_sessions("tw", (start - timedelta(days=30)).isoformat(), (end + timedelta(days=30)).isoformat()) - closed.keys()
    official = Official(client, limit)
    plans = []
    blocked = defaultdict(dict)
    for row in ki.read_log(archive_dir / archive.LOG)["quarantined"]:
        blocked[row["symbol"]][row["date"]] = row["reason"]
    years = {str(y) for y in range(start.year - 1, (end + timedelta(days=30)).year + 1)}
    for folder in sorted((archive_dir / "tw").iterdir()):
        if folder.is_dir() and SYMBOL.fullmatch(folder.name):
            rows = archive.symbol_rows(archive_dir, folder.name, years)
            plans.extend(plan_symbol(folder.name, rows, calendar, official, blocked[folder.name], start, end))
    counts = Counter(item["status"] for item in plans)
    summary = {"badSegments": len(plans), "repairedSegments": counts["corrected"],
               "quarantinedSegments": counts["quarantined"], "unverifiedSegments": counts["pending"],
               "officialRequests": limit - official.left}
    log("TW transient-scale segments: " + json.dumps(summary, sort_keys=True))
    for item in plans[:25]:
        log(f'{item["symbol"]} {item["runStart"]}..{item["runEnd"]}: {item["status"]} {item["reason"] or ""}'.rstrip())
    if summary["unverifiedSegments"] or summary["quarantinedSegments"]:
        log(f"::warning::TW archive scale diagnostics: {summary['unverifiedSegments']} pending proof; "
            f"{summary['quarantinedSegments']} quarantined")
    if write:
        apply(archive_dir, plans, now or datetime.now(timezone.utc))
    return summary, plans


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", required=True, type=Path)
    parser.add_argument("--source-cache", required=True, type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--offline", action="store_true", help="Require already downloaded official responses")
    args = parser.parse_args(argv)
    if not 0 <= (args.end - args.start).days <= 366 or args.end >= date.today():
        parser.error("Range must be historical and span at most 366 days")
    run(args.archive_dir, args.start, args.end, OfficialClient(args.source_cache, offline=args.offline), write=args.apply)


if __name__ == "__main__":
    main()
