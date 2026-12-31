"""US issuer vs. security capitalization. A quarterly earnings denominator is NOT a cover share count.

Inputs are point-in-time SEC filing receipts and already collected, same-session prices.
Never allocate shares by ticker suffix, infer an ADS ratio, or price unlisted voting shares.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date

COVER_MAX_AGE = 120  # more than a normal US filing cycle: do not project the observation indefinitely
CORROBORATION = .02  # corroborate the reported class/issuer, not a looser version of the 35% alert
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
CACHED_FILE = ".cache/us-cap-covers.json"
TICKER_DIRECTORY = "https://www.sec.gov/files/company_tickers.json"


def issuer_on(symbol, prior_map, store, on):
    """Only apply a newer SEC identity binding observed by this quote date. A removed or reused symbol
    cannot inherit the older issuer's receipts. Ignore an override if the base directory itself changed."""
    current = prior_map.get(symbol)
    current = str(int(current)) if str(current).isdigit() and int(current) > 0 else None
    directory = store.get("directory") or {}
    if directory.get("source") == TICKER_DIRECTORY and day(on):
        change = (directory.get("changes") or {}).get(symbol)
        if (isinstance(change, list) and len(change) == 3 and change[0] == current
                and day(change[2]) and change[2] <= on):
            updated = change[1]
            return str(int(updated)) if str(updated).isdigit() and int(updated) > 0 else None
    return current


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None
    except ValueError:
        return None


def close_to(a, b):
    return number(a) and number(b) and abs(a / b - 1) <= CORROBORATION


def source(cik, accession):
    if not isinstance(cik, str) or not re.fullmatch(r"\d{1,10}", cik) or not int(cik) or not isinstance(accession, str) or not ACCESSION.fullmatch(accession):
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/R1.htm"


def official_url(item):
    expected = source(item.get("cik"), item.get("accession"))
    return bool(expected and item.get("url") in
                {expected, expected.rsplit("/", 1)[0] + "/" + item["accession"] + ".txt"})


def admissible(receipt, on):
    if not isinstance(receipt, dict) or not day(on):
        return False
    observed, filed = day(receipt.get("date")), day(receipt.get("filed"))
    return bool(observed and filed and observed <= filed <= day(on) and (day(on) - observed).days <= COVER_MAX_AGE
                and official_url(receipt)
                and isinstance(receipt.get("classes"), dict) and receipt["classes"]
                and all(isinstance(s, str) and number(n) for s, n in receipt["classes"].items()))


def reconcile(securities, store, tickers):
    """{symbol: (close, unmodified provider cap, quote day)} -> sparse decisions, never mutates the inputs.

    Multiple classes: require a 1:1 *listing* (not economic conversion) for every outstanding class, each with its
    own contemporaneous quote. For a verified pair sum per-class values once; aggregation consumers keep the
    actual class weights. Unpriced classes/Up-C entities cannot be valued from voting rights.
    """
    groups, decisions = defaultdict(set), {}
    for s in securities:
        value = issuer_on(s, tickers, store, securities[s][2])
        if value:
            groups[value].add(s)
    for cik, symbols in groups.items():
        slot = (store.get("issuers") or {}).get(cik, {})
        obs = slot.get("current") or {}
        if (slot.get("lastFiling") or "") > (obs.get("filed") or ""):
            continue  # a more recent original exists, but its cover could not be bound
        classes = obs.get("classes") or {}
        if not classes or not isinstance(classes, dict):
            continue
        for s in symbols & classes.keys():
            px, cap, on = securities[s]
            if not number(px) or not number(cap) or not admissible(obs, on) or str(int(obs["cik"])) != cik:
                continue
            base = {"priceDate": on, "sharesDate": obs["date"], "filed": obs["filed"], "url": obs["url"],
                    "cik": cik, "accession": obs["accession"], "sourceCap": cap, "close": px}
            current, filed = cap / px, classes[s]  # classes[] contains listed-security units (incl. explicitly stated ADS ratio)
            if day(slot.get("pendingAction")) and obs["date"] < slot["pendingAction"] <= on:
                decisions[s] = {**base, "status": "unconfirmed", "reason": "action-after-cover"}
                continue
            action = slot.get("action") or {}
            if action and day(action.get("effective")) and obs["date"] < action["effective"] <= on:
                decisions[s] = {**base, "status": "unconfirmed", "reason": "action-after-cover"}
                continue
            # Only a single-class issuer with concordant exact pre/post counts and an independently filed, dated
            # split may replace an old-basis vendor count. Never convert a multi-class/ADS/Up-C capitalization.
            if not close_to(current, filed) and len(classes) == 1 and obs.get("complete"):
                prior = slot.get("prior") or {}
                pre = (prior.get("classes") or {}).get(s)
                factor, eff = action.get("factor"), action.get("effective")
                acc = action.get("accession")
                if (number(factor) and factor < 1 and source(obs["cik"], acc) and day(eff) and day(action.get("filed"))
                        and action["filed"] <= on and admissible(prior, prior.get("filed"))
                        and str(int(prior["cik"])) == cik and prior.get("complete") and len(prior["classes"]) == 1
                        and prior["date"] < eff <= obs["date"] <= on and close_to(current, pre)
                        and close_to(pre * factor, filed) and not obs.get("ads") and not slot.get("conflict")):
                    new = round(px * filed)
                    decisions[s] = {**base, "status": "split-corrected", "marketCap": new, "classCap": new,
                                    "shares": filed, "action": {"effective": eff, "factor": factor, "accession": acc},
                                    "prior": prior["url"]}
                    continue
            if (not slot.get("conflict") and len(classes) == 1 and symbols == {s} and not obs.get("ads")
                    and obs.get("unlisted") and official_url({**obs, "url": obs.get("exchangeUrl")})
                    and obs["exchangeUrl"].endswith(".txt") and close_to(current, obs.get("exchangeEquivalent"))
                    and obs["exchangeEquivalent"] == filed + sum(obs["unlisted"].values())):
                decisions[s] = {**base, "status": "verified-fully-exchanged", "marketCap": cap, "classCap": cap,
                                "shares": obs["exchangeEquivalent"], "listedShares": filed, "exchangeUrl": obs["exchangeUrl"]}
                continue
            if slot.get("conflict") or not close_to(current, filed):
                decisions[s] = {**base, "status": "unconfirmed", "reason": "conflicting-sources",
                                "filedShares": filed}
            elif not obs.get("complete"):
                decisions[s] = {**base, "status": "unconfirmed", "reason": "other-or-unpriced-classes",
                                "filedShares": filed}
            elif set(classes) == {s} and symbols == {s}:
                decisions[s] = {**base, "status": "verified", "marketCap": cap, "classCap": cap, "shares": filed}
        if not obs.get("complete") or slot.get("conflict") or len(classes) < 2 or set(classes) != symbols:
            continue
        days = {securities[s][2] for s in symbols}
        if len(days) != 1:
            continue
        on = next(iter(days))
        if not admissible(obs, on) or str(int(obs["cik"])) != cik:
            continue
        outstanding = sum(classes.values())
        if any(not number(securities[s][0]) or not number(securities[s][1])
               or not (close_to(securities[s][1] / securities[s][0], classes[s])
                       or close_to(securities[s][1] / securities[s][0], outstanding))
               or (decisions.get(s) or {}).get("reason") == "action-after-cover" for s in symbols):
            continue
        # Some feeds quote the primary as *all* shares at its own price but quote the secondary as a class.
        # Summing their caps would count the secondary twice. Price the proved filed classes independently.
        weights = {s: round(classes[s] * securities[s][0]) for s in symbols}
        cap = sum(weights.values())
        for s in symbols:
            px, original, _ = securities[s]
            decisions[s] = {"status": "issuer-total", "priceDate": on, "sharesDate": obs["date"], "filed": obs["filed"],
                            "url": obs["url"], "cik": cik, "accession": obs["accession"], "sourceCap": original,
                            "close": px, "classCap": weights[s], "shares": classes[s], "marketCap": cap}
    return decisions


def confirmed(item, cap, price, asof):
    """Status consumer rebinds the receipt to the exact published price, cap and effective date."""
    if not isinstance(item, dict) or item.get("status") not in ("issuer-total", "verified", "split-corrected", "verified-fully-exchanged"):
        return False
    return bool(official_url(item) and asof == item.get("priceDate") and day(asof)
                and day(item.get("sharesDate")) and day(item.get("filed"))
                and item["sharesDate"] <= item["filed"] <= asof and (day(asof) - day(item["sharesDate"])).days <= COVER_MAX_AGE
                and number(price) and price == item.get("close") and number(cap) and cap == item.get("marketCap")
                and number(item.get("classCap")) and item["classCap"] <= cap and close_to(item["classCap"] / price, item.get("shares")))


def valuation_counts(universe, quotes, asof):
    """An EPS denominator never comes from dividing an issuer total by *one* class's price.

    Use a matched, same-session, independently priced and verified SEC class count *only* for
    checking already reported domestic EPS. Foreign EPS is never constructed from this evidence.
    """
    fields = universe.get("fields") or []
    market = (universe.get("markets") or {}).get("US") or {}
    reviews = market.get("marketCapReview") or {}
    if not reviews or not {"symbol", "asOf", "close", "marketCap"} <= set(fields):
        return
    for row in market.get("rows") or []:
        item = dict(zip(fields, row, strict=False))
        s = item.get("symbol")
        q, obs = quotes.get(s), reviews.get(s)
        if not q or q.get("currency") != "USD" or q.get("priceDate") != asof or item.get("asOf") != asof:
            continue
        if confirmed(obs, item.get("marketCap"), item.get("close"), asof) and q.get("price") == item.get("close"):
            q["filedClassShares"] = obs.get("listedShares", obs["shares"])
