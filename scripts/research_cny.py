"""USD/CNY quality evidence and an independent, single-price ECB reference."""
from datetime import date, time, timedelta, timezone
from http.client import HTTPException
import math
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from dateutil.easter import easter
from research_freshness import cny_market_session, world_next_session
from research_io import SourceError, meta, retain
from scripts.http_fetch import get_bytes

ECB_SOURCE = "European Central Bank (ECB)"
ECB_PUBLIC_URL = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"
ECB_XML = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
ECB_METHOD = "ecb-eur-cross"
ECB_ZONE = ZoneInfo("Europe/Berlin")
ECB_NS = {"fx": "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"}


def target_session(day):
    # https://www.ecb.europa.eu/press/pr/date/2000/html/pr001214_4.en.html
    sunday = easter(day.year)
    return (day.weekday() < 5 and (day.month, day.day) not in {(1, 1), (5, 1), (12, 25), (12, 26)}
            and (day - sunday).days not in (-2, 1))


def ecb_due_day(now):
    local = now.astimezone(ECB_ZONE)
    day = local.date() - timedelta(days=local.time() < time(16))
    while not target_session(day):
        day -= timedelta(days=1)
    return day


def ecb_cross_rates(body, due):
    try:
        root = ElementTree.fromstring(body)
        if root.tag != "{http://www.gesmes.org/xml/2002-08-01}Envelope":
            raise ValueError("Unexpected ECB namespace")
        seen, rows = set(), []
        cutoff = due - timedelta(days=90)
        for packet in root.findall("fx:Cube/fx:Cube", ECB_NS):
            raw_day = packet.attrib["time"]
            day = date.fromisoformat(raw_day)
            if raw_day != day.isoformat() or day in seen:
                raise ValueError("Invalid/duplicate ECB observation date")
            seen.add(day)
            if not cutoff <= day <= due:
                continue
            if not target_session(day):
                raise ValueError("Unexpected TARGET-closed session")
            rates = {}
            for value in packet.findall("fx:Cube", ECB_NS):
                currency = value.attrib["currency"]
                if currency not in ("CNY", "USD"):
                    continue
                rate = float(value.attrib["rate"])
                if currency in rates or not math.isfinite(rate) or rate <= 0:
                    raise ValueError("Invalid/duplicate ECB reference currency")
                rates[currency] = rate
            cross = rates["CNY"] / rates["USD"]
            if not math.isfinite(cross) or cross <= 0:
                raise ValueError("Invalid EUR cross rate")
            rows.append([raw_day, cross])
        if not rows:
            raise ValueError("ECB reference set is empty")
        return sorted(rows)
    except (ElementTree.ParseError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SourceError("ECB 參考匯率資料不完整或無法核對。") from exc


def fetch_ecb_xml():
    # Official linked machine-readable download; no account, scraping, or paid fallback.
    return get_bytes(ECB_XML, timeout=12, max_bytes=256_000,
                     user_agent="my-stock-screener/1.0 (+https://github.com/wudn9922/my-stock-screener)")


def ecb_cny_reference(previous, now, fetch):
    due = ecb_due_day(now)
    prior = previous if previous and previous.get("basis") == ECB_METHOD and previous.get("history") else None
    if prior and prior.get("asOf") == due.isoformat() and prior.get("status") == "ok":
        return prior  # Same eligible TARGET day; no second scheduled download.
    try:
        rows = ecb_cross_rates(fetch(), due)
        asof = rows[-1][0]
        if prior and asof <= prior["asOf"] and asof < due.isoformat():
            raise SourceError(f"ECB 尚未公布 {due.isoformat()} 參考匯率，沿用上次資料。")
        # A late release may nevertheless advance our previous observation. Keep
        # previously verified ECB dates omitted by a later download in the same
        # rolling window. Never invent a TARGET date or insert a Yahoo close.
        if prior:
            cutoff = (due - timedelta(days=90)).isoformat()
            combined = {day: value for day, value in prior["history"] if cutoff <= day <= asof}
            combined.update(rows)
            rows = [[day, combined[day]] for day in sorted(combined)]
        return {
            **meta(ECB_SOURCE, ECB_PUBLIC_URL, asof, fetched=now.astimezone(timezone.utc).isoformat(),
                   status="ok" if asof == due.isoformat() else "stale",
                   reason=None if asof == due.isoformat() else f"ECB 尚未公布 {due.isoformat()} 參考匯率。"),
            "basis": ECB_METHOD, "unit": "CNY/USD", "history": rows,
        }
    except (SourceError, OSError, HTTPException, ValueError) as exc:
        reason = str(exc) if isinstance(exc, SourceError) else "ECB 參考匯率暫時無法取得。"
        return {**retain(prior, ECB_SOURCE, ECB_PUBLIC_URL, reason),
                "basis": ECB_METHOD, "unit": "CNY/USD"}


def cny_stagnation(archived, fresh, previous):
    """Dates that repeat the previous session's entire OHLC (equal closes alone are normal).

    The detector may also inspect rejected dates from the previous run, but never
    writes synthetic bars or substitutes the ECB cross rate as market data.
    """
    observed = {row[0]: row[:5] for row in fresh}
    tail = previous.get("stagnantTail")
    if tail:
        observed.setdefault(tail[0], tail)
    # Archived values, even when rejected from the view, remain immutable.
    observed.update((row[0], row[:5]) for row in archived)
    dates = set(previous.get("stagnantDates", []))
    last = None
    for day, row in sorted(observed.items()):
        session = date.fromisoformat(day)
        if not cny_market_session(session):
            continue
        # The full OHLC must match at the source precision. FX volume is not
        # reported consistently (0 versus null) and provides no proof either way.
        if (last and date.fromisoformat(last[0]) < session
                and world_next_session(date.fromisoformat(last[0]), cny_market_session) == session
                and row[1:] == last[1:]):
            # The first print is a genuine quote; only its unchanged repeats are doubtful.
            dates.add(day)
        last = row
    return sorted(dates), observed.get(max(dates)) if dates else None
