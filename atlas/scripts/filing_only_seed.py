"""Evidence-only first statements. No requests, ticker overrides, inferred EPS or synthetic quarters.

For a periodic report use the registrant's *own* current fiscal period (not a comparative).
Registration filings lack a reliable report date and often include financials of a predecessor:
require same-accession DEI registrant name AND non-shell declaration, no former name, no
business-combination report, and only paired undimensioned numeric facts. Missing proof is normal.
BDC figures use distinct field identifiers so ordinary sales/growth screens cannot consume them.
"""

from collections import defaultdict
import re

import build_financials as fin
import registration_seed_cover as reg_cover

# Contract revenue alone can be only a component; require an issuer-wide total.
REVENUE = ("Revenues", "Revenue")
INCOME = ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent")
# FASB investment-company implementation guide, example 2, L59: NetIncomeLoss is
# the parent-attributable change in net assets from operations, not InvestmentIncomeNet.
BDC = {
    "bdcInvestmentIncome": ("GrossInvestmentIncomeOperating",),
    "bdcNetAssetsFromOperations": ("NetIncomeLoss",),
}
ACC = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
ELECTION = re.compile(r"814-0*\d+")
REG = re.compile(r"(?:S-1|F-1|424B[1-8])")
PERIODIC = {"10-Q", "10-K", "20-F", "40-F", "6-K"}


def recordset(sub):
    recent = (sub.get("filings") or {}).get("recent") or {}

    def value(key, i):
        col = recent.get(key) or ()
        return str(col[i] or "") if i < len(col) else ""

    return {
        acc: {
            k: value(k, i)
            for k in (
                "form",
                "reportDate",
                "filingDate",
                "fileNumber",
                "items",
                "isInlineXBRL",
                "primaryDocument",
            )
        }
        for i, acc in enumerate(recent.get("accessionNumber") or ())
        if isinstance(acc, str) and ACC.fullmatch(acc)
    }


def elections_before(records, day):
    return sorted(
        (r["filingDate"], r["form"])
        for r in records
        if r["form"] in {"N-54A", "N-54C"}
        and fin.parse_day(r["filingDate"])
        and r["filingDate"] <= day
    )


def bdc(sub):
    records = list(recordset(sub).values())
    elections = elections_before(records, "9999-12-31")
    if elections and elections[-1][1] == "N-54C":
        return False
    periodic = [
        r
        for r in records
        if r["form"].removesuffix("/A") in {"10-Q", "10-K"}
        and fin.parse_day(r["filingDate"])
    ]
    if not periodic:
        return False
    latest = max(periodic, key=lambda r: r["filingDate"])
    return bool(
        ELECTION.fullmatch(latest["fileNumber"])
        or elections
        and elections[-1][1] == "N-54A"
    )


def filed_as_bdc(doc, start, end, records):
    if doc["form"].removesuffix("/A") not in {"10-Q", "10-K"}:
        return False
    events = elections_before(records, end)
    if events and (events[-1][1] == "N-54C" or events[-1][0] > start):
        return False
    return bool(
        ELECTION.fullmatch(doc["fileNumber"]) or events and events[-1][1] == "N-54A"
    )


def listed_bdc_cover(cik, key, sub, cover, today):
    """The universe's optional common-class receipt can vouch for its one accession only."""
    if (
        not isinstance(cover, dict)
        or cover.get("kind") != "bdc"
        or cover.get("cik") != cik
    ):
        return None
    acc = cover.get("accession")
    if (
        not isinstance(acc, str)
        or not ACC.fullmatch(acc)
        or not isinstance(cover.get("title"), str)
    ):
        return None
    if not re.search(r"\bcommon\b", cover["title"], re.I) or re.search(
        r"\b(note|bond|preferred|debt|warrant)s?\b", cover["title"], re.I
    ):
        return None
    if cover.get("exchange") not in {"NASDAQ", "NYSE"} or key not in {
        fin.financials_key(t) for t in sub.get("tickers") or []
    }:
        return None
    r = recordset(sub).get(acc)
    checked = fin.parse_day(cover.get("checked"))
    if not r or not checked or checked > today or r["form"] not in {"10-K", "10-Q"}:
        return None
    if (r["form"], r["fileNumber"], r["filingDate"]) != (
        cover.get("form"),
        cover.get("fileNumber"),
        cover.get("filed"),
    ):
        return None
    events = elections_before(recordset(sub).values(), today.isoformat())
    if (
        not fin.parse_day(r["filingDate"])
        or checked.isoformat() < r["filingDate"]
        or events
        and events[-1][1] == "N-54C"
    ):
        return None
    return acc


def identity_boundary(sub):
    """A successor may retain the SPAC CIK: its own first period must *start* after the transaction.
    Use the filed date as a conservative upper bound if the actual closing day is unavailable.
    An ordinary acquisition alone is not a shell transition.
    """
    # A capitalization/punctuation-only entry in formerNames (AEVEX Corp.) is not a new
    # issuer. A 5.06 shell conversion or 8-K12B remains a hard boundary regardless of name.
    def canonical(text):
        return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())
    renamed = [entry for entry in (sub.get("formerNames") or [])
               if not entry.get("name") or canonical(entry["name"]) != canonical(sub.get("name"))]
    changed_name = bool(renamed)
    renames = [day for entry in renamed if (day := fin.parse_day(str(entry.get("to") or "")[:10]))]
    days = []
    for row in recordset(sub).values():
        form = row["form"].removesuffix("/A")
        # A successor that files as a foreign private issuer never sends the 8-K. The old listing being
        # removed in the same days as the name change is the same event (Spring Valley → General Fusion).
        if form in {"25", "25-NSE"} and (removed := fin.parse_day(row["filingDate"])) and any(
                abs((removed - day).days) <= 10 for day in renames):
            days.append(row["filingDate"])
            continue
        items = {item.strip() for item in row["items"].split(",")}
        if form == "8-K12B" or (
            form == "8-K"
            and ("5.06" in items or "2.01" in items and (changed_name or "5.01" in items))
        ):
            if not fin.parse_day(row["filingDate"]):
                return "9999-12-31"
            days.append(row["filingDate"])
    return max(days, default="")


def registration_proven(sub, facts, acc, read_original=None):
    if sub.get("formerNames") or any(
        "2.01" in {v.strip() for v in r["items"].split(",")}
        for r in recordset(sub).values()
    ):
        return False

    def values(tag):
        units = (facts.get("facts", {}).get("dei", {}).get(tag) or {}).get(
            "units"
        ) or {}
        return {
            str(p.get("val")).strip().casefold()
            for ps in units.values()
            if isinstance(ps, list)
            for p in ps
            if isinstance(p, dict) and p.get("accn") == acc and not p.get("segment")
        }

    names, shells = values("EntityRegistrantName"), values("EntityShellCompany")
    expected = {str(sub.get("name") or "").strip().casefold()}
    if (
        names
        and names != expected
        or shells
        and shells not in ({"false"}, {"no"}, {"0"})
    ):
        return False
    if expected != {""} and names == expected and shells:
        return True
    if not read_original:
        return False
    record = recordset(sub)[acc]
    cik = str(sub["cik"]).zfill(10)
    filing = reg_cover.filing_for(cik, acc, record)
    if not filing:
        return False
    return reg_cover.verified(
        read_original(filing), cik, sub.get("name"), record["form"]
    )


def build(key, cik, sub, cf, now, is_bdc=False, cover_acc=None, read_original=None, *, short_period=False):
    if (
        not isinstance(cf, dict)
        or str(cf.get("cik")).zfill(10) != cik
        or str(sub.get("cik")).zfill(10) != cik
    ):
        return None
    if key not in {fin.financials_key(s) for s in sub.get("tickers") or []}:
        return None
    docs = recordset(sub)
    boundary = identity_boundary(sub)
    election_records = [r for r in docs.values() if r["form"] in {"N-54A", "N-54C"}]
    reg_ok = {}
    roles = BDC if is_bdc else {"revenue": REVENUE, "netIncome": INCOME}
    pool = defaultdict(lambda: defaultdict(set))
    income_units = defaultdict(set)
    today = now.date()
    for namespace in ("us-gaap",) if is_bdc else ("us-gaap", "ifrs-full"):
        tags = (cf.get("facts") or {}).get(namespace) or {}
        scanned = (
            roles
            if is_bdc or namespace != "us-gaap"
            else {
                **roles,
                "contract": ("RevenueFromContractWithCustomerExcludingAssessedTax",),
                "cost": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
                "gross": ("GrossProfit",),
                "expense": ("CostsAndExpenses",),
                "operating": ("OperatingIncomeLoss",),
                "pretax": ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",),
            }
        )
        for role, concepts in scanned.items():
            for tag in concepts:
                for unit, points in (tags.get(tag, {}).get("units") or {}).items():
                    if not re.fullmatch(r"[A-Z]{3}", unit) or not isinstance(
                        points, list
                    ):
                        continue
                    for p in points:
                        if not isinstance(p, dict):
                            continue
                        acc = p.get("accn")
                        doc = docs.get(acc)
                        if (
                            not doc
                            or p.get("form") != doc["form"]
                            or p.get("filed") != doc["filingDate"]
                        ):
                            continue
                        form = doc["form"].removesuffix("/A")
                        start, end, filed = (
                            fin.parse_day(p.get(k)) for k in ("start", "end", "filed")
                        )
                        value = fin.finite_number(p.get("val"))
                        if (
                            not start
                            or not end
                            or not filed
                            or not start < end <= filed <= today
                            or start.isoformat() <= boundary
                            or value is None
                            or p.get("segment")
                            or p.get("dimensions")
                            or p.get("coreg")
                            or (today - end).days > 15 * 366
                            or (
                                is_bdc
                                and acc != cover_acc
                                and not filed_as_bdc(
                                    doc,
                                    start.isoformat(),
                                    end.isoformat(),
                                    election_records,
                                )
                            )
                        ):
                            continue
                        if not REG.fullmatch(form) and (
                            form not in PERIODIC or end.isoformat() != doc["reportDate"]
                        ):
                            continue
                        days = (end - start).days + 1
                        kind = (
                            "annual"
                            if 350 <= days <= 380
                            else "quarterly"
                            if 80 <= days <= 100
                            else None
                        )
                        if (
                            not kind
                            or (form in {"10-K", "20-F", "40-F"} and kind != "annual")
                            or (form == "10-Q" and kind != "quarterly")
                        ):
                            continue
                        if role == "netIncome":
                            income_units[kind, end.isoformat(), start.isoformat(), acc, namespace].add(unit)
                        pool[
                            (
                                kind,
                                end.isoformat(),
                                start.isoformat(),
                                unit,
                                acc,
                                namespace,
                            )
                        ][role].add(value)
    pairs = defaultdict(list)
    for (kind, end, start, unit, acc, ns), amounts in sorted(
        pool.items(), key=lambda item: docs[item[0][4]]["filingDate"], reverse=True
    ):
        # When US companies also have non-contract revenue, contract revenue alone is not total revenue.
        # Only a full bridge printed in the same filing, period and currency can admit that tag.
        if (
            not is_bdc
            and not amounts.get("revenue")
            and len(amounts.get("contract", ())) == 1
        ):
            contract = next(iter(amounts["contract"]))
            bridges = {
                next(iter(amounts[a])) + next(iter(amounts[b]))
                for a, b in (("cost", "gross"), ("expense", "operating"))
                if len(amounts.get(a, ())) == len(amounts.get(b, ())) == 1
            }
            if bridges == {contract}:
                amounts["revenue"] = {contract}
        complete = all(len(amounts.get(role, ())) == 1 for role in roles)
        # A verified operating issuer can disclose losses without an independently provable
        # total sales line. Publish only directly filed fields from its OWN quarterly/yearly
        # report. A registration, a BDC or a comparative column cannot use this exception.
        partial = (
            short_period and not is_bdc and ns == "us-gaap" and unit == "USD"
            and docs[acc]["form"] in {"10-Q", "10-K"}
            and not amounts.get("revenue") and len(amounts.get("netIncome", ())) == 1
            and income_units[kind, end, start, acc, ns] == {unit}
            and any(len(amounts.get(r, ())) == 1 for r in ("operating", "pretax"))
        )
        if complete or partial:
            if REG.fullmatch(docs[acc]["form"].removesuffix("/A")):
                if acc not in reg_ok:
                    reg_ok[acc] = registration_proven(sub, cf, acc, read_original)
                if not reg_ok[acc]:
                    continue
            pairs[kind, end].append(
                (start, unit, tuple((r, next(iter(amounts[r]))) for r in roles if amounts.get(r))
                 + (tuple((field, next(iter(amounts[role]))) for role, field in
                          (("operating", "operatingIncome"), ("pretax", "pretaxIncome"))
                          if len(amounts.get(role, ())) == 1) if partial else ()), acc, ns)
            )
    annual, quarters, currencies = [], [], set()
    for (kind, end), choices in sorted(pairs.items()):
        if len({(s, u, v, ns) for s, u, v, _, ns in choices}) != 1:
            continue
        _, unit, v, acc, _ = max(
            choices, key=lambda c: (docs[c[3]]["filingDate"], c[3])
        )
        currencies.add(unit)
        row = fin.period(
            end, dict(v), "sec", {"filingAccession": acc}
        )
        (annual if kind == "annual" else quarters).append(row)
    latest = max((r["end"] for r in annual + quarters), default=None)
    if len(currencies) != 1 or not latest or (today - fin.parse_day(latest)).days > 400:
        return None
    month = fin.fy_end_month([r["end"] for r in annual])
    if not month:
        fye = str(sub.get("fiscalYearEnd") or "")
        if (
            len(fye) != 4
            or not fye.isdigit()
            or not 1 <= int(fye[:2]) <= 12
            or not 1 <= int(fye[2:]) <= 31
        ):
            return None
        month = int(fye[:2])
    fin.assign_fiscal_labels(annual, quarters, fallback_end_month=month)
    currency = next(iter(currencies))
    result = {
        "version": 1,
        "symbol": key,
        "market": "US",
        "currency": currency,
        "fyEndMonth": month,
        "source": "SEC EDGAR",
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "checkedAt": today.isoformat(),
        "annual": fin.write_section(annual, {}, False),
        "quarterly": fin.write_section(quarters, {}, True),
        "split": {"adjusted": False, "events": []},
        "quality": fin.quality(annual, quarters, set(), currency != "USD"),
    }
    if (
        any(
            d["form"].removesuffix("/A") in {"20-F", "40-F", "6-K", "F-1"}
            for d in docs.values()
        )
        or currency != "USD"
    ):
        result["foreignReporter"] = True
    if not is_bdc and "short-history" in result["quality"]["issues"]:
        # All newly created short filings, including verified registrations or an issuer coming
        # out of a merger. A new merger at the same CIK must not graft its periods onto the old file.
        result["secFirstFilingCik"] = cik
        if boundary:
            result["secFirstFilingAfter"] = boundary
    if is_bdc:
        result["statementBasis"] = "bdc-investment-operations"
    return result


def preserve_history(old, fresh):
    """SEC recent submissions can drop old accessions. Union rows; never replace a known filed amount."""
    if (
        not (old.get("statementBasis") == "bdc-investment-operations"
             or old.get("secFirstFilingCik") and fresh.get("secFirstFilingCik") == old["secFirstFilingCik"])
        or fresh.get("secFirstFilingAfter") != old.get("secFirstFilingAfter")
        or fresh.get("statementBasis") != old.get("statementBasis")
        or old["currency"] != fresh["currency"]
    ):
        return None
    a, b = fin.read_sections(old), fin.read_sections(fresh)
    result = dict(fresh)
    promote = result.pop("_firstFilingPromotion", False)
    allrows = {}
    for kind in ("annual", "quarterly"):
        rows = {row["end"]: row for row in a[kind]}
        if promote and not set(rows).issubset({row["end"] for row in b[kind]}):
            return None
        for row in b[kind]:
            prior = rows.get(row["end"])
            if prior is None:
                if any(abs(fin.days_between(day, row["end"])) <= 10 for day in rows):
                    return None  # never duplicate a period via a slightly different end
                rows[row["end"]] = row
            elif promote:
                if any(row["values"].get(k) != v for k, v in prior["values"].items()):
                    return None  # release only once every old filed cell agrees with the full SEC seed
                rows[row["end"]] = {**row, "extra": {**row["extra"], **prior["extra"]}}
            elif prior["values"] != row["values"]:
                if (not old.get("secFirstFilingCik") or
                    any(row["values"].get(k) != v for k, v in prior["values"].items()) or
                    not prior["extra"].get("filingAccession") or
                    prior["extra"]["filingAccession"] != row["extra"].get("filingAccession")):
                    return None
                rows[row["end"]] = row
        allrows[kind] = [rows[k] for k in sorted(rows)]
    fin.assign_fiscal_labels(
        allrows["annual"], allrows["quarterly"], fallback_end_month=fresh["fyEndMonth"]
    )
    for kind, rows in allrows.items():
        result[kind] = fin.write_section(rows, a["extras"][kind], kind == "quarterly")
    result["quality"] = fin.quality(
        allrows["annual"], allrows["quarterly"], set(), fresh["currency"] != "USD"
    )
    if promote:
        result.pop("secFirstFilingCik")
        result.pop("secFirstFilingAfter", None)
    if old.get("quality", {}).get("revisions"):
        result["quality"]["revisions"] = old["quality"]["revisions"]
    return result
