"""SEC coverage of the US list: empty money cells of the newest period, then listings without a file.

Runs after Yahoo, the EPS gaps and the rotation (financials.yml), with its own small budgets. One state object in
index.json (build_financials.SEC_NEW_FILES_KEY) holds the cooldowns, so every run continues where the last stopped.

Cells (fill_cells): Yahoo sometimes publishes a quarter with EPS and shares only. The money cells that are still null
take the values the normal SEC extraction gives the same fiscal period (single quarters: year-to-date differences,
Q4 = year - nine months), only when the per-share figures and every stored amount agree with SEC and the same
extraction reproduces the stored prior period. Stored values never change.

Files (create): listings of the full US list without a file, largest market cap first. SEC submissions establish the
issuer (ticker association, name) and exclude unverified funds, blank checks and asset-backed trusts; then the
normal seeder (seed_financials_sec.seed_ticker, foreign private issuers included) builds the file. A company whose
SEC history is still short can start from independently verified filed periods. If evidence is insufficient
it gets a receipt instead: build_financials.py then
asks Yahoo for it and only writes the file when Yahoo's history agrees with the receipt (receipt_conflict).
"""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
import unicodedata

import backfill_financials_us_market as market
import build_financials as fin
import filing_only_seed as first
import sec_listing_directory as directory
from build_valuation_us import read_json, write_atomic
from refresh_financials_us_rotation import MARKET_SEC_GAP, cohort
from refresh_sec_eps_gaps import FILL_TOLERANCE, eligible, only_filled
import sec_client
from sec_client import FetchError, SecClient, SecForbidden, TooManyFailures
import sec_ifrs
from sec_parent_income import with_parent_income
import sec_bank_revenue as bank
from sec_bank_revenue import with_bank_revenue
from sec_merge import YAHOO_MATCH_DAYS, YAHOO_QUARTER_MATCH_DAYS, read_index, reference_from_document
import sec_parse
import seed_financials_sec as seeder

STATE = fin.SEC_NEW_FILES_KEY
SOURCE_ERRORS = (FetchError, SecForbidden, TooManyFailures)
FETCH_ERROR = "fetch-error"
PAYLOAD_ERRORS = (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError)

# --- cells -----------------------------------------------------------------------------------
MAX_CELL_FACTS = 40
CELL_BUDGET_SECONDS = 75
CELL_RECENT_DAYS = 150
CELL_RECHECK_DAYS = 7
CELL_UNFILED_RECHECK_DAYS = 3
NOT_FILED = "not filed yet"
MONEY = tuple(name for name in sec_parse.CONCEPTS if name not in fin.PER_SHARE_FIELDS)
CELL_FIELDS = ("revenue", "netIncome", "operatingCashFlow", "equity", "totalAssets", "cash")
PROTECTED = ("secQuarterVerified", "secKeepAsReported", "secRestatementIssues", "yahooAnnualBackfill")
SAME_CENT = 0.005
STEP_DAYS = {"annual": (350, 380), "quarterly": (75, 120)}
# Issues that quality() derives from the periods themselves; the others keep their stored verdict
DERIVED_ISSUES = {"missing-cashflow", "missing-balance", "short-history", "financial-sector-format", "negative-equity",
                  "quarter-annual-mismatch", "quarterly-ytd-suspected"}

# --- files -----------------------------------------------------------------------------------
MAX_NEW_CHECKS = 30
NEW_BUDGET_SECONDS = 120
NEW_RECHECK_DAYS = 14                # an issuer that may file its first report any day
SETTLED_RECHECK_DAYS = 90            # a fund, blank check or asset-backed trust
SETTLED = ("investment-company", "registered-closed-end", "blank-check", "asset-backed",
           "royalty-trust", "bank-reports", "bank-occ-reports")
MAX_REPORT_AGE_DAYS = 400
FOREIGN_REPORT_AGE_DAYS = 550
FULL_YEAR_BARS = 252
ANNUAL_FOREIGN = ("20-F", "40-F")
PERIODIC = ("10-K", "10-KT", "10-Q", *ANNUAL_FOREIGN)
# Filed by registered investment companies and BDCs only (13F managers also file N-PX: not evidence)
FUND_FORMS = {"N-CSR", "N-CSRS", "N-CEN", "NPORT-P", "N-2", "N-2ASR", "N-54A", "N-Q", "N-30D", "40-17G"}
FUND_FORM_DAYS = 3 * 366
# With SEC's nightly archive on disk only the filing list of a company still costs a request
ARCHIVE_LIMITS = {"cells": {"max_facts": 1000, "budget": 180}, "files": {"max_checks": 120, "budget": 240}}
LEGAL_WORDS = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "sa", "nv", "ag",
    "ab", "se", "spa", "asa", "oyj", "sab", "cv", "the", "new", "and", "trust", "holding", "holdings", "group",
}


# ---------------------------------------------------------------------------------------------
# Cells
# ---------------------------------------------------------------------------------------------
def empty_cells(document, today):
    """Kinds whose newest, recent period lacks an amount that one of the four periods before it has."""
    found = []
    for kind in ("annual", "quarterly"):
        section = document.get(kind) or {}
        ends = section.get("end") or []
        end = fin.parse_day(ends[-1]) if len(ends) > 1 else None
        if not end or not 0 <= (today - end).days <= CELL_RECENT_DAYS:
            continue
        columns = [(section.get("values") or {}).get(name) or [None] for name in CELL_FIELDS]
        if any(column[-1] is None and any(value is not None for value in column[-5:-1]) for column in columns):
            found.append(kind)
    return found


def sec_row(rows, item, kind):
    """The one SEC period of a stored period: its recorded SEC end, else the usual Yahoo label window."""
    known = item["extra"].get("secEnd")
    window = 0 if known else YAHOO_MATCH_DAYS if kind == "annual" else YAHOO_QUARTER_MATCH_DAYS
    near = [row for row in rows if abs(fin.days_between(known or item["end"], row["end"])) <= window]
    return near[0] if len(near) == 1 else None


def contradiction(target, row, fourth):
    """Why the SEC period is not the stored one, or None once EPS (or revenue and net income) prove it is."""
    stored, filed = target["values"], row["values"]

    def pair(name):
        return stored.get(name), filed.get(name)

    amounts = 0
    for name in ("revenue", "netIncome", "equity", "totalAssets"):
        ours, theirs = pair(name)
        if ours is None or theirs is None or name == "revenue" and (bank.computed(target) or bank.computed(row)):
            continue            # a bank's computed revenue is no filed figure and identifies nothing
        if fin.relative_change(ours, theirs) > fin.RESTATE_TOLERANCE:
            return f"{name} differs"
        amounts += name in ("revenue", "netIncome")
    ours, theirs = pair("dilutedShares")
    if ours and theirs and fin.relative_change(ours, theirs) > FILL_TOLERANCE:
        return "dilutedShares differs"
    income, shares = filed.get("netIncome"), ours or theirs
    if fourth:
        # A 10-K has no fourth-quarter EPS: Yahoo's must be the derived net income over its share count
        eps = stored.get("epsDiluted")
        if eps and income is not None and shares:
            return None if abs(eps - income / shares) <= FILL_TOLERANCE * abs(eps) else "epsDiluted differs"
        return None if amounts == 2 else "no common evidence"
    proven = False
    for name in ("epsDiluted", "epsBasic"):
        ours, theirs = pair(name)
        if ours is not None and theirs is not None:
            if abs(ours - theirs) >= SAME_CENT:
                return f"{name} differs"
            proven = True
    if fin.eps_inconsistent({"netIncome": income, "epsDiluted": stored.get("epsDiluted"), "dilutedShares": shares}):
        return "netIncome differs from EPS"
    return None if proven or amounts == 2 else "no common evidence"


def same_scope(name, earlier, rows, kind):
    """The extraction must reproduce the last stored value of the field, or a new cell would have another scope."""
    known = next((item for item in reversed(earlier) if item["values"].get(name) is not None), None)
    if known is None:
        return name not in sec_parse.EXISTENCE_FIELDS
    row = sec_row(rows, known, kind)
    value = row["values"].get(name) if row else None
    return value is not None and fin.relative_change(known["values"][name], value) <= fin.RESTATE_TOLERANCE


def fill_cells(document, key, cik, facts, now, *, hold_tail=False):
    """→ (document or None, [(kind, end, fields)], reason when nothing was filled)."""
    if not eligible(document, key) or not facts:
        return None, [], "no-sec-facts"
    parsed = sec_parse.extract_periods(facts, reference_from_document(document))
    if parsed.skip or parsed.cik != cik or "foreign-filer" in parsed.issues:
        return None, [], parsed.skip or "issuer-differs"
    stored = fin.read_sections(document)
    last_split = max((day for day, _ in stored["events"]), default="")
    year_ends = {row["end"] for row in parsed.annual}
    result = deepcopy(document)
    filled, reasons, issues, concepts = [], [], set(), {}
    for kind in empty_cells(document, now.date()):
        target, prior = stored[kind][-1], stored[kind][-2]
        if hold_tail and kind == "quarterly" and target["src"] == "yahoo":
            reasons.append("quarterly: held by SEC rotation")
            continue
        rows = getattr(parsed, kind)
        row, before = sec_row(rows, target, kind), sec_row(rows, prior, kind)
        if row is None:
            reasons.append(f"{kind}: {NOT_FILED}")
            continue
        series = result[kind]
        fourth = kind == "quarterly" and row["end"] in year_ends
        low, high = STEP_DAYS[kind]
        if (before is None or not low <= fin.days_between(before["end"], row["end"]) <= high
                or row["end"] < last_split or any(target["extra"].get(name) for name in PROTECTED)
                or (kind == "quarterly" and fourth != (series["fq"][-1] == 4))):
            reasons.append(f"{kind}: period not established")
            continue
        conflict = contradiction(target, row, fourth)
        if conflict:
            reasons.append(f"{kind}: {conflict}")
            continue
        names = [name for name in MONEY if row["values"].get(name) is not None
                 and target["values"].get(name) is None and (
                     bank.fits(kind, stored, len(stored[kind]) - 1, parsed.bank_revenue) if name == "revenue" and bank.computed(row)
                     else same_scope(name, stored[kind][-5:-1], rows, kind))]
        if not names:
            reasons.append(f"{kind}: no comparable value")
            continue
        count = len(series["end"])

        def put(column, value, series=series, count=count):
            series.setdefault(column, [None] * count)[-1] = value

        for name in names:
            series["values"].setdefault(name, [None] * count)[-1] = row["values"][name]
            concepts.setdefault(name, set()).update(parsed.period_concepts[kind, row["end"]].get(name, []))
        if "revenue" in names and bank.computed(row):
            put(bank.COLUMN, bank.CONCEPT)
        if target["src"] != "sec":
            put("fieldSrc", {**(target["extra"].get("fieldSrc") or {}), **dict.fromkeys(names, "sec")})
        if not target["extra"].get("secEnd"):
            put("secEnd", row["end"])
        if row["extra"].get(sec_parse.DERIVED):
            put(sec_parse.DERIVED, 1)
        issues |= parsed.period_issues[kind, row["end"]] & {"debt-approx", "q4-derived", "capex-sign"}
        filled.append((kind, target["end"], names))
    if not filled:
        return None, [], "; ".join(reasons) or "no empty cell"
    known = result.setdefault("secConcepts", {})
    for name, used in concepts.items():
        known[name] = sorted(set(known.get(name) or []) | used)
    result["source"] = fin.SOURCE_MIXED
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    if not only_filled(document, {**result, "source": document.get("source")}):
        raise ValueError(f"{key}: the money-cell fill would change a stored value")
    regrade(result, issues)
    return result, filled, None


def regrade(document, added):
    """The quality note after a fill, in place: the period-derived codes and the level are computed again."""
    sections = fin.read_sections(document)
    for kind in ("annual", "quarterly"):
        for index, item in enumerate(sections[kind]):
            item["fy"] = document[kind]["fy"][index]
            item["fq"] = document[kind]["fq"][index] if kind == "quarterly" else None
    old = document["quality"]
    kept = [code for code in old.get("issues") or [] if code not in DERIVED_ISSUES]
    grade = fin.quality(sections["annual"], sections["quarterly"], {*kept, *added}, False)
    grade["issues"] += sorted({*kept, *added}.difference(fin.ISSUES))
    sec_ifrs.apply_gate(grade, sections["annual"])
    document["quality"] = {**old, **grade}


def run_cells(out, index, state, listed, now, client, clock, max_facts=MAX_CELL_FACTS, budget=CELL_BUDGET_SECONDS):
    """Fill the newest periods; files are written one by one and the caller saves the index."""
    today, stop = now.date(), clock() + budget
    checks = state.setdefault("cells", {})
    queue, empty = [], set()
    for key, item in index["items"].items():
        latest = [fin.parse_day(item.get(name)) for name in ("latestQuarter", "latestAnnual")]
        if (item.get("market") != "US" or item.get("currency") != "USD"
                or not any(day and 0 <= (today - day).days <= CELL_RECENT_DAYS for day in latest)):
            continue
        status, document = fin.load_document(out / f"{key}.json", key)
        if status != "ok" or not eligible(document, key) or not empty_cells(document, today):
            continue
        empty.add(key)
        entry = checks.get(key) or {}
        checked = fin.parse_day(entry.get("checkedOn"))
        wait = CELL_UNFILED_RECHECK_DAYS if NOT_FILED in entry.get("outcome", "") else CELL_RECHECK_DAYS
        if checked and 0 <= (today - checked).days < wait:
            continue
        queue.append((checked or date.min, -(listed.get(key) or {}).get("cap", 0), key))
    for key in [key for key in checks if key not in empty]:
        del checks[key]
    stats = {"due": len(queue), "requested": 0, "filled": 0, "held": 0}
    if not queue:
        return stats
    tickers = client.ticker_map()
    for _, _, key in sorted(queue):
        if clock() >= stop or stats["requested"] >= max_facts:
            break
        cik = tickers.get(key)
        if not cik:
            continue
        stats["requested"] += 1
        try:
            facts = with_bank_revenue(with_parent_income(client.company_facts(cik)))
        except FetchError:
            checks[key] = {"checkedOn": today.isoformat(), "outcome": FETCH_ERROR}
            raise
        path = out / f"{key}.json"
        try:
            held = bool(index["items"][key].get(fin.SEC_MARKET_HELD_KEY))
            updated, filled, reason = fill_cells(read_json(path), key, cik, facts, now, hold_tail=held)
        except PAYLOAD_ERRORS as error:
            updated, filled, reason = None, [], f"unusable SEC facts ({type(error).__name__})"
        if updated:
            write_atomic(str(path), updated)
            index["items"][key]["level"] = updated["quality"]["level"]
            stats["filled"] += 1
            print(f"{key}: SEC filled " + ", ".join(f"{kind} {end} {'/'.join(names)}" for kind, end, names in filled))
        else:
            stats["held"] += 1
        checks[key] = {"checkedOn": today.isoformat(), "outcome": reason or "filled"}
    return stats


# ---------------------------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------------------------
def listings(report, today):
    """{key: {name, cap, bars}} of the current full US list; {} when it is stale or not the full list."""
    keys = set(cohort(report, today))
    if not keys:
        return {}
    universe = read_json(report / "universe.json")
    fields = universe["fields"]
    result = {}
    class_proofs = universe["markets"]["US"].get("listedClassEvidence") or {}
    for row in universe["markets"]["US"]["rows"]:
        cell = dict(zip(fields, row, strict=False))
        key = fin.financials_key(cell.get("symbol"))
        if key in keys:
            result.setdefault(key, {"name": cell.get("name"), "cap": fin.finite_number(cell.get("marketCap")) or 0,
                                    "bars": cell.get("hiBars") or 0, **({"cover": class_proofs[key]}
                                    if isinstance(class_proofs, dict) and key in class_proofs else {})})
    return result


def issuer_words(name):
    """An issuer name without legal forms, share classes and state suffixes, as one comparable word."""
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"^\s*d/b/a\s+", "", text)  # Exchange legal-name prefix, never an alias inferred from similarity.
    text = re.sub(r"\s*/[a-z .]{2,20}/?\s*$", "", text)
    text = re.sub(r"\b(?:class|series)\b.*$", "", text)
    words = re.findall(r"[a-z0-9]+", re.sub(r"[.']", "", text))
    return "".join([word for word in words if word not in LEGAL_WORDS] or words)


def same_issuer(left, right):
    left, right = issuer_words(left), issuer_words(right)
    short, long = sorted((left, right), key=len)
    return bool(short) and (short == long or (len(short) >= 5 and long.startswith(short)))


def filings(submissions):
    """[(form without /A, filing date, report date)] of the recent filings."""
    recent = (submissions.get("filings") or {}).get("recent") or {}
    rows = zip(recent.get("form") or [], recent.get("filingDate") or [], recent.get("reportDate") or [], strict=False)
    return [(str(form).removesuffix("/A"), fin.parse_day(filed), report) for form, filed, report in rows]


def screen(submissions, cik, key, listing, today, cover_acc=None):
    """Why this SEC registrant is not the listed operating company, or None."""
    # Only classify a trust/fund for its current verified issuer, not a previous ticker owner.
    bound = (str(submissions.get("cik")).zfill(10) == cik
             and key in {fin.financials_key(t) for t in submissions.get("tickers") or ()}
             and same_issuer(submissions.get("name"), listing.get("name")))
    if bound and submissions.get("sic") == "6792" and "royalty trust" in str(submissions.get("name")).casefold():
        return "royalty-trust"
    if str(submissions.get("sic")) == "6189":
        return "asset-backed"
    known_bdc = bool(cover_acc or first.bdc(submissions))
    if known_bdc:
        # BDC 10-Q/10-Ks carry SEC file number 814-…; N-2 alone is never proof.
        if (str(submissions.get("cik")).zfill(10) != cik or key not in {fin.financials_key(k) for k in submissions.get("tickers") or ()}
                or not same_issuer(submissions.get("name"), listing.get("name"))):
            return "issuer-unverified"
        return None
    if bound and any(form in {"N-CSR", "N-CSRS"} and filed and (today - filed).days <= FUND_FORM_DAYS
                     for form, filed, _ in filings(submissions)) and any(
            form in {"N-2", "N-2ASR"} for form, _, _ in filings(submissions)):
        return "registered-closed-end"
    if any(form in FUND_FORMS and filed and (today - filed).days <= FUND_FORM_DAYS
           for form, filed, _ in filings(submissions)):
        return "investment-company"
    status, _ = market.submissions_classification(submissions, cik, [key])
    if status == "excluded_sic_6770":
        return "blank-check"
    if status != "operating_candidate":
        return "issuer-unverified"
    # SEC's ticker file can lag a reused ticker: the registrant must also carry the listing's name
    names = [submissions.get("name"), *(item.get("name") for item in submissions.get("formerNames") or [])]
    return None if any(same_issuer(name, listing["name"]) for name in names) else "name-differs"


class _Fetched:
    """The company facts already in hand, as seed_ticker's client (no other issuer, no second request)."""

    def __init__(self, cik, facts):
        self.cik, self.facts = cik, facts

    def company_facts(self, cik):
        return self.facts if cik == self.cik else None


def seed(key, cik, facts, now, splits):
    """→ (document, None) from the normal seeder, or (None, reason)."""
    home = fin.HOME_CURRENCY["US"]
    if sec_ifrs.extract(facts, sec_ifrs.US_GAAP_FOREIGN_BASIS).currency not in (None, home):
        # A 10-K filer reporting in another currency (ENB, CNI: CAD); its few USD facts are not its statements
        document, reason = sec_ifrs.build_foreign_document(facts, key, now)
    else:
        with TemporaryDirectory(prefix="us-new-file-") as staging:
            outcome = seeder.seed_ticker(key, {key: cik}, _Fetched(cik, facts), staging, False, now,
                                         splits=splits, foreign=True)
        document, reason = outcome["document"], outcome["note"] or outcome["detail"] or outcome["result"]
        if outcome["note"]:
            document = None
    if document is None:
        return None, reason
    newest = max(document["annual"]["end"][-1:] + document["quarterly"]["end"][-1:], default=None)
    if not newest or (now.date() - fin.parse_day(newest)).days > MAX_REPORT_AGE_DAYS:
        return None, "no-recent-report"
    return document, None


def receipt(cik, facts, submissions, listing, today):
    """What SEC shows of an issuer the seeder cannot build yet, for build_financials.receipt_conflict, or None."""
    reports = [(form, day) for form, _, day in filings(submissions) if form in PERIODIC and fin.parse_day(day)]
    annual_foreign = sorted({day for form, day in reports if form in ANNUAL_FOREIGN})
    foreign = bool(annual_foreign) and not any(form.startswith("10-") for form, _ in reports)
    sources = []
    if facts and not foreign:
        parsed = sec_parse.extract_periods(facts)
        if parsed.cik == cik and parsed.skip == "short-history" and "foreign-filer" not in parsed.issues:
            sources = [(fin.HOME_CURRENCY["US"], parsed)]
    elif facts and str(facts.get("cik")).zfill(10) == cik:
        sources = [(result.currency, result) for basis in (sec_ifrs.IFRS_BASIS, sec_ifrs.US_GAAP_FOREIGN_BASIS)
                   if (result := sec_ifrs.extract(facts, basis)).currency]
    for currency, found in sources:
        periods = {kind: [{"end": row["end"], **{name: row["values"][name] for name in fin.RECEIPT_FIELDS
                                                 if row["values"].get(name) is not None}}
                          for row in getattr(found, kind)
                          if row["values"].get("netIncome") and not (row.get("extra") or {}).get(sec_parse.DERIVED)][-4:]
                   for kind in ("annual", "quarterly")}
        if any(periods.values()):
            return {"cik": cik, "foreign": foreign, "currency": currency, **periods}
    # No usable SEC figures at all: only a ticker traded for a full year by an issuer with two annual reports
    if (foreign and not sources and len(annual_foreign) >= 2 and listing["bars"] >= FULL_YEAR_BARS
            and (today - fin.parse_day(annual_foreign[-1])).days <= FOREIGN_REPORT_AGE_DAYS):
        return {"cik": cik, "foreign": True, "annualEnds": annual_foreign[-4:]}
    return None


def check_listing(key, cik, listing, client, now, splits, read_original=None, *, managed_cik=None, managed_after=""):
    """One listing without a file → (document or None, outcome, receipt or None)."""
    submissions = client.get_json(market.SUBMISSIONS_URL.format(cik=cik), allow_404=True)
    if not isinstance(submissions, dict):
        return None, "issuer-unverified", None
    cover_acc = first.listed_bdc_cover(cik, key, submissions, listing.get("cover"), now.date())
    reason = screen(submissions, cik, key, listing, now.date(), cover_acc)
    if reason:
        return None, (directory.bank_reason(key, listing.get("name")) or reason) if reason == "issuer-unverified" else reason, None
    accepted = any(form in PERIODIC for form, _, _ in filings(submissions))
    identified = first.recordset(submissions)
    registration = any(first.REG.fullmatch(r["form"].removesuffix("/A")) for r in identified.values())
    interim = any(r["form"] == "6-K" for r in identified.values())
    if not accepted and not registration and not interim:
        return None, directory.bank_reason(key, listing.get("name")) or "no-periodic-filing", None
    original_facts = client.company_facts(cik)
    facts = with_bank_revenue(with_parent_income(original_facts))
    if facts is not None:
        if str(facts.get("cik")).zfill(10) != cik:
            return None, "issuer-unverified", None
        is_bdc = bool(cover_acc or first.bdc(submissions))
        boundary = first.identity_boundary(submissions)
        if managed_cik:
            if managed_cik != cik or is_bdc or boundary != managed_after:
                return None, "successor-unverified", None
            # The unrestricted full seeder cannot be used if a successor boundary was imposed.
            mature = seed(key, cik, facts, now, None)[0] if not boundary else None
            if mature:
                # Recheck previously published cells before handing this issuer to the regular seeder.
                mature["secFirstFilingCik"] = cik
                mature["_firstFilingPromotion"] = True
                # If old cells disagree, still allow a subsequent new, verified first-filing period.
                direct = first.build(key, cik, submissions, original_facts, now, short_period=True)
                mature["_directFallback"] = (direct | {"secFirstFilingCik": cik}) if direct else None
                return mature, "written", None
            document = first.build(key, cik, submissions, original_facts, now, read_original=read_original, short_period=True)
            if document:
                document["secFirstFilingCik"] = cik
                if boundary:
                    document["secFirstFilingAfter"] = boundary
            return document, "written" if document else "short-history", None
        if is_bdc or not accepted or boundary:
            document = first.build(key, cik, submissions, original_facts, now, is_bdc, cover_acc, read_original,
                                   short_period=not is_bdc)
            reason = ("bdc-no-pair" if is_bdc else "successor-unverified" if boundary
                      else "registration-unverified" if registration else "interim-unverified")
            return document, "written" if document is not None else reason, None
        document, reason = seed(key, cik, facts, now, splits)
        if document is None and reason in {"short-history", "us-gaap-no-usable-facts", "ifrs-no-usable-facts", "no-us-gaap"}:
            document = first.build(key, cik, submissions, original_facts, now, read_original=read_original,
                                   short_period=True)

        if document is not None:
            return document, "written", None
    else:
        reason = "no-facts"
    if first.identity_boundary(submissions):
        return None, "successor-unverified", None  # A generic receipt must not import the shell's history.
    return None, reason, receipt(cik, facts, submissions, listing, now.date())


def run_files(out, index, state, listed, now, client, clock, splits=None, max_checks=MAX_NEW_CHECKS,
              budget=NEW_BUDGET_SECONDS):
    """Create missing files; every file and its index entry are saved at once, so a stop keeps them."""
    today, stop = now.date(), clock() + budget
    checks = state.setdefault("files", {})
    reviewed_funds = set(state.get("fundBasisChecked") or []).intersection(listed)
    # The BDC lane must continue after the first file, with the same bounded request budget.
    managed = {k for k, v in index["items"].items() if v.get("statementBasis") == "bdc-investment-operations" or v.get("secFirstFilingCik")}
    for key in [key for key, entry in checks.items()
                if key not in listed or ((out / f"{key}.json").exists() and key not in managed and not entry.get("receipt"))]:
        del checks[key]
    queue = []
    for key, listing in listed.items():
        if key not in managed and (out / f"{key}.json").exists():
            continue
        entry = checks.get(key) or {}
        checked = fin.parse_day(entry.get("checkedOn"))
        outcome = entry.get("outcome")
        wait = 1 if outcome == FETCH_ERROR else SETTLED_RECHECK_DAYS if outcome in SETTLED else NEW_RECHECK_DAYS
        if outcome == "investment-company" and key not in reviewed_funds:
            wait = 0  # Legacy blanket exclusion: assess once under the new rules, keeping the same run cap.
        if checked and 0 <= (today - checked).days < wait:
            continue
        queue.append((checked or date.min, -listing["cap"], key))
    stats = {"missing": sum(not (out / f"{key}.json").exists() for key in listed), "due": len(queue),
             "checked": 0, "written": 0, "receipts": 0, "held": {}}
    if not queue:
        return stats
    path = os.environ.get("ATLAS_GROSS_TICKER_FILE")
    current_map = directory.same_run_map(path)
    if not current_map:
        fetched = client.ticker_map()  # populates the same-run witness when the file was not there yet
        current_map = directory.same_run_map(path) or fetched
    if isinstance(client, SecClient):
        client.bind_basis_symbols(current_map)
    tickers = fin.supplement_witnessed_ciks(current_map, read_json(out.parent / "universe.json"))
    # At most two supplementary registration covers across the entire rotation. Use the
    # already rate-limited client, explicit deployment identity, original time/failure budget.
    covers_left = 2

    def read_original(filing):
        nonlocal covers_left
        if (not covers_left or clock() >= stop or not isinstance(client, SecClient)
                or not os.environ.get("SEC_USER_AGENT", "").strip()
                or client.user_agent != os.environ["SEC_USER_AGENT"].strip()):
            return None
        covers_left -= 1
        try:
            blob = client.get_html(filing.url(xml=True)).encode("utf-8")
            return blob
        except FetchError as err:
            if err.status == 404:
                return None
            raise

    for _, _, key in sorted(queue, key=lambda item: (item[2] in tickers, *item)):
        cik = tickers.get(key)
        listing = listed[key]
        document, proof = None, None
        if not cik:
            outcome = directory.bank_reason(key, listing.get("name")) or "no-cik"
        else:
            if clock() >= stop or stats["checked"] >= max_checks:
                continue  # Still classify no-CIK listings locally even after the last request slot.
            stats["checked"] += 1
            try:
                previous = index["items"].get(key) or {}
                document, outcome, proof = check_listing(key, cik, listing, client, now, splits, read_original,
                                                         managed_cik=previous.get("secFirstFilingCik"),
                                                         managed_after=previous.get("secFirstFilingAfter", ""))
            except FetchError:
                # Behind the unchecked listings next time: one broken answer must not block the queue
                checks[key] = {**(checks.get(key) or {}), "checkedOn": today.isoformat(), "outcome": FETCH_ERROR}
                raise
            except PAYLOAD_ERRORS as error:
                outcome = f"unusable SEC data ({type(error).__name__})"
        if document is not None and key in managed:
            status, old = fin.load_document(out / f"{key}.json", key)
            fallback = document.pop("_directFallback", None)
            document = first.preserve_history(old, document) if status == "ok" else None
            if document is None and status == "ok" and fallback:
                document = first.preserve_history(old, fallback)
            if document is None:
                document, outcome = None, "filed-history-preserved" if (index["items"].get(key) or {}).get("secFirstFilingCik") else "bdc-preserved"
            elif fin.same_content(old, document):
                document, outcome = None, "unchanged"
        if document is not None:
            write_atomic(str(out / f"{key}.json"), document)
            index["items"][key] = fin.index_item(document, None, today.isoformat())
            if document.get("statementBasis") or document.get("secFirstFilingCik"):
                checks[key] = {"checkedOn": today.isoformat(), "outcome": "written"}
            else:
                checks.pop(key, None)
            stats["written"] += 1
            print(f"{key}: SEC file written ({len(document['annual']['end'])} annual, "
                  f"{len(document['quarterly']['end'])} quarterly, {document['currency']})")
            save(out, index)
            continue
        if outcome == "investment-company":
            reviewed_funds.add(key)
            state["fundBasisChecked"] = sorted(reviewed_funds)
        checks[key] = {"checkedOn": today.isoformat(), "outcome": outcome, **({"receipt": proof} if proof else {})}
        stats["receipts"] += proof is not None
        stats["held"][outcome] = stats["held"].get(outcome, 0) + 1
    return stats


# ---------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------
def save(out, index):
    index["items"] = dict(sorted(index["items"].items()))
    write_atomic(str(out / "index.json"), index)


def run(report, out, now, client, clock=time.monotonic, splits=None, **limits):
    status, index = read_index(out)
    if status != "ok" or client is None:
        return {"status": "no-contact" if status == "ok" else "no-index"}
    state = index[STATE] if isinstance(index.get(STATE), dict) else {}
    index[STATE] = state
    listed = listings(report, now.date())
    stats = {"status": "checked"}
    try:
        stats["cells"] = run_cells(out, index, state, listed, now, client, clock, **limits.get("cells", {}))
        stats["files"] = run_files(out, index, state, listed, now, client, clock, splits, **limits.get("files", {}))
    except SOURCE_ERRORS as error:
        stats["status"] = "source-hold"
        print(f"::warning::SEC coverage step held ({type(error).__name__}); files already written kept")
    finally:
        directory.update_progress(report, os.environ.get("ATLAS_GROSS_TICKER_FILE"), now)
        save(out, index)
    return stats


if __name__ == "__main__":
    report_dir = Path(os.environ.get("ATLAS_REPORT_DIR", "../docs/report"))
    out_dir = Path(os.environ.get("ATLAS_FINANCIALS_DIR", report_dir / "financials"))
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    # An HTTP refusal stops the run rather than retrying the same service.
    sec = SecClient(sec_client.resolve_user_agent({"SEC_USER_AGENT": agent}), backoff=(), stop_on_forbidden=True,
                    sleeper=lambda period: time.sleep(max(period, MARKET_SEC_GAP)),
                    archive=sec_client.facts_archive(os.environ)) if agent else None
    # Yahoo is only asked for split events; its patient reconnects would outlast this step's budget
    checker = sec_client.SplitChecker(sleep=lambda period: time.sleep(min(period, 5)))
    print("SEC coverage:", json.dumps(run(report_dir, out_dir, datetime.now(timezone.utc), sec, splits=checker,
                                             **(ARCHIVE_LIMITS if sec and sec.archive else {}))))
