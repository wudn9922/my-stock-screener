#!/usr/bin/env python3
"""Refresh public US 10-K segment evidence; the analysis itself reads only the cache.

A full refresh is manual and local. The scheduled analysis runs `--due` first: only stocks
without a filing, or whose financial statements moved to another fiscal year, are looked up,
through the shared EDGAR client and its cooldown.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import time

import requests
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_conservative_pe as pe
from atlas.scripts.sec_edgar_throttle import ArchivesThrottle, configured_agent

US_SEC = pe.ROOT / "docs/report/fundamentals/us-sec.json"
SOURCE = "SEC EDGAR submissions and 10-K iXBRL"
MAX_BYTES = 25_000_000


class StopFetch(Exception):
    """Stop immediately without losing successful earlier filings."""


def cik_map(document):
    fields = document.get("fields", [])
    result = {}
    for row in document["rows"]:
        try:
            symbol, cik = (row["symbol"], row["cik"]) if isinstance(row, dict) else (
                row[fields.index("symbol")], row[fields.index("cik")])
            if isinstance(cik, str) and re.fullmatch(r"[0-9]{1,10}", cik):
                cik = int(cik)
            symbol = pe.normalize(symbol)
            if symbol and type(cik) is int and 0 < cik <= 9999999999:
                result[symbol] = cik
        except (KeyError, ValueError, IndexError, TypeError):
            continue
    return result


def latest_filing(document, cik, today):
    recent = document["filings"]["recent"]
    name = document["name"]
    filings = []
    for i, form in enumerate(recent["form"]):
        if form != "10-K":
            continue
        end, filed, accession, primary = (recent[key][i] for key in (
            "reportDate", "filingDate", "accessionNumber", "primaryDocument"))
        if (not pe.date(end) or not pe.date(filed) or not end <= filed <= today.isoformat()
                or not isinstance(accession, str) or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
                or not isinstance(primary, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", primary)):
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{primary}"
        row = dict(cik=cik, name=name, accession=accession, url=url, filed=filed, periodEnd=end, facts={})
        if pe.valid_segment_row(row):
            filings.append(row)
    return max(filings, key=lambda row: (row["filed"], row["periodEnd"], row["accession"]), default=None)


class Client:
    def __init__(self, session, agent, budget, *, clock=time.monotonic, sleep=time.sleep):
        self.session, self.agent, self.clock, self.sleep = session, agent, clock, sleep
        self.throttle = ArchivesThrottle.network() if isinstance(session, requests.Session) else None
        self.deadline, self.next_request = clock() + budget, 0

    def remaining(self):
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise StopFetch("time budget exhausted")
        return remaining

    def get(self, url):
        wait = max(0, self.next_request - self.clock())
        if wait >= self.remaining():
            raise StopFetch("time budget exhausted")
        if wait:
            self.sleep(wait)
        timeout = min(30, self.remaining())
        self.next_request = self.clock() + 0.2
        headers = {"User-Agent": self.agent}
        opts = dict(headers=headers, timeout=timeout, allow_redirects=False, stream=True)
        if self.throttle:
            if self.throttle.active():
                raise StopFetch("SEC shared EDGAR cooldown active")
            try:
                context = self.throttle.requests_get(self.session.get, url, **opts)
            except (OSError, ValueError) as err:
                raise StopFetch("SEC transport unavailable") from err
        else:
            context = self.session.get(url, **opts)
        with context as response:
            if response.status_code in (403, 429):
                raise StopFetch(f"SEC HTTP {response.status_code}: {url}")
            if response.status_code != 200:
                raise pe.Invalid(f"SEC HTTP {response.status_code}: {url}")
            body = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                self.remaining()
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise pe.Invalid("SEC response exceeds size limit")
            self.remaining()
            return bytes(body)


class EdgarClient(Client):
    """The scheduled run's client: declared contact, paced requests and the shared cooldown."""
    def __init__(self, http, budget, *, clock=time.monotonic):
        super().__init__(None, None, budget, clock=clock)
        self.http = http

    def get(self, url):
        from build_sec_radar import Cooldown, SourceError
        self.remaining()
        try:
            body = self.http.get(url)
        except Cooldown as error:
            raise StopFetch(str(error)) from error
        except SourceError as error:  # this request failed; the next one may not
            raise pe.Invalid(str(error)) from error
        if len(body) > MAX_BYTES:
            raise pe.Invalid("SEC response exceeds size limit")
        return body


def read_existing(path):
    if not path.exists():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("rows"), dict):
        raise pe.Invalid("Invalid existing cache; refusing to overwrite")
    return document["rows"]


def refresh_priority(symbol, company, rows):
    row = rows.get(symbol)
    if not pe.valid_segment_row(row):
        return (0, "", symbol)  # missing/invalid before already verified symbols
    end = company["baseline"]["annualEnd"]
    row_end = row.get("periodEnd")
    if (pe.date(end) and pe.date(row_end)
            and abs((pe.dt.date.fromisoformat(end) - pe.dt.date.fromisoformat(row_end)).days) > 7):
        return (1, row["filed"], symbol)
    if row.get("parser", 1) < pe.SEGMENT_PARSER_VERSION and not pe.usable_segment_facts(row):
        return (2, row["filed"], symbol)
    if "productSales" not in row:  # read before sales by product were kept
        return (3, row["filed"], symbol)
    return (4, row["filed"], symbol)


def due(selected, rows):
    """US stocks whose filing row is missing, unreadable, from another fiscal year, or without sales by product."""
    return {symbol: company for symbol, company in selected.items()
            if company["market"] == "US" and refresh_priority(symbol, company, rows)[0] in (0, 1, 3)}


def refresh(selected, ciks, path, client, current):
    rows = read_existing(path)
    changed, stopped = False, False
    us = {symbol: company for symbol, company in selected.items() if company["market"] == "US"}
    try:
        for symbol, company in sorted(us.items(), key=lambda item: refresh_priority(*item, rows)):
            client.remaining()
            cik = ciks.get(symbol)
            if not cik:
                print(f"{symbol}: no CIK in us-sec.json", flush=True)
                continue
            try:
                document = json.loads(client.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
                row = latest_filing(document, cik, current.date())
                if row is None:
                    print(f"{symbol}: no valid 10-K in recent submissions", flush=True)
                    continue
                old = rows.get(symbol)
                if (pe.valid_segment_row(old) and old["cik"] == cik and old["accession"] == row["accession"]
                        and "productSales" in old
                        and (old.get("parser") == pe.SEGMENT_PARSER_VERSION
                             or old.get("parser") == 3 and pe.usable_segment_facts(old))):
                    print(f"{symbol}: unchanged {row['accession']}", flush=True)
                    continue
                body = client.get(row["url"])
                result = pe.operating_segments(body, row["periodEnd"], company["baseline"]["currency"], cik=cik)
                row["parser"] = pe.SEGMENT_PARSER_VERSION
                if result.facts:
                    row["metric"] = result.metric
                    # Deployed v1 readers interpret facts as operating income. Keep rival
                    # measures hidden from that reader until the new code is deployed.
                    field = "facts" if result.metric == "operating-income" else "alternativeFacts"
                    row[field] = dict(sorted(result.facts.items(), key=lambda item: (-item[1], item[0]))[:10])
                if result.reason is not None:
                    row["reason"] = result.reason
                try:
                    row["productSales"] = pe.product_sales(body, row["periodEnd"], company["baseline"]["currency"])
                except (ValueError, TypeError, etree.LxmlError, AttributeError, IndexError):
                    row["productSales"] = {}
                try:
                    risks, risk_reason = pe.risk_factors(body)
                except (ValueError, TypeError, etree.LxmlError, AttributeError, IndexError):
                    risks, risk_reason = [], "risk-parse-error"
                row["riskFactors"] = risks
                if risk_reason:
                    row["riskReason"] = risk_reason
                if not pe.valid_segment_row(row):
                    raise pe.Invalid("invalid parsed filing")
                rows[symbol] = row
                changed = True
                print(f"{symbol}: {len(result.facts)} segment facts, {len(row['productSales'].get('products', {}))} products"
                      + (f" ({result.reason})" if result.reason else ""), flush=True)
            except (pe.Invalid, requests.RequestException, ValueError, KeyError, TypeError, IndexError, etree.LxmlError) as error:
                print(f"WARNING {symbol}: failed ({type(error).__name__}); previous cache kept", flush=True)
    except (StopFetch, KeyboardInterrupt) as error:
        stopped = True
        print(f"WARNING: stopped: {error or 'interrupted'}; no further SEC requests; completed filings kept", flush=True)
    finally:
        if changed:
            path.parent.mkdir(parents=True, exist_ok=True)
            pe.write_json(path, dict(version=1, generatedAt=current.isoformat(), source=SOURCE, rows=rows))
    valid = [rows[symbol] for symbol in us if pe.valid_segment_row(rows.get(symbol))]
    present = sum(bool(pe.usable_segment_facts(row)) for row in valid)
    empty = len(valid) - present
    print(f"US eligible: {len(us)}; with facts: {present}; confirmed empty: {empty}; uncached: {len(us)-present-empty}", flush=True)
    reasons = Counter(row["reason"] for row in valid if row.get("parser", 1) >= 3 and "reason" in row)
    print("Parser reasons:", json.dumps(dict(sorted(reasons.items()))), flush=True)
    risk_rows = [row for row in valid if row.get("parser", 1) >= 3]
    print(f"Risk factors: {sum(bool(row.get('riskFactors')) for row in risk_rows)}/{len(us)} US eligible; "
          f"parser v3+: {len(risk_rows)}", flush=True)
    for symbol in ("CACI", "BCPC", "BAC"):
        if row := rows.get(symbol):
            print(f"{symbol} riskFactors: {json.dumps(row.get('riskFactors', []), ensure_ascii=False)}", flush=True)
    return 2 if stopped else 0


def refresh_due(selector, budget, out):
    sys.path.insert(0, str(pe.ROOT / "scripts"))
    from build_sec_radar import SecHttp
    current = pe.now()
    selected = due(pe.select_public(selector, current), read_existing(out))
    print(f"US stocks whose 10-K evidence is missing, from another year or without product sales: {len(selected)}", flush=True)
    if not selected:
        return 0
    ciks = cik_map(json.loads(US_SEC.read_text(encoding="utf-8")))
    before = out.read_bytes() if out.exists() else None
    code = refresh(selected, ciks, out, EdgarClient(SecHttp({}), budget), current)
    # Filings read before a cooldown or the time limit are worth publishing too.
    if out.exists() and out.read_bytes() != before and (target := os.environ.get("GITHUB_OUTPUT")):
        with open(target, "a", encoding="utf-8") as stream:
            print("changed=true", file=stream)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selector", required=True)
    parser.add_argument("--budget", type=int, default=900)
    parser.add_argument("--out", type=Path, default=pe.US_SEGMENTS, help="write the bounded, local receipt to a chosen file")
    parser.add_argument("--due", action="store_true",
                        help="scheduled: only stocks without a filing for their latest fiscal year, in CI too")
    args = parser.parse_args(argv)
    if args.budget <= 0:
        parser.error("--budget must be positive")
    if args.due:
        return refresh_due(args.selector, args.budget, args.out)
    # The existing local-only SEC policy and User-Agent implementation are shared.
    sys.path.insert(0, str(pe.ROOT / "atlas/scripts"))
    from seed_financials_sec import refusal_reason
    from sec_client import TICKERS_URL, parse_ticker_map

    if reason := refusal_reason(os.environ):
        parser.error(reason)
    try:
        agent = configured_agent()
    except ValueError as error:
        parser.error(str(error))
    current = pe.now()
    selected = pe.select_public(args.selector, current)
    ciks = cik_map(json.loads(US_SEC.read_text(encoding="utf-8")))
    with requests.Session() as session:
        client = Client(session, agent, args.budget)
        missing = {s for s, row in selected.items() if row["market"] == "US" and s not in ciks}
        if missing:
            # SEC frame coverage is narrower than the issuer directory. Use
            # the existing paced, local-only client; never query in daily AI.
            try:
                tickers = parse_ticker_map(json.loads(client.get(TICKERS_URL)))
                ciks.update({s: int(tickers[s]) for s in missing if s in tickers})
            except StopFetch as error:
                print(f"WARNING: stopped: {error}; no further SEC requests")
                return 2
            except (pe.Invalid, requests.RequestException, ValueError) as error:
                print(f"WARNING: SEC issuer directory unavailable ({type(error).__name__})")
        return refresh(selected, ciks, args.out, client, current)


if __name__ == "__main__":
    sys.exit(main())
