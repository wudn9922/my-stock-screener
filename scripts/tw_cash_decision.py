"""Normalize government-licensed TWSE/TPEx ex-rights disclosures. No price inference.

Inputs are the government-listed CSV files (or TWSE's same official OpenAPI).
TWT49U archive, public mirrors and unofficial dividend feeds are not used.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from io import StringIO
import re
from zoneinfo import ZoneInfo

from breakout_alert.cash_dividend_basis import CashAction, SessionBook

TWSE_ANNOUNCEMENTS = "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL"
TWSE_REFERENCE = "https://www.twse.com.tw/exchangeReport/TWT84U?response=open_data"
TPEX_ANNOUNCEMENTS = "https://www.tpex.org.tw/web/stock/exright/preAnnounce/prepost_result.php?l=zh-tw&o=data"
TPEX_REFERENCE = "https://www.tpex.org.tw/web/stock/exright/dailyquo/exDailyQ_result.php?l=zh-tw&o=data"
LICENSE = "https://data.gov.tw/license"
ORIGINS = {"TWSE": "data.gov.tw:89748+11873", "TPEX": "data.gov.tw:11634+11633"}
ID = re.compile(r"[0-9]{4,6}[A-Z]?")
# Market-wide sheets also list securities we never adjust, e.g. preferred share 2887Z1.
LISTED = re.compile(r"[0-9]{4}[0-9A-Z]{0,4}")
TZ = ZoneInfo("Asia/Taipei")


def flat(v):
    return str("" if v is None else v).strip().removeprefix('="').removesuffix('"').strip()


def number(v):
    s = flat(v).replace(",", "")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def session_date(v):
    s = flat(v)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return date.fromisoformat(s)
    m = (re.fullmatch(r"(\d{3})(\d{2})(\d{2})", s) or
         re.fullmatch(r"(\d{3})[-./年]([01]?\d)[-./月]([0-3]?\d)日?", s))
    if not m:
        raise ValueError("unrecognized exchange date")
    return date(int(m[1]) + 1911, int(m[2]), int(m[3]))


def known_code(value, message):
    """The code, or None for a listed security outside our symbol format. Anything else is a broken source."""
    code = flat(value)
    if ID.fullmatch(code):
        return code
    if LISTED.fullmatch(code):
        return None
    raise ValueError(f"{message}: {code[:12]!r}")


def csv_rows(text, required):
    """Preambles/Excel symbol quoting permitted; HTML, duplicate headings, truncated rows are not."""
    if text.lstrip().startswith("<"):
        raise ValueError("not a government CSV")
    reader = csv.reader(StringIO(text.lstrip("\ufeff")), strict=True)
    for fields in reader:
        head = [flat(k) for k in fields]
        if set(required) <= set(head):
            break
    else:
        raise ValueError("exchange source columns unavailable")
    if len(head) != len(set(head)):
        raise ValueError("ambiguous CSV headings")
    rows = []
    for fields in reader:
        if not fields or not any(f.strip() for f in fields):
            continue
        if len(fields) != len(head):
            raise ValueError("incomplete CSV row")
        rows.append(dict(zip(head, map(flat, fields), strict=True)))
    if not rows:
        raise ValueError("empty source is not proof of no events")
    return rows


def ordinary_tick(price):
    # TWSE common shares only (not ETFs, warrants, ADRs or substituted prices).
    for ceiling, tick in ((10, ".01"), (50, ".05"), (100, ".1"), (500, ".5"), (1000, "1")):
        if price < ceiling:
            return Decimal(tick)
    return Decimal(5)


def notices(rows, venue, day):
    if not rows:
        raise ValueError("source calendar unavailable")
    out = {}
    keys = (("Code", "Date", "Exdividend", "CashDividend") if venue == "TWSE"
            else ("股票代號", "除權息日期", "除權息", "現金股利"))
    for row in rows:
        code, ex, action, amt = (flat(row[k]) for k in keys)
        if known_code(code, "invalid symbol in ex-date calendar") is None:
            continue
        ex_day = session_date(ex)
        if ex_day != day:
            continue
        kind = action.replace("除", "").replace(" ", "")
        # Only a positive named-only rights report with cash explicitly 0 is
        # evidence of no cash. Blank or unknown is never 0.
        if kind not in ("權", "息", "權息", "息權"):
            kind = "?"
        item = (kind, number(amt))
        if code in out:
            # We do not know whether duplicates are cumulative or corrective.
            raise ValueError(f"repeated same-day ex-date notice: {code}")
        out[code] = item
    return out


def action(symbol, amount, kind, before=None, ref=None, prev=None,
           *, origin, reference_kind="ex_reference", tick=None):
    return CashAction(symbol, amount, before, ref, prev, origin, "TWD",
                      kind=kind, reference_kind=reference_kind, tick=tick)


def twse_book(day, previous, when, announced, reference, ordinary, *, delayed_slot=False):
    """Use TWSE's two independent free feeds. No TWT49U subscription.

    Only a true traded prior-session close is accepted (never auction substitutes).
    This initial adapter leaves simultaneous rights pending even where the core
    could do the math: the auction benchmark is not the full ex-rights reference.
    """
    _check_clock(day, previous, when, delayed_slot=delayed_slot)
    plans = notices(announced, "TWSE", day)
    mapping = {}
    last_trade = []
    for row in reference:
        code = known_code(row["證券代號"], "invalid reference symbol")
        if code is None:
            continue
        if code in mapping:
            raise ValueError(f"repeated reference symbol: {code}")
        try:
            traded = session_date(row["最近成交日"])
        except ValueError:
            # Never traded, or a placeholder. This one stays unproved; if the whole
            # column were unreadable, the expected-session check below refuses the sheet.
            traded = None
        if traded:
            last_trade.append(traded)
        mapping[code] = (number(row["前日收盤價"]), number(row["本日開盤競價基準"]), traded)
    # Before today's opening, a reference sheet whose latest traded session is
    # not yesterday is not current. Require the extensive all-market sheet, not
    # an isolated stock query pretending to certify no action elsewhere.
    if not ordinary or len(set(ordinary) & set(mapping)) * 10 < len(ordinary) * 9:
        raise ValueError("incomplete common-share benchmark coverage")
    if not last_trade or max(last_trade) != previous:
        raise ValueError(f"opening benchmark not from the expected session: {max(last_trade, default=None)}, expected {previous}")
    events, unchanged = [], set()
    for code in sorted(set(plans) | (set(ordinary) & set(mapping))):
        symbol = code + ".TW"
        pre, official, traded = mapping.get(code, (None, None, None))
        info = plans.get(code)
        if info is None:
            if code in ordinary and traded == previous and pre and pre == official:
                unchanged.add(symbol)
            continue
        flag, cash = info
        verified_range = code in ordinary and traded == previous and pre and official
        if flag == "權" and cash == 0:
            events.append(action(symbol, cash, "rights_only", origin=ORIGINS["TWSE"]))
        elif verified_range and flag == "息" and cash and pre > cash:
            events.append(action(symbol, cash, "cash", pre, official, traded, origin=ORIGINS["TWSE"],
                                 reference_kind="auction", tick=ordinary_tick(pre - cash)))
        else:
            events.append(action(symbol, cash, "pending", origin=ORIGINS["TWSE"]))
    return SessionBook("TWSE", day, when, False, tuple(events), frozenset(unchanged))


def tpex_book(day, previous, when, announced, reference, prior_closes, *, delayed_slot=False):
    """Explicit ex-date/amount from 11634 + 11633, independently validate the
    stock's last actual traded close in original pre-ex share units. Empty TPEx
    event lists on a normal session do NOT establish market-wide coverage.
    """
    _check_clock(day, previous, when, delayed_slot=delayed_slot)
    plans = notices(announced, "TPEX", day)
    mapping = {}
    for row in reference:
        code, dt = known_code(row["代號"], "invalid TPEx symbol"), session_date(row["除權息日期"])
        if code is None or dt != day:
            continue
        if code in mapping:
            raise ValueError("duplicate TPEx reference")
        mapping[code] = row
    events = []
    for code in sorted(set(plans) | set(mapping)):
        sym, row = code + ".TWO", mapping.get(code)
        kind, cash = plans.get(code, ("?", None))
        if not row:
            events.append(action(sym, cash, "pending", origin=ORIGINS["TPEX"]))
            continue
        prevdate, last = prior_closes.get(sym, (None, None))
        pre = number(row["除權息前收盤價"])
        ref = number(row["除權息參考價"])
        ref_kind = flat(row["權或息"]).replace("除", "")
        if (kind == "息" and ref_kind == "息" and cash and cash == number(row["息值"]) and
             cash == number(row["現金股利"]) and prevdate == previous and pre and pre == last):
            events.append(action(sym, cash, "cash", pre, ref, prevdate, origin=ORIGINS["TPEX"]))
        elif kind == "權" and ref_kind == "權" and cash == number(row["息值"]) == 0:
            events.append(action(sym, cash, "rights_only", origin=ORIGINS["TPEX"]))
        else:
            events.append(action(sym, cash, "pending", origin=ORIGINS["TPEX"]))
    return SessionBook("TPEX", day, when, False, tuple(events))


def _check_clock(day, previous, when, *, delayed_slot=False):
    if not isinstance(when, datetime) or when.utcoffset() is None or previous >= day:
        raise ValueError("invalid decision date or timestamp")
    local = when.astimezone(TZ)
    # Only the normal morning slot can opt into a late, same-session receipt.
    # Never backdate to 08:35. Existing validation of the effective date and
    # actual preceding traded close still applies, including during the session.
    limit = time(13, 30) if delayed_slot else time(9)
    if local.date() != day or not time(8, 30) <= local.time() < limit:
        raise ValueError("outside the allowed morning collection window")
