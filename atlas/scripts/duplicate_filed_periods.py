"""Resolve duplicate financial periods using original filings, never the equality itself.

An accession is the *current* statement only for its own final reporting date. Later comparative
numbers cannot vote an original out. Additive properties need a separate nine-month or FY check;
per-share figures are never subtracted, summed, divided or generated from income.
"""

from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from math import isfinite
import re

KIND = "filed-duplicate-period"
PAIR = ("revenue", "netIncome")
EPS = {"epsBasic", "epsDiluted"}
PER_SHARE = EPS | {"dilutedShares"}
ADD = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "netIncome": ("NetIncomeLoss",),
    "grossProfit": ("GrossProfit",),
    "costOfRevenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "operatingIncome": ("OperatingIncomeLoss",),
    "pretaxIncome": (
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ),
    "taxProvision": ("IncomeTaxExpenseBenefit",),
    "interestExpense": ("InterestExpense",),
    "operatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment",),
}
TAGS = {
    **ADD,
    "epsBasic": ("EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"),
    "epsDiluted": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
    "dilutedShares": ("WeightedAverageNumberOfDilutedSharesOutstanding",),
}
ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
DURATION = {1: (77, 104), 2: (166, 197), 3: (252, 288), 4: (345, 380)}


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def cell(section, key, i):
    col = section.get(key)
    return col[i] if isinstance(col, list) and 0 <= i < len(col) else None


@lru_cache(maxsize=4096)
def day(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def span(start, end, n):
    a, b = day(start), day(end)
    return bool(a and b and DURATION[n][0] <= (b - a).days + 1 <= DURATION[n][1])


def exact_end(section, i):
    return cell(section, "secEnd", i) or cell(section, "end", i)


def access(cik, acc):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"


def groups(doc):
    if doc.get("market") != "US":
        return
    for kind in ("annual", "quarterly"):
        s = doc.get(kind) or {}
        matches = defaultdict(list)
        for i, end in enumerate(s.get("end", ())):
            r, n = (cell(s.get("values", {}), f, i) for f in PAIR)
            if day(end) and number(r) and number(n) and abs(r) > 100_000:
                matches[r, n].append(i)
        for indices in matches.values():
            if len({s["end"][i] for i in indices}) > 1:
                yield kind, indices


class Facts:
    """Undimensioned, unambiguous amounts within an exact issuer / currency / accession / duration."""

    def __init__(self, doc, cik, data):
        self.values = defaultdict(lambda: defaultdict(set))
        self.reporting = defaultdict(list)
        self.tags = dict(TAGS)
        if (doc.get("secConcepts") or {}).get("netIncome") == ["ProfitLoss"]:
            self.tags["netIncome"] = ("ProfitLoss",)  # expressly consolidated, not ordinary income
        if not cik or str((data or {}).get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
            return
        observed, forms, filed = defaultdict(set), {}, {}
        units = {
            "epsBasic": doc["currency"] + "/shares",
            "epsDiluted": doc["currency"] + "/shares",
            "dilutedShares": "shares",
        }
        taxonomies = data.get("facts", {})
        taxonomy = taxonomies.get("us-gaap", {})
        if not taxonomy and doc.get("foreignReporter") and taxonomies.get("ifrs-full"):
            taxonomy = taxonomies["ifrs-full"]
            self.tags = {
                "revenue": ("Revenue", "RevenueFromContractsWithCustomers"),
                "netIncome": ("ProfitLossAttributableToOwnersOfParent",),
                "grossProfit": ("GrossProfit",),
                "costOfRevenue": ("CostOfSales",),
                "operatingIncome": ("ProfitLossFromOperatingActivities",),
                "pretaxIncome": ("ProfitLossBeforeTax",),
                "epsBasic": ("BasicEarningsLossPerShare",),
                "epsDiluted": ("DilutedEarningsLossPerShare",),
                "operatingCashFlow": ("CashFlowsFromUsedInOperatingActivities",),
                "capex": ("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",),
            }
        if not taxonomy:
            return
        for field, tags in self.tags.items():
            for tag in tags:
                for row in taxonomy.get(tag, {}).get("units", {}).get(units.get(field, doc["currency"]), []):
                    a, b, acc, form, fdate, v = (row.get(k) for k in ("start", "end", "accn", "form", "filed", "val"))
                    if (
                        form not in {"10-Q", "10-Q/A", "10-K", "10-K/A", "20-F", "20-F/A", "6-K"}
                        or not number(v)
                        or not ACC.fullmatch(acc or "")
                        or not (day(a) and day(b) and day(fdate) and a <= b <= fdate)
                        or any(row.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg"))
                    ):
                        continue
                    self.values[acc, b][tag].add((a, v))
                    if any(span(a, b, n) for n in range(1, 5)):
                        observed[acc].add(b)
                    forms[acc], filed[acc] = form, fdate
        # A sparse filing can have only a comparative income context. An ordinary
        # balance-sheet instant later in that same filing still disqualifies the
        # comparative from being mistaken for its own original. Do not use the
        # cover-page shares date (it can legitimately be after the reporting date).
        for tag in (
            "Assets",
            "AssetsCurrent",
            "CurrentAssets",
            "Liabilities",
            "LiabilitiesAndStockholdersEquity",
            "EquityAndLiabilities",
            "CashAndCashEquivalentsAtCarryingValue",
            "CashAndCashEquivalents",
        ):
            for row in taxonomy.get(tag, {}).get("units", {}).get(doc["currency"], []):
                a, b = row.get("accn"), row.get("end")
                if (
                    a in observed
                    and not row.get("start")
                    and day(b)
                    and b <= filed[a]
                    and number(row.get("val"))
                    and row.get("filed") == filed[a]
                    and row.get("form") == forms[a]
                    and not any(row.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg"))
                ):
                    observed[a].add(b)
        for acc, ends in observed.items():
            b = max(ends)
            if 0 <= (day(filed[acc]) - day(b)).days <= 185:
                self.reporting[b].append((filed[acc], acc, forms[acc]))
        for entries in self.reporting.values():
            entries.sort()

    def current(self, end, form):
        """Multiple competing originals or amendments: do not decide which basis prevailed."""
        entries = [(d, a, f) for d, a, f in self.reporting.get(end, ()) if f.removesuffix("/A") in form]
        return entries[0][1] if len(entries) == 1 and not entries[0][2].endswith("/A") else None

    def reading(self, acc, end, n, field):
        """Do not choose the largest/smallest, average competing tags, or accept alternate period starts."""
        bucket = self.values.get((acc, end), {})
        by_field = {(a, v) for tag in self.tags.get(field, ()) for a, v in bucket.get(tag, ()) if span(a, end, n)}
        if len(by_field) != 1:
            return None
        a, v = next(iter(by_field))
        tags = [t for t in self.tags[field] if (a, v) in bucket.get(t, ())]
        return a, v, tags


def subsections(doc, fy):
    q, y = doc.get("quarterly") or {}, doc.get("annual") or {}
    indices = defaultdict(list)
    for i, year in enumerate(q.get("fy", [])):
        quarter = cell(q, "fq", i)
        if year == fy and quarter in (1, 2, 3, 4):
            indices[quarter].append(i)
    a = [i for i, year in enumerate(y.get("fy", [])) if year == fy]
    return {n: ids[0] for n, ids in indices.items() if len(ids) == 1}, (a[0] if len(a) == 1 else None)


def consecutive(start, end):
    return bool(day(start) and day(end) and day(start) == day(end) + timedelta(days=1))


def quarter_basis(doc, field, facts, fy, n, candidate_positions):
    """Certified single quarter using same-tag fiscal chain. Returns a proof or no answer.

    For Q4 an original 10-K that itself restates the first nine months is authoritative for
    BOTH columns; only use a separate original Q3 if no same-accession comparator exists
    and the entire saved nine-month basis agrees. Never derive EPS or weighted shares.
    """
    q, y = doc["quarterly"], doc["annual"]
    quarters, yi = subsections(doc, fy)
    if n not in quarters:
        return
    i, currency = quarters[n], doc["currency"]
    end = exact_end(q, i)
    fyend = exact_end(y, yi) if yi is not None else None
    yf = facts.current(fyend, {"10-K", "20-F"}) if fyend else None
    q3end = exact_end(q, quarters[3]) if 3 in quarters else None
    q3filing = facts.current(q3end, {"10-Q", "6-K"}) if q3end else None
    cf = yf if n == 4 else facts.current(end, {"10-Q", "6-K"})
    if not cf:
        return
    single = facts.reading(cf, end, 1, field)
    stored_year = cell(y.get("values", {}), field, yi) if yi is not None else None
    yr = facts.reading(yf, fyend, 4, field)
    if field in PER_SHARE:
        return (
            {
                "value": single[1],
                "accn": cf,
                "tag": single[2][0],
                "method": "printed-single-quarter",
                "start": single[0],
                "currency": currency,
            }
            if single
            else None
        )
    if yr and number(stored_year) and yr[1] != stored_year:
        return  # audit disagrees with this source basis
    nine_in_k = facts.reading(yf, q3end, 3, field)
    nine = nine_in_k or facts.reading(q3filing, q3end, 3, field)
    nine_acc = yf if nine_in_k else q3filing
    if n == 4:
        if not (
            end == fyend
            and yr
            and nine
            and yr[0] == nine[0]
            and number(stored_year)
            and set(yr[2]) & set(nine[2])
            and all(j in quarters for j in (1, 2, 3))
        ):
            return
        prev = [cell(q.get("values", {}), field, quarters[j]) for j in (1, 2, 3)]
        if not all(map(number, prev)) or sum(prev) != nine[1]:
            return
        derived = yr[1] - nine[1]
        if not nine_in_k and not single:
            return  # separate original FY and nine months alone do not prove post-restatement compatibility
        if single and (single[1] != derived or not consecutive(single[0], q3end)):
            return
        return {
            "value": derived,
            "accn": cf,
            "tag": sorted(set(yr[2]) & set(nine[2]))[0],
            "method": "original-FY-minus-reconciled-nine-months",
            "anchorAccn": nine_acc,
            "fiscalStart": yr[0],
            "nineEnd": q3end,
            "annual": yr[1],
            "nineMonths": nine[1],
            "currency": currency,
        }
    if not single or not nine:
        return
    # The first three quarters may ALL have been copied to another year. Use each
    # original separately, not the three suspect stored values as corroboration.
    start, parts, accs, tags, prior_end = nine[0], [], [], set(nine[2]), None
    for j in (1, 2, 3):
        if j not in quarters:
            return
        ix = quarters[j]
        b = exact_end(q, ix)
        af = facts.current(b, {"10-Q", "6-K"})
        piece = facts.reading(af, b, 1, field)
        if (
            not piece
            or (prior_end is None and piece[0] != start)
            or (prior_end is not None and not consecutive(piece[0], prior_end))
        ):
            return
        stored = cell(q.get("values", {}), field, ix)
        if number(stored) and stored != piece[1] and ("quarterly", ix) not in candidate_positions:
            return
        tags.intersection_update(piece[2])
        parts.append(piece[1])
        accs.append(af)
        prior_end = b
    if not tags or sum(parts) != nine[1]:
        return
    return {
        "value": single[1],
        "accn": cf,
        "tag": sorted(tags)[0],
        "method": "original-quarter-to-nine-months",
        "start": single[0],
        "anchorAccn": nine_acc,
        "quarterAccns": accs,
        "parts": parts,
        "nineMonths": nine[1],
        "currency": currency,
    }


def fiscal_table(doc, field, facts, fy, n):
    """A 10-K can print all four quarter columns, including the issuer's restated comparatives.
    Do not confuse a later-year comparative tag with the *own FY* quarterly table.
    """
    if n not in (1, 2, 3, 4) or field in PER_SHARE:
        return None
    q, y = doc["quarterly"], doc["annual"]
    qs, yi = subsections(doc, fy)
    if yi is None or set(qs) != {1, 2, 3, 4}:
        return None
    ye = exact_end(y, yi)
    af = facts.current(ye, {"10-K", "20-F"})
    full = facts.reading(af, ye, 4, field)
    if not full or full[1] != cell(y["values"], field, yi):
        return None
    vs, prev, tags = [], None, set(full[2])
    for j in range(1, 5):
        b = exact_end(q, qs[j])
        sample = facts.reading(af, b, 1, field)
        if not sample or (prev is None and sample[0] != full[0]) or (prev and not consecutive(sample[0], prev)):
            return None
        tags.intersection_update(sample[2])
        vs.append(sample[1])
        prev = b
    if tags and prev == ye and sum(vs) == full[1]:
        return {
            "value": vs[n - 1],
            "method": "own-10K-quarter-table-to-FY",
            "tag": sorted(tags)[0],
            "accn": af,
            "currency": doc["currency"],
            "parts": vs,
            "annual": full[1],
        }


def annual_basis(doc, field, facts, i):
    """No circular check: require four *printed* quarters (Q4 is not annual minus nine).
    A directly printed annual per-share fact is eligible
    only after the original annual revenue/net-income pair itself was reconciled."""
    a, q = doc["annual"], doc["quarterly"]
    fy = cell(a, "fy", i)
    qs, yi = subsections(doc, fy)
    if yi != i or set(qs) != {1, 2, 3, 4}:
        return
    end = exact_end(a, i)
    acc = facts.current(end, {"10-K", "20-F"})
    full = facts.reading(acc, end, 4, field)
    if not full:
        return
    if field in PER_SHARE:
        # These fields are never summed or inferred from the four quarters.
        # The column and share class must independently match the original FY.
        pair = [facts.reading(acc, end, 4, f) for f in PAIR]
        if any(not v or v[0] != full[0] for v in pair):
            return
        return {
            "value": full[1],
            "accn": acc,
            "tag": full[2][0],
            "method": "printed-full-year",
            "start": full[0],
            "currency": doc["currency"],
        }
    parts, accs, tags, last = [], [], set(full[2]), None
    for j in range(1, 5):
        b = exact_end(q, qs[j])
        af = acc if j == 4 else facts.current(b, {"10-Q", "6-K"})
        v = facts.reading(af, b, 1, field)
        if not v or (last is None and v[0] != full[0]) or (last is not None and not consecutive(v[0], last)):
            return
        stored = cell(q.get("values", {}), field, qs[j])
        if not number(stored) or stored != v[1]:
            return
        parts.append(v[1])
        accs.append(af)
        tags.intersection_update(v[2])
        last = b
    if tags and last == end and sum(parts) == full[1]:
        return {
            "value": full[1],
            "accn": acc,
            "tag": sorted(tags)[0],
            "method": "original-FY-to-four-printed-quarters",
            "quarterAccns": accs,
            "parts": parts,
            "currency": doc["currency"],
        }


def shares_ok(doc, end):
    # A release in ordinary shares is not automatically EPS/ADR; an old printed
    # EPS before a share-basis change is not today's historical split-adjusted EPS.
    if doc.get("foreignReporter"):
        adr = doc.get("adrRatio") or {}
        if adr.get("epsFactor") != 1 or adr.get("basis") not in {"ADR", "ordinary"}:
            return False
    split = doc.get("split") or {}
    if not isinstance(split.get("events"), list):
        return False
    if split.get("adjusted") and not split.get("events"):
        return False
    for event in split.get("events") or []:
        stamp = event.get("date") if isinstance(event, dict) else None
        if not day(stamp) or stamp > end:
            return False
    return True


def reviewed_table(doc, i, peers, item):
    """Validate hand-transcribed *source* columns, not ticker-based replacement values.
    A changed annual, contradictory sibling, currency or reporting basis invalidates its proof.
    Some FPI quarters are absent from Company Facts but present in the actual 6-K exhibit.
    """
    q, y = doc["quarterly"], doc["annual"]
    end = exact_end(q, i)
    if (
        item["currency"] != doc.get("currency")
        or item["peerEnd"] not in [exact_end(q, p) for p in peers]
        or len(item["quarterPairs"]) != 4
        or end not in item["periodEnds"]
    ):
        return {}, {}
    peer = next(p for p in peers if exact_end(q, p) == item["peerEnd"])
    if [cell(q["values"], f, peer) for f in PAIR] != item["peerPair"]:
        return {}, {}
    years = [j for j in range(len(y.get("end", []))) if exact_end(y, j) == item["fyEnd"]]
    if len(years) != 1:
        return {}, {}
    good, held = {}, {}
    for slot, field in enumerate(PAIR):
        fy = item["fy"][slot]
        nine = (item.get("nine") or [None, None])[slot]
        parts = [p[slot] for p in item["quarterPairs"]]
        if fy != cell(y["values"], field, years[0]) or parts[3] is None:
            continue
        if nine is not None and nine + parts[3] != fy:
            continue
        if None not in parts and sum(parts) != fy:
            continue
        if None in parts and nine is None:
            continue
        if item.get("scopeConflict", {}).get(field):
            held[field] = item["scopeConflict"][field]
            continue
        if any(
            number(stored) and number(value) and stored != value
            for b, value in zip(item["periodEnds"], parts, strict=True)
            if b != end
            for j in range(len(q["end"]))
            if exact_end(q, j) == b
            for stored in [cell(q["values"], field, j)]
        ):
            held[field] = "another stored quarter differs from the release scope"
            continue
        if parts[item["periodEnds"].index(end)] != item["reported"][field]:
            continue
        good[field] = True
    if "netIncome" not in good:
        return {}, held
    base = {
        "method": "filed-table-to-audited-FY",
        "accn": item["accn"],
        "url": item["url"],
        "currency": item["currency"],
        "label": item["label"],
        "fiscalEnd": item["fyEnd"],
        "FYPair": item["fy"],
        "quarterPairs": item["quarterPairs"],
        "annualUrl": item["annualUrl"],
        "peerUrl": item["peerUrl"],
        "sources": item["quarterUrls"],
    }
    if "nine" in item:
        base["nineMonthPair"] = item["nine"]
    out = {
        field: {**base, "value": value}
        for field, value in item["reported"].items()
        if (field in good or (field not in PAIR and (len(good) == 2 or field in PER_SHARE)))
    }
    extra = item.get("alsoReported", {})
    if extra and len(good) == 2:
        before = item["periodEnds"][0]
        xs = [j for j in range(len(q["end"])) if exact_end(q, j) == before]
        for field, val in extra["values"].items():
            old = cell(q["values"], field, xs[0]) if len(xs) == 1 else None
            if number(old) and old + val == extra["halfYear"].get(field):
                out[field] = {
                    **base,
                    "value": val,
                    "columnUrl": extra["url"],
                    "columnAccn": extra["accn"],
                    "q1": old,
                    "halfYear": extra["halfYear"][field],
                    "columnLabel": extra["label"],
                }
    return out, held


def matching_unchanged(doc, kind, i, facts):
    """The period's own printed pair can independently confirm a legitimate equality."""
    sec = doc[kind]
    end = exact_end(sec, i)
    n = 4 if kind == "annual" else 1
    qn = cell(sec, "fq", i)
    af = facts.current(end, {"10-K", "20-F"} if n == 4 or qn == 4 else {"10-Q", "6-K"})
    if not af:
        return
    vals = [facts.reading(af, end, n, f) for f in PAIR]
    if all(vals) and vals[0][0] == vals[1][0] and [v[1] for v in vals] == [cell(sec["values"], f, i) for f in PAIR]:
        return af


def corroborated_peer(doc, kind, i, facts, cik, book):
    """Which period *really* owns the old pair? A different original by itself could
    simply precede a legitimate restatement, not identify the copied quarter."""
    sec = doc[kind]
    end = exact_end(sec, i)
    stored = [cell(sec["values"], f, i) for f in PAIR]
    cur = matching_unchanged(doc, kind, i, facts)
    if cur:
        return access(cik, cur)
    for item in book:
        if (
            str(item["cik"]).lstrip("0") == str(cik).lstrip("0")
            and item["peerEnd"] == end
            and item["peerPair"] == stored
            and item["currency"] == doc["currency"]
            and item["period"] == kind
        ):
            return item["peerUrl"]
    if kind != "quarterly":
        return None
    fy = cell(sec, "fy", i)
    n = cell(sec, "fq", i)
    table = [fiscal_table(doc, f, facts, fy, n) for f in PAIR]
    if all(table) and [v["value"] for v in table] == stored:
        return access(cik, table[0]["accn"])
    # An audited annual can restate Q1-Q3 in the annual filing while omitting Q4.
    qs, yi = subsections(doc, fy)
    if n not in (1, 2, 3) or yi is None or not all(j in qs for j in (1, 2, 3)):
        return None
    y = doc["annual"]
    ye = exact_end(y, yi)
    af = facts.current(ye, {"10-K", "20-F"})
    for f, value in zip(PAIR, stored, strict=True):
        fyval = facts.reading(af, ye, 4, f)
        nine = facts.reading(af, exact_end(sec, qs[3]), 3, f)
        if not fyval or not nine or fyval[0] != nine[0] or fyval[1] != cell(y["values"], f, yi):
            return None
        prior = None
        common = set(nine[2]) & set(fyval[2])
        pieces = []
        for j in (1, 2, 3):
            b = exact_end(sec, qs[j])
            p = facts.reading(af, b, 1, f)
            if (
                not p
                or (not prior and p[0] != nine[0])
                or (prior and not consecutive(p[0], prior))
                or p[1] != cell(sec["values"], f, qs[j])
            ):
                return None
            pieces.append(p[1])
            common.intersection_update(p[2])
            prior = b
        if not common or sum(pieces) != nine[1] or pieces[n - 1] != value:
            return None
    return access(cik, af)


def reject_copied_normalizations(doc, cik, book, today):
    """A compound signature can disprove a vendor series, not supply a replacement.
    Require both independently identified periods, their reported operating-income bridge
    and *all three* normalized vendor metrics in the peer. No computed number is published."""
    q = doc.get("quarterly") or {}
    audit = []
    revisions = (doc.get("quality") or {}).get("revisions", [])
    for item in book:
        fp = item.get("normalizedFingerprints")
        if not fp or str(item["cik"]).lstrip("0") != str(cik).lstrip("0") or fp["units"] != doc.get("currency"):
            continue
        own, peer = item["end"], item["peerEnd"]
        if own not in q.get("end", ()) or peer not in q["end"]:
            continue
        i, j = q["end"].index(own), q["end"].index(peer)
        certified, _ = reviewed_table(doc, i, [j], item)
        if not all(f in certified and cell(q["values"], f, i) == certified[f]["value"] for f in PAIR):
            continue
        if not any(
            r.get("kind") == KIND
            and r.get("field") == "revenue"
            and r.get("end") == own
            and r.get("old") == item["peerPair"][0]
            and r.get("new") == certified["revenue"]["value"]
            and r.get("accn") == item["accn"]
            for r in revisions
        ):
            continue
        columns = fp["printedColumns"]
        signature = {}
        for k, n in ((i, "own"), (j, "peer")):
            a = columns[n]
            normalized = a["revenue"] - a["totalExpenses"] + a["otherOperating"]
            if (
                a["revenue"] != cell(q["values"], "revenue", k)
                or normalized + a["derivatives"] != a["reportedOperating"]
                or a["reportedOperating"] != cell(q["values"], "operatingIncomeReported", k)
            ):
                break
            cost = a["vesselExpenses"] + a["depreciation"]
            signature[n] = {"costOfRevenue": cost, "grossProfit": a["revenue"] - cost, "operatingIncome": normalized}
        if len(signature) != 2 or any(cell(q["values"], f, j) != v for f, v in signature["peer"].items()):
            continue
        fields = {}
        for field, wrong in signature["peer"].items():
            if (
                wrong == signature["own"][field]
                or cell(q["values"], field, i) != wrong
                or (cell(q, "fieldSrc", i) or {}).get(field, cell(q, "src", i)) != "yahoo"
            ):
                continue
            proof = {
                "method": "wrong-period-normalized-components",
                "value": None,
                "accn": fp["sourceAccn"],
                "anchorAccn": item["accn"],
                "peerAccn": fp["peerAccn"],
                "url": fp["source"],
                "peerUrl": fp["peerSource"],
                "currency": fp["units"],
                "ownEnd": own,
                "peerEnd": peer,
                "printedColumns": columns,
            }
            receipt = {
                "kind": KIND,
                "period": "quarterly",
                "end": own,
                "field": field,
                "old": wrong,
                "new": None,
                "accn": fp["sourceAccn"],
                "source": fp["source"],
                "duplicateEnds": [peer],
                "peerSource": fp["peerSource"],
                "proof": proof,
                "currency": doc["currency"],
            }
            if not any(all(r.get(k) == v for k, v in receipt.items()) for r in revisions):
                revisions.append({**receipt, "seen": today})
            q["values"][field][i] = None
            fields[field] = {
                "old": wrong,
                "new": None,
                "reason": "other-quarter-fingerprint-no-filed-replacement",
                "proof": proof,
            }
        if fields:
            pair = [certified[f]["value"] for f in PAIR]
            audit.append(
                {
                    "symbol": doc["symbol"],
                    "period": "quarterly",
                    "end": own,
                    "peerEnds": [peer],
                    "oldPair": pair,
                    "fields": fields,
                    "status": "foreign-period-normalization-refuted",
                }
            )
    return audit


def source_meta(doc, section, i, r):
    """Supersede the disproved *active* source, not an unrelated receipt or the whole row."""
    f, end = r["field"], r["end"]
    old = cell(section, "fieldSrc", i) or {}
    altered = False
    if old.get(f, cell(section, "src", i)) != "sec":
        col = section.setdefault("fieldSrc", [None] * len(section["end"]))
        col[i] = {**old, f: "sec"}
        altered = True
    if f in EPS and r["period"] == "quarterly":
        facts = doc.get("secQ4EpsFacts", {}).get(end, {})
        prior = facts.get(f)
        if isinstance(prior, dict) and prior.get("value") == r["old"]:
            r.setdefault("supersededSecQ4Fact", prior)
            del facts[f]
            if not facts:
                doc["secQ4EpsFacts"].pop(end, None)
            altered = True
    return altered


def restore(doc, previous=None):
    """Reapply only a specifically refuted old value. A newly filed third value, split or
    currency change cannot be overwritten merely because this ledger also matches the date."""
    changed = False
    if previous and (doc.get("symbol"), doc.get("currency")) != (previous.get("symbol"), previous.get("currency")):
        previous = None
    active = list((doc.get("quality") or {}).get("revisions") or [])
    for r in ((previous or {}).get("quality") or {}).get("revisions") or []:
        if r.get("kind") == KIND and r not in active and r.get("end") in (doc.get(r["period"]) or {}).get("end", ()):
            active.append(r)
            changed = True
    if not any(r.get("kind") == KIND for r in active):
        return changed
    for r in active:
        if r.get("kind") != KIND or r.get("currency") != doc.get("currency"):
            continue
        section = doc.get(r["period"]) or {}
        if r["end"] not in section.get("end", ()) or (r["field"] in PER_SHARE and not shares_ok(doc, r["end"])):
            continue
        idx = section["end"].index(r["end"])
        if cell(section.get("values", {}), r["field"], idx) == r["old"]:
            if (r.get("proof") or {}).get("method") == "wrong-period-normalized-components" and (
                    (cell(section, "fieldSrc", idx) or {}).get(r["field"], cell(section, "src", idx)) != "yahoo"):
                continue  # this disproof identifies the peer's vendor normalization, not a new direct filing
            section["values"][r["field"]][idx] = r["new"]
            changed = True
        if r["new"] is not None and cell(section.get("values", {}), r["field"], idx) == r["new"]:
            changed = source_meta(doc, section, idx, r) or changed
    if changed:
        doc.setdefault("quality", {})["revisions"] = active
    return changed


def proven_field(doc, kind, i, field, facts, cik, positions, receipt):
    if field in receipt:
        return dict(receipt[field])
    sec = doc[kind]
    fy = cell(sec, "fy", i)
    n = cell(sec, "fq", i)
    proof = (
        annual_basis(doc, field, facts, i) if kind == "annual" else quarter_basis(doc, field, facts, fy, n, positions)
    )
    if not proof and kind == "quarterly" and field not in PER_SHARE:
        proof = fiscal_table(doc, field, facts, fy, n)
    if proof:
        proof["url"] = access(cik, proof["accn"])
    return proof


def owns_field(doc, kind, peer, field, old, facts, cik, book):
    sec = doc[kind]
    end = exact_end(sec, peer)
    number_of_quarters = 4 if kind == "annual" else 1
    for item in book:
        if (
            str(cik).lstrip("0") == str(item["cik"]).lstrip("0")
            and kind == item["period"]
            and doc["currency"] == item["currency"]
            and end == item["peerEnd"]
            and item.get("peerReported", {}).get(field) == old
        ):
            return item["peerUrl"]
    acc = facts.current(end, {"10-K", "20-F"} if kind == "annual" or cell(sec, "fq", peer) == 4 else {"10-Q", "6-K"})
    val = facts.reading(acc, end, number_of_quarters, field)
    if val and val[1] == old:
        return access(cik, acc)
    if kind == "quarterly" and field not in PER_SHARE:
        proof = fiscal_table(doc, field, facts, cell(sec, "fy", peer), cell(sec, "fq", peer))
        if proof and proof["value"] == old:
            return access(cik, proof["accn"])
        # An own-FY 10-K may explicitly restate Q1-Q3. Check that the very
        # same 10-K supports the peer's revenue/profit pair and this column.
        _, yi = subsections(doc, cell(sec, "fy", peer))
        if yi is not None and cell(sec, "fq", peer) in (1, 2, 3):
            y = doc["annual"]
            ye = exact_end(y, yi)
            a = facts.current(ye, {"10-K", "20-F"})
            fps = facts.reading(a, end, 1, field)
            if fps and fps[1] == old and corroborated_peer(doc, kind, peer, facts, cik, book) == access(cik, a):
                return access(cik, a)
    return None


def closing_quarters(doc, facts, cik, shared_cik, today):
    """The fourth quarter of a year whose earlier quarters this review corrected.

    It was either the year less the refuted quarters or itself the next year's, and no equal pair marks it. Corrected
    only to the figure printed in the year's own 10-K, and an amount only when it is also the year less the nine
    months now stored. Per-share figures need that filing's own revenue and net income of the quarter to be the
    stored ones."""
    q = doc["quarterly"]
    receipts = [r for r in (doc.get("quality") or {}).get("revisions") or [] if r.get("kind") == KIND and r["period"] == "quarterly"]
    touched = defaultdict(set)
    for r in receipts:
        if r["end"] in q["end"]:
            i = q["end"].index(r["end"])
            if cell(q, "fq", i) in (1, 2, 3) and cell(q["values"], r["field"], i) == r["new"]:
                touched[cell(q, "fy", i)].add(r["field"])
    events = []
    for fy in sorted(touched):
        quarters, _ = subsections(doc, fy)
        if 4 not in quarters:
            continue
        i = quarters[4]
        end = exact_end(q, i)
        acc = facts.current(end, {"10-K", "20-F"})
        fields = {}
        # Amounts first: they decide whether the per-share figures of this filing are on the stored basis.
        for field in sorted(q["values"], key=lambda f: f in PER_SHARE):
            old, printed = cell(q["values"], field, i), facts.reading(acc, end, 1, field)
            if not number(old) or not printed or printed[1] == old:
                continue
            if field in PER_SHARE:
                pair = [facts.reading(acc, end, 1, f) for f in PAIR]
                if (
                    shared_cik
                    or not touched[fy] & set(PAIR)
                    or not shares_ok(doc, end)
                    or any(not v or v[1] != cell(q["values"], f, i) for f, v in zip(PAIR, pair, strict=True))
                ):
                    continue
                proof = quarter_basis(doc, field, facts, fy, 4, set())
            elif field in touched[fy]:
                proof = quarter_basis(doc, field, facts, fy, 4, set())
            else:
                continue
            if not proof or proof["value"] != printed[1]:
                continue
            if any(
                r.get("field") == field
                and r.get("end") == q["end"][i]
                and r.get("period") == "quarterly"
                and r.get("old") == proof["value"]
                and r.get("new") != r.get("old")
                and r.get("kind") not in {"restated", "basis-unrestated"}
                for r in doc["quality"]["revisions"]
            ):
                continue  # an earlier review refuted this very figure
            proof.update(url=access(cik, proof["accn"]), closesYear=fy)
            fields[field] = {"old": old, "new": proof["value"], "reason": "closes-the-corrected-year", "proof": proof}
            receipt = {
                "kind": KIND,
                "period": "quarterly",
                "end": q["end"][i],
                "field": field,
                "old": old,
                "new": proof["value"],
                "seen": today,
                "currency": doc["currency"],
                "accn": proof["accn"],
                "source": proof["url"],
                "proof": proof,
            }
            doc["quality"]["revisions"].append(receipt)
            q["values"][field][i] = proof["value"]
            source_meta(doc, q, i, receipt)
        if fields:
            events.append(
                {
                    "symbol": doc["symbol"],
                    "period": "quarterly",
                    "end": q["end"][i],
                    "peerEnds": [],
                    "oldPair": [fields.get(f, {}).get("old", cell(q["values"], f, i)) for f in PAIR],
                    "fields": fields,
                    "status": "closes-the-corrected-year",
                }
            )
    return events


def review(doc, cik, payload, book, today, *, facts=None, shared_cik=False):
    """Snapshot all decisions before writing. Audits include unchanged and refused fields."""
    changed = restore(doc)
    found = list(groups(doc))
    if not found:
        refuted = reject_copied_normalizations(doc, cik, book, today) if not shared_cik else []
        return refuted, bool(refuted) or changed
    positions = {(k, i) for k, indices in found for i in indices}
    facts = facts or Facts(doc, cik, payload)
    index = {(str(r["cik"]).lstrip("0"), r["period"], r["end"]): r for r in book}
    previous = (doc.get("quality") or {}).get("revisions") or []
    audited = []
    for kind, indices in found:
        s = doc[kind]
        for i in indices:
            end = s["end"][i]
            peers = [j for j in indices if s["end"][j] != end]
            one = {
                "symbol": doc["symbol"],
                "period": kind,
                "end": end,
                "peerEnds": [s["end"][p] for p in peers],
                "oldPair": [cell(s["values"], f, i) for f in PAIR],
                "fields": {},
            }
            reviewed = index.get((str(cik).lstrip("0"), kind, exact_end(s, i)))
            receipt, denied = reviewed_table(doc, i, peers, reviewed) if reviewed else ({}, {})
            confirmed = corroborated_peer(doc, kind, i, facts, cik, book)
            owned_by = next((u for peer in peers if (u := corroborated_peer(doc, kind, peer, facts, cik, book))), None)
            direct = {}

            if not confirmed:
                for f in PAIR:
                    if f not in denied:
                        direct[f] = proven_field(doc, kind, i, f, facts, cik, positions, receipt)
            changed_fields = {f for f, p in direct.items() if p and p["value"] != cell(s["values"], f, i)}
            authorized = (
                bool(changed_fields)
                and bool(owned_by)
                and (all(direct.get(f) for f in PAIR) or all(direct.get(f) or f in denied for f in PAIR))
            )
            # A directly printed Q4 (including legitimate coincidence) is not a
            # warrant to revert a reclassification on its peer. Require a bridge.
            if confirmed:
                one.update(status="original-supports-stored-pair", source=confirmed)
            elif authorized:
                one["status"] = "original-and-cumulative-agree"
                one["peerSource"] = owned_by
            else:
                if changed_fields and not owned_by:
                    one["status"] = "no-original-confirms-peer-ownership"
                elif not payload and not reviewed:
                    one["status"] = "no-issuer-archive"
                elif not any(facts.reporting.get(exact_end(s, i), ())) and not reviewed:
                    one["status"] = "no-original-for-exact-reporting-end"
                else:
                    one["status"] = "no-coherent-original-and-cumulative"
            for f in s["values"]:
                old = cell(s["values"], f, i)
                if not number(old):
                    continue  # missing cells are not repair targets
                same = any(old == cell(s["values"], f, p) for p in peers)
                if f not in PAIR and not same and not (receipt and f in receipt):
                    if f in {"epsBasic", "epsDiluted", "dilutedShares", "grossProfit", "operatingCashFlow", "capex"}:
                        one["fields"][f] = {
                            "old": old,
                            "new": old,
                            "reason": (reviewed or {}).get("fieldWarnings", {}).get(f) or "not-a-duplicate-peer-field",
                        }
                    continue
                p = None
                if f in denied:
                    why = denied[f]
                elif not authorized:
                    why = one["status"]
                elif f in PER_SHARE and (not shares_ok(doc, exact_end(s, i)) or (shared_cik and f not in receipt)):
                    why = "share-basis-not-proven"
                else:
                    p = direct.get(f) if f in PAIR else proven_field(doc, kind, i, f, facts, cik, positions, receipt)
                    if p and f not in PAIR and p["value"] != old:
                        # A quarter table in the own FY filing may confirm an auxiliary
                        # column across editions, but it must print the same new pair.
                        primary_accs = {v["accn"] for v in direct.values() if v}
                        if p["accn"] not in primary_accs:
                            n = 4 if kind == "annual" else 1
                            pair = [facts.reading(p["accn"], exact_end(s, i), n, name) for name in PAIR]
                            if any(
                                not v or not direct.get(name) or v[1] != direct[name]["value"]
                                for name, v in zip(PAIR, pair, strict=True)
                            ):
                                one["fields"][f] = {
                                    "old": old,
                                    "new": old,
                                    "reason": "auxiliary-filing-pair-basis-not-proven",
                                }
                                continue
                        owner = next(
                            (
                                src
                                for j in peers
                                if cell(s["values"], f, j) == old
                                and (src := owns_field(doc, kind, j, f, old, facts, cik, book))
                            ),
                            None,
                        )
                        if not owner:
                            one["fields"][f] = {"old": old, "new": old, "reason": "peer-field-source-not-proven"}
                            continue
                        p["peerFieldSource"] = owner
                    if (
                        p
                        and p["value"] != old
                        and any(
                            r.get("field") == f
                            and r.get("end") == end
                            and r.get("period") == kind
                            and r.get("old") == p["value"]
                            and r.get("new") != r.get("old")
                            and r.get("kind") not in {"restated", "basis-unrestated"}
                            for r in previous
                        )
                    ):
                        p = None
                        why = "previously-refuted-value"
                    else:
                        why = "independently-proven" if p else "field-or-scope-not-proven"
                one["fields"][f] = {"old": old, "new": p["value"] if p else old, "reason": why}
                if p:
                    one["fields"][f]["proof"] = p
            audited.append(one)
    for row in audited:
        sec = doc[row["period"]]
        i = sec["end"].index(row["end"])
        for field, v in row["fields"].items():
            if v["old"] == v["new"]:
                continue
            proof = v["proof"]
            doc.setdefault("quality", {}).setdefault("revisions", []).append(
                {
                    "kind": KIND,
                    "period": row["period"],
                    "end": row["end"],
                    "field": field,
                    "old": v["old"],
                    "new": v["new"],
                    "seen": today,
                    "currency": doc["currency"],
                    "accn": proof["accn"],
                    "source": proof["url"],
                    "duplicateEnds": row["peerEnds"],
                    "peerSource": row["peerSource"],
                    "proof": proof,
                }
            )
            sec["values"][field][i] = v["new"]
            source_meta(doc, sec, i, doc["quality"]["revisions"][-1])
            changed = True
    refuted = reject_copied_normalizations(doc, cik, book, today) if not shared_cik else []
    return audited + refuted, changed or bool(refuted)
