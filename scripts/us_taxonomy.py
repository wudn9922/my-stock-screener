"""Verified fallbacks for missing Nasdaq labels; never infer identity from ticker spelling.

The publisher is offline. The existing serial SEC listing review supplies a small cache
of submissions evidence. Only original Nasdaq-labelled rows can be sibling donors.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from scripts import us_listed_equity as listed

FIELDS = ("sector", "industry")
CACHE_KEY = "usTaxonomy"
MAPPING_FILE = Path(__file__).with_name("sic_nasdaq_taxonomy.json")
BLANK_CHECK = "6770"


def collect_input(doc):
    """Revisit prior fallback rows too, not just today's remaining blank cells."""
    fields = doc.get("fields") or []
    us = (doc.get("markets") or {}).get("US") or {}
    if us.get("scope") != "full" or not all(k in fields for k in ("symbol", "name", *FIELDS)):
        return {}
    overrides = (us.get("profileTaxonomy") or {}).get("overrides") or {}
    indices = [fields.index(k) for k in ("symbol", "name", *FIELDS)]
    targets = {}
    for row in us.get("rows") or ():
        if isinstance(row, list) and len(row) > max(indices):
            s, n, sector, industry = (row[i] for i in indices)
            if listed.ticker(s) == s and isinstance(n, str) and n and (not sector or not industry or s in overrides):
                targets[s] = n
    return targets


def venue(raw):
    # The listing-class collector only examines three venues for ADR/BDC membership.
    # Classification is also needed for common stocks already admitted on TXSE etc.
    extra = {"txse": "TXSE", "texas stock exchange": "TXSE", "nyse texas": "NYSE Texas",
             "nyse arca": "NYSE Arca", "cboe bzx": "Cboe BZX", "iex": "IEX"}
    return listed.venue(raw) or extra.get(str(raw).lower().strip())


def directory_bindings(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("fields"), list):
        return {}
    fields, seen = payload["fields"], defaultdict(set)
    if not {"cik", "ticker", "exchange"} <= set(fields):
        return {}
    for row in payload.get("data") or ():
        if not isinstance(row, list) or len(row) != len(fields):
            continue
        entry = dict(zip(fields, row, strict=True))
        s, ex, cik = listed.ticker(entry.get("ticker")), venue(entry.get("exchange")), str(entry.get("cik"))
        if s and ex and re.fullmatch(r"[1-9]\d{0,9}", cik):
            seen[s].add((cik.zfill(10), ex))
    return {s: next(iter(hits)) for s, hits in seen.items() if len(hits) == 1}


def checked_receipt(s, name, cik, sub, directory, today):
    """Both the current SEC directory AND this specific issuer's submissions list must agree."""
    if not isinstance(sub, dict) or str(sub.get("cik", "")).zfill(10) != cik:
        raise ValueError("submissions identity unavailable")
    tickers, venues = sub.get("tickers"), sub.get("exchanges")
    if not isinstance(tickers, list) or not isinstance(venues, list) or len(tickers) != len(venues):
        raise ValueError("malformed submissions listings")
    verified = {t for symbol, ex in zip(tickers, venues, strict=True)
                if (t := listed.ticker(symbol)) and venue(ex)
                and directory.get(t) == (cik, venue(ex))}
    base = {"name": name, "cik": cik, "checked": today}
    if s not in verified:
        return {**base, "reason": "listing-not-in-submissions"}
    value = str(sub.get("sic") or "")
    if not re.fullmatch(r"\d{1,4}", value) or int(value) == 0:
        return {**base, "reason": "no-sic"}
    return {**base, "sic": value.zfill(4), "peers": sorted(verified - {s})}


def apply(rows, fields, cache, prior=None, mapping=None):
    """Only touch missing cells. Return per-field provenance; other populated fields are Nasdaq."""
    si, ni, a, b = (fields.index(key) for key in ("symbol", "name", *FIELDS))
    indices = (a, b)
    raw = {row[si]: (row[a], row[b]) for row in rows}
    prior = prior or {}
    prior_overrides = prior.get("overrides") or {}
    overrides, held = {}, {}
    mapping = json.loads(MAPPING_FILE.read_text()) if mapping is None else mapping
    for row in rows:
        s, name = row[si], row[ni]
        if all(raw[s]):
            continue
        old = prior_overrides.get(s) or {}
        receipt = cache.get(s)
        # A missing cache / SEC outage is not revocation. An explicit new binding,
        # SIC, empty SIC, delisting, shell or changed listing name is.
        if receipt is None:
            receipt = old.get("evidence") or {}
        if receipt.get("name") != name or not receipt.get("cik"):
            held[s] = receipt.get("reason", "no-verified-identity") if receipt.get("name") == name else "no-verified-identity"
            continue
        sic = receipt.get("sic")
        if not sic or sic == BLANK_CHECK:
            held[s] = "blank-check" if sic == BLANK_CHECK else receipt.get("reason", "no-sic")
            continue
        peer_pairs = {}
        for donor in receipt.get("peers", []):
            pair = raw.get(donor)
            if donor != s and pair and all(pair):
                peer_pairs.setdefault(pair, []).append(donor)
        if len(peer_pairs) > 1:
            held[s] = "conflicting-sibling-labels"
            continue
        donors = []
        if peer_pairs:
            pair, donors = next(iter(peer_pairs.items()))
            source = "same-cik"
        else:
            # A temporarily absent donor is not new evidence. Retain its last
            # verified pair, but never carry it to a different CIK, SIC or class.
            previous = old.get("evidence") or {}
            donors = sorted(set(old.get("donors") or []) & set(receipt.get("peers") or []))
            if donors and isinstance(old.get("pair"), list) and len(old["pair"]) == 2 and previous.get("cik") == receipt["cik"] and previous.get("sic") == sic:
                pair, source = old["pair"], "same-cik"
            else:
                pair, source = mapping.get(sic), "sec-sic"
                donors = []
        if not pair:
            held[s] = "no-unambiguous-sic-mapping"
            continue
        if any(known and known != proposed for known, proposed in zip(raw[s], pair, strict=True)):
            held[s] = "conflicts-with-nasdaq"
            continue
        sources = {}
        for key, idx, value in zip(FIELDS, indices, pair, strict=True):
            if not row[idx]:
                row[idx] = value
                sources[key] = source
        overrides[s] = {"fields": sources, "pair": list(pair), "evidence": receipt,
                        **({"donors": sorted(donors)} if donors else {})}
    return {"defaultSource": "nasdaq", "overrides": overrides, "unresolved": held}
