"""Fill *blank* annual diluted EPS. Read only already-downloaded facts and filed security receipts."""
import re
from collections import defaultdict
from copy import deepcopy
from datetime import date
from fractions import Fraction
from itertools import pairwise
from math import isfinite, prod
from typing import NamedTuple

import us_annual_pe

RULE = "annual-diluted-gap-v1"
FIELD = "epsDiluted"
ACCN = re.compile(r"\d{10}-\d{2}-\d{6}")
ANNUAL_FORMS = {"20-F", "40-F", "10-K", "20-F/A", "40-F/A", "10-K/A"}
# The cover binds one listed ticker to its security in one filing; NOT a permanent ticker/ratio whitelist.
# https://www.sec.gov/Archives/edgar/data/{CIK}/{accession without hyphens}/R1.htm
DIRECT = {
    ("ENB", "895728", "0001193125-26-049810"): "10-K",  # Canadian issuer electing domestic forms
    ("CNQ", "1017413", "0001017413-26-000018"): "40-F",
    ("TRP", "1232384", "0001232384-26-000015"): "40-F",  # parent, NOT the co-registrant's debt
}


class Candidate(NamedTuple):
    amount: float
    has_cover: bool
    accession: str
    standard: str
    multiplier: Fraction
    filed: str
    raw: float
    ratio: float
    divisor: float
    income: float
    end: str
    start: str


def at(column, i):
    return column[i] if isinstance(column, list) and i < len(column) else None


def valid_date(s):
    try:
        return date.fromisoformat(s) if isinstance(s, str) and len(s) == 10 else None
    except ValueError:
        return None


def finite(n):
    return type(n) in (int, float) and isfinite(n)


def cells(facts, currency, today, tags):
    """The candidate and its parent numerator must be in the same filing, on identical dates."""
    rows = defaultdict(lambda: defaultdict(set))
    for tax, (_, diluted, parent) in tags.items():
        block = facts.get(tax, {})
        for tag, unit, field in [(diluted, currency + "/shares", FIELD), (parent, currency, "income"),
                                 ("NetIncomeLossAvailableToCommonStockholdersBasic", currency, "common")]:
            for f in block.get(tag, {}).get("units", {}).get(unit, []):
                start, end, filed = (valid_date(f.get(k)) for k in ("start", "end", "filed"))
                acc, form = f.get("accn"), f.get("form")
                if (not all((start, end, filed)) or not end <= filed <= today or
                        not 350 <= (end-start).days + 1 <= 380 or form not in ANNUAL_FORMS or
                        not ACCN.fullmatch(acc or "") or not finite(f.get("val"))):
                    continue
                rows[(acc, form, tax, f["filed"], f["start"], f["end"])][field].add(f["val"])
    return rows


def absent_reason_index(facts, currency, tags):
    """Distinguish an absent period from other-currency, interim and non-annual filing facts."""
    by_end = defaultdict(set)
    for tax, (_, diluted, _) in tags.items():
        for unit, rows in facts.get(tax, {}).get(diluted, {}).get("units", {}).items():
            for row in rows:
                end, start = valid_date(row.get("end")), valid_date(row.get("start"))
                if not end:
                    continue
                flags = by_end[row["end"]]
                flags.add("any")
                if unit != currency + "/shares":
                    continue
                flags.add("currency")
                if not start or not 350 <= (end-start).days + 1 <= 380:
                    continue
                flags.add("duration")
                if row.get("form") in ANNUAL_FORMS:
                    flags.add("form")
    reasons = {}
    for end, flags in by_end.items():
        reasons[end] = ("filed-diluted-eps-different-currency-or-unit" if "currency" not in flags else
                        "filed-diluted-eps-not-full-year" if "duration" not in flags else
                        "annual-length-eps-only-in-nonannual-filing" if "form" not in flags else
                        "invalid-or-unmatched-annual-fact-identity")
    return reasons


def ratio_proof(scoped, cik, accession):
    # #1298 may have changed an old Yahoo basis after actually checking the same filing.
    # A bare changed basis string cannot substitute for that official security evidence.
    prefix = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    proof = scoped.get("proof") or ""
    return proof if proof.startswith(prefix) and scoped.get("underlying") in {"direct", "ordinary"} else None


def gap_fill(doc, facts, cik, covers, day, tags):
    """(new document or None, held {period: reason}); no global or quarterly state changes."""
    data = doc.get("annual") or {}
    ends = data.get("end") or []
    vals = data.get("values") or {}
    blank = [i for i in range(len(ends)) if at(vals.get(FIELD), i) is None]
    if not blank:
        return None, {}

    def order(why):
        return {ends[i]: why for i in blank}

    if not isinstance(facts, dict) or not str(cik).isdigit() or int(cik) <= 0 or (
            str(facts.get("cik") or "").lstrip("0") != str(int(cik))):
        return None, order("no-local-companyfacts-for-this-cik")
    if not us_annual_pe.valid_split_entries(doc.get("split") or {}):
        return None, order("invalid-split-history")
    if FIELD in vals and (not isinstance(vals[FIELD], list) or len(vals[FIELD]) != len(ends)):
        return None, order("inconsistent-stored-annual-column-length")
    split = doc.get("split") or {}
    events = {d: n for d, n in split.get("events") or [] if d <= day}
    if (len(events) != sum(d <= day for d, _ in split.get("events") or []) or
            any(d <= day and events.get(d) != n for d, n in split.get("proven") or [])):
        return None, order("unresolved-split-history")
    currency, symbol = doc["currency"], doc["symbol"]
    cik = str(int(cik))
    covers = {a: c for a, c in (covers or {}).items() if c.get("symbol") == symbol and
              str(c.get("cik", "")).lstrip("0") == cik and c.get("accession") == a and
              valid_date(c.get("filed")) and c["filed"] <= day and valid_date(c.get("end"))}
    scoped = doc.get("adrRatio") or {}
    revisions = (doc.get("quality") or {}).get("revisions") or []
    prior_yahoo = any((r.get("oldAdrRatio") or {}).get("basis") == "Yahoo"
                      and (r.get("newAdrRatio") or {}).get("proof") == scoped.get("proof") for r in revisions)
    issues = set((doc.get("quality") or {}).get("issues") or [])
    standards = {std for issue, std in (("foreign-gaap", "us-gaap"), ("ifrs", "ifrs-full")) if issue in issues}
    pos = defaultdict(list)
    for i, e in enumerate(ends):
        pos[at(data.get("secEnd"), i) or e].append(i)
    blocks = facts.get("facts") or {}
    held, allfacts = {}, cells(blocks, currency, valid_date(day), tags)
    absent = absent_reason_index(blocks, currency, tags)
    candidates, rejected, comparisons = defaultdict(list), defaultdict(set), defaultdict(dict)
    # Keep independently stored years only: our own fills cannot bootstrap more "proof" on pass two.
    own = {r["end"] for r in revisions
           if (r.get("filedEps") or {}).get("rule") == RULE}
    for (acc, form, tax, filed, start, end), values in allfacts.items():
        if len(pos[end]) != 1 or not values.get(FIELD):
            continue
        i = pos[end][0]
        reason = rejected[i].add
        std = (at(data.get("financialBasis"), i) or {}).get("standard")
        if (std and std != tax) or (not std and standards and standards != {tax}):
            reason("different-accounting-standard")
            continue
        ni = at(vals.get("netIncome"), i)
        if not finite(ni) or values.get("income") != {ni} or len(values[FIELD]) != 1:
            reason("same-filing-parent-income-or-diluted-eps-not-unique")
            continue
        raw = next(iter(values[FIELD]))
        common = values.get("common") or set()
        if raw * ni < 0 and (len(common) != 1 or raw * next(iter(common)) <= 0):
            reason("common-share-income-sign-unconfirmed")
            continue
        cover = covers.get(acc) or {}
        direct = DIRECT.get((symbol, cik, acc)) == form or (
            cover.get("underlying") == "direct" and cover.get("factor") == 1)
        public = direct or (cover.get("underlying") == "ordinary" and finite(cover.get("factor"))
                            and cover["factor"] > 0)
        if cover and (cover["filed"] != filed or cover["end"] < end):
            reason("cover-period-mismatch")
            continue
        factor = 1 if direct else cover.get("factor") if public else scoped.get("epsFactor")
        unit = (cover.get("printedUnits") or {}).get(f"{tax}:{tags[tax][1].lower()}|{start}|{end}")
        if not public and (scoped.get("basis") != "ADR" or scoped.get("periodScoped") or form.startswith("10-K") or
                           prior_yahoo and not ratio_proof(scoped, cik, acc)):
            reason("listed-security-cover-required")
            continue
        if public and not direct and factor != 1 and unit not in {"ordinary", "ads"}:
            reason("printed-per-ordinary-or-per-ads-not-established")
            continue
        if not finite(factor) or factor <= 0:
            reason("listed-share-ratio-not-established")
            continue
        if public:
            dates = sorted({valid_date(filed), *(valid_date(c["filed"]) for c in covers.values() if c["filed"] >= filed)})
            if (valid_date(day) - dates[-1]).days > 400 or any((b-a).days > 460 for a, b in pairwise(dates)):
                reason("deposit-agreement-history-not-continuous")
                continue
        if any(c["filed"] >= filed and (c.get("factor") != factor or
               direct != (c.get("underlying") == "direct")) for c in covers.values()):
            reason("listed-share-terms-changed")
            continue
        if any(end < d <= filed for d in events):
            # The filing may already have restated the comparative onto the new basis, or may not.
            # Let a contemporaneous pre-split original prove the value instead.
            reason("split-between-period-and-filing")
            continue
        divisor = prod(n for d, n in events.items() if filed < d)
        multiplier = Fraction(str(1 if unit == "ads" else factor)) / Fraction(str(divisor))
        amount = round(float(Fraction(str(raw)) * multiplier), 4)
        previous = at(vals.get(FIELD), i)
        if previous is not None and ends[i] not in own:
            # A loss/profit of zero reproduces *every* factor and therefore proves none.
            comparisons[(acc, tax, multiplier)][end] = bool(finite(previous) and raw and
                                                           abs(previous - amount) <= abs(amount) * .01 + 1e-12)
        elif previous is None:
            candidates[i].append(Candidate(amount, public, acc, tax, multiplier, filed, raw, factor, divisor, ni, end, start))

    # Two independent years can also bracket the gap in different originals. Reject mismatches in
    # any filed annual overlap in the interval; do not extend a ratio past a different period basis.
    by_basis = defaultdict(lambda: defaultdict(set))
    for (_, tax, mult), matches in comparisons.items():
        for end, ok in matches.items():
            by_basis[tax, mult][end].add(ok)
    new = None
    for i in blank:
        options = candidates[i]
        if len({(r.amount, r.standard, r.end, r.start) for r in options}) > 1:
            held[ends[i]] = "conflicting-filing-values-or-standard"
            continue
        if not options:
            held[ends[i]] = ",".join(sorted(rejected[i])) or absent.get(
                at(data.get("secEnd"), i) or ends[i], "no-filed-standard-diluted-eps-for-period")
            continue
        winner = None
        for r in sorted(options, key=lambda r: (r.has_cover, r.filed, r.accession), reverse=True):
            amount, public, acc, tax, mult, filed, raw, factor, divisor, income, end, start = r
            peers = comparisons[(acc, tax, mult)]
            # A single SEC annual column set directly attests a common reporting and share basis
            # for the target and two independently stored fiscal years. No extrapolation across
            # missing deposit-agreement history, differing classes or a standalone ratio guess.
            if all(peers.values()) and not public:
                all_peers = by_basis[tax, mult]
                earlier = max((d for d in all_peers if d < end), default=None)
                later = min((d for d in all_peers if d > end), default=None)
                if (earlier and later and all_peers[earlier] == all_peers[later] == {True}
                        and (valid_date(end) - valid_date(earlier)).days <= 380
                        and (valid_date(later) - valid_date(end)).days <= 380
                        and not any(earlier < d <= later for d in events)
                        and not any(earlier <= c["end"] <= later and c.get("factor") != factor for c in covers.values())):
                    peers = {**peers, earlier: True, later: True}
            direct = DIRECT.get((symbol, cik, acc)) is not None or (covers.get(acc) or {}).get("underlying") == "direct"
            needs_pairs = scoped.get("basis") == "ADR" and not direct
            if (public and not needs_pairs) or (len(peers) >= 2 and all(peers.values()) and (
                    valid_date(max(peers)) - valid_date(min(peers))).days >= 300):
                winner = r, sorted(peers) if needs_pairs or not public else []
                break
        if not winner:
            held[ends[i]] = "two-matching-independent-fiscal-years-on-same-filed-basis-required"
            continue
        (amount, public, acc, tax, mult, filed, raw, factor, divisor, income, end, start), witnesses = winner
        if new is None:
            new = deepcopy(doc)
        a = new["annual"]
        link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
        stamp = {"rule": RULE, "accn": acc, "url": link + acc + "-index.htm", "standard": tax, "currency": currency,
                 "amount": raw, "multiplier": [mult.numerator, mult.denominator], "basisThrough": day, "value": amount,
                 "income": income, "incomeRounding": 0, "listedRatio": factor, "splitDivisor": divisor, "filed": filed,
                 "end": end, "start": start, "overlapYears": witnesses}
        stamp["ratioAtFill"] = {k: scoped.get(k) for k in ("basis", "epsFactor", "periodScoped", "underlying")}
        if public or ratio_proof(scoped, cik, acc):
            stamp["coverUrl"] = ratio_proof(scoped, cik, acc) or link + "R1.htm"
        a["values"].setdefault(FIELD, [None]*len(ends))[i] = amount
        receipts = a.setdefault("filedEps", [None]*len(ends))
        receipts[i] = {**(receipts[i] or {}), FIELD: stamp}
        sources = a.setdefault("fieldSrc", [None]*len(ends))
        sources[i] = {**(sources[i] or {}), FIELD: "sec"}
        new.setdefault("quality", {}).setdefault("revisions", []).append({
            "kind": "foreign-filed-eps", "period": "annual", "end": ends[i], "field": FIELD, "old": None, "new": amount,
            "seen": day, "accn": acc, "url": stamp["url"], "taxonomy": tax, "currency": currency, "storedIncome": income,
            "reported": raw, "effectiveMultiplier": float(mult), "cik": cik, "filedEps": stamp})
    return new, held


def receipt_still_on_basis(doc, stamp):
    if stamp.get("rule") != RULE:
        return True
    ratio = doc.get("adrRatio") or {}
    if {k: ratio.get(k) for k in ("basis", "epsFactor", "periodScoped", "underlying")} != stamp.get("ratioAtFill"):
        return False
    split = doc.get("split") or {}
    if not us_annual_pe.valid_split_entries(split):
        return False
    actions = set(map(tuple, split.get("events") or []))
    return (not any(stamp["end"] < d <= stamp["filed"] for d, _ in actions)
            and not any(d > stamp["end"] and (d, n) not in actions for d, n in split.get("proven") or [])
            and prod(n for d, n in actions if d > stamp["filed"]) == stamp["splitDivisor"])
