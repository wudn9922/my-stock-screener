"""Direct interest expense and same-filing sign checks. Never publish a residual as a repair."""
from collections import defaultdict
from functools import cache
import json
from pathlib import Path
import re

from financial_basis_evidence import ACC, day, finite

FIELD = "interestExpense"
KIND = "interest-review"
GROSS = "InterestExpense"
NET = ("InterestIncomeExpenseNonoperatingNet", "InterestIncomeExpenseNet")
INCOME = ("InvestmentIncomeInterest", "InterestIncomeOperating", "InterestIncomeOther", "InterestIncomeNonoperating")
INVEST = "InvestmentIncomeNet"
PENSION = "NetPeriodicDefinedBenefitsExpenseReversalOfExpenseExcludingServiceCostComponent"
OP = "OperatingIncomeLoss"
BEFORE = ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments")
NONOP = "NonoperatingIncomeExpense"
OTHER = "OtherNonoperatingIncomeExpense"
OTHER_INCOME = "OtherNonoperatingIncome"
OTHER_EXPENSE = "OtherNonoperatingExpense"
EXTINGUISH = "GainsLossesOnExtinguishmentOfDebt"
TAGS = {GROSS, *NET, *INCOME, INVEST, PENSION, OP, *BEFORE, NONOP, OTHER, OTHER_INCOME, OTHER_EXPENSE, EXTINGUISH}
FORMS = {"10-K", "10-Q", "20-F", "40-F", "6-K"}


def at(block, name, i):
    col = block.get(name)
    return col[i] if isinstance(col, list) and i < len(col) else None


def cells(doc):
    for kind in ("annual", "quarterly"):
        block = doc.get(kind) or {}
        for i, end in enumerate(block.get("end") or ()):
            value = at(block.get("values") or {}, FIELD, i)
            if finite(value):
                yield dict(period=kind, i=i, end=end, secEnd=at(block, "secEnd", i) or end,
                           fy=at(block, "fy", i), fq=at(block, "fq", i), old=value,
                           src=(at(block, "fieldSrc", i) or {}).get(FIELD) or at(block, "src", i))


def statements(payload, unit, today):
    """One context per namespace, currency, duration and accession. No segments or arbitrary value selection."""
    from sec_parse import ANNUAL_DAYS, QUARTER_DAYS, _confirmed_quarter, _parse_fact

    groups = defaultdict(dict)
    annuals, quarters, cumulative = defaultdict(list), defaultdict(list), defaultdict(list)
    for ns in ("us-gaap", "ifrs-full"):
        facts = ((payload or {}).get("facts") or {}).get(ns) or {}
        for tag in sorted(TAGS & facts.keys()):
            for p in (facts[tag].get("units") or {}).get(unit) or ():
                if not isinstance(p, dict) or not finite(p.get("val")) or any(
                        p.get(key) for key in ("segment", "axis", "dimensions", "coreg", "parentSource", "filedForm")):
                    continue
                form = str(p.get("form")).removesuffix("/A")
                if form not in FORMS or not ACC.fullmatch(str(p.get("accn"))):
                    continue
                start, end, filed = (day(p.get(key)) for key in ("start", "end", "filed"))
                if not (start and end and filed and start < end <= filed and p["filed"] <= today):
                    continue
                days = (end - start).days
                kind = ("annual" if form not in ("10-Q", "6-K") and ANNUAL_DAYS[0] <= days <= ANNUAL_DAYS[1]
                        else "quarterly" if QUARTER_DAYS[0] <= days <= QUARTER_DAYS[1]
                        else "ytd" if 160 <= days <= 195 or 250 <= days <= 285 else None)
                if tag == GROSS and kind:
                    fact = _parse_fact(p)
                    if kind != "ytd" and form not in ("10-Q", "6-K"):
                        (annuals if kind == "annual" else quarters)[ns, p["accn"]].append(fact)
                    elif kind == "ytd" and form in ("10-Q", "6-K"):
                        cumulative[ns].append(fact)
                if kind:
                    record = groups[kind, p["end"], p["filed"], p["accn"], p["start"], p["form"], ns]
                    if record.setdefault(tag, p["val"]) != p["val"]:
                        record[tag] = None
    index = defaultdict(list)
    for (kind, end, filed, accn, start, form, ns), record in sorted(groups.items()):
        # A three-month context in an annual filing can actually be the
        # annual amount. Apply the SEC reader's existing scope veto.
        if kind == "quarterly" and form.removesuffix("/A") not in ("10-Q", "6-K") and GROSS in record:
            peers = quarters[ns, accn]
            if not any(f.start == day(start) and f.end == day(end) and f.value == record[GROSS]
                       and _confirmed_quarter(f, annuals[ns, accn], GROSS, peers, cumulative[ns]) for f in peers):
                record[GROSS] = None
        if GROSS in record or any(t in record for t in NET):
            index[kind, end].append(dict(accn=accn, start=start, end=end, filed=filed, form=form,
                                         unit=unit, namespace=ns, facts=record))
    return index


def bridges(row):
    """The signed contribution of interest to earnings, tested against fixed accounting identities."""
    amount = row[GROSS]
    if not amount:
        return
    incomes = [t for t in INCOME if t in row]
    for net in NET:
        if not finite(row.get(net)):
            continue
        for income in incomes:
            if finite(row[income]) and row[income] > 0:
                yield row[net] - row[income], (net, income)
        # A pension expense is a debit. A reversal therefore adds to investment income.
        if finite(row.get(INVEST)) and finite(row.get(PENSION)):
            yield row[net] - row[INVEST] + row[PENSION], (net, INVEST, PENSION)
    # Operating income plus the separately reported nonoperating lines equals pretax.
    # Do not search subsets of unrelated numbers for an accidental match.
    if any(t in row for t in NET) or len(incomes) > 1:
        return
    if OTHER in row and (OTHER_INCOME in row or OTHER_EXPENSE in row):
        return
    extras = [*incomes, *(t for t in (OTHER, OTHER_INCOME, OTHER_EXPENSE, EXTINGUISH) if t in row)]
    if any(not finite(row[t]) for t in extras):
        return
    offset = sum(-row[t] if t == OTHER_EXPENSE else row[t] for t in extras)
    if finite(row.get(NONOP)) and extras:
        yield row[NONOP] - offset, (NONOP, *extras)
    if finite(row.get(OP)):
        for pretax in BEFORE:
            if finite(row.get(pretax)):
                yield row[pretax] - row[OP] - offset, (pretax, OP, *extras)


@cache
def presentation():
    """SEC Financial Statement Data Sets, pre.txt, stmt=IS, tag=InterestExpense.

    Only captions, display negation flags and accession identifiers. No issuer rules or amounts.
    A caption cannot be borrowed from an earlier report, even for the same year.
    """
    path = Path(__file__).resolve().parents[2] / "config" / "interest-presentation.json"
    return json.loads(path.read_bytes())


def gross_caption(label):
    text = " ".join(re.findall(r"[a-z]+", label.lower()))
    return text in {"interest expense", "interest expenses", "total interest expense"}


def reversal_caption(lines):
    """Parentheses identify which side is a reversal. Apply SEC's display flag
    to the negative XBRL fact only for that explicit two-sided caption."""
    for label, negating in lines:
        text = label.lower().strip()
        if negating == "0" and text == "interest expense (reversal)":
            continue
        if negating == "1" and text in ("interest (expense) expense reversal", "interest expense reversal (expense)"):
            continue
        return False
    return bool(lines)


def assess(report):
    """Return only the filed magnitude. The bridge establishes orientation, never a missing value."""
    row = report["facts"]
    v = row.get(GROSS)
    if v is None:
        return None, "no-direct-expense", ()
    lines = report.get("presentation", [])
    reversal = v < 0 and reversal_caption(lines)
    labels = [label for label, _ in lines]
    if not reversal and labels and not all(gross_caption(label) for label in labels):
        if all(re.search(r"\b(income|net|other|financial|financing)\b", label, re.I)
               and "net of" not in label.lower() for label in labels):
            return None, "presentation-not-gross", ()
        return None, "ambiguous-caption", ()
    matches = {impact: tags for impact, tags in bridges(row) if impact in (v, -v)}
    if len(matches) > 1:
        return None, "conflicting-sign", ()
    if v and any(row.get(t) in (v, -v) for t in NET):
        return None, "indistinguishable-net", ()
    if reversal:
        if v in matches:
            return None, "conflicting-sign", ()
        return v, "filed-credit", matches.get(-v, ())
    # Pretax less operating income can explain the *sign* of a NET
    # interest line too. Require separate evidence for gross vs net.
    separate = [t for t in INCOME if finite(row.get(t)) and row[t] > 0]
    if not labels and not separate and not any(tags[0] in NET for tags in matches.values()):
        return None, "gross-unverified", ()
    if v >= 0:
        if v in matches:
            return None, "income-direction", matches[v]
        return v, "reported-expense", matches.get(-v, tuple(separate))
    if v in matches:
        return -v, "expense-debit", matches[v]
    if -v in matches:
        # Require a separate positive interest income and a net credit greater
        # than that income, not just a positive swing in total pretax income.
        tags = matches[-v]
        if tags[0] in NET and tags[1] in INCOME:
            return v, "filed-credit", tags
    return None, "sign-unverified", ()


def direct(index, cell):
    reports = index[cell["period"], cell["secEnd"]]
    old = cell["old"]
    gross = [r for r in reports if GROSS in r["facts"]]
    if not gross:
        net = next((r for r in reversed(reports) if any(r["facts"].get(k) in (old, -old) for k in NET)), None)
        return None, "net-only" if net else "missing-period", net
    report = dict(gross[-1])
    if report["namespace"] == "us-gaap":
        report["presentation"] = presentation().get(report["accn"], [])
    if len({r["start"] for r in gross}) > 1 or len([r for r in gross if r["filed"] == report["filed"]]) != 1:
        return None, "ambiguous-context", report
    filed = report["facts"][GROSS]
    if filed is not None and old not in (filed, -filed):
        return None, "different-amount", report
    value, reason, inputs = assess(report)
    return value, reason, dict(report, inputs=list(inputs))


def difference(cell, group, index):
    """Replay an existing subtraction for attribution only. No result here supplies a new cell."""
    q = cell["fq"]
    if cell["period"] != "quarterly" or q not in (2, 3, 4):
        return None
    if index is not None:
        for total in reversed(index["ytd" if q < 4 else "annual", cell["secEnd"]]):
            amount = total["facts"].get(GROSS)
            if amount is None:
                continue
            for (kind, end), reports in index.items():
                if kind != ("quarterly" if q == 2 else "ytd"):
                    continue
                if not 75 <= (day(cell["secEnd"]) - day(end)).days <= 105:
                    continue
                for prior in reports:
                    if (prior["start"] == total["start"] and prior["namespace"] == total["namespace"]
                            and prior["facts"].get(GROSS) == amount - cell["old"]):
                        return dict(accn=total["accn"], total=amount, priorAccn=prior["accn"],
                                    prior=[prior["facts"][GROSS]], priorEnd=end)
    parts = sorted([r for r in group if r["period"] == "quarterly" and r["end"] <= cell["end"]], key=lambda x: x["end"])
    if [r["fq"] for r in parts] != list(range(1, q + 1)):
        return None
    amounts = [r["old"] for r in parts]
    if q == 4 and any(r["period"] == "annual" and r["secEnd"] == cell["secEnd"]
                      and r["old"] - sum(amounts[:-1]) == cell["old"] for r in group):
        return dict(total=sum(amounts), prior=amounts[:-1])
    if index is not None:
        for r in index["ytd" if q < 4 else "annual", cell["secEnd"]]:
            if r["facts"].get(GROSS) == sum(amounts):
                return dict(accn=r["accn"], total=sum(amounts), prior=amounts[:-1])
    return None


def decision(doc, cell, group, index):
    old = cell["old"]
    if doc["market"] == "TW":
        # Only the cash-flow adjustment for Q1 and FY is directly reported.
        # Q2..4 use successive filings. In a broken series either endpoint
        # can be wrong, including a following *positive* residual.
        if cell["src"] == "finmind" and cell["period"] == "quarterly" and cell["fq"] in (2, 3, 4):
            return None, "finmind-ytd-difference", difference(cell, group, None)
        if old >= 0:
            return old, "unchanged-direct", None
        return None, "no-expense-proof", None
    if index is None:
        return None, "source-unavailable", difference(cell, group, None)
    value, reason, proof = direct(index, cell)
    if reason == "missing-period" and (diff := difference(cell, group, index)):
        return None, "mixed-period-difference", diff
    return value, reason, proof


def revisions(doc):
    return [r for r in ((doc or {}).get("quality") or {}).get("revisions") or ()
            if r.get("kind") == KIND and r.get("field") == FIELD]


def protect(doc, previous=None):
    """Retain reviewed cells by period, not by row number, across a later vendor or SEC merge."""
    history = revisions(doc)
    if previous and (previous.get("symbol"), previous.get("market")) == (doc.get("symbol"), doc.get("market")):
        history = revisions(previous) + history
    if not history:
        return
    for revision in history:
        block = doc.get(revision["period"]) or {}
        for i, end in enumerate(block.get("end") or ()):
            actual = at(block, "secEnd", i)
            same_end = (actual == revision["secEnd"] if actual else end in (revision["secEnd"], revision["end"]))
            if not same_end or doc.get("currency") != revision.get("currency"):
                continue
            values = block.setdefault("values", {})
            values.setdefault(FIELD, [None] * len(block["end"]))[i] = revision["new"]
            kept = doc.setdefault("quality", {}).setdefault("revisions", [])
            if revision not in kept:
                kept.append(revision)


def review(doc, payload, today):
    """Check the original whole fiscal group before mutating any amount."""
    locked = {(r["period"], r["secEnd"]) for r in revisions(doc)
              if r["currency"] == doc.get("currency") and r["reason"] != "source-unavailable"}
    records = [c for c in cells(doc) if (c["period"], c["secEnd"]) not in locked]
    pending = {}
    # A temporarily missing archive can withhold a negative but must not
    # permanently prevent proof on the next successful bulk run.
    if payload:
        for r in revisions(doc):
            if r["reason"] != "source-unavailable" or doc.get("currency") != r["currency"]:
                continue
            block = doc.get(r["period"]) or {}
            for i, end in enumerate(block.get("end", [])):
                if ((at(block, "secEnd", i) or end) == r["secEnd"]
                        and at(block["values"], FIELD, i) is None):
                    pending[r["period"], i] = r
                    records.append(dict(r, i=i, end=end))
    suspect = {r["fy"] for r in records if r["old"] < 0}
    # A fourth quarter or vendor supplement can arrive after we reviewed
    # the first three. Still examine additions to that same fiscal year.
    if doc["market"] == "TW" or payload:
        suspect.update(r["fy"] for r in revisions(doc)
                       if r["old"] < 0 and r["currency"] == doc.get("currency"))
    if not suspect:
        return []
    index = statements(payload, doc.get("currency"), today) if payload else None
    events = []
    for c in records:
        if c["fy"] not in suspect or (c["fy"] is None and c["old"] >= 0):
            continue
        group = [v for v in records if v["fy"] == c["fy"]]
        value, reason, proof = decision(doc, c, group, index)
        event = dict(c, currency=doc.get("currency"), field=FIELD, new=value, reason=reason, evidence=proof)
        events.append(event)
        original = pending.get((c["period"], c["i"]))
        # A real, explicitly proved reversal should survive the next vendor
        # refresh and a temporary archive outage just like a corrected value.
        if value == c["old"] and not original and reason != "filed-credit":
            continue
        doc[c["period"]]["values"][FIELD][c["i"]] = value
        if original:
            original.update(new=value, reason=reason, evidence=proof, seen=today)
        else:
            revision = {k: v for k, v in event.items() if k != "i"}
            doc.setdefault("quality", {}).setdefault("revisions", []).append(dict(revision, seen=today, kind=KIND))
    return events
