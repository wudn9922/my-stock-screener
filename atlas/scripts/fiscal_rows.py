"""Check one proposed cell against the other facts in its exact SEC row."""

from math import isclose

import build_financials as fin
from fiscal_reconcile import SALES, at
from financial_basis_evidence import finite
from sec_parse import CONCEPTS

FIELDS = (
    "revenue",
    "costOfRevenue",
    "grossProfit",
    "operatingIncome",
    "pretaxIncome",
    "netIncome",
    "epsDiluted",
    "epsBasic",
    "dilutedShares",
    "operatingCashFlow",
)
EPS = ("epsDiluted", "epsBasic")
SHARES = "dilutedShares"
TAGS = {field: tuple(tag for tag, role in CONCEPTS[field] if role == "value") for field in FIELDS}
UNITS = {
    tag: "USD/shares" if field in EPS else "shares" if field == SHARES else "USD"
    for field, tags in TAGS.items()
    for tag in tags
}


def facts(rows, anchor):
    return [
        p
        for p in rows
        if p["ns"] == "us-gaap"
        and p["start"] == anchor["start"]
        and p["accn"] == anchor["accn"]
        and p["filed"] == anchor["filed"]
        and p["end"] == anchor["end"]
        and p["form"] == anchor["form"]
    ]


def possible_successor(years):
    """A CIK can survive a reverse merger. Veto discontinuities, not a legal diagnosis."""
    originals = [p for p in years if p["ns"] == "us-gaap" and p["form"] == "10-K"]
    if not originals:
        return False
    first = originals[0]
    base = {p["tag"]: p["val"] for p in facts(years, first)}
    sales = SALES
    for p in originals:
        if p["filed"] <= first["filed"] or p["start"] != first["start"]:
            continue
        old = base.get(p["tag"])
        if p["tag"] in sales and p["val"] > 0:
            if old and p["val"] > 4 * abs(old):
                return True
            # Shell to operating company: first appearance of sales and
            # cost of sales combined with a changed earnings history.
            if not any(base.get(t) for t in (*sales, "GrossProfit")):
                later = {r["tag"]: r["val"] for r in facts(years, p)}
                if any(later.get(t) for t in TAGS["costOfRevenue"]) and any(
                    t in base and t in later and base[t] != later[t] for t in TAGS["netIncome"]
                ):
                    return True
    return False


def companions(rows, anchor, values, name):
    """Prefer parent to consolidated and direct to combined EPS. A duplicate
    with incompatible values cannot be resolved by picking whichever fits.
    """
    group = facts(rows, anchor)
    result = {}
    for field, tags in TAGS.items():
        if field == name or not finite(values[field]):
            continue
        for tag in tags:
            hits = [p for p in group if p["tag"] == tag]
            if hits:
                if len({p["val"] for p in hits}) != 1:
                    return None
                result[field] = hits[0]
                break
    return result


def agrees(field, value, reported, factor):
    if field in EPS:
        # Both presentation bases may round to cents. On the same basis
        # adjacent printed cents are distinct.
        return abs(value - reported / factor) <= 0.005001 + (0.005 / factor if factor != 1 else 0)
    if field == SHARES:
        return isclose(value, reported * factor, abs_tol=0.5)
    return value == reported


def bases(split, anchor):
    yield 1
    factor = 1
    for date, ratio in fin.known_splits(split):
        if date > anchor["filed"] and finite(ratio) and ratio > 0:
            factor *= ratio
            yield factor


def snapshot(block, i, name):
    """Bind a correction to its companions, not just to the disputed number."""
    return {k: at(block["values"], k, i) for k in FIELDS if k != name}


def verify(doc, block, i, name, target, rows):
    values = snapshot(block, i, name)
    peers = companions(rows, target, values, name)
    if peers is None:
        return "ambiguous-row", []
    checked = set(peers)
    dollars = checked.difference((*EPS, SHARES))
    independent = len(dollars) + (SHARES in checked) + bool(checked.intersection(EPS))
    if not dollars or independent < 2:
        return "sparse-row", []
    split = doc.get("split") or {}
    if not any(
        all(agrees(k, values[k], p["val"], factor) for k, p in peers.items())
        for factor in bases(split, target)
    ):
        return "row-conflict", list(peers.values())

    new, old = target["val"], at(block["values"], name, i)
    eps, shares = values["epsDiluted"], values[SHARES]
    disproved = False
    if name == "netIncome":
        if finite(eps) and finite(shares) and shares > 0:
            # Validate only. Neither earnings nor per-share values are inferred.
            if abs(new - eps * shares) > 0.0051 * shares:
                return "eps-conflict", list(peers.values())
            disproved = abs(old - eps * shares) > 0.0051 * shares
        elif "epsDiluted" not in peers or new * eps < 0:
            return "unverified-eps", list(peers.values())
    elif finite(values["operatingIncome"]) and values["operatingIncome"] > new:
        return "operating-income", list(peers.values())

    # Two editions with the same companions are not a reason to prefer
    # the one that happens to sum. Require a distinguishing witness.
    for rival in rows:
        if (rival["ns"], rival["tag"], rival["start"], rival["val"]) != (
            target["ns"],
            target["tag"],
            target["start"],
            old,
        ):
            continue
        other = companions(rows, rival, values, name)
        # A split or a thousands-vs-units discrepancy in competing
        # share counts alone cannot distinguish two sales presentations.
        if not disproved and not any(values[k] != other[k]["val"] for k in dollars.intersection(other or {})):
            return "indistinguishable-row", list(peers.values())
    return None, list(peers.values())
