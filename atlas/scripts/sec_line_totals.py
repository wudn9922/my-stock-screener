"""Totals that a filing states only as two lines, or on a line of another name (offline, no request).

- EPS: earnings per share of continuing + discontinued operations (DELL FY2022 tags 6.26 and 0.76, no 7.02). The
  continuing line alone is the total only where the filing shows no discontinued result. The filed total is proven the
  same way where the usual gate had no share count to compare it with (a loss that tags only the basic figures).
- Operating cash flow: the continuing + the discontinued line (or the continuing one alone), only where it closes the
  cash flow statement: operating + investing + financing (+ exchange rates) = the change in cash, tagged or by the
  balances at both ends.
- Total assets: total liabilities and equity.

Only cells that the rest of the healing left empty are filled. Every line comes from one filing, for one start and end
and next to the net income that the file holds; an EPS has to equal that filing's net income (to common) over its own
weighted shares up to the rounding of its lines. The ratio is only a check, never the value. Versions of a period that
disagree say nothing. Every filled cell names what it was added up from in its period's column (COLUMN).
"""
import re

import build_financials as fin
import sec_parse
from sec_quarter_append import actual_end, share_level

COLUMN = fin.LINE_TOTALS
FIELDS = ("epsBasic", "epsDiluted", "operatingCashFlow", "totalAssets")
EPS = ("epsBasic", "epsDiluted")
DAYS = {"quarterly": sec_parse.QUARTER_DAYS, "annual": sec_parse.ANNUAL_DAYS}
FORMS = {"quarterly": sec_parse.QUARTERLY_FORMS | sec_parse.ANNUAL_FORMS, "annual": sec_parse.ANNUAL_FORMS}
CENT = .0051                    # one figure rounded to cents
RATIO_TOLERANCE = .005
SAME_SHARES = .03
MIN_SCALED = .04                # below this, cents say nothing about a share count
LARGE_LINE = 5                  # a line this many times the total needs its own amount as evidence (DELL: -40000 + 40000)
CASH_TOLERANCE = .001
NEAR_ROWS = 5
ASSETS_JUMP = 5

SHARES = {"epsBasic": ("WeightedAverageNumberOfSharesOutstandingBasic", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"),
          "epsDiluted": ("WeightedAverageNumberOfDilutedSharesOutstanding",
                         "WeightedAverageNumberOfShareOutstandingBasicAndDiluted")}
_SUFFIXES = {"epsBasic": ("Basic", "BasicAndDiluted"), "epsDiluted": ("Diluted", "BasicAndDiluted")}
TOTAL = {name: tuple(f"EarningsPerShare{suffix}" for suffix in found) for name, found in _SUFFIXES.items()}
CONTINUING = {name: tuple(f"IncomeLossFromContinuingOperationsPer{suffix}Share" for suffix in found)
              for name, found in _SUFFIXES.items()}
DISCONTINUED = {name: tuple(f"{stem}Per{suffix}Share" for suffix in found for stem in (
    "IncomeLossFromDiscontinuedOperationsNetOfTax", "DiscontinuedOperationIncomeLossFromDiscontinuedOperationNetOfTax"))
    for name, found in _SUFFIXES.items()}
COMMON = ("NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLossAvailableToCommonStockholdersDiluted")
INCOME = ("NetIncomeLoss", "ProfitLoss")
CONTINUING_INCOME = ("IncomeLossFromContinuingOperations",
                     "IncomeLossFromContinuingOperationsIncludingPortionAttributableToNoncontrollingInterest")
DISCONTINUED_INCOME = ("NetIncomeLossFromDiscontinuedOperationsAvailableToCommonShareholdersBasic",
                       "IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity",
                       "IncomeLossFromDiscontinuedOperationsNetOfTax",
                       "DiscontinuedOperationIncomeLossFromDiscontinuedOperationNetOfTax")
CASH = {name: (f"NetCashProvidedByUsedIn{name}Activities", f"NetCashProvidedByUsedIn{name}ActivitiesContinuingOperations",
               f"CashProvidedByUsedIn{name}ActivitiesDiscontinuedOperations") for name in ("Operating", "Investing", "Financing")}
_CASH = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
CHANGE = tuple(f"{stem}PeriodIncreaseDecrease{suffix}" for stem in (_CASH, "CashAndCashEquivalents")
               for suffix in ("IncludingExchangeRateEffect", "ExcludingExchangeRateEffect", "")) + ("CashPeriodIncreaseDecrease",)
BALANCES = (_CASH, f"{_CASH}IncludingDisposalGroupAndDiscontinuedOperations", "CashAndCashEquivalentsAtCarryingValue",
            "CashAndDueFromBanks", "Cash")
CLAIMS = "LiabilitiesAndStockholdersEquity"


def _close(a, b, tolerance):
    return abs(a - b) <= tolerance * max(abs(a), abs(b))


class Lines:
    """The payload by filing: {(start, end, accession, form): fact} of a tag; two values for one key say nothing."""

    def __init__(self, facts, today):
        self.gaap, self.today, self.known = facts["facts"]["us-gaap"], today, {}
        self.exchange = [tag for tag in self.gaap if tag.startswith("EffectOfExchangeRateOn")]

    def of(self, tag, unit="USD"):
        if (tag, unit) not in self.known:
            found, unclear = {}, set()
            for r in ((self.gaap.get(tag) or {}).get("units") or {}).get(unit) or ():
                filed = fin.parse_day(r.get("filed"))
                if not filed or filed > self.today or fin.finite_number(r.get("val")) is None or not fin.parse_day(
                        r.get("end")) or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn") or ""):
                    continue
                key = r.get("start"), r["end"], r["accn"], r.get("form")
                if found.setdefault(key, r)["val"] != r["val"]:
                    unclear.add(key)
            self.known[tag, unit] = {key: r for key, r in found.items() if key not in unclear}
        return self.known[tag, unit]

    def first(self, tags, key, unit="USD"):
        """(tag, value) of the first tag the filing gives for the period, else (None, None)."""
        return next(((tag, self.of(tag, unit)[key]["val"]) for tag in tags if key in self.of(tag, unit)), (None, None))

    def keys(self, tags, end, days, forms, unit="USD"):
        return sorted({key: r["filed"] for tag in tags for key, r in self.of(tag, unit).items() if key[1] == end
                       and key[3] in forms and key[0] and days[0] <= fin.days_between(key[0], end) + 1 <= days[1]}.items(),
                      key=lambda item: (item[1], item[0][2]))


# ---------------------------------------------------------------------------------------------
# EPS
# ---------------------------------------------------------------------------------------------
def _no_discontinued(lines, key):
    income, whole = lines.first(CONTINUING_INCOME, key)[1], [lines.first([tag], key)[1] for tag in INCOME]
    if income is not None:
        return any(total is not None and _close(income, total, CASH_TOLERANCE) for total in whole)
    return not any(lines.of(tag).get(key, {}).get("val") for tag in DISCONTINUED_INCOME)


def stated_eps(lines, name, key):
    """
    → (value, concept, shares, whether the filing tags them in thousands) of one filing's EPS for the period, or the
    reason (text) it is not proven.
    """
    unit = "USD/shares"
    tag, value = lines.first(TOTAL[name], key, unit)
    count, parts = 1, ()
    if tag is None:
        tag, value = lines.first(CONTINUING[name], key, unit)
        other, more = lines.first(DISCONTINUED[name], key, unit)
        if more is not None:
            count, parts = 2, (value, more)
            tag, value = f"{tag}+{other}", round(value + more, 4)
        elif not _no_discontinued(lines, key):
            return "discontinued-unknown"
    income = next((amount for tags in (COMMON[::-1] if name == "epsDiluted" else COMMON, INCOME)
                   if (amount := lines.first(tags, key)[1]) is not None), None)
    shares = lines.first(SHARES[name], key, "shares")[1]
    if shares is None and income is not None and income < 0:     # a loss dilutes nothing
        shares = lines.first(SHARES["epsBasic"], key, "shares")[1]
    if income is None or not shares or shares <= 0:
        return "no-check"
    # A count tagged in thousands (VPG 13431) shows as an exact factor; _on_basis compares it with the stored counts
    by = next((by for by in (1, 1000) if value * income >= 0 and abs(value - income / shares / by)
               <= CENT * count + RATIO_TOLERANCE * abs(income / shares / by)), None)
    if by is None or by > 1 and abs(value) < MIN_SCALED:
        return "check-failed"
    ratio, shares = income / shares / by, shares * by
    if parts:
        amounts = [lines.of(tag)[key]["val"] / shares for tag in DISCONTINUED_INCOME if key in lines.of(tag)]
        if max(map(abs, parts)) > LARGE_LINE * max(abs(ratio), .1) and not any(
                abs(parts[1] - amount) <= CENT + SAME_SHARES * abs(parts[1]) for amount in amounts):
            return "line-implausible"
    return value, tag, shares, by > 1


def _on_basis(view, kind, i, end, shares, compare=False):
    """The factor that takes a filing's per-share figures to the file's share basis; None when it is not proven (compare: there has to
    be a stored count next to it)."""
    row = view.rows[kind][i]
    ratio = 1
    for day, by in view.events:
        ratio *= by if day > end else 1
    own = row["values"].get("dilutedShares")
    if own:
        return next((by for by in dict.fromkeys((1, ratio)) if _close(shares * by, own, SAME_SHARES)), None)
    if ratio != 1:
        return None
    rows = view.rows[kind]
    for side in (reversed(rows[max(0, i - NEAR_ROWS):i]), rows[i + 1:]):
        near = next((level for other in side if (level := share_level(other))), None)
        if near and not fin.SHARE_JUMP_DOWN < shares / near < fin.SHARE_JUMP_UP:
            return None
        compare = compare and not near
    return None if compare else 1


def eps_of(lines, view, kind, i, name):
    """→ (value on the file's basis, concept, receipt) or the reason (text)."""
    row = view.rows[kind][i]
    end, income = actual_end(row), row["values"].get("netIncome")
    keys = lines.keys((*TOTAL[name], *CONTINUING[name]), end, DAYS[kind], FORMS[kind], "USD/shares")
    if not keys:
        return "not-stated"
    if income is None:
        return "no-net-income"
    found, reason = [], "restated"
    for key, filed in keys:
        if not any(amount is not None and _close(amount, income, sec_parse.RESTATED_MIN_CHANGE)
                   for amount in (lines.first([tag], key)[1] for tag in INCOME)):
            continue
        stated = stated_eps(lines, name, key)
        if isinstance(stated, str):
            reason = stated
            continue
        value, concept, shares, scaled = stated
        diluted = None if scaled else lines.first(SHARES["epsDiluted"], key, "shares")[1]
        by = _on_basis(view, kind, i, end, diluted or shares, scaled)
        if by is None:
            reason = "share-basis"
            continue
        found.append((round(value / by, 6), concept, dict(accession=key[2], filed=filed, start=key[0], end=end,
                                                          form=key[3], concept=concept)))
    if not found:
        return reason
    if any(abs(value - found[0][0]) > CENT + RATIO_TOLERANCE * abs(value) for value, *_ in found):
        return "versions-differ"
    return found[0]


def _fits(basic, diluted, income):
    sign = 1 if income > 0 else -1
    return basic is None or diluted is None or (basic - diluted) * sign >= -2 * CENT and basic * diluted >= 0


# ---------------------------------------------------------------------------------------------
# Operating cash flow
# ---------------------------------------------------------------------------------------------
def balance_changes(lines, key):
    """The change in cash over the period by the balances the same filing gives for its two ends."""
    start, end, accession, form = key
    for tag in BALANCES:
        held = {day: r["val"] for (begun, day, accn, on), r in lines.of(tag).items() if not begun and accn == accession and on == form}
        before = next((held[day] for day in held if 0 <= fin.days_between(day, start) <= fin.SAME_PERIOD_DAYS), None)
        if end in held and before is not None:
            yield held[end] - before


def closes(lines, key, operating, totals_only=False):
    """operating + investing + financing (+ exchange rates) = the change in cash, all of one filing and period."""
    changes = [lines.of(tag)[key]["val"] for tag in CHANGE if key in lines.of(tag)] or [*balance_changes(lines, key)]
    rates = [0, *(lines.of(tag)[key]["val"] for tag in lines.exchange if key in lines.of(tag))]
    flows = []
    for name in ("Investing", "Financing"):
        whole, part, other = (lines.first([tag], key)[1] for tag in CASH[name])
        if totals_only and whole is None:
            return False
        flows.append({*(() if whole is None else (whole,)),
                      *(() if part is None or totals_only else (part + (other or 0),))} or {0})
    scale = max(map(abs, (operating, *changes, *flows[0], *flows[1])))
    return any(abs(operating + a + b + rate - change) <= max(2, CASH_TOLERANCE * scale)
               for a in flows[0] for b in flows[1] for rate in rates for change in changes)


def stated_cash(lines, key):
    """→ (value, concept) of the operating cash flow one filing states for the period, else None."""
    total, part, other = CASH["Operating"]
    value = lines.first([total], key)[1]
    if value is not None:
        return value, total
    alone, more = lines.first([part], key)[1], lines.first([other], key)[1]
    if not more or _close(alone, alone + more, CASH_TOLERANCE):
        value, concept = alone + (more or 0), f"{part}+{other}" if more else part
        # Without its own line a discontinued business (WTM) may sit in the change in cash of some other line
        hidden = more is None and any(lines.of(tag).get(key, {}).get("val") for tag in DISCONTINUED_INCOME)
        return (value, concept) if closes(lines, key, value, totals_only=hidden) else None
    # EHC's "continuing" line already holds the discontinued one: it closes the statement with the other two totals
    both, single = closes(lines, key, alone + more), closes(lines, key, alone, totals_only=True)
    if both and not closes(lines, key, alone):
        return alone + more, f"{part}+{other}"
    elsewhere = any(lines.first([CASH[name][2]], key)[1] for name in ("Investing", "Financing"))
    return (alone, part) if single and not both and not elsewhere else None


def cash_of(lines, end, days, forms, income, latest=False):
    """→ (value, concept, start) of a period in the filings with the file's net income, or the reason (text)."""
    found, reason = [], "not-stated"
    for key, _ in lines.keys(CASH["Operating"][:2], end, days, forms):
        if not any(amount is not None and _close(amount, income, sec_parse.RESTATED_MIN_CHANGE)
                   for amount in (lines.first([tag], key)[1] for tag in INCOME)):
            reason = "restated"
            continue
        stated = stated_cash(lines, key)
        if stated is None:
            reason = "check-failed"
            continue
        found.append((*stated, key[0]))
    if not found:
        return reason
    if latest:                  # a year keeps the last version filed, as every other figure of the file does
        return found[-1]
    if any(start != found[0][2] or not _close(value, found[0][0], sec_parse.RESTATED_MIN_CHANGE) for value, _, start in found):
        return "versions-differ"
    return next((item for item in found if item[1] != CASH["Operating"][0]), found[0])


def cash_flow(lines, view, kind, i):
    """→ (value, concept) of a year, a first quarter, or a year-to-date figure minus the stored quarters before it."""
    rows, total = view.rows[kind], CASH["Operating"][0]
    row, end = rows[i], actual_end(rows[i])
    number = 1 if kind == "annual" else row["fq"]
    if number not in (1, 2, 3, 4):
        return "not-stated"
    before = rows[i - number + 1:i] if i >= number - 1 else []
    if len(before) != number - 1 or any((q["fy"], q["fq"]) != (row["fy"], n) for n, q in enumerate(before, 1)):
        return "quarters-missing"
    parts = [q["values"].get("operatingCashFlow") for q in before]
    income = [q["values"].get("netIncome") for q in (*before, row)]
    if None in parts or None in income:
        return "quarters-missing"
    days = DAYS["annual"] if number == 4 else DAYS[kind] if number == 1 else (90 * number - 10, 90 * number + 20)
    found = cash_of(lines, end, days, FORMS[kind], sum(income), kind == "annual")
    if isinstance(found, str):
        return found
    value, concept, start = found
    if number > 1:
        days = DAYS[kind] if number == 2 else (90 * number - 100, 90 * number - 70)
        earlier = cash_of(lines, actual_end(before[-1]), days, FORMS[kind], sum(income[:-1]))
        if isinstance(earlier, str):
            return earlier
        if earlier[2] != start or abs(earlier[0] - sum(parts)) > sec_parse.Q4_TOLERANCE * max(map(abs, (*parts, value))):
            return "quarters-differ"
        value -= sum(parts)
        concept = concept if concept != total else earlier[1]
    return (value, concept) if concept != total else "tagged"


# ---------------------------------------------------------------------------------------------
# Total assets
# ---------------------------------------------------------------------------------------------
def assets_of(lines, view, kind, i):
    rows = view.rows[kind]
    end = actual_end(rows[i])
    found = {tag: [r["val"] for key, r in lines.of(tag).items() if key[1] == end and not key[0] and key[3] in FORMS[kind]]
             for tag in ("Assets", CLAIMS)}
    if not found[CLAIMS]:
        return "not-stated"
    value = found[CLAIMS][0]
    if any(not _close(value, other, sec_parse.RESTATED_MIN_CHANGE) for values in found.values() for other in values):
        return "versions-differ"
    for side in (reversed(rows[max(0, i - NEAR_ROWS):i]), rows[i + 1:i + 1 + NEAR_ROWS]):
        near = next((level for other in side if (level := other["values"].get("totalAssets"))), None)
        if near and not 1 / ASSETS_JUMP < value / near < ASSETS_JUMP:
            return "check-failed"
    return (value, CLAIMS) if value > 0 and value >= (rows[i]["values"].get("equity") or 0) else "check-failed"


# ---------------------------------------------------------------------------------------------
# One file
# ---------------------------------------------------------------------------------------------
def fill(document, view, today, protected=(), log=None):
    """Fill what is still empty in SEC's rows, in place → [(kind, end, fields)]. log collects (kind, end, field, outcome)."""
    lines, filled = Lines(view.facts, today), []
    for kind in ("annual", "quarterly"):
        series, count = document.get(kind) or {}, len(view.stored[kind])
        for i, (item, row) in enumerate(zip(view.stored[kind], view.rows[kind], strict=True)):
            names = [name for name in FIELDS if item["values"].get(name) is None]
            if not names or row["src"] != "sec" or any(item["extra"].get(name) for name in protected):
                continue
            taken, receipt = {}, None
            for name in names:
                if name == "operatingCashFlow":
                    found = cash_flow(lines, view, kind, i)
                elif name == "totalAssets":
                    found = assets_of(lines, view, kind, i)
                elif item["extra"].get(fin.BASIS_UNPROVEN):
                    continue
                elif kind == "quarterly" and (row["fq"] == 4 or actual_end(row) in view.raw["annual"]):
                    continue        # the fourth quarter has its own derivation
                else:
                    found = eps_of(lines, view, kind, i, name)
                    if not isinstance(found, str) and not _fits(*({**item["values"], **{
                            key: value for key, (value, _) in taken.items()}, name: found[0]}.get(key) for key in EPS),
                            row["values"]["netIncome"]):
                        found = "eps-pair"
                    elif not isinstance(found, str) and fin.refuted(document, kind, item["end"], name, found[0]):
                        found = "refuted"
                if log is not None:
                    log.append((kind, item["end"], name, found))
                if not isinstance(found, str):
                    taken[name] = found[:2]
                    receipt = found[2] if name in EPS else receipt
            if not taken:
                continue
            for name, (value, _) in taken.items():
                series["values"].setdefault(name, [None] * count)[i] = row["values"][name] = fin.clean_value(value)
            added = {name: concept for name, (_, concept) in taken.items() if concept not in TOTAL.get(name, ())}
            if added:
                series.setdefault(COLUMN, [None] * count)[i] = {**(item["extra"].get(COLUMN) or {}), **added}
            if receipt and not item["extra"].get("epsFiling"):
                series.setdefault("epsFiling", [None] * count)[i] = receipt
            if item["src"] != "sec":
                series.setdefault("fieldSrc", [None] * count)[i] = {**(item["extra"].get("fieldSrc") or {}),
                                                                   **dict.fromkeys(taken, "sec")}
            filled.append((kind, item["end"], sorted(taken)))
    return filled
