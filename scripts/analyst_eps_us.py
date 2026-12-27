"""Pure rules for the analyst series. Nothing in valuation, GAAP or screening imports this module."""

from __future__ import annotations

from datetime import date, datetime, timezone
import math
import re

PERIODS = ("0q", "+1q", "0y", "+1y")
WINDOW = 21  # symmetric: 52/53-week years may cross a calendar-month boundary
US_SYMBOL = re.compile(r"[A-Z][A-Z0-9.\-]{0,14}\Z")
DEPOSITARY = re.compile(
    r"\b(?:ADR|ADS|American Deposit[ao]ry|Deposit[ao]ry (?:Shares?|Receipts?))\b", re.I
)


def num(x):
    if isinstance(x, dict):
        x = x.get("raw")
    return (
        x
        if isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)
        else None
    )


def iso(x):
    """A strict date (not a time or a locale-dependent display string)."""
    if not isinstance(x, str) or len(x) != 10:
        return None
    try:
        return x if date.fromisoformat(x).isoformat() == x else None
    except ValueError:
        return None


def source_day(x):
    if not isinstance(x, dict):
        return iso(x)
    n, fmt = num(x), iso(x.get("fmt"))
    if n is None:
        return fmt
    try:
        raw = datetime.fromtimestamp(n, timezone.utc).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return None
    return raw if not fmt or fmt == raw else None


def gap(a, b):
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def qualify(symbol, name, doc):
    if (
        not US_SYMBOL.fullmatch(symbol)
        or doc.get("symbol") != symbol
        or doc.get("market") != "US"
    ):
        return "unverified-security"
    if doc.get("currency") != "USD":
        return "reporting-currency-not-USD"
    # A proven ratio in GAAP does not itself show which units the analyst feed uses.
    # Only a verified 1:1 depositary basis makes that choice immaterial.
    adr = doc.get("adrRatio")
    if doc.get("foreignReporter") is not False or adr or DEPOSITARY.search(name):
        if not (
            isinstance(adr, dict)
            and adr.get("basis") == "ADR"
            and num(adr.get("epsFactor")) == 1
            and (num(adr.get("pairs")) or 0) >= 2
        ):
            return "ADR-unit-unverified"
    return None


def filing_dates(doc, label):
    section = doc.get("quarterly") or {}
    candidates = []
    for i, end in enumerate(section.get("end") or []):
        if not iso(end):
            continue
        ends = set()
        for field in ("secEnd", "epsFiling", "secIncomeFiling"):
            values = section.get(field)
            v = values[i] if isinstance(values, list) and i < len(values) else None
            witness = iso(v.get("end") if isinstance(v, dict) else v)
            if witness and abs(gap(witness, end)) <= WINDOW:
                ends.add(witness)
        if min(abs(gap(label, d)) for d in ends | {end}) <= WINDOW:
            candidates.append((end, ends))
    answer = {"sourceEnd": label, "end": label}
    if len(candidates) != 1:
        return {**answer, "dateMatch": "ambiguous" if candidates else "unmatched"}
    key, exact = candidates[0]
    if len(exact) > 1:
        return {**answer, "dateMatch": "conflicting-filing-ends"}
    return {
        **answer,
        "end": next(iter(exact), key),
        "financialEnd": key,
        "dateMatch": "filed-end" if exact else "financial-label-only",
    }


def ledger(doc):
    """Exact ex-dates only. SEC split.proven may contain a *filing* date, not the ex-date."""
    block = doc.get("split")
    if not isinstance(block, dict) or not isinstance(block.get("events"), list):
        return None
    exact, unknown = {}, set()
    for prop in ("events", "proven"):
        events = block.get(prop, [])
        if not isinstance(events, list):
            return None
        for event in events:
            if (
                not isinstance(event, (tuple, list))
                or len(event) != 2
                or not iso(event[0])
            ):
                return None
            day, ratio = event
            if num(ratio) is None or ratio <= 0:
                unknown.add(day)
            elif prop == "events":
                if day in exact and not math.isclose(exact[day], ratio):
                    unknown.add(day)
                else:
                    exact[day] = ratio
            elif not any(
                math.isclose(r, ratio, rel_tol=0.02) and 0 <= gap(day, d) <= 120
                for d, r in exact.items()
            ):
                unknown.add(day)
    return exact, unknown


def split_view(doc, witness):
    """Cross-check the latest quoteSummary split against the local dated event history.
    No event in lastSplit* is not used to erase events already in the financial file."""
    split = ledger(doc)
    if split is None:
        return None
    events, unknown = split
    if witness and witness.get("day"):
        d, factor = witness["day"], num(witness.get("factor"))
        if (
            not factor
            or d not in events
            or not math.isclose(events[d], factor, rel_tol=0.001)
        ):
            unknown.add(
                d
            )  # date/factor not corroborated; keep raw observation, withhold public EPS
    elif witness and witness.get("invalid"):
        return None
    return events, unknown


def last_split(stats):
    raw_day = stats.get("lastSplitDate")
    raw_factor = stats.get("lastSplitFactor")
    if not (raw_day or raw_factor):
        return None
    day = source_day(raw_day)
    if not day:
        return {"invalid": True}
    if isinstance(raw_factor, dict):
        raw_factor = raw_factor.get("fmt") or raw_factor.get("raw")
    pieces = str(raw_factor or "").split(":")
    try:
        a, b = (float(x) for x in pieces)
        ratio = a / b if a > 0 and b > 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        ratio = None
    return {"day": day, "factor": num(ratio)}


def adjusted(obs, end, splits, now):
    if not obs:
        return None, None
    raw, basis = num(obs.get("value")), iso(obs.get("on"))
    if raw is None:
        return None, None
    if splits is None or not basis:
        return None, "split-basis-unverified"
    events, unknown = splits
    # If first observed *after* a split inside the reporting/observation window,
    # Yahoo's historical value could be on either basis. No silent double adjustment.
    if any(min(end, basis) <= d <= now for d in unknown) or any(
        end < d <= basis for d in events
    ):
        return None, "split-basis-unverified"
    factor = math.prod(v for d, v in events.items() if basis < d <= now)
    if not math.isfinite(factor) or factor <= 0:
        return None, "split-basis-unverified"
    value = raw / factor
    return (
        (round(value, 8), None)
        if math.isfinite(value)
        else (None, "split-basis-unverified")
    )


def present(item, doc, now, blocked=None):
    splits = split_view(doc, item.get("lastSplitWitness"))
    for q in item.get("quarters", []):
        match = filing_dates(doc, q["sourceEnd"])
        q.pop("financialEnd", None)
        q.update(match)
        missing = blocked
        for key in ("actual", "estimate"):
            obs = q["observations"].get(key)
            value, reason = adjusted(obs, min(q["end"], q["sourceEnd"]), splits, now)
            if key == "actual" and q.get("unresolvedActual"):
                value, reason = None, "vendor-split-basis-conflict"
            q[key] = None if blocked else value
            missing = missing or reason
        if missing:
            q["basisStatus"] = missing
        else:
            q.pop("basisStatus", None)
    # The reverse ambiguity matters too: two Yahoo labels cannot both join to one financial row.
    matches = {}
    for row in item.get("quarters", []):
        if "financialEnd" in row:
            matches.setdefault(row["financialEnd"], []).append(row)
    for rows in matches.values():
        if len(rows) > 1:
            for row in rows:
                row.pop("financialEnd")
                row.update(end=row["sourceEnd"], dateMatch="ambiguous-source-labels")
    for f in item.get("next", []):
        value, reason = adjusted(f.get("observation"), f["end"], splits, now)
        f["estimate"] = None if blocked else value
        if blocked or reason:
            f["basisStatus"] = blocked or reason
        else:
            f.pop("basisStatus", None)
    return item


def parse(symbol, payload, now):
    wrapper = payload.get("quoteSummary") or {}
    results = wrapper.get("result")
    if wrapper.get("error") or not isinstance(results, list) or len(results) != 1:
        raise ValueError("quoteSummary unavailable")
    r = results[0]
    price = r.get("price") or {}
    if (
        price.get("symbol") != symbol
        or price.get("quoteType") != "EQUITY"
        or price.get("currency") != "USD"
    ):
        raise ValueError("unverified symbol, price currency or security type")
    histories = (r.get("earningsHistory") or {}).get("history")
    trends = (r.get("earningsTrend") or {}).get("trend")
    if not isinstance(histories, list) or not isinstance(trends, list):
        raise ValueError("missing earnings modules")
    history, future = {}, {}
    for row in histories:
        label = source_day(row.get("quarter"))
        if not label or label > now or row.get("currency") not in (None, "USD"):
            continue
        actual = num(row.get("epsActual"))
        if actual is not None:
            pair = actual, num(row.get("epsEstimate"))
            if label in history and history[label] != pair:
                raise ValueError("conflicting earnings history")
            history[label] = pair
    for row in trends:
        p, end = row.get("period"), source_day(row.get("endDate"))
        e = row.get("earningsEstimate") or {}
        if (
            p not in PERIODS
            or not end
            or row.get("currency") not in (None, "USD")
            or e.get("earningsCurrency") not in (None, "USD")
            or (p.endswith("q") and end in history)
        ):
            continue
        estimate, n = num(e.get("avg")), num(e.get("numberOfAnalysts"))
        if estimate is None:
            continue
        value = {
            "period": p,
            "end": end,
            "estimate": estimate,
            "analysts": int(n) if n is not None and n >= 0 and int(n) == n else None,
            "observation": {"value": estimate, "on": now},
        }
        if p in future and future[p] != value:
            raise ValueError("conflicting earnings forecast")
        future[p] = value
    return (
        history,
        [future[p] for p in PERIODS if p in future],
        last_split(r.get("defaultKeyStatistics") or {}),
    )


def apply(item, doc, payload, now):
    # Parse completely before mutating retained history. This is not filed GAAP EPS.
    history, future, split_witness = parse(doc["symbol"], payload, now)
    previous_witness = item.get("lastSplitWitness")
    if split_witness:
        if (
            not previous_witness
            or split_witness.get("day", "") >= previous_witness.get("day", "")
            or split_witness.get("invalid")
        ):
            item["lastSplitWitness"] = split_witness
    old = {q["sourceEnd"]: q for q in item.get("quarters", [])}
    prior = {f["end"]: f for f in item.get("next", []) if f["period"] in ("0q", "+1q")}
    splits = split_view(doc, item.get("lastSplitWitness"))
    for end, (actual, estimate) in history.items():
        if end not in old:
            q = old[end] = {"sourceEnd": end, "firstSeen": now, "observations": {}}
            before = prior.get(end)
            # Preserve an earlier *observed forward* snapshot, but do not claim that a
            # delayed feed was truly pre-announcement. Imported history is not PIT.
            before_on = (before or {}).get("observation", {}).get("on")
            if before and before_on and before_on < now:
                q["lastObservedForward"] = dict(before["observation"])
            if estimate is not None:
                q["observations"]["estimate"] = {"value": estimate, "on": now}
                q["estimateSource"] = "first-seen-with-actual"
            elif "lastObservedForward" in q:
                q["observations"]["estimate"] = dict(q["lastObservedForward"])
                q["estimateSource"] = "observed-forward-before-actual"
            else:
                q["estimateSource"] = "unavailable-at-first-actual"
        q = old[end]
        prev = q["observations"].get("actual")
        if prev is None:
            q["observations"]["actual"] = {"value": actual, "on": now}
        elif actual == prev["value"]:
            q.pop("unresolvedActual", None)
        else:
            norm, _ = adjusted(prev, min(end, q.get("end", end)), splits, now)
            crossed = splits is None or any(
                prev["on"] < d <= now for d in (*splits[0], *splits[1])
            )
            if (
                crossed
                and norm is not None
                and math.isclose(actual, norm, rel_tol=1e-8, abs_tol=1e-8)
            ):
                q.pop("unresolvedActual", None)  # same economics, no earnings revision
            elif crossed:
                if (q.get("unresolvedActual") or {}).get("value") != actual:
                    q["unresolvedActual"] = {
                        "value": actual,
                        "on": now,
                        "reason": "split-basis-unverified",
                    }
                    q.setdefault("unconfirmedObservations", []).append(
                        dict(q["unresolvedActual"])
                    )
            else:
                q.setdefault("actualRevisions", []).append({**prev, "replacedOn": now})
                q["observations"]["actual"] = {"value": actual, "on": now}
                q.pop("unresolvedActual", None)
    item.update(checkedOn=now, quarters=[old[k] for k in sorted(old)], next=future)
    return present(item, doc, now)
