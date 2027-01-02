"""Bind append-only evidence to the accepted daily Yahoo packet and pinned archive prefix."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
import hashlib
import io
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import us_revision_append as policy

NY = ZoneInfo("America/New_York")
ATTR = "usRevisionYahooEvidence"
REFETCH_ATTR = "usRevisionYahooRefetchEvidence"
MARK = "usMinorRevisionGate"
RECOVERY = "usSourceRevisionRecovery"
STATE_KEY = "usRevisionProofId"
OLD_WARNING = "Retained OHLCV differs without a price adjustment witness"
REASON = "kline-archive/us-source-minor-revision"
PROOF_DIR = "us-revision-proofs"
MINOR_PROOF = 1
EXACT_PROOF = 2
RECENT_PROOF = 3
GAP_PROOF = 4
SAFE_TAIL_PROOF = 5
PROOF_VERSIONS = (MINOR_PROOF, EXACT_PROOF, RECENT_PROOF, GAP_PROOF, SAFE_TAIL_PROOF)
GAP_WINDOW = 65  # ~one fiscal quarter; no old-year backfill by daily collection
MAX_INTERIOR = 15
ANCHORS = 5
MAX_TAIL = 40


def object_id(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def source_packet(payload, symbol, *, taiwan=False):
    """Select only public quote fields. Unknown or malformed split metadata is not 'no splits'."""
    try:
        chart = payload["chart"]
        if chart["error"] is not None or len(chart["result"]) != 1:
            return None
        result = chart["result"][0]
        meta = result["meta"]
        keys = ["symbol", "currency", "exchangeTimezoneName", "dataGranularity", "instrumentType"]
        values = [meta.get(k) for k in keys]
        currency, zone = ("TWD", "Asia/Taipei") if taiwan else ("USD", "America/New_York")
        if values != [symbol, currency, zone, "1d", "EQUITY"]:
            return None
        timestamps = result["timestamp"]
        quote = result["indicators"]["quote"]
        if not isinstance(timestamps, list) or not timestamps or len(quote) != 1:
            return None
        fields = [quote[0][k] for k in policy.FIELDS]
        if any(not isinstance(col, list) or len(col) != len(timestamps) for col in fields):
            return None

        def day(ts):
            if type(ts) is not int or ts <= 0:
                raise ValueError("invalid timestamp")
            return datetime.fromtimestamp(ts, ZoneInfo(zone)).date().isoformat()

        # Network.chart and chart_period explicitly request events=splits. Yahoo
        # omits the events/splits member entirely when a successful chart has none.
        splits = result.get("events", {}).get("splits", {})
        if not isinstance(splits, dict):
            return None
        split_days = []
        for key, record in splits.items():
            if day(int(key)) != day(record["date"]):
                return None
            split_days.append(day(record["date"]))
        rows = [[day(ts), *(col[i] for col in fields)] for i, ts in enumerate(timestamps)]
        return {"meta": dict(zip(keys, values, strict=True)), "splitDays": sorted(set(split_days)), "rows": rows}
    except (KeyError, TypeError, IndexError, ValueError, OverflowError, OSError, AttributeError):
        return None


@lru_cache(maxsize=12)
def _grid(start_year, end_day):
    import exchange_calendars as xcals

    cal = xcals.get_calendar(
        "XNYS", start=f"{start_year}-01-01", end=(date.fromisoformat(end_day) + timedelta(days=1)).isoformat()
    )
    return [
        (d.strftime("%Y-%m-%d"), close.to_pydatetime() + timedelta(minutes=15))
        for d, close in cal.schedule["close"].items()
    ]


def completed(first, as_of):
    # Identical XNYS as the dry-run. Never manufacture sessions from observed bars.
    return [d for d, cutoff in _grid(int(first[:4]), as_of.date().isoformat()) if d >= first and cutoff <= as_of]


def interior_dates(archive, now):
    """Only dates strictly between retained rows, never infer a missing listing prefix."""
    if len(archive) < ANCHORS * 2:
        return []
    window = archive[-GAP_WINDOW:]
    known = {r[0] for r in window}
    return [d for d in completed(window[0][0], now) if d < window[-1][0] and d not in known]


def checked_candidate(symbol, archive, packet, as_of, *, accepted=None, version=MINOR_PROOF):
    from scripts.kline_archive import normalize

    if type(version) is not int or version not in PROOF_VERSIONS:
        raise ValueError("Unknown US source proof version")

    if as_of.tzinfo is None or not isinstance(packet, dict) or not archive:
        raise ValueError("missing-source-evidence")
    if packet.get("meta") != {
        "symbol": symbol,
        "dataGranularity": "1d",
        "currency": "USD",
        "instrumentType": "EQUITY",
        "exchangeTimezoneName": "America/New_York",
    }:
        raise ValueError("source-identity-mismatch")
    gap = version == GAP_PROOF
    safe_tail = version == SAFE_TAIL_PROOF
    recent = gap or version == RECENT_PROOF
    overlap = archive[-GAP_WINDOW:] if gap else archive[-ANCHORS:] if recent else archive
    if recent and len(overlap) < ANCHORS:
        raise ValueError("missing-session-evidence")
    # Validate every date before using the packet's first date as a boundary.
    if not isinstance(packet.get("splitDays"), list) or not isinstance(packet.get("rows"), list):
        raise ValueError("malformed-source-packet")
    for index, row in enumerate(packet["rows"], 1):
        if not isinstance(row, (list, tuple)) or len(row) != 6:
            raise policy.InvalidRevisionRow("source", index, None, "row", "row-shape",
                                            reason="malformed-source-row")
        try:
            policy._day(row[0])
        except ValueError as exc:
            raise policy.InvalidRevisionRow("source", index, None, "date", "malformed-date",
                                            reason="malformed-source-row") from exc
    first = overlap[0][0]
    if safe_tail:
        # Compare every shared date in this one packet, never just the final
        # five anchors. Reject a gap anywhere in the retained archive.
        sessions = completed(first, as_of)
        tip = archive[-1][0]
        if [r[0] for r in archive] != [d for d in sessions if d <= tip]:
            raise ValueError("archive-session-gap")
        first = max(first, min((r[0] for r in packet["rows"]), default=tip))
        overlap = [r for r in archive if r[0] >= first]
        if len(overlap) < ANCHORS:
            raise ValueError("insufficient-overlap")
        sessions = [d for d in sessions if d >= first]
    else:
        sessions = completed(first, as_of)
    if not sessions:
        raise ValueError("missing-session-evidence")
    current_day = as_of.astimezone(NY).date().isoformat()
    # A current open session can appear when the collector uses range=2y. Only
    # that very date may be excluded. Weekend/foreign/future sessions fail closed.
    open_current = current_day > sessions[-1] and any(
        d == current_day and cutoff > as_of for d, cutoff in _grid(int(first[:4]), as_of.date().isoformat())
    )
    trimmed = [r for r in packet["rows"] if r[0] >= first and not (open_current and r[0] == current_day)]
    missing, unconfirmed = [], []
    if gap:
        missing = interior_dates(archive, as_of)
        if any(first <= policy._day(d) <= sessions[-1] for d in packet["splitDays"]):
            raise ValueError("split-in-range")
        if not missing or len(missing) > MAX_INTERIOR:
            raise ValueError("unverified-interior-gap")
        validated = policy._canonical(trimmed, "source")
        # Both sides of every missing interval must already have five retained
        # observations in this very packet. A fabricated/suspended zero bar or
        # a discontinuity on either side cannot prove a trade.
        if not all(overlap[ANCHORS - 1][0] < d < overlap[-ANCHORS][0] and d in validated
                   for d in missing):
            raise ValueError("unverified-interior-gap")
        unconfirmed = [d for d in missing if int(validated[d][5]) == 0]
        # Flat carry-forward prints provide no evidence of a trade. Do not
        # store them or use their prices as bridge anchors. Non-flat zero
        # volume is contradictory, so cannot authorize the remaining batch.
        if any(len(set(validated[d][1:5])) != 1 for d in unconfirmed):
            raise ValueError("unverified-interior-gap")
        if list(validated) != sessions:
            raise ValueError("tail-session-gap")
        traded = [d for d in sessions if d not in unconfirmed]
        for left, right in zip(traded[:-1], traded[1:], strict=True):
            if any(left <= d <= right for d in missing):
                check_transition([validated[left]], [validated[right]])
        # Fill holes only for checking coverage. Non-hole observations remain
        # actual archive rows and pass exactly the same close/OHL/split rules.
        overlap = sorted([*overlap, *(validated[d] for d in missing)])
    result = policy.evaluate_final(
        symbol, overlap, trimmed, split_days=packet["splitDays"], completed_sessions=sessions,
        exact_overlap=version == EXACT_PROOF,
        recent=recent,
        safe_tail=safe_tail,
    )
    if result["status"] != "would-append":
        if result["reason"] == "close-mismatch" and "closeWitness" in result:
            raise policy.CloseMismatch(result["closeWitness"])
        detail = result.get("invalidRow")
        if detail:
            raise policy.InvalidRevisionRow(detail["scope"], detail["row"], detail.get("date"),
                                            detail["field"], detail["category"], reason=result["reason"])
        raise ValueError(result["reason"])
    if accepted is not None and [normalize(r) for r in trimmed] != [tuple(r) for r in accepted if r[0] >= first]:
        raise ValueError("accepted-frame-disagrees-with-yahoo-packet")
    tip = archive[-1][0]
    tail = [normalize(r) for r in trimmed if r[0] > tip]
    if recent or safe_tail:
        check_transition(archive, tail)
        result["receipt"].update(preservedFrom=archive[0][0], archiveSha256=policy._hash(archive),
                                 comparedFrom=first)
    if gap:
        verified_gaps = sorted(set(missing) - set(unconfirmed))
        inserted = [normalize(r) for r in trimmed if r[0] in verified_gaps]
        tail = inserted + tail
        result["receipt"].update(gapDates=verified_gaps, unconfirmedGapDates=unconfirmed, comparedDays=len(overlap)-len(missing),
                                 tailSha256=policy._hash(tail))
    proof = {
        "version": version,
        "symbol": symbol,
        "fetchedAt": as_of.isoformat(),
        "packet": {**packet, "rows": trimmed},
        "receipt": result["receipt"],
    }
    return proof, tail


def checked_safe_tail(symbol, archive, packet, as_of, *, accepted, rejected_close=None):
    proof, tail = checked_candidate(symbol, archive, packet, as_of, accepted=accepted, version=SAFE_TAIL_PROOF)
    if rejected_close:
        day = rejected_close.get("date") if isinstance(rejected_close, dict) else None
        if not isinstance(day, str) or not proof["receipt"]["comparedFrom"] <= day <= archive[-1][0]:
            raise ValueError("close-mismatch")  # never forget a prior dispute outside the packet
    return proof, tail


def check_transition(archive, tail):
    if not tail or len(tail) > MAX_TAIL:
        raise ValueError("tail-session-gap")
    for previous, row in zip([archive[-1], *tail[:-1]], tail, strict=True):
        if abs(float(row[1]) / float(previous[4]) - 1) > .30:
            raise ValueError("unexplained-price-gap")


def proof_path(root, symbol):
    if not policy.US_SYMBOL.fullmatch(symbol):
        raise ValueError("invalid US revision symbol")
    return Path(root) / PROOF_DIR / (symbol + ".json")


def acknowledged(cache, symbol, state_id, has_file, receipts):
    """Only the journal receipt for this exact pending proof may unlock a symbol."""
    if state_id and receipts.get(state_id) != symbol:
        return False
    if not has_file:
        return bool(state_id)  # its exact digest and symbol already matched the journal
    try:
        path = proof_path(cache, symbol)
        if path.is_symlink():
            return False
        saved = json.loads(path.read_bytes())
        digest = object_id(saved)
        return (saved.get("symbol") == symbol and (not state_id or state_id == digest)
                and receipts.get(digest) == symbol)
    except (OSError, TypeError, ValueError, AttributeError):
        return False


def make_record(proof):
    stamp = proof["fetchedAt"]
    r = proof["receipt"]
    obj = {
        "symbol": r["symbol"],
        "date": r["appendThrough"],
        "reason": REASON,
        "status": "appended",
        "sourceUrl": "https://query1.finance.yahoo.com/v8/finance/chart/" + r["symbol"],
        "fetchedAt": stamp,
        "revision": r,
        "proofSha256": object_id(proof),
        **({"proofVersion": proof["version"]} if proof.get("version") in PROOF_VERSIONS[1:] else {}),
    }
    return {**obj, "loggedAt": stamp, "id": object_id(obj)}


def _valid_safe_close_summary(receipt):
    """Check the persisted extrema; staging/apply replay every raw observation."""
    changed = receipt["changedByField"]["close"]
    relative = receipt["maxRelativeCloseDifference"]
    if not changed:
        return (receipt["closeMatch"] == "exact" and relative == 0
                and receipt["maxDifference"]["close"] == receipt["maxTicksWitness"]["close"]["ticks"] == 0
                and any(receipt["changedByField"][k] for k in policy.FIELDS[:3]))
    if not (receipt["closeMatch"] in ("cent-rounded", "mill-rounded") and 0 < relative <= float(policy.CENT_ROUND_LIMIT)):
        return False
    for key in ("maxUsdWitness", "maxTicksWitness"):
        witness = receipt[key]["close"]
        old, new = (Decimal(str(witness[k])) for k in ("archivedUsd", "sourceUsd"))
        if not (policy.is_cent_rounding(old, new, new)
                or receipt["closeMatch"] == "mill-rounded" and policy.is_mill_rounding(old, new, new)):
            return False
    return True


def verify_record(record):
    obj = dict(record)
    logged, ident = obj.pop("loggedAt", None), obj.pop("id", None)
    r = obj.get("revision")
    if (
        not isinstance(r, dict)
        or object_id(obj) != ident
        or logged != obj.get("fetchedAt")
        or obj.get("reason") != REASON
        or obj.get("status") != "appended"
        or obj.get("symbol") != r.get("symbol")
        or obj.get("date") != r.get("appendThrough")
        or r.get("kind") != policy.KIND
        or r.get("units") != policy.UNITS
        or ("proofVersion" in obj and obj["proofVersion"] not in PROOF_VERSIONS[1:])
        or (obj.get("proofVersion") == EXACT_PROOF and r.get("changedDays") != 0)
    ):
        raise ValueError("Invalid US source revision receipt")
    gap = obj.get("proofVersion") == GAP_PROOF
    recent = gap or obj.get("proofVersion") == RECENT_PROOF
    safe_tail = obj.get("proofVersion") == SAFE_TAIL_PROOF
    try:
        sku = r["symbol"]
        span = [
            date.fromisoformat(r[k]) for k in ("preservedFrom", "preservedThrough", "appendFrom", "appendThrough")
        ]
        if (
            not policy.US_SYMBOL.fullmatch(sku)
            or datetime.fromisoformat(logged).tzinfo is None
            or obj["sourceUrl"] != "https://query1.finance.yahoo.com/v8/finance/chart/" + sku
            or any(
                not re.fullmatch("[0-9a-f]{64}", h)
                for h in (r["archiveSha256"], r["tailSha256"], obj["proofSha256"])
            )
            or not span[0] <= span[1] < span[2] <= span[3]
            or type(r["appendCount"]) is not int
            or r["appendCount"] < 1
            or not 0 <= r["changedDays"] <= r["comparedDays"]
            or (not safe_tail and r["maxTicksWitness"]["close"]["ticks"] > (5 if recent else 1))
            or (safe_tail and (
                type(r["comparedDays"]) is not int or r["comparedDays"] < ANCHORS or r["appendCount"] > MAX_TAIL
                or not span[0] <= date.fromisoformat(r["comparedFrom"]) <= span[1]
                or not _valid_safe_close_summary(r)
            ))
            or (gap and (not isinstance(r.get("gapDates"), list) or not isinstance(r.get("unconfirmedGapDates"), list)
                         or not 1 <= len(r["gapDates"]) + len(r["unconfirmedGapDates"]) <= MAX_INTERIOR
                         or set(r["gapDates"]) & set(r["unconfirmedGapDates"])
                         or r["gapDates"] != sorted(set(r["gapDates"]))
                         or r["unconfirmedGapDates"] != sorted(set(r["unconfirmedGapDates"]))
                         or not all(r["comparedFrom"] < policy._day(d) < r["preservedThrough"] for d in r["gapDates"] + r["unconfirmedGapDates"])))
            or (recent and ((not ANCHORS * 2 <= r["comparedDays"] <= GAP_WINDOW if gap else r["comparedDays"] != ANCHORS) or r["appendCount"] > MAX_TAIL
                            or r["ohlBeyondMinor"] or not span[0] <= date.fromisoformat(r["comparedFrom"]) <= span[1]))
            # Receipts written before OHL-only revisions were admitted omit the flag.
            or type(r.get("ohlBeyondMinor", False)) is not bool
        ):
            raise ValueError
        for field in policy.FIELDS:
            if r["maxDifference"][field] < 0 or not 0 <= r["changedByField"][field] <= r["changedDays"]:
                raise ValueError
            if field != "volume":
                largest = r["maxUsdWitness"][field]
                if (
                    r["maxDifference"][field] != largest["absoluteDeltaUsd"]
                    or largest["ticks"] > r["maxTicksWitness"][field]["ticks"]
                ):
                    raise ValueError
    except (ArithmeticError, TypeError, ValueError, KeyError, AttributeError) as exc:
        raise ValueError("Invalid US source revision receipt details") from exc


def verify_new_record(root, base, record):
    """Re-check the parent commit's actual prefix even after a publisher Git rebase."""
    from scripts import kline_archive as ka

    verify_record(record)
    r = record["revision"]
    symbol = record["symbol"]
    if not policy.US_SYMBOL.fullmatch(symbol):
        raise ValueError("Invalid US revision symbol")
    path = "us/" + symbol
    prior = []
    for file in sorted(ka._git(root, "ls-tree", "-r", "--name-only", base, "--", path).splitlines()):
        if not file.startswith(path + "/") or not file.endswith(".csv"):
            raise ValueError("Unexpected revision prefix file")
        prior.extend(ka._read_rows(io.StringIO(ka._git(root, "show", f"{base}:{file}")), file, True))
    current = ka.symbol_rows(root, symbol)
    start, end = r["appendFrom"], r["appendThrough"]
    tail = [row for row in current if start <= row[0] <= end]
    gaps = set(r.get("gapDates", ())) if record.get("proofVersion") == GAP_PROOF else set()
    if gaps & {row[0] for row in prior}:
        raise ValueError("Gap proof cannot replace existing rows")
    inserted = [row for row in current if row[0] in gaps]
    current = [row for row in current if row[0] not in gaps]
    if (
        len(inserted) != len(gaps)
        or not prior
        or prior[-1][0] != r["preservedThrough"]
        or current[: len(prior)] != prior
        or policy._hash(prior) != r["archiveSha256"]
        or policy._hash(inserted + tail) != r["tailSha256"]
        or len(tail) != r["appendCount"]
        or current[len(prior) : len(prior) + len(tail)] != tail
    ):
        raise ValueError("Revision receipt does not preserve the Git parent and exact tail")
