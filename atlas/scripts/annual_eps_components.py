"""Evidence for foreign annual EPS gaps, scoped to one consolidated filing column.

Money is in the statement currency and shares are the period's weighted average,
never balance-sheet shares. The production reader supplies already-downloaded facts.
"""
from collections import defaultdict
from datetime import date
from math import isclose

# Each tuple is (IFRS, US GAAP); no continuing-operations or class-dimensional totals.
TAGS = {
    "joint": ("BasicAndDilutedEarningsLossPerShare", "EarningsPerShareBasicAndDiluted"),
    "commonBasic": ("ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity",
                    "NetIncomeLossAvailableToCommonStockholdersBasic"),
    "commonDiluted": ("ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntityIncludingDilutiveEffects",
                      "NetIncomeLossAvailableToCommonStockholdersDiluted"),
    "basicShares": ("WeightedAverageShares", "WeightedAverageNumberOfSharesOutstandingBasic"),
    "dilutedShares": ("AdjustedWeightedAverageShares", "WeightedAverageNumberOfDilutedSharesOutstanding"),
}
BOTH_SHARES = ("WeightedAverageNumberOfShareOutstandingBasicAndDiluted", "WeightedAverageNumberOfSharesOutstandingBasicAndDiluted")


def tag(standard, key):
    return TAGS[key][standard == "us-gaap"]


def concepts(standard, base, currency):
    basic, diluted, parent = base
    yield diluted, currency + "/shares", "epsDiluted"
    yield basic, currency + "/shares", "basic"
    yield tag(standard, "joint"), currency + "/shares", "joint"
    yield parent, currency, "income"
    yield "ProfitLoss", currency, "total"
    for key in ("commonDiluted", "commonBasic", "basicShares", "dilutedShares"):
        yield tag(standard, key), "shares" if key.endswith("Shares") else currency, key
    if standard == "us-gaap":
        for name in BOTH_SHARES:
            yield name, "shares", name


def one(v, key):
    nums = v.get(key, set())
    return next(iter(nums)) if len(nums) == 1 else None


def reported_ends(blocks, tags, day):
    """Even a basic-only, different currency, or differently scoped filed EPS blocks deriving from absence."""
    ends = set()
    for std, names in tags.items():
        for name in (names[0], names[1], tag(std, "joint")):
            for rows in blocks.get(std, {}).get(name, {}).get("units", {}).values():
                for r in rows:
                    start, end = r.get("start"), r.get("end")
                    if (r.get("filed") or "9999") > day:
                        continue
                    try:
                        if 350 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 380:
                            ends.add(end)
                    except (TypeError, ValueError):
                        continue
    return ends


def select(v, std, base, cover, start, end, has_reported):
    """Return raw filing units plus independent verification, or an explicit reason."""
    joint, standalone, basic = one(v, "joint"), one(v, "epsDiluted"), one(v, "basic")
    if any(len(v.get(k, ())) > 1 for k in ("joint", "epsDiluted", "basic")) or (
            joint is not None and any(n is not None and n != joint for n in (standalone, basic))):
        return None, "conflicting-basic-diluted-facts"
    method = "combined" if joint is not None else "reported" if standalone is not None else None
    concept = tag(std, "joint") if joint is not None else base[1]
    raw = joint if joint is not None else standalone
    if method is None and basic is not None:
        # A real row label saying BOTH basic and diluted is required; a loss alone is not evidence.
        eq_key = f"{std}:{base[0].lower()}|{start}|{end}|basicEqualsDiluted"
        if basic < 0 and (cover.get("printedUnits") or {}).get(eq_key):
            raw, method, concept = basic, "reported-equal-in-loss", base[0]
        else:
            return None, "only-basic-eps-no-filed-dilution-equality"
    if method is None and has_reported:
        return None, "reported-eps-present-other-filing-or-unit"

    # Explicit common numerator only. Consolidated ProfitLoss may include minorities or preferred income.
    numerator_key = "commonDiluted" if v.get("commonDiluted") else "commonBasic"
    numerator = one(v, numerator_key)
    if numerator is None:
        return None, "filed-common-income-not-unique-or-absent"
    shares_key = next((k for k in ("dilutedShares", *BOTH_SHARES) if v.get(k)), None)
    if shares_key is None and method in {"combined", "reported-equal-in-loss"}:
        shares_key = "basicShares"  # check printed *basic* EPS; same printed column explicitly covers diluted too
    shares = one(v, shares_key)
    if shares is None or shares <= 0 or any(len(v.get(k, ())) > 1 for k in (numerator_key, shares_key)):
        return None, "filed-weighted-shares-missing-or-conflicting"
    if any(one(v, k) != shares for k in BOTH_SHARES if v.get(k) and shares_key != "basicShares"):
        return None, "conflicting-diluted-weighted-shares"
    if shares_key == "basicShares":
        numerator_key = "commonBasic"
        numerator = one(v, numerator_key)
        if numerator is None:
            return None, "filed-common-income-not-unique-or-absent"
    ntag = tag(std, numerator_key)
    stag = tag(std, shares_key) if shares_key in TAGS else shares_key
    ratio = numerator / shares
    if method is None:
        # Missing structured tags are not proof the full monetary statements lack printed EPS.
        # The cache is supplied by the existing filing reader; use a positive filing-scoped receipt only.
        proof = (cover.get("printedUnits") or {}).get(f"{std}|{start}|{end}|epsNotReported")
        if proof != "explicit":
            return None, "no-original-confirmation-eps-not-reported"
        raw, method, concept = ratio, "derived", None
    else:
        if not isclose(raw, ratio, rel_tol=0, abs_tol=max(.01, .03 * abs(raw)) + 1e-12):
            return None, "common-income-per-weighted-share-outside-tolerance"
        if raw * ratio < 0:
            return None, "common-income-sign-conflict"
    return {"raw": raw, "method": method, "sourceTag": concept,
            "commonIncomeTag": ntag, "commonIncome": numerator, "weightedShareTag": stag,
            "weightedShares": shares, "check": None if method == "derived" else ratio}, None


def real_inputs(values, ni):
    # A different parent/common and consolidated amount is legitimate. Require a same-column
    # match for the stored income, but never use a consolidated amount as common numerator.
    return any(one(values, key) == ni for key in ("income", "total", "commonBasic", "commonDiluted"))


def period_facts(blocks, currency, today, tags, valid_date, forms, accession_re, finite):
    out = defaultdict(lambda: defaultdict(set))
    for tax, base in tags.items():
        for name, unit, field in concepts(tax, base, currency):
            for f in blocks.get(tax, {}).get(name, {}).get("units", {}).get(unit, []):
                start, end, filed = (valid_date(f.get(k)) for k in ("start", "end", "filed"))
                acc, form = f.get("accn"), f.get("form")
                if (all((start, end, filed)) and end <= filed <= today and 350 <= (end-start).days+1 <= 380
                        and form in forms and accession_re.fullmatch(acc or "") and finite(f.get("val"))):
                    out[acc, form, tax, f["filed"], f["start"], f["end"]][field].add(f["val"])
    return out
