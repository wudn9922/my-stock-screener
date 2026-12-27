"""Collect *reported* issuer adjusted diluted EPS. Daily is incremental; historical replay is offline only.

python -m scripts.build_adjusted_eps_us
python -m scripts.build_adjusted_eps_us --offline-cache /path/to/SEC-cache --targets targets.json \
    --output /tmp/adjusted-eps.json --audit /tmp/adjusted-eps-audit.json
targets.json: [{"symbol":"CRM","end":"2026-10-31"}]. No source contacts in offline mode.
"""

import argparse
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time

from scripts import adjusted_eps_quarters as q
from scripts import adjusted_eps_sources as src
from scripts import jsonio

OUTPUT = Path("docs/report/adjusted-eps/us.json")
STATE = Path(".cache/adjusted-eps-us-state.json")
HTTP_CACHE = Path(".cache/adjusted-eps-sec")
MAX_TARGETS = 150
LOOKBACK = 7  # first run/new listing: use only a real recent filed date, not the file's rebuild date
LAST_END_DAYS = 150
MAX_CHECKS = (
    12  # an unavailable/unproven quarter isn't a durable claim that EPS does not exist
)


def read(path, fallback=None):
    return jsonio.read_json(path) if Path(path).is_file() else fallback


def write(path, data):
    jsonio.write_json_atomic(path, data, compact=True, newline=True)


def public(path):
    doc = read(path, {"version": 1, "items": {}})
    if (
        not isinstance(doc, dict)
        or doc.get("version") != 1
        or not isinstance(doc.get("items"), dict)
    ):
        raise ValueError("invalid stored adjusted EPS file")
    for symbol, item in doc["items"].items():
        if (
            not q.SYMBOL.fullmatch(symbol)
            or not isinstance(item, dict)
            or not isinstance(item.get("quarters"), list)
        ):
            raise ValueError("invalid stored issuer")
        ends = set()
        for row in item["quarters"]:
            if (
                not q.day(row["end"])
                or row["end"] in ends
                or not isinstance(row.get("sources"), list)
                or not row["sources"]
            ):
                raise ValueError("invalid stored quarter")
            ends.add(row["end"])
            for s in row["sources"]:
                if (
                    not q.finite(s["printed"])
                    or not q.day(s["filed"])
                    or not src.safe_url(s["url"])
                    or not s.get("accession")
                ):
                    raise ValueError("invalid original exhibit")
    return doc


def checkpoint(path):
    s = read(path, {"version": 1, "latest": {}, "pending": {}, "held": {}})
    if (
        not isinstance(s, dict)
        or s.get("version") != 1
        or not all(isinstance(s.get(k), dict) for k in ("latest", "pending", "held"))
    ):
        raise ValueError("invalid queue; refuse to restart as a new baseline")
    return s


def key(symbol, end):
    return symbol + "|" + end


def stored_doc(root, symbol):
    if not isinstance(symbol, str) or not q.SYMBOL.fullmatch(symbol):
        return {}
    return read(root / "docs/report/financials" / (symbol + ".json"), {})


def observe(root, state, items, today):
    """At cutover snapshot latest keys. Never seed a historical crawl from a regenerated financial file."""
    folder = root / "docs/report/financials"
    paths = sorted(folder.glob("*.json"))
    if not paths:
        raise ValueError("financial archive absent")
    found = set()
    for path in paths:
        symbol = path.stem
        if not q.SYMBOL.fullmatch(symbol):
            continue
        d = read(path)
        if symbol in items:
            for i, row in enumerate(items[symbol]["quarters"]):
                items[symbol]["quarters"][i] = q.project(row, d, today)
            found.add(symbol)
        if not q.eligible(symbol, d):
            continue
        ends = (d.get("quarterly") or {}).get("end") or []
        end = max((x for x in ends if q.day(x) and x <= today), default=None)
        if not end:
            continue
        target = q.target_for(d, end)
        if not target:
            continue
        prior = state["latest"].get(symbol)
        # Preserve a monotone watermark, never dequeue based on a missing/truncated input.
        if prior and end < prior:
            continue
        stamp = target["anchorFiledOn"]
        fresh = q.distance(today, end) <= LAST_END_DAYS
        just_filed = stamp and 0 <= q.distance(today, stamp) <= LOOKBACK
        k = key(symbol, end)
        # Two bounded amendment checks belong to the same *newly released* quarter.
        # Never seed a whole-history scan or expand the per-run HTTP allowance.
        known = next(
            (r for r in items.get(symbol, {}).get("quarters", []) if r["end"] == end),
            None,
        )
        checks = state.setdefault("review", {})
        last = checks.get(k, {})
        amended = stamp and just_filed and stamp > last.get("filed", "")
        due = bool(
            last.get("nextOn") and today >= last["nextOn"] and last.get("round", 0) < 2
        )
        first = (prior and end > prior) or just_filed
        if fresh and ((not known and first) or (known and (due or amended))):
            held = state["held"].get(k, {})
            if not held or amended and stamp > held.get("lastOn", ""):
                state["held"].pop(k, None)
                state["pending"].setdefault(
                    k, {"symbol": symbol, "end": end, "queuedOn": today, "count": 0}
                )
        state["latest"][symbol] = end
    # Do not lose delisted/temporarily absent issuers; retain printed provenance but withhold a currently unverified basis.
    for symbol in set(items) - found:
        items[symbol]["quarters"] = [
            q.project(row, {}, today) for row in items[symbol]["quarters"]
        ]


def ticker_map(client):
    from atlas.scripts import backfill_q4_eps_8k as base

    raw = client.get_json(base.TICKERS_URL)
    if not isinstance(raw, dict) or not raw:
        raise ValueError("unavailable SEC ticker directory")
    ids = {}
    for row in raw.values():
        if not isinstance(row, dict):
            continue
        symbol, n = row.get("ticker"), str(row.get("cik_str", ""))
        if (
            isinstance(symbol, str)
            and q.SYMBOL.fullmatch(symbol)
            and n.isdigit()
            and 0 < len(n) <= 10
            and int(n) > 0
        ):
            ids.setdefault(symbol, set()).add(int(n))
    return {k: next(iter(v)) for k, v in ids.items() if len(v) == 1}


def check_one(doc, target, mapping, client, today):
    if not target or target["epsDiluted"] is None and target["netIncome"] is None:
        return None, "missing-filed-GAAP-anchor"
    sym = target["symbol"]
    if not q.eligible(sym, doc):
        return None, "unverified-USD-security"
    cik = mapping.get(sym)
    if not cik or target["cik"] and cik != target["cik"]:
        return None, "unverified-issuer-CIK"
    result = src.list_exhibits(client, cik, target)
    if not result["complete"] or not result["exhibits"]:
        return None, result["reason"] or "no-eligible-EX99"
    return q.prove(target, doc, result["exhibits"], today)


def put(items, sym, value, doc, today):
    rows = items.setdefault(sym, {"quarters": []})["quarters"]
    by = {r["end"]: r for r in rows}
    by[value["end"]] = q.merge_record(by.get(value["end"]), value, doc, today)
    items[sym]["quarters"] = [by[k] for k in sorted(by)]


def order_pending(state, today):
    fresh, retry = [], []
    for k, row in state["pending"].items():
        if row.get("nextOn", "") > today:
            continue
        (retry if row.get("count") or row.get("cursor") else fresh).append(k)
    fresh.sort(key=lambda k: (state["pending"][k]["queuedOn"], k))
    retry.sort(
        key=lambda k: (
            not state["pending"][k].get("cursor"),
            state["pending"][k].get("lastOn", ""),
            k,
        )
    )
    # Reserve places for old/unavailable releases; interrupted work gets its cached cursor first.
    kept = MAX_TARGETS // 4
    return (retry[:kept] + fresh + retry[kept:])[:MAX_TARGETS]


def publish_if_changed(path, previous, items, now):
    if items != previous["items"]:
        write(
            path,
            {
                "version": 1,
                "asOf": now.astimezone(timezone.utc).isoformat(),
                "items": items,
            },
        )
        return True
    return False


def daily(root, now=None, factory=src.make_live):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    out, st = root / OUTPUT, root / STATE
    old = public(out)
    state = checkpoint(st)
    if state.get("attemptOn") == today or state.get("notBefore", 0) > now.timestamp():
        return {"result": "already-ran-or-cooling", "http": 0}
    items = copy.deepcopy(old["items"])
    observe(root, state, items, today)
    # On denial discard ALL this batch's public changes. Retain the pending queue + refusal deadline.
    initial = copy.deepcopy(state)
    selected = order_pending(state, today)
    client = factory(root / HTTP_CACHE)
    status = "ok"
    try:
        ids = ticker_map(client) if selected else {}
        for k in selected:
            row = state["pending"][k]
            sym = row["symbol"]
            doc = stored_doc(root, sym)
            try:
                value, why = check_one(
                    doc, q.target_for(doc, row["end"]), ids, client, today
                )
            except src.Stop as exc:
                if exc.reason in ("request-budget", "time-budget", "budget"):
                    row["cursor"] = True
                raise
            if value is not None:
                already = any(
                    r["end"] == row["end"]
                    for r in items.get(sym, {}).get("quarters", [])
                )
                put(items, sym, value, doc, today)
                checks = state.setdefault("review", {})
                prev = checks.get(k, {})
                r = prev.get("round", 0) + (1 if already else 0)
                last = q.target_for(doc, row["end"]) or {}
                checks[k] = {
                    "round": r,
                    "filed": last.get("anchorFiledOn") or "",
                    "nextOn": (
                        now.date() + timedelta(days=7 if not already else 23)
                    ).isoformat()
                    if r < 2
                    else None,
                }
                del state["pending"][k]
            else:
                row.pop("cursor", None)
                row.update(count=row["count"] + 1, lastOn=today, reason=why)
                if row["count"] >= MAX_CHECKS:
                    state["held"][k] = {"lastOn": today, "reason": why}
                    del state["pending"][k]
                else:
                    row["nextOn"] = (
                        now.date() + timedelta(days=min(7, row["count"]))
                    ).isoformat()
    except src.Stop as exc:
        status = exc.reason
        if exc.retry_after or status not in ("request-budget", "time-budget", "budget"):
            initial.update(attemptOn=today, notBefore=int(exc.retry_after or 0))
            write(st, initial)
            return {
                "result": status,
                "http": client.requests,
                "published": False,
                "pending": len(initial["pending"]),
            }
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        # Connection failure/corrupt metadata must not publish a partial collection.
        initial["attemptOn"] = today
        write(st, initial)
        return {
            "result": "source-or-input-unavailable",
            "http": client.requests,
            "published": False,
        }
    published = publish_if_changed(out, old, items, now)
    state["attemptOn"] = today
    state.pop("notBefore", None)
    write(st, state)
    return {
        "result": status,
        "http": client.requests,
        "published": published,
        "pending": len(state["pending"]),
        "held": len(state["held"]),
    }


def replay(root, targets, cache, output, audit, now=None, client=None):
    """An explicit target list, read-only SEC response cache, separate local output. No live fallback."""
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    root = Path(root)
    baseline = public(output)
    items = copy.deepcopy(baseline["items"])
    results = []
    client = client or src.make_offline(cache)
    if not client.offline:
        raise ValueError("offline replay requires offline client")
    ids = ticker_map(client)
    for row in targets:
        sym, label = row["symbol"], row["end"]
        doc = stored_doc(root, sym)
        target = q.target_for(doc, label, nearby=True)
        try:
            value, why = check_one(doc, target, ids, client, today)
        except src.Stop as exc:
            value, why = None, exc.reason
        if value is not None:
            put(items, sym, value, doc, today)
        results.append(
            {
                "symbol": sym,
                "requestedEnd": label,
                "end": target and target["end"],
                "adjusted": value and value["adjusted"],
                "reason": why or (value or {}).get("basisStatus"),
                "url": value and value["url"],
            }
        )
    changed = publish_if_changed(output, baseline, items, now)
    write(audit, results)
    return {
        "requested": len(targets),
        "accepted": sum(x["adjusted"] is not None for x in results),
        "http": client.requests,
        "changed": changed,
    }


def trim_runner_cache(folder, *, total=64 * 1024 * 1024, age=8 * 86400, now=None):
    # Actions cache is a short-lived cursor, not a second permanent SEC archive.
    # Keep the newest bounded set of public source bodies; never delete the refusal timer.
    now = time.time() if now is None else now
    used = 0
    bodies = sorted(
        ((p.stat().st_mtime, p) for p in folder.glob("*.body")), reverse=True
    )
    for stamp, p in bodies:
        size = p.stat().st_size
        if now - stamp > age or used + size > total:
            p.unlink(missing_ok=True)
        else:
            used += size


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--trim-runner-cache", action="store_true")
    p.add_argument("--offline-cache", type=Path)
    p.add_argument("--targets", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--audit", type=Path)
    args = p.parse_args(argv)
    if args.trim_runner_cache:
        if args.offline_cache or args.targets or args.output or args.audit:
            p.error("cache trimming is separate from offline replay")
        trim_runner_cache(args.root / HTTP_CACHE)
        return 0
    if args.offline_cache:
        if not all((args.targets, args.output, args.audit)):
            p.error("offline mode requires --targets, --output and --audit")
        files = [args.targets.resolve(), args.output.resolve(), args.audit.resolve()]
        if len(set(files)) != 3 or any(
            path.is_relative_to((args.root / "docs/report").resolve())
            for path in files[1:]
        ):
            p.error(
                "offline audit/output must be distinct from inputs and outside existing docs/report"
            )
        result = replay(
            args.root, read(args.targets), args.offline_cache, args.output, args.audit
        )
    else:
        if args.targets or args.output or args.audit:
            p.error("historical targets are offline-only")
        result = daily(args.root)
    print(result)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        print(
            "Invalid inputs or unavailable source; reported EPS data retained.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
