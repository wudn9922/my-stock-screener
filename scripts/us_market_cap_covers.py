"""SEC cover tables: bind dei shares to a named listed security and an actual instant, not weighted EPS shares.

Run with --apply only to save a checkpoint. Without --network the command is offline. A supplied directory holds
{accession}/R1.htm, unmodified SEC originals. Production reuses the SEC contact/throttle and at most 24 requests
per existing financials run; no request is made for an accession already reviewed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
from collections import defaultdict
from contextlib import nullcontext
from datetime import date, datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atlas.scripts.sec_edgar_throttle import ArchivesThrottle, configured_agent
from scripts import foreign_eps_covers
from scripts import us_market_cap_basis as basis
from scripts import us_market_cap_inline as inline

TOTAL = re.compile(r"^Entity Common (?:Stock|Shares), Shares Outstanding(?: \(in shares\))?$", re.IGNORECASE)
SIZE = 2_000_000
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}
EXCLUDED = re.compile(r"depositary|preferred|preference|warrant|note due|debenture|units? representing|interest in|rights to", re.IGNORECASE)
ORDINARY = re.compile(r"common stock|common shares?|ordinary shares?", re.IGNORECASE)


class CoverTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.table = 0
        self.rows, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table += 1
        elif self.table and tag == "tr":
            self.row = []
        elif self.row is not None and tag in {"th", "td"}:
            self.cell = []
        elif self.cell is not None and tag == "br":
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "table":
            self.table = max(0, self.table - 1)
        elif tag in {"th", "td"} and self.row is not None and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = self.cell = None

    def handle_data(self, value):
        if self.cell is not None:
            self.cell.append(value)


def filed_date(s):
    if basis.day(s):
        return s
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s.replace(".", ""), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def resolve_symbol(raw, tickers):
    def norm(x):
        return re.sub(r"[.\-/]", "", x).upper()
    hits = [s for s in tickers if norm(s) == norm(raw)]
    return hits[0] if len(hits) == 1 else None


def cover_rows(rows, filing, tickers):
    cik, acc, filed = filing["cik"], filing["accession"], filing["filed"]
    if not basis.source(cik, acc) or not basis.day(filed):
        return None, "invalid-filing"
    ciks, forms, periods = set(), set(), {}
    slots = defaultdict(lambda: {"symbols": set(), "titles": set(), "points": []})
    group, scale = "", 1
    for row in rows:
        if not row:
            continue
        name = " ".join(row[0].split())
        if name.startswith(("- Definition", "Definition ")):
            break
        if all(filed_date(" ".join(v.split())) for v in row):
            # SEC's usual two-line heading: the title spans both lines, so this line starts one column late.
            periods = {i: filed_date(" ".join(v.split())) for i, v in enumerate(row, 1)}
            continue
        vals = [(i, " ".join(v.split())) for i, v in enumerate(row[1:], 1) if v.strip()]
        if "shares in " in name.lower() and not TOTAL.fullmatch(name):
            unit = re.search(r"shares in (thousands|millions|billions)\b", name, re.IGNORECASE)
            if unit:
                scale = {"thousands": 1000, "millions": 10**6, "billions": 10**9}[unit[1].lower()]
        dates = {i: d for i, x in vals if (d := filed_date(x))}
        if (not name or name == "^" or not vals or "ended" in name.lower() or "document and entity" in name.lower()):
            # Headers may have the date in the first cell; share rows must later name the same date column.
            if dates:
                periods = dates
            elif (name and not vals and name not in {"^", "Document and Entity Information - shares"}
                    and not re.search(r"\[(?:line items|axis|table|abstract)\]$", name, re.IGNORECASE)):
                # Includes both "Common Class A [Member]" and unqualified issuer-defined class headings.
                # A later debt/warrant section MUST break the association with the preceding class.
                group = name
            continue
        if name == "Entity Central Index Key":
            ciks.update(str(int(x)) for _, x in vals if x.isdigit())
        elif name == "Document Type":
            forms.update(x for _, x in vals)
        elif name == "Trading Symbol":
            slots[group]["symbols"].update(x for _, x in vals)
        elif name == "Title of 12(b) Security":
            slots[group]["titles"].update(x for _, x in vals)
        elif TOTAL.fullmatch(name):
            for i, v in vals:
                if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", v) or not periods.get(i):
                    return None, "unknown-cover-unit-or-instant"
                slots[group]["points"].append((periods[i], int(v.replace(",", "")) * scale))
    if ciks != {str(int(cik))} or not forms or not forms <= FORMS:
        return None, "issuer-or-form-not-unique"
    classes, all_dates, unpriced, other_counts = {}, set(), [], {}
    for key, slot in slots.items():
        if not slot["symbols"] and slot["points"]:
            name = re.search(r"\bclass\s+([a-z0-9]+)\b", key, re.IGNORECASE)
            if name:
                matches = [group for group in slots.values() if group["symbols"] and any(
                    re.search(r"\bclass\s+" + re.escape(name[1]) + r"\b", title, re.IGNORECASE) for title in group["titles"])]
                if len(matches) == 1:
                    slot["symbols"], slot["titles"] = matches[0]["symbols"].copy(), matches[0]["titles"].copy()
        points = set(slot["points"])
        if not points:
            continue  # an independently named class heading may carry the number
        if len(points) != 1:
            return None, "conflicting-counts-or-dates"
        d, n = next(iter(points))
        if n <= 0:
            continue
        all_dates.add(d)
        titles = slot["titles"]
        symbol = resolve_symbol(next(iter(slot["symbols"])), tickers) if len(slot["symbols"]) == 1 else None
        if not symbol or len(titles) != 1 or not ORDINARY.search(next(iter(titles))) or EXCLUDED.search(next(iter(titles))):
            unpriced.append(key or "unassigned-count")
            if key and not slot["symbols"] and re.search(r"(?:class |stock|share)", key, re.IGNORECASE):
                other_counts[key] = n
            continue
        if symbol in classes and classes[symbol] != n:
            return None, "conflicting-class"
        classes[symbol] = n
    for slot in slots.values():
        if any(ORDINARY.search(t) and not EXCLUDED.search(t) for t in slot["titles"]) and (
                len(slot["symbols"]) != 1 or resolve_symbol(next(iter(slot["symbols"])), tickers) not in classes):
            unpriced.append("unmatched-listed-class")
    if not classes or len(all_dates) != 1:
        return None, "class-or-share-date-unproven"
    obs = {"cik": cik, "accession": acc, "filed": filed, "date": next(iter(all_dates)), "url": basis.source(cik, acc),
               "classes": classes, "complete": not unpriced and set(tickers) == set(classes)}
    if other_counts and len(other_counts) == len(unpriced):
        obs["unlisted"] = other_counts
    return (obs, None) if basis.admissible(obs, filed) else (None, "invalid-observation-date")


def corroborate_exchange(obs, body):
    """Identify an Up-C only from the same *filed* original: named unlisted voting class paired with an equal
    number of common units, exchangeable into the sole listed class on a one-for-one basis. Voting power is not
    economics. Multiple listed classes, historical/conditional or conflicting terms fail closed.
    """
    if obs.get("complete") or not obs.get("unlisted") or len(obs.get("classes", {})) != 1:
        return
    if not re.search(r'name=["\']dei:EntityCentralIndexKey["\'][^>]*>\s*0*' + str(int(obs["cik"]))
                     + r'\s*<', body, re.IGNORECASE):
        return
    paragraphs = (re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", p))).strip()
                  for p in re.split(r"</(?:p|div|tr)>", body, flags=re.IGNORECASE))
    clauses = []
    number_word = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|[0-9]+(?:\.[0-9]+)?)"
    ratios = re.compile(rf"\b({number_word})[- ](?:for|to)[- ]({number_word})\b|\b(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
    for p in paragraphs:
        if len(p) > 2800 or re.search(r"initial(?:ly)?|prior to|formerly|would be|propos|warrants?|as if", p, re.IGNORECASE):
            continue
        if re.search(r"exchang|redeem", p, re.IGNORECASE) and re.search(r"\bunits?\b", p, re.IGNORECASE):
            if re.search(r"class A (?:common (?:shares?|stock) )?(?:or|and/or) (?:class )?B\b", p, re.IGNORECASE):
                return  # destination/consideration depends on the holder (e.g. OWL)
            for match in ratios.finditer(p):
                a, b = (match[1] or match[3]).lower(), (match[2] or match[4]).lower()
                if a not in {"one", "1"} or b not in {"one", "1"}:
                    return  # competing terms (e.g. CVNA's four-to-five LLC conversion)
        clauses.extend(cl for cl in re.split(r"(?<=[.!?])\s+", p) if re.search(r"exchang|redeem", cl, re.IGNORECASE)
                       and re.search(r"one[- ](?:for|to)[- ]one|1[-:]1", cl, re.IGNORECASE)
                       and re.search(r"(?:equivalent|equal|corresponding) number|one (?:corresponding )?share", cl, re.IGNORECASE)
                       and re.search(r"(?:common|LLC|partnership|operating group) units?", cl, re.IGNORECASE)
                       and re.search(r"(?:for|into) (?:a share|shares?|one share) of (?:the |our |[A-Za-z-]+ )?class A", cl, re.IGNORECASE))
    for heading in obs["unlisted"]:
        cls = re.search(r"\bclass\s+([b-z][a-z0-9-]*)\b", heading, re.IGNORECASE)
        if (not cls or not any(re.search(r"\bclass\s+" + re.escape(cls[1]) + r"\b", c, re.IGNORECASE) for c in clauses)):
            return
    obs["exchangeEquivalent"] = next(iter(obs["classes"].values())) + sum(obs["unlisted"].values())
    obs["exchangeUrl"] = inline.primary_url(obs["cik"], obs["accession"])


def pick(report, symbols, clock, observe=None):
    found = {}
    for s in symbols:
        if not re.fullmatch(r"[A-Z0-9-]{1,20}", s):
            continue
        path = report / "financials" / (s + ".json")
        if not path.is_file():
            continue
        doc = json.loads(path.read_text())
        if observe:
            observe(s, doc)
        for section in ("annual", "quarterly"):
            for f in (doc.get(section) or {}).get("epsFiling") or ():
                if not isinstance(f, dict) or f.get("form") not in FORMS or not basis.day(f.get("filed")):
                    continue
                cik, acc = f.get("cik"), f.get("accession")
                if clock < f["filed"] or not basis.source(cik, acc):
                    continue
                key = (str(int(cik)), acc)
                found[key] = {**{k: f[k] for k in ("cik", "accession", "filed")}, "form": f["form"]}
    return sorted(found.values(), key=lambda f: (f["filed"], f["accession"]), reverse=True)


def latest_facts(facts, cik, today, forms=FORMS, since=None):
    """Find candidate original accessions (not class counts!) in the already downloaded SEC bulk ZIP."""
    if not isinstance(facts, dict) or str(facts.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        return []
    units = (facts.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {})
             .get("units", {}).get("shares", []))
    if forms == foreign_eps_covers.FORMS:
        units = list(units)
        for tax, tag in (("ifrs-full", "DilutedEarningsLossPerShare"), ("us-gaap", "EarningsPerShareDiluted")):
            for unit, entries in facts.get("facts", {}).get(tax, {}).get(tag, {}).get("units", {}).items():
                if unit.endswith("/shares"):
                    units.extend(entries)
    picked = {}
    for fact in units:
        day, filed, acc, form = (fact.get(k) for k in ("end", "filed", "accn", "form"))
        if (form in forms and basis.day(day) and basis.day(filed) and day <= filed <= today
                and basis.source(str(cik), acc)
                and ((day >= since and filed >= since) if since is not None else
                     (basis.day(today) - basis.day(filed)).days <= (400 if forms == foreign_eps_covers.FORMS else basis.COVER_MAX_AGE))):
            picked[acc] = {"cik": str(cik), "accession": acc, "filed": filed, "form": form}
    return sorted(picked.values(), key=lambda f: (f["filed"], f["accession"]), reverse=True)


def actions_from_facts(slot, facts, sym_events, today):
    """A candidate split in a local statement never proves an action. Require the SEC's *same-day* ratio,
    plus before and after share counts in reconcile(). Multi-period ratios/book-end dates are not effective dates.
    A new count in a later SEC filing or an unresolved action after the cover vetoes use of the older basis.
    """
    obs = slot.get("current") or {}
    if not obs:
        return
    same_issuer = isinstance(facts, dict) and str(facts.get("cik", "")).lstrip("0") == str(obs["cik"]).lstrip("0")
    groups = (facts.get("facts") or {}) if same_issuer else {}
    facts_shares = groups.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    newer = [x for x in facts_shares if basis.day(x.get("end")) and basis.day(x.get("filed"))
             and obs["date"] < x["end"] <= x["filed"] <= today and x.get("form") in FORMS
             and basis.source(obs["cik"], x.get("accn")) and basis.number(x.get("val"))]
    if newer:
        slot["lastFiling"] = max(slot.get("lastFiling", ""), max(x["filed"] for x in newer))
    events = {(e[0], e[1]) for e in sym_events if isinstance(e, list) and len(e) == 2 and basis.day(e[0])
              and e[0] <= today and basis.number(e[1]) and e[1] != 1}
    if not events:
        return
    effective = max(d for d, _ in events)
    ratios = {n for d, n in events if d == effective}
    # Even an unverified later event vetoes use of a stale observation; it cannot change a number.
    slot["pendingAction"] = effective
    if len(ratios) != 1:
        return
    target = next(iter(ratios))
    facts_ratio = groups.get("us-gaap", {}).get("StockholdersEquityNoteStockSplitConversionRatio1", {}).get("units", {})
    proofs = [x for x in facts_ratio.get("pure", []) if x.get("end") == effective and x.get("start") in (None, effective)
              and basis.day(x.get("filed")) and effective <= x["filed"] <= today and basis.number(x.get("val"))
              and abs(x["val"] / target - 1) < 0.0001 and basis.source(obs["cik"], x.get("accn"))]
    if proofs:
        proof = max(proofs, key=lambda x: x["filed"])
        slot["action"] = {"effective": effective, "factor": proof["val"], "filed": proof["filed"],
                          "accession": proof["accn"], "cik": obs["cik"]}


def directory_changes(raw, symbols, progress, today, previous=None):
    """Reuse the official directory already fetched by SecClient. Never treat a partial list as removals."""
    if not isinstance(raw, dict) or not basis.day(today):
        return None
    groups = defaultdict(set)
    for item in raw.values():
        if not isinstance(item, dict) or not isinstance(item.get("ticker"), str):
            continue
        key = item["ticker"].upper().replace(".", "-").replace("/", "-")
        cik = item.get("cik_str")
        if key in symbols and str(cik).isdigit() and 0 < int(cik) <= 9999999999:
            groups[key].add(str(int(cik)))
    if not symbols or len(groups) < .90 * len(symbols):
        return None
    changes = {}
    for s in symbols:
        n = groups.get(s, set())
        new = next(iter(n)) if len(n) == 1 else None
        old = basis.issuer_on(s, progress, {}, today)
        if old != new:
            prev = ((previous or {}).get("changes") or {}).get(s)
            first = (prev[2] if isinstance(prev, list) and len(prev) == 3 and prev[:2] == [old, new]
                     and basis.day(prev[2]) and prev[2] <= today else today)
            changes[s] = [old, new, first]
    return {"date": today, "source": basis.TICKER_DIRECTORY, "changes": changes}


def scan(report, store, today, read, limit, save, bulk=None, original=None, directory=None):
    progress_path, universe_path = report / "fundamentals/us-market-progress.json", report / "universe.json"
    if not progress_path.is_file() or not universe_path.is_file():
        print("現有美股名單或申報代號對照尚未還原；保留既有市值證據。")
        return 0, 0
    progress = json.loads(progress_path.read_text()).get("tickerMap", {})
    data = json.loads(universe_path.read_text())
    us, fields = data["markets"]["US"], data["fields"]
    symbols = {r[fields.index("symbol")]: r for r in us["rows"]}
    if directory:
        update = directory_changes(directory, symbols, progress, today, store.get("directory"))
        if update and store.get("directory") != update:
            store["directory"] = update
            save(store)
    issuers = defaultdict(set)
    for s in symbols:
        cik = basis.issuer_on(s, progress, store, today)
        if cik:
            issuers[cik].add(s)
    candidates = []
    keys = sorted(issuers)
    # The bulk ZIP is local. Check another bounded group even if its statements have no epsFiling (CVNA).
    cursor = store.get("bulkCursor", 0) if bulk else 0
    window = min(64, len(keys))
    extra = {keys[(cursor + i) % len(keys)] for i in range(window)} if bulk and keys else set()
    def bulk_facts(cik):
        if not bulk:
            return None
        try:
            return json.loads(bulk.read(f"CIK{int(cik):010d}.json"))
        except (KeyError, ValueError, OSError, zipfile.BadZipFile):
            return None
    eligible, foreign_ends = {}, {}
    from scripts import statement_crosscheck as checks
    for cik, tickers in issuers.items():
        suspects, local_events = set(), []
        def observe(s, doc, suspects=suspects, local_events=local_events, cik=cik):
            if doc.get("foreignReporter") is True:
                series = doc.get("annual") or {}
                for i, end in enumerate(series.get("end") or []):
                    vals = (series.get("values") or {}).get("epsDiluted") or []
                    if isinstance(end, str) and end >= "2011-01-01" and (i >= len(vals) or vals[i] is None):
                        foreign_ends[cik] = min(foreign_ends.get(cik, end), end)
            local_events.extend((doc.get("split") or {}).get("events") or [])
            row = symbols[s]
            cap, px = (row[fields.index(k)] for k in ("marketCap", "close"))
            shares = checks.newest_shares(checks.Rows(doc, "quarterly"))
            if (basis.number(cap) and basis.number(px) and shares and doc.get("currency") == "USD"
                    and not checks.fin.foreign_filer(doc)):
                ratio = cap / px / shares * checks.ADS_SHARES.get(s, 1)
                if ratio > 1.35 or ratio < 1 / 1.35:
                    suspects.add(s)
        originals = pick(report, tickers, today, observe)
        cap = max((symbols[s][fields.index("marketCap")] for s in tickers
                   if basis.number(symbols[s][fields.index("marketCap")])), default=0)
        eligible[cik] = (tickers, suspects, originals, local_events, cap)
    # Start with previously unbound flagged issuers. A large recent merger / ticker change shouldn't
    # wait for the 64-CIK bulk cursor to go through the whole market just to discover its filing.
    if bulk:
        pending = sorted((-cap, cik) for cik, (_, suspects, originals, _, cap) in eligible.items()
                         if suspects and not originals and not (store["issuers"].get(cik) or {}).get("seen"))
        extra.update(cik for _, cik in pending[:16])
    for cik, (tickers, suspects, originals, local_events, cap) in eligible.items():
        cached = store["issuers"].get(cik, {})
        if cached.get("current"):
            before = (cached.get("lastFiling"), cached.get("pendingAction"), cached.get("action"))
            actions_from_facts(cached, bulk_facts(cik) if cik in extra else None, local_events, today)
            if before != (cached.get("lastFiling"), cached.get("pendingAction"), cached.get("action")):
                save(store)
        if cik in extra:
            facts = bulk_facts(cik)
            originals.extend(latest_facts(facts, cik, today))
            foreign = latest_facts(facts, cik, today, foreign_eps_covers.FORMS)
            # Latest original first. For an actual historical gap walk the intervening
            # 20-F/40-F originals, newest first, at most ONE candidate per CIK per rotation.
            # A historical contract alone never establishes the current ADS basis.
            if foreign and cik in foreign_ends:
                foreign = latest_facts(facts, cik, today, foreign_eps_covers.FORMS, since=foreign_ends[cik])
            for f in foreign:
                if f["accession"] not in cached.get("foreignEpsSeen", {}):
                    candidates.append((True, True, -cap, f["accession"], cik, f))
                    break
        files = {x["accession"]: x for x in originals if str(int(x["cik"])) == cik}
        files = sorted(files.values(), key=lambda f: (f["filed"], f["accession"]), reverse=True)[:2]
        if not files:
            continue
        slot = store["issuers"].get(cik, {})
        # A lone class that already agrees with its statements has nothing to prove. Reading it anyway would
        # spend months of requests and grow the report every page downloads.
        if not suspects and len(tickers) == 1 and not slot.get("current"):
            continue
        seen = slot.get("seen", {})
        for f in files:
            if f["accession"] in seen or (basis.day(today) - basis.day(f["filed"])).days > basis.COVER_MAX_AGE:
                continue
            candidates.append((not suspects and len(tickers) == 1, f != files[0], -cap, f["accession"], cik, f))
    attempted = accepted = failures = 0
    for _, _, _, acc, cik, f in sorted(candidates):
        if attempted >= limit:
            break
        try:
            attempted += 1
            result = read(f)
            if result is None:  # offline corpus lacks this exact accession
                attempted -= 1
                continue
        except HTTPError as e:
            if e.code == 404:
                result = b""
            elif e.code in (403, 429):
                attempted -= 1  # refused page was not read; this lane ends immediately
                break  # refused: no new source/identity, retain all receipts
            else:
                failures += 1
                if failures >= 2:
                    break
                continue
        except (OSError, ValueError):
            failures += 1  # one slow filing must not end every night's run at the same place
            if failures >= 2:
                break
            continue
        table = CoverTable()
        table.feed(result.decode("utf-8", errors="replace"))
        if f["form"] in foreign_eps_covers.FORMS:
            slot = store["issuers"].setdefault(cik, {})
            recs = foreign_eps_covers.read_cover(table.rows, f, issuers[cik], filed_date)
            if any(c["underlying"] != "direct" for c in recs.values()) and original:
                if attempted >= limit:
                    # Never consume a 25th request. Retry the existing cover with enough budget another night.
                    continue
                attempted += 1
                try:
                    body = original(f)
                except HTTPError as exc:
                    if exc.code != 404:
                        break
                    body = None
                except (OSError, ValueError):
                    break
                units = foreign_eps_covers.printed_units(body, cik) if body else {}
                for c in recs.values():
                    c["printedUnits"] = units
            slot.setdefault("foreignEpsSeen", {})[acc] = bool(recs)
            if recs:
                slot.setdefault("foreignEps", {})[acc] = recs
            save(store)
            continue
        obs, reason = cover_rows(table.rows, f, issuers[cik])
        slot = store["issuers"].setdefault(cik, {})
        slot["lastFiling"] = max(slot.get("lastFiling", ""), f["filed"])
        seen = slot.setdefault("seen", {})
        seen[acc] = reason or "verified-cover"
        stopped = False
        if original and (not obs or not obs.get("complete")) and attempted < limit:
            try:
                attempted += 1
                body = original(f)
                if body is None:
                    attempted -= 1  # offline original absent: no request
                else:
                    direct = inline.filed_issuer(body, f, issuers[cik])
                    if direct:
                        obs = direct
                        seen[acc] = "verified-original"
                    if obs:
                        corroborate_exchange(obs, body)
            except HTTPError as exc:
                if exc.code != 404:
                    stopped = True
                    seen.pop(acc, None)
            except (OSError, ValueError):
                stopped = True
                seen.pop(acc, None)
        elif original and (not obs or not obs.get("complete")) and attempted >= limit:
            seen.pop(acc, None)  # leave the last outstanding original eligible on the next run
        if obs:
            accepted += 1
            by_acc = {v["accession"]: v for v in (slot.get("prior"), slot.get("current"), obs) if v}
            recs = sorted(by_acc.values(), key=lambda r: (r["date"], r["filed"], r["accession"]), reverse=True)
            slot["current"] = recs[0]
            if len(recs) > 1:
                slot["prior"] = recs[1]
            # Only about the newest date: last quarter's contradiction must not outlive the next cover.
            slot.pop("conflict", None)
            if any(x["date"] == recs[0]["date"] and x["classes"] != recs[0]["classes"] for x in recs[1:]):
                slot["conflict"] = True
        if slot.get("current"):
            events = []
            for s in issuers[cik]:
                p = report / "financials" / (s + ".json")
                if p.is_file():
                    events.extend((json.loads(p.read_text()).get("split") or {}).get("events") or [])
            actions_from_facts(slot, bulk_facts(cik), events, today)
        save(store)
        if stopped:
            break
    if extra and keys:
        store["bulkCursor"] = (cursor + window) % len(keys)
        save(store)
    return attempted, accepted


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, default=ROOT / "docs/report")
    p.add_argument("--state", type=Path, default=ROOT / basis.CACHED_FILE)
    p.add_argument("--covers", type=Path, help="Offline directory: accession/R1.htm")
    p.add_argument("--network", action="store_true")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if a.limit < 1 or a.network == bool(a.covers):
        p.error("select exactly one of --covers or --network and a positive limit")
    store = json.loads(a.state.read_text()) if a.state.exists() else {"version": 1, "issuers": {}}
    if a.network:
        try:
            opener = ArchivesThrottle.network().opener(configured_agent())
        except ValueError:
            print("未設定 SEC 聯絡方式，保留資料。")
            return
        def read(f):
            with opener(Request(basis.source(f["cik"], f["accession"])), timeout=10) as response:
                body = response.read(SIZE + 1)
                # An oversize page is reviewed as unreadable; raising would stop every later run at it.
                return body if len(body) <= SIZE else b""
    else:
        def read(f):
            path = a.covers / f["accession"] / "R1.htm"
            return path.read_bytes() if path.is_file() else None
    def original(f):
        if not a.network:
            path = a.covers / f["accession"] / "primary.htm"
            return path.read_text(encoding="utf-8") if path.is_file() else None
        # Inside the same hard limit, read only the first complete primary; ignore all exhibits.
        with opener(Request(inline.primary_url(f["cik"], f["accession"])), timeout=12) as response:
            raw = response.read(4 * SIZE).decode("utf-8", errors="replace")
        header, marker, rest = raw.partition("<DOCUMENT>")
        if not marker or not re.search(r"ACCESSION NUMBER:\s*" + re.escape(f["accession"]), header):
            return ""
        body, end, _ = rest.partition("</DOCUMENT>")
        if not end or not re.search(r"<TYPE>" + re.escape(f["form"]) + r"\s", body[:1500]):
            return ""
        return body
    def save(data):
        if a.apply:
            a.state.parent.mkdir(parents=True, exist_ok=True)
            temp = a.state.with_suffix(".tmp")
            temp.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
            temp.replace(a.state)
    archive = os.environ.get("SEC_FACTS_ARCHIVE")
    directory_path = os.environ.get("ATLAS_GROSS_TICKER_FILE")
    directory = json.loads(Path(directory_path).read_text()) if directory_path and Path(directory_path).is_file() else None
    with zipfile.ZipFile(archive) if archive and Path(archive).is_file() else nullcontext() as bulk:
        attempted, accepted = scan(a.report, store, date.today().isoformat(), read, a.limit, save, bulk, original, directory)
    print(f"封面 {attempted} 份，可配對股別 {accepted} 份；{'已保存進度' if a.apply else '試跑，沒有寫入'}。")


if __name__ == "__main__":
    main()
