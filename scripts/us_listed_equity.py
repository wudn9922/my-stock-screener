"""Class evidence for live NasdaqTrader rows otherwise excluded as funds/preferreds/units.

No ticker list. Neither the SEC issuer identity nor a last sale identifies the listed
security: match the class, symbol and venue in the SAME iXBRL cover context. These
receipts are for membership only, never ratios, prices or fills for the archive.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from html.parser import HTMLParser
import json
import math
import re
import time
from urllib.error import HTTPError
from urllib.request import Request

from atlas.scripts.sec_edgar_throttle import ArchivesThrottle, configured_agent

MAPPING = "https://www.sec.gov/files/company_tickers_exchange.json"
# The stock selection job must continue if EDGAR is busy. Review missing evidence in
# rotation using its private rolling cache; a refusal stops the whole evidence pass.
CACHE = ".cache/us-listed-classes.json"
MAX_ISSUERS = 8
MAX_SECONDS = 35
REFRESH_DAYS = 14
RECEIPT_DAYS = 42
COVER_BYTES = 4_000_000  # a prefix of the filing; Grupo Cibest's cover starts after 2.7 MB of hidden facts
SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,6}(?:-[A-Z0-9]{1,2})?")
ADR = r"(?:american deposit[ao]ry (?:shares?|receipts?)|\bAD[RS]\b)"
BAD = re.compile(r"%|\b(?:series|warrants?|rights?|etfs?|notes?|debentures?|convertible|mandatory|redeemable|"
                 r"perpetual|cumulative|subordinated|fixed[- ]rate|depositary interests?)\b", re.I)
WITH_PREFERRED = re.compile(ADR + r".*\bpreferred shares?\s*\)?\s*$", re.I)
WITH_UNIT = re.compile(ADR + r",?\s+each representing (?:one|1) unit\s*$", re.I)
FUND = re.compile(r" - closed[- ]end fund$|\bcommon shares? of beneficial interest$", re.I)
ADR_COVER = re.compile(r"\b(?:american deposit[ao]ry (?:shares?|receipts?)|ADSs?|ADRs?)\b", re.I)
CLEAN_UNIT = re.compile(
    r"\bunit(?:\s*\(or a right to receive one unit\))?[, ]+(?:which is |is |each unit )?"
    r"(?:consist(?:s|ing) of|compris(?:ed of|ing)|composed of)\s+(?:one|1) common share"
    r"(?:, no par value,)? and (?:one|1) preferred share(?:, no par value,)?"
    r"(?=\s*(?:[.;)]|of\b|$))", re.I)
# For a GENERIC single-class cover, only a direct definition of all these ADSs
# qualifies. Never borrow another class's underlying shares or an unrelated ratio.
ADS_DEFINITION = re.compile(
    r"(?:(?:each|one) (?:of (?:the|our) )?(?:american deposit[ao]ry (?:share|receipt)|ADS)s? (?:represents?|representing)"
    r"|american deposit[ao]ry (?:shares?|receipts?)\s*[,;:]?\s*each representing)\s+"
    r"(?:one|two|three|four|five|ten|twenty|\d+)(?:\s*\(\d+\))? (?:of (?:our|the) )?"
    r"(preferred|ordinary|common) shares?\b", re.I)
# Form 25 is absent on purpose: exchanges file it whenever a note or preferred issue matures
# (Petrobras 2026-09-25, WhiteHorse 2026-12-14), and a candidate is by definition still in
# today's exchange directory. A delisted class leaves that directory by itself.
WITHDRAWALS = {"N-54C", "15-12B", "15-12G"}
FIELDS = {"security12btitle", "tradingsymbol", "securityexchangename", "entitycentralindexkey", "documenttype"}


def age(day, today):
    try:
        diff = (date.fromisoformat(today) - date.fromisoformat(day)).days
        return diff if diff >= 0 else 10_000
    except (TypeError, ValueError):
        return 10_000


def candidate(name, reason):
    """Derivatives, ETFs, SPACs and ambiguous mixed issues are never relaxed."""
    if not isinstance(name, str) or BAD.search(name):
        return None
    if reason == "fund" and FUND.search(name):
        return "bdc"
    if reason == "preferred" and WITH_PREFERRED.search(name):
        return "preferred-ads"
    if reason == "unit" and WITH_UNIT.search(name):
        return "equity-unit-ads"
    return None


def ticker(raw):
    text = str(raw or "").strip().upper().replace(".", "-").replace("/", "-")
    return text if SYMBOL.fullmatch(text) else None


def venue(raw):
    return {"nyse": "NYSE", "new york stock exchange": "NYSE", "nasdaq": "NASDAQ",
            "nasdaq global select market": "NASDAQ", "nasdaq global market": "NASDAQ",
            "nasdaq capital market": "NASDAQ", "nasdaq stock market llc": "NASDAQ", "nasdaqgs": "NASDAQ", "nasdaqgm": "NASDAQ", "nasdaqcm": "NASDAQ",
            "nyse american": "NYSE American", "nyseamer": "NYSE American"}.get(str(raw or "").strip().lower().removeprefix("the "))


class Cover(HTMLParser):
    """Preserve iXBRL contextRef (including the class dimension) and ignore hidden facts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.stack = []
        self.contexts = defaultdict(lambda: defaultdict(set))
        self.plain = []

    def handle_starttag(self, tag, attrs):
        if tag in ("ix:hidden", "script", "style"):
            self.hidden += 1
        if tag == "ix:nonnumeric":
            a = dict(attrs)
            name = (a.get("name") or "").lower()
            ctx = a.get("contextref")
            ok = name.startswith("dei:") and name.split(":", 1)[1] in FIELDS and ctx and not a.get("continuedat")
            if self.hidden and name not in ("dei:entitycentralindexkey", "dei:documenttype"):
                ok = False
            self.stack.append((ctx, name[4:], []) if ok else None)

    def handle_endtag(self, tag):
        if tag in ("ix:hidden", "script", "style") and self.hidden:
            self.hidden -= 1
        elif tag == "ix:nonnumeric" and self.stack:
            row = self.stack.pop()
            if row:
                ctx, name, bits = row
                text = " ".join("".join(bits).split())
                if text:
                    self.contexts[ctx][name].add(text)

    def handle_data(self, text):
        if not self.hidden:
            self.plain.append(text)
        if self.stack and self.stack[-1]:
            self.stack[-1][2].append(text)


class TableRows(HTMLParser):
    """Read actual rows/cells; never match labels on opposite sides of a table heading."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell = [], None, None
        self.tables, self.open_tables = [], []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
            self.open_tables.append(len(self.tables) - 1)
        if tag == "tr":
            self.row = []
        elif self.row is not None and tag in ("td", "th"):
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            if self.open_tables:
                self.tables[self.open_tables[-1]].append(self.row)
            self.row, self.cell = None, None
        if tag == "table" and self.open_tables:
            self.open_tables.pop()


R1_FIELDS = {"Document Type": "documenttype", "Entity Central Index Key": "entitycentralindexkey",
             "Title of 12(b) Security": "security12btitle", "Security 12b Title": "security12btitle",
             "Security Exchange Name": "securityexchangename", "Trading Symbol": "tradingsymbol"}


def rendered_cover(rows):
    """SEC R1.htm renderer groups each listing in a separate member/heading block."""
    out = defaultdict(lambda: defaultdict(set))
    block = 0
    for row in rows:
        if not row or not row[0]:
            continue
        label = row[0].strip()
        values = {v for v in row[1:] if v}
        # Plain headings such as "Common Stock" and explicit member headings
        # both delimit contexts. Keep [Line Items] inside their member.
        if not values and not label.lower().endswith("[line items]"):
            block += 1
        field = R1_FIELDS.get(label)
        if field and values:
            if len(values) != 1:
                return {}  # dates/values mixed in this cover
            # A fresh issue title also starts a block if the prior one ended.
            if field == "security12btitle" and out[block].get(field):
                block += 1
            out[block][field].update(values)
    return out


def mapped(payload):
    """A security mapped to two CIKs or exchanges is ambiguous, not a membership proof."""
    if not isinstance(payload, dict) or not isinstance(payload.get("fields"), list):
        return {}
    cols = payload["fields"]
    out = defaultdict(set)
    for row in payload.get("data") or ():
        if not isinstance(row, list) or len(row) != len(cols):
            continue
        item = dict(zip(cols, row, strict=True))
        t, ex, cik = ticker(item.get("ticker")), venue(item.get("exchange")), str(item.get("cik", ""))
        if t and ex and re.fullmatch(r"[1-9]\d{0,9}", cik):
            out[t].add((cik.zfill(10), ex))
    return {s: next(iter(v)) for s, v in out.items() if len(v) == 1}


def periodic(sub, cik, symbol, exchange, kind, today):
    if not isinstance(sub, dict) or str(sub.get("cik", "")).zfill(10) != cik:
        return None
    tickers, venues = sub.get("tickers"), sub.get("exchanges")
    if not isinstance(tickers, list) or not isinstance(venues, list) or len(tickers) != len(venues):
        return None
    if [(ticker(t), venue(v)) for t, v in zip(tickers, venues, strict=True)].count((symbol, exchange)) != 1:
        return None
    recent = (sub.get("filings") or {}).get("recent") or {}
    keys = ("form", "fileNumber", "filingDate", "accessionNumber", "primaryDocument")
    if not all(isinstance(recent.get(k), list) for k in keys) or len({len(recent[k]) for k in keys}) != 1:
        return None
    rows = sorted(zip(*(recent[k] for k in keys), strict=True), key=lambda r: r[2], reverse=True)
    forms = {"10-Q", "10-K"} if kind == "bdc" else {"20-F"}
    for form, file_no, day, acc, doc in rows:
        if form in WITHDRAWALS and (kind == "bdc" or form != "N-54C"):
            return None
        if form not in forms:
            continue
        if (age(day, today) > (185 if kind == "bdc" else 465)
                or not re.fullmatch(r"\d{1,4}-\d{4,7}", str(file_no))
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", str(acc))
                or not re.fullmatch(r"[A-Za-z0-9_-]+\.html?", str(doc), re.I)):
            return None
        # Some BDCs also report under a 001- number. In that case the
        # current report itself must explicitly attest to the issuer's BDC election.
        return {"cik": cik, "form": form, "fileNumber": file_no, "filed": day, "accession": acc, "document": doc}
    return None


BDC_ELECTION = re.compile(
    r"\b(?:we (?:are|operate as|were formed)|the company (?:is|operates as|was formed))\b[^.!?]{0,260}"
    r"\b(?:has|have) elected to be regulated as a business development company under the "
    r"(?:investment company act|1940 act)", re.I)


def verified_title(contexts, primary, receipt, symbol, exchange, kind):
    all_contexts = contexts.values()
    if kind == "bdc" and not str(receipt.get("fileNumber", "")).startswith("814-") and not BDC_ELECTION.search(primary):
        return None
    ciks = {v.zfill(10) for c in all_contexts for v in c.get("entitycentralindexkey", ())}
    forms = {v for c in all_contexts for v in c.get("documenttype", ())}
    if ciks != {receipt["cik"]} or forms != {receipt["form"]}:
        return None
    matched = [c for c in all_contexts if symbol in {ticker(t) for t in c.get("tradingsymbol", ())}]
    titles = set()
    for c in matched:
        if ({ticker(t) for t in c["tradingsymbol"]} != {symbol}
                or {venue(v) for v in c.get("securityexchangename", ())} != {exchange}
                or len(c.get("security12btitle", ())) != 1):
            return None
        titles.update(c["security12btitle"])
    if len(titles) != 1:
        return None
    title = titles.pop()
    if BAD.search(re.sub(r"\(or a right to receive one unit\)", "", title, flags=re.I)):
        return None
    if kind == "bdc":
        return title if re.match(r"^(?:class [a-z0-9]+ )?common (?:shares?|stock)\b", title, re.I) else None
    if not ADR_COVER.search(title):
        return None
    if kind == "preferred-ads":
        if re.search(r"\bpreferred (?:dividend )?shares?\b", title, re.I):
            return title
        # e.g. a 20-F footnote defines the only NYSE-traded ADS. More than
        # one listed class or conflicting definitions means no attribution.
        listed = {ticker(v) for c in all_contexts for v in c.get("tradingsymbol", ())
                  if c.get("securityexchangename")}
        defs = {d.casefold() for d in ADS_DEFINITION.findall(primary)}
        return title if listed == {symbol} and defs == {"preferred"} else None
    if kind == "equity-unit-ads":
        if CLEAN_UNIT.search(title):
            return title
        # Exact definition in the same filing, only when there is a single
        # traded security; no unrelated "unit" elsewhere can qualify.
        listed = {ticker(v) for c in all_contexts for v in c.get("tradingsymbol", ()) if c.get("securityexchangename")}
        clause = re.search(r"american deposit[ao]ry shares?, each representing (?:one|1) (unit.{0,260})",
                           primary, re.I)
        return title if listed == {symbol} and clause and CLEAN_UNIT.match(clause[1]) else None
    return None


def printed_ads(rows, contexts, receipt, symbol, exchange, kind):
    """Printed 20-F cover may state a class more precisely than its tagged title.

    The Petrobras cover, for example, explicitly lists the pair PBR/PBRA against
    TWO identified ADS types, while it tags only PBR. Match that list only for an
    exchange directory issue explicitly identifying its own preferred underlying.
    """
    if kind not in ("preferred-ads", "equity-unit-ads") or receipt["form"] != "20-F":
        return None
    ciks = {v.zfill(10) for c in contexts.values() for v in c.get("entitycentralindexkey", ())}
    forms = {v for c in contexts.values() for v in c.get("documenttype", ())}
    if ciks != {receipt["cik"]} or forms != {"20-F"}:
        return None
    titles, header = set(), False
    for raw in rows:
        cells = [v.strip() for v in raw if v.strip()]
        if not cells:
            continue
        if not header:
            desc = " ".join(cells).lower()
            header = "trading symbol" in desc and "exchange" in desc and ("class" in desc or "security" in desc)
            continue
        if len(cells) != 3 or venue(cells[2]) != exchange:
            continue
        title, symbols = cells[:2]
        # No ordinary pref, note or receipt carrying a bond, coupon, warrant or subscription right.
        if not ADR_COVER.search(title) or BAD.search(re.sub(r"\(or a right to receive one unit\)", "", title, flags=re.I)):
            continue
        aliases = {v.strip().upper() for v in symbols.split("/")}
        direct = ticker(symbols) == symbol
        root, _, cls = symbol.partition("-")
        pair = bool(cls and aliases == {root, root + cls})
        if not direct and not pair:
            continue
        if ((kind == "preferred-ads" and re.search(r"represent(?:s|ing) (?:one|two|four|twenty|\d+) preferred shares?\b", title, re.I))
                or (kind == "equity-unit-ads" and direct and CLEAN_UNIT.search(title))):
            titles.add(title)
    return next(iter(titles)) if len(titles) == 1 else None


def class_title(html, receipt, symbol, exchange, kind, *, primary_html=""):
    cover = Cover()
    cover.feed(primary_html or html)
    primary = " ".join(" ".join(cover.plain).split())
    table = TableRows()
    table.feed(html)
    contexts = rendered_cover(table.rows)
    primary_table = TableRows()
    primary_table.feed(primary_html)
    for facts in (contexts, cover.contexts):
        title = verified_title(facts, primary, receipt, symbol, exchange, kind)
        if title:
            return title
        in_tables = {t for table in primary_table.tables
                     if (t := printed_ads(table, facts, receipt, symbol, exchange, kind))}
        if len(in_tables) == 1:
            return next(iter(in_tables))
    return None


# "Ares Capital Corporation" against "Eaton Vance Tax-Managed Income Fund": most candidates are
# ordinary closed-end funds. The name only orders the queue; it never proves anything.
FUND_NAME = re.compile(r"\b(?:funds?|trust|municipals?)\b", re.I)
RETRY_DAYS = 3


def queue_rank(symbol, security, row, today):
    """Renew a proven stock before its receipt lapses, then unreviewed likely issuers, then the rest.

    A few hundred funds share eight reviews a night, more than one receipt's lifetime. In plain
    rotation a proven stock would drop out of the roster until its next turn. A renewal tried in
    the last days waits its turn, so one unreadable filing cannot block the queue every night.
    """
    attempted, checked = row.get("attempted") or "", row.get("checked") or ""
    renew = bool(row.get("proof")) and age(attempted, today) >= RETRY_DAYS
    name = re.sub(r" - closed[- ]end fund$", "", security[0], flags=re.I)
    return (not renew, max(attempted, checked), security[2] == "bdc", bool(FUND_NAME.search(name)), symbol)


def resolve(candidates, today, state, get, *, seconds=MAX_SECONDS, monotonic=time.monotonic, log=None):
    """Bound the whole evidence lookup. Same-day repeated runs don't re-fetch known results."""
    deadline = monotonic() + seconds
    cache = state.setdefault("classes", {}) if isinstance(state, dict) else None
    if not isinstance(cache, dict):
        return {}
    current = {}
    if not candidates:
        return current
    for s, r in list(cache.items()):
        if s not in candidates or not isinstance(r, dict) or r.get("security") != list(candidates[s]):
            del cache[s]
    pending = sorted((s for s in candidates if age(cache.get(s, {}).get("checked"), today) >= REFRESH_DAYS),
                     key=lambda s: queue_rank(s, candidates[s], cache.get(s, {}), today))
    try:
        if pending and get and monotonic() < deadline:
            mapping = mapped(json.loads(get(MAPPING, 1_500_000, deadline)))
            if not mapping:
                raise ValueError("unavailable SEC security mapping")
            for s in pending[:MAX_ISSUERS]:
                if monotonic() >= deadline:
                    break
                name, ex, kind = candidates[s]
                # Bound a single bad issuer without starving subsequent sessions.
                cache.setdefault(s, {"security": [name, ex, kind]})["attempted"] = today
                receipt = None
                hit = mapping.get(s)
                if hit and hit[1] == ex:
                    cik = hit[0]
                    sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik}.json", 3_000_000, deadline))
                    receipt = periodic(sub, cik, s, ex, kind, today)
                    if receipt:
                        folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{receipt['accession'].replace('-', '')}"
                        try:
                            rendered = get(f"{folder}/R1.htm", 300_000, deadline).decode("utf-8", errors="replace")
                        except HTTPError as err:
                            if err.code != 404:
                                raise
                            rendered = ""
                        title = class_title(rendered, receipt, s, ex, kind)
                        if not title and monotonic() < deadline:
                            try:
                                body = get(f"{folder}/{receipt['document']}", COVER_BYTES, deadline)
                            except HTTPError as err:
                                if err.code != 404:
                                    raise
                                body = b""
                            title = class_title(rendered, receipt, s, ex, kind,
                                                primary_html=body.decode("utf-8", errors="replace"))
                        receipt = {**receipt, "title": title} if title else None
                cache[s] = {"security": [name, ex, kind], "checked": today, "proof": receipt}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Log only the class/status: an HTTP exception string may contain a URL.
        if log:
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            log(f"SEC listing evidence stopped ({reason}); retaining unexpired receipts.")
    for s, r in cache.items():
        proof = r.get("proof")
        if (isinstance(proof, dict) and proof.get("title") and proof.get("form") in ("20-F", "10-K", "10-Q")
                and re.fullmatch(r"\d{10}", str(proof.get("cik"))) and proof.get("fileNumber")
                and re.fullmatch(r"\d{10}-\d{2}-\d{6}", str(proof.get("accession"))) and age(r.get("checked"), today) < RECEIPT_DAYS
                and age(proof.get("filed"), today) <= (185 if candidates[s][2] == "bdc" else 465)):
            current[s] = {**proof, "name": candidates[s][0], "exchange": candidates[s][1],
                          "kind": candidates[s][2], "checked": r["checked"]}
    return current


def network_get():
    try:
        opener = ArchivesThrottle.network().opener(configured_agent())
    except ValueError:
        return None

    def get(url, limit, deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        with opener(Request(url), timeout=max(.1, min(5., left))) as response:
            data = response.read(limit + 1)
            if len(data) > limit and not url.lower().endswith((".html", ".htm")):
                raise ValueError("large SEC response")
            return data[:limit]
    return get


# USD per day: use a prior 20-session average, not one exceptional print. Watch
# for 14 calendar days; never rank or publish quotes for these names as stocks.
HIGH_DOLLAR_VOLUME = 10_000_000
WATCH_DAYS = 14


def watch_candidates(previous, fields, listing, today):
    old = (previous or {}).get("markets", {}).get("US", {})
    if old.get("scope") != "full" or age(old.get("asOf"), today) > WATCH_DAYS:
        return {}
    result = {}
    for sym, seen in (old.get("rosterWatch") or {}).items():
        if ticker(sym) == sym and sym not in listing and age(seen, today) <= WATCH_DAYS:
            result[sym] = seen
    for row in old.get("rows") or ():
        if not isinstance(row, list):
            continue
        f = dict(zip(fields, row, strict=False))
        sym, day, value = f.get("symbol"), f.get("asOf"), f.get("turnover20")
        if (isinstance(sym, str) and ticker(sym) == sym and sym not in listing and day == old.get("asOf")
                and age(day, today) <= WATCH_DAYS and type(value) in (int, float) and math.isfinite(value)
                and value >= HIGH_DOLLAR_VOLUME):
            result[sym] = day
    return dict(sorted(result.items()))


def still_quoted(watched, bars, as_of):
    return [s for s, seen in watched.items() if isinstance(as_of, str) and as_of > seen
            and (q := bars.get(s)) and q.get("date") == as_of
            and q.get("quoteType") == "EQUITY" and q.get("symbol") == s
            and type(q.get("close")) in (int, float) and math.isfinite(q["close"]) and q["close"] > 0
            and type(q.get("volume")) in (int, float) and math.isfinite(q["volume"]) and q["volume"] > 0]
