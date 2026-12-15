"""Reviewed, source-gated SEC seeds for two missing US financial files.

This entry is offline. Nothing is persisted unless the operator gives --out.
Only audited candidates can be staged; broader dry-run leads are never written.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import date, datetime
from pathlib import Path

from sec_parse import CONCEPTS, FIELD_UNITS

# Exact SEC submissions identity cross-checked with the current NasdaqTrader directory.
# CBC's 50-for-1 split is in its FY2025 10-K. Do not import pre-split per-share/share values.
APPROVED = {
    "CBC": ("0002065601", "NASDAQ", "Central Bancompany, Inc.", "6022", "2025-10-09", "0001628280-26-021067"),
    "PXED": ("0001600222", "NYSE", "Phoenix Education Partners, Inc.", "8200", None, "0001193125-26-445323"),
}
MAX_DRY_RUN_LEADS = 12
SHARE_FIELDS = ("epsBasic", "epsDiluted", "dilutedShares")
FORMS = {"10-K", "10-Q"}
# Do not import composite totalDebt (may include lease components) or synthetic zeros.
# cash is included only with a direct reporting cash equivalent, never a composite.
SAFE_CASH = {"CashAndCashEquivalentsAtCarryingValue"}


def read(path):
    return json.loads(Path(path).read_bytes())


def identity_name(value):
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value.casefold() if c.isalnum())


def iso(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def entity_matches(payload, cik):
    returned = payload.get("cik")
    return type(returned) in (int, str) and str(returned).isdigit() and str(returned).zfill(10) == cik


def roster(directory, today):
    stamp = directory.get("generatedAt")
    # An explicitly supplied old directory must not certify present listing identity.
    if not isinstance(stamp, str) or not (generated := iso(stamp[:10])) or not 0 <= (today - generated).days <= 7:
        raise ValueError("current directory snapshot is missing or older than seven days")
    # The product's published directory, not the frozen seed queue or raw SEC YoY frames.
    return {symbol: (name, exchange.upper()) for symbol, name, exchange in directory["items"]
            if exchange.upper() not in {"TWSE", "TPEX"}}


def input_packet(cache, symbol, cik, current):
    metadata = read(cache / f"submissions-{cik}.json")
    facts = read(cache / f"facts-{cik}.json")
    name, exchange = current[symbol]
    # A positive financial file is never created from a shared-CIK/renamed/OTC mismatch.
    if (not entity_matches(metadata, cik) or not entity_matches(facts, cik)
            or metadata.get("tickers") != [symbol] or [str(x).upper() for x in metadata.get("exchanges", [])] != [exchange]
            or identity_name(name) != identity_name(metadata.get("name"))
            or identity_name(name) != identity_name(facts.get("entityName"))
            or not str(metadata.get("sic", "")).isdigit() or str(metadata["sic"]) == "6770"):
        raise ValueError("security, issuer, exchange, or SIC is not established")
    recent = metadata["filings"]["recent"]
    filings = {a: (f, d) for a, f, d in zip(recent["accessionNumber"], recent["form"], recent["filingDate"], strict=True)
               if f in FORMS and iso(d)}
    return metadata, facts, filings


def direct_match(gaap, filings, field, value, kind, end, today):
    stop = iso(end)
    if stop is None or type(value) not in (int, float) or not math.isfinite(value):
        return None
    if field == "totalDebt":
        return None
    if field == "cash":
        concepts = SAFE_CASH
    else:
        concepts = {concept for concept, role in CONCEPTS.get(field, ()) if role == "value"}
    month_index = stop.year * 12 + stop.month - (12 if kind == "annual" else 3)
    year, month0 = divmod(month_index, 12)
    expected_start = date(year, month0 + 1, 1)
    matches = []
    for concept in concepts:
        for fact in gaap.get(concept, {}).get("units", {}).get(FIELD_UNITS[field], []):
            filed = iso(fact.get("filed"))
            form = fact.get("form")
            if (fact.get("end") != end or type(fact.get("val")) not in (int, float) or fact.get("val") != value
                    or not filed or not stop < filed <= today or filings.get(fact.get("accn")) != (form, filed.isoformat())):
                continue
            if field in {"equity", "totalAssets", "cash"}:
                same_period = not fact.get("start")
            else:
                same_period = iso(fact.get("start")) == expected_start
            if same_period and (kind != "annual" or form == "10-K"):
                matches.append(filed)
    return min(matches) if matches else None


class PacketClient:
    def __init__(self, facts, cik):
        self.facts, self.cik = facts, cik

    def company_facts(self, cik):
        # Never reach a network client or accidentally accept unrelated predecessor facts.
        if cik != self.cik:
            return None
        return self.facts


def preview(seed_ticker, symbol, cache, current, now):
    cik, exchange, name, sic, split, anchor = APPROVED[symbol]
    if current.get(symbol) != (name, exchange):
        raise ValueError("not present as reviewed in the current listing directory")
    metadata, facts, filings = input_packet(cache, symbol, cik, current)
    if str(metadata["sic"]) != sic or filings.get(anchor, (None,))[0] != "10-K":
        raise ValueError("reviewed annual filing or SIC no longer matches")
    gaap = facts["facts"]["us-gaap"]
    ratios = gaap.get("StockholdersEquityNoteStockSplitConversionRatio1", {}).get("units", {}).get("pure", [])
    if ratios and (not split or {(r.get("end"), r.get("val"), r.get("accn")) for r in ratios} != {(split, 50, anchor)}):
        raise ValueError("split facts require a new review")
    if split and not ratios:
        raise ValueError("known split proof is absent")
    with tempfile.TemporaryDirectory(prefix="atlas-verified-sec-") as staging:
        result = seed_ticker(symbol, {symbol: cik}, PacketClient(facts, cik), staging, False, now)
    doc = result.get("document")
    if (result.get("result") != "written" or result.get("note") or not doc
            or doc.get("symbol") != symbol or doc.get("market") != "US" or doc.get("currency") != "USD"):
        raise ValueError(f"ordinary SEC seed not eligible: {result.get('detail') or result.get('note')}")

    for kind in ("annual", "quarterly"):
        block = doc[kind]
        quality = [{} for _ in block["end"]]
        for field, series in block["values"].items():
            for i, candidate in enumerate(series):
                end = block["end"][i]
                filed = direct_match(gaap, filings, field, candidate, kind, end, now.date())
                if (not filed or (field in SHARE_FIELDS and split and end < split)
                        or (field in SHARE_FIELDS and kind == "quarterly" and block["fq"][i] == 4)):
                    series[i] = None
                elif field in {"epsBasic", "epsDiluted"}:
                    quality[i][field + "Filed"] = filed.isoformat()
                    # Ordinary chart date granularity is UTC midnight. If the chart's period floor
                    # (60 days for U.S. year-end, 45 days for U.S. quarterly) does not already
                    # reach past the full NY filing day, B keeps this reported value table-only.
                    floor = 60 if kind == "annual" else 45
                    quality[i][field] = "A" if (filed - iso(end)).days + 2 <= floor else "B"
        block["epsQuality"] = [item or None for item in quality]
    for kind, count in (("annual", 2), ("quarterly", 1)):
        if sum(x is not None for x in doc[kind]["values"]["netIncome"]) < count:
            raise ValueError("not enough directly supported financial periods")
    return doc


def install_new(target, doc):
    """Exclusive atomic install in the operator's staging dir; never overwrite a file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".atlas-sec-", dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        staged.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        os.link(staged, target)


def print_seed_plan(seed_ticker, cache, directory, report_dir, output, now: datetime):
    current = roster(read(directory), now.date())
    if output and Path(output).resolve().is_relative_to(Path(report_dir).resolve()):
        raise ValueError("write only to a staging directory outside the current report tree")
    fail = False
    for symbol in APPROVED:
        if os.path.lexists(Path(report_dir) / "financials" / f"{symbol}.json"):
            print(f"{symbol}: skipped; current financial file exists")
            continue
        try:
            doc = preview(seed_ticker, symbol, cache, current, now)
            if output:
                install_new(Path(output) / f"{symbol}.json", doc)
            counts = [sum(x is not None for vals in doc[kind]["values"].values() for x in vals)
                      for kind in ("annual", "quarterly")]
            print(f"{symbol}: {counts[0]} annual + {counts[1]} quarterly directly matched cells; "
                  f"{'staged new file' if output else 'preview only'}")
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{symbol}: held ({error})")
            fail = True
    return int(fail)


def cached_leads(cache, directory, report_dir, now):
    """Bounded, offline dry-run planner. Unknown/old/held filings never create a document."""
    current = roster(read(directory), now.date())
    base = Path(report_dir)
    progress = read(base / "fundamentals" / "us-market-progress.json")
    frozen = {r["symbol"] for r in read(base / "fundamentals" / "us-market-snapshot.json")["eligibleSymbols"]}
    imports = {f.stem.removeprefix("submissions-"): f for f in cache.glob("submissions-*.json")}
    for cik, file in sorted(imports.items())[:MAX_DRY_RUN_LEADS]:
        try:
            meta = read(file)
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        tickers = meta.get("tickers", [])
        if len(tickers) != 1 or not isinstance(tickers[0], str):
            continue
        symbol = tickers[0]
        if symbol not in current or os.path.lexists(base / "financials" / f"{symbol}.json"):
            continue
        old = progress["symbols"].get(symbol)
        if (old is None and symbol in frozen
                or old is not None and (old.get("status") != "short-history" or old.get("cik") != cik)):
            continue
        try:
            _, _, filings = input_packet(cache, symbol, cik, current)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        issuer = progress["issuers"].get(cik, {})
        checked = iso(str(issuer.get("lastAttemptAt", ""))[:10])
        annuals = [iso(day) for form, day in filings.values() if form == "10-K" and iso(day) <= now.date()]
        if not annuals or (old is not None and (not checked or max(annuals) <= checked)):
            continue
        yield symbol, "new-roster" if old is None else "fresh-10-K-recheck"
