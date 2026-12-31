"""Read only original SEC DEI cover facts, their instant, class, unit and CIK. No annual weighted shares."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from scripts import us_market_cap_basis as b

DEI = {"documenttype", "entitycentralindexkey", "security12btitle", "tradingsymbol", "entitycommonstocksharesoutstanding"}
AXIS = {"us-gaap:statementclassofstockaxis", "srt:statementclassofstockaxis", "us-gaap:classofstockaxis"}


def primary_url(cik, accession):
    base = b.source(cik, accession)
    return base.rsplit("/", 1)[0] + "/" + accession + ".txt" if base else None


class Inline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ctx, self.unit, self.fact = None, None, None
        self.capture = None
        self.contexts, self.units, self.facts = {}, {}, []
        self.buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        name = tag.rsplit(":", 1)[-1]
        if tag == "xbrli:context":
            self.ctx = {"id": a.get("id"), "members": []}
        elif tag == "xbrli:unit":
            self.unit = a.get("id")
        elif self.ctx is not None and name in ("identifier", "instant", "startdate", "enddate", "explicitmember", "typedmember") or self.unit and name == "measure":
            self.capture, self.buf = (name, a), []
        elif tag in {"ix:nonfraction", "ix:nonnumeric"}:
            tax, _, metric = a.get("name", "").lower().partition(":")
            if tax == "dei" and metric in DEI:
                self.fact = (metric, a, [])

    def handle_data(self, value):
        if self.capture:
            self.buf.append(value)
        if self.fact:
            self.fact[2].append(value)

    def handle_endtag(self, tag):
        name = tag.rsplit(":", 1)[-1]
        if self.capture and name == self.capture[0]:
            text, a = " ".join("".join(self.buf).split()), self.capture[1]
            if name == "measure" and self.unit:
                self.units.setdefault(self.unit, []).append(text.lower())
            elif self.ctx is not None:
                if name in ("explicitmember", "typedmember"):
                    self.ctx["members"].append((a.get("dimension", "").lower(), text))
                else:
                    self.ctx[name] = text
            self.capture = None
        if tag == "xbrli:context" and self.ctx is not None:
            self.contexts[self.ctx["id"]] = self.ctx
            self.ctx = None
        elif tag == "xbrli:unit":
            self.unit = None
        elif self.fact and tag in {"ix:nonfraction", "ix:nonnumeric"}:
            metric, attrs, values = self.fact
            self.facts.append((metric, attrs, " ".join("".join(values).split())))
            self.fact = None


def ads_equivalent(body, points, title):
    """A title alone does not tell whether DEI is per ordinary share or per ADS. Require the cover's
    stated total ordinary shares, ordinary shares on deposit, actual ADS count and explicit ratio to agree.
    """
    plain = " ".join(re.sub(r"<[^>]+>", " ", body[:600_000]).split())
    match = re.search(r"As of ([A-Za-z]+ \d{1,2}, \d{4}), ([\d,]+) ordinary shares[^.;]{0,120}"
                      r"(?:were|are) outstanding, of which ([\d,]+) ordinary shares[^.;]{0,80}"
                      r"(?:form of|represented by) ([\d,]+) (?:American Depositary Shares|ADSs?)"
                      r"[^.;]{0,90}?each representing (\d+) ordinary shares", plain, re.IGNORECASE)
    if not match or not re.search(r"American Depositary", title, re.IGNORECASE):
        return None
    from scripts.us_market_cap_covers import filed_date
    day = filed_date(match[1])
    total, held, ads, ratio = [int(v.replace(",", "")) for v in match.groups()[1:]]
    title_ratios = re.findall(r"each (?:representing|represents) (\d+) ordinary shares?", title, re.IGNORECASE)
    if (any(int(n) != ratio for n in title_ratios) or ratio <= 0 or not 0 < held <= total or ads * ratio != held or points != {(day, total)}
            or re.search(r"class [a-z] (?:ordinary|common)", match[0], re.IGNORECASE)):
        return None
    return day, total / ratio, ratio


def filed_issuer(body, filing, tickers):
    from scripts import us_market_cap_covers as covers
    cik, acc, filed = (filing[k] for k in ("cik", "accession", "filed"))
    p = Inline()
    p.feed(body)
    slots = defaultdict(lambda: defaultdict(set))
    forms = set()
    for metric, attrs, value in p.facts:
        ctx = p.contexts.get(attrs.get("contextref"))
        if not ctx or ctx.get("identifier", "").lstrip("0") != cik.lstrip("0"):
            continue
        dims = ctx["members"]
        if len(dims) > 1 or dims and dims[0][0] not in AXIS:
            if metric == "entitycommonstocksharesoutstanding" and re.search(r"[1-9]", value):
                return None  # do not silently lose an unclassified positive class
            continue
        member = dims[0][1] if dims else ""
        if metric == "documenttype":
            forms.add(value)
        elif metric in {"security12btitle", "tradingsymbol"}:
            slots[member][metric].add(value)
        elif metric == "entitycommonstocksharesoutstanding":
            when = ctx.get("instant")
            if not b.day(when) or when > filed or p.units.get(attrs.get("unitref")) != ["xbrli:shares"]:
                return None
            if attrs.get("sign") == "-" or not re.fullmatch(r"[\d,]+(?:\.\d+)?", value):
                return None
            try:
                scale = int(attrs.get("scale", "0"))
                if not -4 <= scale <= 9:
                    return None
                quantity = Decimal(value.replace(",", "")) * Decimal(10) ** scale
            except (ValueError, InvalidOperation):
                return None
            if quantity != int(quantity):
                return None
            slots[member]["points"].add((when, int(quantity)))
    if len(forms) != 1 or not forms <= covers.FORMS:
        return None
    dated = {d for slot in slots.values() for d, n in slot["points"] if n > 0}
    if len(dated) != 1:
        return None
    date = next(iter(dated))
    # Company-wide market value per listed ADS, not a US float cap, and never an EPS estimate.
    if len(tickers) == 1:
        symbol = next(iter(tickers))
        listed = [v for v in slots.values() if any(covers.resolve_symbol(sym, tickers) == symbol for sym in v["tradingsymbol"])]
        if len(listed) == 1 and len(listed[0]["security12btitle"]) == 1:
            dates_counts = {q for v in slots.values() for q in v["points"] if q[1] > 0}
            proven = ads_equivalent(body, dates_counts, next(iter(listed[0]["security12btitle"])))
            if proven:
                day, n, ratio = proven
                obs = {"cik": cik, "accession": acc, "filed": filed, "date": day, "url": primary_url(cik, acc),
                       "classes": {symbol: n}, "complete": True, "ads": True, "ordinaryPerAds": ratio}
                return obs if b.admissible(obs, filed) else None
    rows = [["^", date], ["Entity Central Index Key", cik], ["Document Type", next(iter(forms))]]
    for member, slot in slots.items():
        label = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", member.rsplit(":", 1)[-1]) or "Entity"
        rows.append([label + " [Member]"])
        for metric, name in (("security12btitle", "Title of 12(b) Security"), ("tradingsymbol", "Trading Symbol")):
            rows.extend([name, x] for x in sorted(slot[metric]))
        for d, n in slot["points"]:
            if d == date:
                rows.append(["Entity Common Stock, Shares Outstanding", str(n)])
    obs, _ = covers.cover_rows(rows, filing, tickers)
    if not obs:
        return None
    obs["url"] = primary_url(cik, acc)
    # Subsidiary exchangeable shares are not automatically economically identical or priced in USD (e.g. TAP).
    plain = " ".join(re.sub(r"<[^>]+>", " ", body[:600_000]).split()).lower()
    if "exchangeable shares" in plain and "subsidiary" in plain:
        obs["complete"] = False
    return obs
