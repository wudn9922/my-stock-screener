"""
Seeds docs/report/financials/<KEY>.json (財報分析中心) with long statement history from SEC EDGAR
companyfacts (https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json).

The pure parsing and document merge live in sec_parse and sec_merge.
This module keeps the command-line workflow and the original import surface. The seeder turns
one companyfacts payload into
annual / quarterly periods (extract_periods) and merges them into the stored per-ticker document
(merge_into_document) with exactly the schema and helpers of build_financials.py, so the daily
Yahoo run (build_financials.update_document) keeps working on the result:

- Periods are written with src "sec". build_financials never replaces or removes SEC periods; it
  only fills their null fields and appends newer Yahoo periods.
- Values are raw reporting-currency units (USD), capex / dividendsPaid / buybacks positive
  outflows, EPS per share, dilutedShares a share count. operatingIncomeReported and fcfYahoo
  (Yahoo-only fields) are never written.

Extraction rules (see CONCEPTS for the us-gaap concepts per field):
- Units: USD for money, USD/shares for EPS, shares for dilutedShares; anything else is ignored.
- Several facts for the same period: the latest `filed` wins (restatements in later filings),
  ties broken by accession number. Facts whose `val` is not a finite number are ignored. Revenue
  concepts only: a later value below 15% of the earlier filed one is a narrow line item re-using
  the tag (CPT after ASC 842) and is not adopted (annual, 3-month and YTD values alike).
- Scale errors (every concept): a filed version 10^(3k) times another version of the same period is
  the number filed in thousands / millions as units; the version consistent with the neighbouring
  periods wins (_resolve_versions). Single filed values in another scale are left null, never
  rescaled (_Facts._clean_per_share): share counts below 100,000 or 10^2.5 away from the local share
  level (net income / EPS of the nearest periods, else the nearest counts), EPS 20x away from net
  income / shares. Real splits (<= 50:1) never reach these limits. Counts: SecResult.dropped.
- Concept candidates (series-level primary, see _concept_orders): for a field with several candidate
  concepts ONE primary concept is chosen for the whole series; the other candidates only fill the
  periods the primary lacks, in CONCEPTS order. The primary is the candidate that (1) for
  CROSS_CHECK_FIELDS minimises the fiscal years whose four quarters do not add up to the annual value
  (|Σ quarters − annual| > 2% for every filed version of it), (2) covers clearly more periods itself
  (annual + quarterly; > max(4, 10%) more than an earlier candidate), (3) comes first in CONCEPTS.
  This keeps a partial line item (e.g. a segment's "Revenues") from replacing the total in the
  years both exist, and keeps one scope over the series where the data allows it.
  Revenue also has total-revenue concepts of banks / brokers / utilities / lessors after the original
  four, and an optional Yahoo arbiter (extract_periods' `reference`, see _arbitrate): when the stored
  file's Yahoo revenue contradicts the series these rules give by more than 5% and another concept
  matches it (within 25%), that concept leads the order. Yahoo only picks the concept, every value is
  SEC's; the decision is stored (secConcepts.arbiter) so re-seeding repeats it.
- Annual: 10-K / 10-K/A / 10-KT / 10-KT/A facts lasting 350–380 days (52/53-week years included);
  an annual period exists where revenue or net income does. Balance-sheet (instant) fields at the
  fiscal-year end come from the 10-K (falling back to the same date in a 10-Q's comparative column).
- Quarterly: 3-month values (80–120 days: 12/13/14- and 16/17-week quarters) of 10-Q / 10-Q/A AND
  of 10-K-type forms (restated quarters and Q4 values that only a 10-K reports) form one pool, the
  latest filed per period wins. Otherwise the quarter is the difference of two year-to-date values
  (10-Q) with the same fiscal-year start (cash-flow items are only reported year-to-date), or the
  year-to-date value minus the earlier quarters of that fiscal year; a first quarter may also be a
  restated 6-month YTD − Q2. When a reported 3-month value and such a difference both exist, the
  more recently filed one wins (a difference is as recent as its oldest piece; one within 0.5% of
  the reported value keeps it).
  10-K 3-month values count only when the same filing reports the year containing the quarter, the
  value is not that year's own (a mis-tagged context, see _confirmed_quarter) and a Q4 is in the
  year's scope (within 25% of the annual value minus the first nine months, _q4_in_scope).
  Q4 = annual (10-K) − 9-month YTD (or − Q1..Q3) and is flagged "q4-derived", but only when the
  pieces are one version: Q1+Q2+Q3 within 1% of the 9-month YTD, and the annual value is the one the
  first 10-K filed after the YTD reported (within 1%); otherwise Q4 stays null. A derived value of a
  NON_NEGATIVE field below zero is never stored (outflows are subtracted as positive amounts).
  Per-share fields are never subtracted except Q4 EPS = annual EPS − (Q1+Q2+Q3 EPS) when all four
  are reported on one share basis (diluted shares, else net income / EPS, within SPLIT_MATCH) and the
  result has the sign of the Q4 net income; dilutedShares has no derived Q4. Nothing is derived unless
  every piece exists. After the split adjustment (below) a Q4 EPS still missing is derived once more, on the
  basis the periods now hold (build_financials.fill_q4_eps: the same rule, also used by repair_q4_eps.py on
  stored files), so a split restated in a later filing no longer blocks it.
- EPS fallbacks only fill periods without EarningsPerShareDiluted / -Basic: the combined
  EarningsPerShareBasicAndDiluted tag, then continuing-operations EPS where it equals net income /
  diluted shares (within 3%, i.e. no discontinued operations; never a derived Q4).
- Period ends within SAME_PERIOD_DAYS (5) of each other are one period. Quarter ends 6–79 days apart
  are two reporting calendars under one CIK (a merger's predecessor and the registrant): only the
  one filed later is kept (_drop_colliding_quarters). Annual periods are never dropped.
- totalDebt / cash: see sec_total_debt / _cash. Debt is a complete balance of one filing, else that
  filing's borrowing lines ("debt-approx") when it names no larger borrowing, else null. A current
  portion alone is never a total debt, nor is a partial balance next to full ones (_suspect_debt).
- Revenue scope: with a stored Yahoo revenue the SEC series must lie within a median 50% of it, else
  the file is not written at all (skip "revenue-scope-mismatch", _revenue_scope_error).

Merge rules (merge_into_document): SEC periods are capped at the newest 20 annual / 60 quarterly;
a SEC period replaces every stored period (SEC or Yahoo) labelled for it (±10 days annual, ±25 days
quarterly, nearest SEC period only, see _match_section; a Yahoo value > 2% off on revenue / net income
is recorded as a "yahoo-differs" revision). The latest SEC period takes the later Yahoo label it
replaced when that lies more than 5 days away (_aligned_end), so that the next Yahoo run does not add
it again. Stored Yahoo periods overlapping a SEC period (closer than 340 / 80 days: another calendar
after a fiscal-year change) are dropped, and after the fiscal labels a Yahoo period carrying a SEC
period's (fy, fq) goes too (_dedupe_labels). Every other stored period is kept, except stored SEC
quarters at the ends this extraction dropped as another calendar's quarters.
Fiscal labels, splits, revisions and quality are computed with build_financials' own helpers, then
the SEC-only issue codes and the quality gates are applied.

Splits: companyfacts per-share values are as originally reported, and only periods a later filing
restated (~3 years back) carry the post-split basis. Like build_financials.update_document, the
stored split events are applied first and, when diluted share counts still jump, the Yahoo chart
events are fetched once (fetch_splits) and applied (adjust_splits; Q4 quarters, which have no share
count, follow their annual period). SEC periods without a diluted share count (GOOGL / GOOG tag none
without a class dimension) take an implied one (net income / EPS) for this step only, never written
(_implied_shares), so their EPS is checked and adjusted too. A failed fetch leaves the values as
reported and flags the ticker split-check-pending. Q4 EPS is not derived when its four pieces are on
different share bases.
"""
import argparse
import os
import sys
import textwrap
import time
from collections import Counter
from datetime import datetime, timezone

from build_financials import (
    MAX_CHECK_AGE_DAYS, REPORT_DUE_DAYS, SEC_CHECKED_KEY,
    collect_symbols, financials_key, has_sec, load_document, market_of,
    needs_refresh, parse_day, read_sections, same_content,
)
from build_valuation_us import read_json, write_atomic
import sec_client as _sec_client
import sec_ifrs
import sec_merge as _sec_merge
import sec_parse as _sec_parse

from sec_client import (
    DEFAULT_USER_AGENT, ESTIMATE_SECONDS_PER_REQUEST, FetchError, MIN_INTERVAL, PENDING,
    SecClient, SecForbidden, SplitChecker, SplitUnavailable, TooManyFailures, UserAgentError,
    parse_ticker_map, refusal_reason, resolve_user_agent,
)
from sec_merge import merge_into_document, read_index, reference_from_document, update_index, upgrade_document
from sec_bank_revenue import with_bank_revenue
from sec_parent_income import with_parent_income
from sec_parse import (
    ANNUAL_FORMS, CONCEPTS, FIELD_UNITS, FLOW_FIELDS, INSTANT_FIELDS, QUARTERLY_FORMS,
    SEC_ISSUES, SecResult, eps_inconsistent, extract_periods,
)


__all__ = [
    "ANNUAL_FORMS", "CONCEPTS", "FIELD_UNITS", "FLOW_FIELDS", "INSTANT_FIELDS", "QUARTERLY_FORMS",
    "SEC_ISSUES", "SecResult", "eps_inconsistent", "extract_periods", "merge_into_document",
    "reference_from_document",
]


# =============================================================================================
# I/O: SEC access rules, client, CLI.  Local manual use only (never in CI).
#
#   python atlas/scripts/seed_financials_sec.py [--limit N] [--tickers AAPL,MSFT] [--force] [--no-splits]
#          [--out docs/report/financials] [--report-dir docs/report] [--data-dir data] [--budget SECONDS]
#   python atlas/scripts/seed_financials_sec.py --due [--budget SECONDS]     (quarterly re-check, see below)
#   python atlas/scripts/seed_financials_sec.py --due --dry-run               (offline: lists what is due)
#   python atlas/scripts/seed_financials_sec.py --foreign [--upgrade] [--dry-run]   (foreign filers, see sec_ifrs.py;
#          --upgrade merges the SEC document into the Yahoo-only foreign files, see upgrade_document)
#
# --due re-checks only the stored US files that already carry SEC periods and are due (select_due; the
# --foreign IFRS / US GAAP files, i.e. foreign reporters, are left out). due_reason: never checked, last check
# older than MAX_CHECK_AGE_DAYS, or latest period older than REPORT_DUE_DAYS and
# last checked more than RECHECK_DAYS ago). The SEC check date of each file is kept in index.json
# (items[KEY].secCheckedAt, SEC_CHECKED_KEY), never in the file and never in checkedAt (the Yahoo date).
# Oldest check first; every checked file is recorded, unchanged ones are not rewritten. --budget stops
# before the next ticker once SECONDS have passed (exit 0, "PAUSED"); a re-run continues with what is left.
# The first HTTP 403 of a --due run stops it at once (SecClient.stop_on_forbidden, SecForbidden): nothing is
# retried or worked around, and the file in progress is not recorded as checked.
#
# Split events come from Yahoo's chart endpoint exactly as in build_financials.main() (connect_yahoo,
# CHART_URL, events=split / range=max / interval=1mo, REQUEST_DELAY after every chart request). The
# Yahoo session is opened lazily, at most once per run, only when the first ticker whose share counts
# jump needs it; if it cannot be opened (or MAX_CHART_FAILURES chart requests fail in a row) the run
# goes on without split checks and those tickers are reported split-check-pending. --no-splits never
# contacts Yahoo.
#
# SEC fair-access rules followed here: a descriptive User-Agent with a contact address on every
# request (env SEC_USER_AGENT, default DEFAULT_USER_AGENT), at most ~7 requests per second
# (MIN_INTERVAL after EVERY request, failed ones included), exponential backoff on 429 / 403 / 5xx /
# network errors, and a hard stop after MAX_CONSECUTIVE_FAILURES failed requests in a row.
# Exit codes: 0 done (also PAUSED by --budget), 1 stopped early (too many failures / HTTP 403 / ticker map
# unavailable), 2 refused to run.
# =============================================================================================
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXIT_DONE, EXIT_STOPPED, EXIT_REFUSED = 0, 1, 2
# Yahoo chart request of build_financials.main()'s fetch_chart
RESULTS = (
    "written", "unchanged", "already-sec", "has-file", "skipped", "no-cik", "no-facts", "not-us", "bad-ticker",
    "corrupt-previous", "fetch-error", "extract-error", "upgraded", "currency-changed", "no-sec-data",
    "not-yahoo-only", "not-processed",
)
# --foreign: outcomes that are final for a ticker (recorded in the check state, not asked again)
FOREIGN_FINAL = ("written", "skipped", "no-cik", "no-facts")
# --upgrade: the outcomes that wrote a merged file (no state record: the file itself is the answer) ...
UPGRADE_RESULTS = ("upgraded", "currency-changed")
# ... and the answers that leave the file untouched, recorded in state["upgraded"] (sec_ifrs.UPGRADE_FINAL)
UPGRADE_FINAL = sec_ifrs.UPGRADE_FINAL


def _outcome(result, detail=None, counts=None, level=None, document=None, size=0, fresh=False, note=None,
             split=None, dropped=None):
    return {"result": result, "detail": detail, "counts": counts or {}, "level": level,
            "document": document, "bytes": size, "new": fresh, "note": note, "split": split,
            "dropped": dropped or {}}


# Tickers whose SEC ticker map entry now points at a successor registrant that carries no XBRL history
# (XOM -> ExxonMobil Holdings Corp, CIK 2115436, while the history stays under Exxon Mobil Corp). Used only
# when the mapped CIK yields "short-history".
PREDECESSOR_CIKS = {"XOM": "0000034088"}


def _foreign_outcome(path, key, facts, now):
    """
    --foreign: the ifrs-full document of a foreign private issuer (sec_ifrs.build_document); a payload without
    ifrs-full facts at all ("no-ifrs") is read with the US GAAP basis (sec_ifrs.build_us_gaap_document) → outcome.
    The outcome's detail is the reason of the last basis tried.
    """
    document, reason = sec_ifrs.build_foreign_document(facts, key, now)
    if document is None:
        return _outcome("skipped", reason)
    size = write_atomic(path, document)
    counts = {"annual": len(document["annual"]["end"]), "quarterly": len(document["quarterly"]["end"])}
    return _outcome("written", counts=counts, level=document["quality"]["level"], document=document, size=size,
                    fresh=True)


def seed_ticker(key, cik_map, client, out_dir, force, now, splits=None, foreign=False):
    """
    One ticker end to end → outcome dict (see _outcome). TooManyFailures propagates.
    splits: None (no split checks) or a SplitChecker; outcome["split"] is merge_into_document's
    {"chart", "chartError", "adjusted", "events"} for merged documents.
    foreign (--foreign): a ticker that already has a file is "has-file" (never touched); a missing file whose
    us-gaap extraction skips as a foreign filer (FOREIGN_SKIPS) gets the ifrs-full document instead (or the
    US GAAP foreign-filer document when it has no ifrs-full facts, see _foreign_outcome).
    """
    path = os.path.join(out_dir, key + ".json")
    status, stored = load_document(path, key)
    if status == "corrupt":
        return _outcome("corrupt-previous", f"{key}.json left untouched: {stored}")
    previous = stored if status == "ok" else None
    if foreign and previous is not None:
        return _outcome("has-file")
    if previous is not None and not force and has_sec(previous):
        return _outcome("already-sec")
    cik = cik_map.get(key)
    if cik is None:
        return _outcome("no-cik")
    try:
        facts = with_bank_revenue(with_parent_income(client.company_facts(cik)))
    except FetchError as error:
        return _outcome("fetch-error", str(error))
    if facts is None:
        return _outcome("no-facts", "SEC has no companyfacts for this CIK (404)")
    fetch_splits = (lambda: splits.fetch_chart(key)) if splits is not None else None
    # the stored file (Yahoo periods, revisions, the stored decision) arbitrates the revenue concept
    reference = reference_from_document(previous)
    try:
        sec = extract_periods(facts, reference)
    except Exception as error:  # noqa: BLE001 - one bad payload must not stop the run
        return _outcome("extract-error", f"{type(error).__name__}: {error}")
    old_cik = PREDECESSOR_CIKS.get(key)
    if sec.skip == "short-history" and old_cik and old_cik != cik:
        # the ticker moved to a successor registrant without history: take the predecessor's filings.
        # Request failures are what they are for the mapped CIK: FetchError → fetch-error, and
        # TooManyFailures stops the run (it propagates)
        try:
            older = with_bank_revenue(with_parent_income(client.company_facts(old_cik)))
        except FetchError as error:
            return _outcome("fetch-error", str(error))
        if older is not None:
            try:
                sec = extract_periods(older, reference)
            except Exception as error:  # noqa: BLE001
                return _outcome("extract-error", f"{type(error).__name__}: {error}")
    try:
        document, info = merge_into_document(previous, sec, key, now, fetch_splits)
    except Exception as error:  # noqa: BLE001 - one bad payload must not stop the run
        return _outcome("extract-error", f"{type(error).__name__}: {error}")
    if document is None:
        if foreign and info["reason"] in sec_ifrs.FOREIGN_SKIPS:
            return _foreign_outcome(path, key, facts, now)
        return _outcome("skipped", info["reason"])
    if info["status"] != "ok":
        return _outcome("corrupt-previous", f"{key}.json left untouched: {info['reason']}")
    # Keep the Yahoo run's cadence: index.json / build_financials.needs_refresh read checkedAt as "last
    # Yahoo check", so an existing file keeps its own value (generatedAt records this change).
    if previous is not None and parse_day(previous.get("checkedAt")):
        document["checkedAt"] = previous["checkedAt"]
    counts = info["counts"]
    note = PENDING if info["shareJump"] else None
    split = {"chart": info["chart"], "chartError": info["chartError"], "adjusted": info["splitAdjusted"],
             "events": info["splitEvents"]}
    dropped = info["dropped"]
    if previous is not None and same_content(previous, document):
        return _outcome("unchanged", counts=counts, level=info["level"], note=note, split=split, dropped=dropped)
    size = write_atomic(path, document)
    return _outcome("written", counts=counts, level=info["level"], document=document, size=size,
                    fresh=previous is None, note=note, split=split, dropped=dropped)


def seed_upgrade(key, cik_map, client, out_dir, now, splits=None):
    """
    --upgrade, one Yahoo-only foreign ticker → outcome dict (see _outcome). The stored file is merged with its SEC
    document (sec_ifrs.build_foreign_document: IFRS, else US GAAP) and written; a ticker without SEC periods keeps
    its file untouched. TooManyFailures and SecForbidden propagate (see main).
    """
    path = os.path.join(out_dir, key + ".json")
    status, previous = load_document(path, key)
    if status == "corrupt":
        return _outcome("corrupt-previous", f"{key}.json left untouched: {previous}")
    if status == "missing":
        return _outcome("not-yahoo-only", "no stored file")
    if not sec_ifrs.is_yahoo_only(previous):
        return _outcome("not-yahoo-only", "the file already holds SEC periods")
    cik = cik_map.get(key)
    if cik is None:
        return _outcome("no-cik")
    try:
        facts = client.company_facts(cik)
    except FetchError as error:
        return _outcome("fetch-error", str(error))
    if facts is None:
        return _outcome("no-facts", "SEC has no companyfacts for this CIK (404)")
    sec, reason = sec_ifrs.build_foreign_document(facts, key, now)
    if sec is None:
        return _outcome("no-sec-data", reason)
    fetch_splits = (lambda: splits.fetch_chart(key)) if splits is not None else None
    try:
        document, info = upgrade_document(previous, sec, key, now, fetch_splits)
    except Exception as error:  # noqa: BLE001 - one bad payload must not stop the run
        return _outcome("extract-error", f"{type(error).__name__}: {error}")
    if document is None:
        return _outcome(info["status"], info["detail"])
    size = write_atomic(path, document)
    split = {"chart": info["chart"], "chartError": info["chartError"], "adjusted": info["splitAdjusted"],
             "events": document["split"]["events"]}
    return _outcome(info["status"], info["detail"], counts=info["counts"], level=info["level"], document=document,
                    size=size, note=PENDING if info["shareJump"] else None, split=split)


def parse_args(argv):
    def positive(text):
        try:
            number = int(text)
        except ValueError:
            number = 0
        if number < 1:
            raise argparse.ArgumentTypeError("must be a positive integer")
        return number

    parser = argparse.ArgumentParser(
        prog="seed_financials_sec.py",
        description="Seed docs/report/financials/<KEY>.json with SEC EDGAR companyfacts history (US stocks; "
                    "local manual use only).",
    )
    parser.add_argument("--limit", type=positive, help="process only the first N symbols of the list")
    parser.add_argument("--tickers", help="comma separated tickers (replaces the symbol list), e.g. AAPL,MSFT,BRK.B")
    parser.add_argument("--force", action="store_true", help="re-seed files that already hold SEC periods")
    parser.add_argument("--no-splits", action="store_true",
                        help="never contact Yahoo for split events (tickers whose share counts jump stay "
                             "as reported and are flagged split-check-pending)")
    parser.add_argument("--out", help="output directory (default <repo>/docs/report/financials)")
    parser.add_argument("--report-dir", help="directory of latest.json / themes.json / universe.json "
                                             "(default <repo>/docs/report)")
    parser.add_argument("--data-dir", help="directory of the CSV fallback (default <repo>/data)")
    parser.add_argument("--budget", type=positive, metavar="SECONDS",
                        help="stop before the next ticker once SECONDS have passed (exit 0, PAUSED); "
                             "re-run the same command to continue")
    parser.add_argument("--due", action="store_true",
                        help="quarterly re-check: only the stored US files with SEC periods that are due, oldest "
                             "check first (needs index.json; SEC check dates are kept there)")
    parser.add_argument("--foreign", action="store_true",
                        help="foreign filers (20-F / 40-F): tickers that have no file and that the US backfill judged "
                             "foreign-filer / no-us-gaap / non-usd get an ifrs-full document, or a US GAAP one when "
                             "they have no ifrs-full facts (sec_ifrs.py); "
                             "without --tickers the list comes from fundamentals/us-market-progress.json")
    parser.add_argument("--upgrade", action="store_true",
                        help="with --foreign: the foreign files that hold only Yahoo periods (no SEC source) are "
                             "merged with their SEC document (IFRS, else US GAAP): SEC values first, Yahoo fills the "
                             "gaps and adds newer periods; currency or EPS basis mismatches are handled as "
                             "described in upgrade_document")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --due or --foreign: print the plan from the local files, offline (no network, "
                             "nothing written)")
    parser.add_argument("--state", help="--foreign check state, git-ignored "
                                        "(default <repo>/.cache/sec-ifrs-state.json)")
    parser.add_argument("--prefer-latest-filing", action="store_true",
                        help="opt in to >2% income restatements, retaining omitted fields (report only)")
    parser.add_argument("--restatement-report", metavar="JSON",
                        help="write a dry-run JSON and Markdown report for every stored US file; never apply")
    parser.add_argument("--restatement-cache", help="companyfacts cache for the report (supports offline replay)")
    parser.add_argument("--verified-missing-us-cache", metavar="DIR",
                        help="offline reviewed CBC/PXED seed; add --out for new-file-only staging")
    parser.add_argument("--verified-missing-us-directory", metavar="JSON",
                        help="current Atlas NasdaqTrader listing directory for the reviewed seed")
    parser.add_argument("--plan-new-us-leads", action="store_true",
                        help="inspect at most 12 cached issuers for changed roster or a new 10-K; never write")
    args = parser.parse_args(argv)
    if args.verified_missing_us_cache:
        if not args.verified_missing_us_directory or not args.report_dir:
            parser.error("verified missing US requires an explicit current directory and --report-dir")
        if any((args.limit, args.tickers, args.force, args.no_splits, args.data_dir, args.budget, args.due,
                args.foreign, args.upgrade, args.dry_run, args.state, args.prefer_latest_filing,
                args.restatement_report, args.restatement_cache)) or (args.plan_new_us_leads and args.out):
            parser.error("verified missing US is an isolated offline mode")
    elif args.verified_missing_us_directory or args.plan_new_us_leads:
        parser.error("verified missing US options require --verified-missing-us-cache")
    if args.prefer_latest_filing and not args.restatement_report:
        parser.error("--prefer-latest-filing requires --restatement-report; use apply_sec_restatements.py for reviewed apply")
    if args.restatement_report and (args.out or args.due or args.foreign or args.upgrade or args.tickers or args.limit):
        parser.error("--restatement-report scans every US file; cannot combine with write/selection modes")
    if args.due and args.foreign:
        parser.error("--due and --foreign cannot be combined")
    if args.upgrade and not args.foreign:
        parser.error("--upgrade needs --foreign")
    if args.dry_run and not (args.due or args.foreign):
        parser.error("--dry-run is only meaningful with --due or --foreign")
    return args


def choose_symbols(args, report_dir, data_dir):
    """→ (US keys in order, [(text, result) for --tickers entries that are not usable US tickers])."""
    rejected = []
    if args.tickers is not None:
        raw = [part for part in args.tickers.replace(";", ",").replace(" ", ",").split(",") if part.strip()]
        candidates = []
        for text in raw:
            key = financials_key(text)
            if key is None:
                rejected.append((text.strip(), "bad-ticker"))
            elif market_of(key) != "US":
                rejected.append((key, "not-us"))
            else:
                candidates.append(key)
    else:
        candidates = [key for key in collect_symbols(report_dir, data_dir) if market_of(key) == "US"]
    keys, seen = [], set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            keys.append(key)
    return keys, rejected


# --due: quarterly re-check of the stored US files that carry SEC periods (see the I/O header above)
DUE_SAVE_EVERY = 100                    # index.json is saved after this many checks, and at the end of the run


def due_state(document, checked):
    """needs_refresh state of a stored file: checkedAt = its SEC check date (None: never checked)."""
    sections = read_sections(document)
    return {
        "checkedAt": checked,
        "latestQuarter": sections["quarterly"][-1]["end"] if sections["quarterly"] else None,
        "latestAnnual": sections["annual"][-1]["end"] if sections["annual"] else None,
    }


def due_reason(state, today):
    """
    Why a stored US file is due for a re-check, or None. The rules are build_financials.needs_refresh's with
    the SEC check date in place of the Yahoo one: never checked; last check older than MAX_CHECK_AGE_DAYS
    (45); or latest reported period older than REPORT_DUE_DAYS (100, a new 10-Q / 10-K may be out) and last
    checked more than RECHECK_DAYS (3) ago, so that a finished run leaves nothing due.
    """
    if not needs_refresh(state, today):
        return None
    checked = parse_day(state.get("checkedAt"))
    if checked is None:
        return "never checked"
    if (today - checked).days > MAX_CHECK_AGE_DAYS:
        return f"last check older than {MAX_CHECK_AGE_DAYS} days"
    return f"latest period older than {REPORT_DUE_DAYS} days"


def select_due(out_dir, items, today, only=None):
    """
    The --due candidates → ([(KEY, reason, SEC check date or None)], oldest check first, Counter of the stored
    files left out). Candidates are US files with SEC periods. Taiwan and other non-US files, Yahoo-only files
    and unreadable ones are left out and counted. Foreign reporters (foreignReporter: the IFRS / US GAAP files
    of sec_ifrs.py, "foreign reporter") are left out too: the US extraction above answers "skipped" for them,
    and the Yahoo daily run keeps them. Nothing is fetched or written. only: set of keys or None.
    """
    due, left = [], Counter()
    names = sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []
    for name in names:
        if not name.endswith(".json") or name == "index.json":
            continue
        key = name[:-len(".json")]
        if only is not None and key not in only:
            continue
        if financials_key(key) != key or market_of(key) != "US":
            left["not US"] += 1
            continue
        status, document = load_document(os.path.join(out_dir, name), key)
        if status != "ok":
            left["unreadable"] += 1
            continue
        if not has_sec(document):
            left["no SEC periods"] += 1
            continue
        if document.get("foreignReporter") is True:
            left["foreign reporter"] += 1
            continue
        known = items.get(key) if isinstance(items.get(key), dict) else {}
        checked = known.get(SEC_CHECKED_KEY) if parse_day(known.get(SEC_CHECKED_KEY)) else None
        reason = due_reason(due_state(document, checked), today)
        if reason is None:
            left["not due"] += 1
        else:
            due.append((key, reason, checked))
    due.sort(key=lambda item: (item[2] or "", item[0]))
    return due, left


def plan_due(args, out_dir, report_dir, data_dir, today):
    """
    The --due plan → (keys in check order, rejected --tickers entries, scan). scan = {"index": state of
    index.json, "due": select_due's list, "left": Counter}. --tickers narrows the stored files considered.
    """
    only, rejected = None, []
    if args.tickers is not None:
        keys, rejected = choose_symbols(args, report_dir, data_dir)
        only = set(keys)
    state, index = read_index(out_dir)
    items = (index or {}).get("items") or {}
    due, left = select_due(out_dir, items, today, only)
    return [key for key, _, _ in due], rejected, {"index": state, "due": due, "left": left}


def print_due_scan(scan, out_dir):
    due, left = scan["due"], scan["left"]
    reasons = Counter(reason for _, reason, _ in due)
    detail = "; ".join(f"{reason}: {count}" for reason, count in sorted(reasons.items()))
    print(f"Stored files in {out_dir}: index.json {scan['index']}; due now {len(due)}"
          + (f" ({detail})" if due else ""), flush=True)
    print(f"  not due {left['not due']}; left out: not US {left['not US']}, foreign reporter "
          f"{left['foreign reporter']}, no SEC periods {left['no SEC periods']}, unreadable {left['unreadable']}",
          flush=True)


def format_duration(seconds):
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def main(argv=None, *, client=None, now=None, environ=None, yahoo_factory=None, sleep=None, clock=None):
    """
    CLI entry → exit code. client / now / environ / clock are injectable for tests, and so are the Yahoo
    session factory (yahoo_factory() → object with get_json(url, params); default
    build_valuation_us.Yahoo) and the sleep used by the split checks (connect retries, REQUEST_DELAY).
    clock: monotonic seconds for --budget (default time.monotonic). A --dry-run reads local files only.
    """
    environ = os.environ if environ is None else environ
    args = parse_args(argv)
    if args.verified_missing_us_cache:
        from pathlib import Path

        from seed_verified_missing_us import cached_leads, print_seed_plan

        cache = Path(args.verified_missing_us_cache)
        verified_now = now or datetime.now(timezone.utc)
        try:
            if args.plan_new_us_leads:
                for symbol, reason in cached_leads(cache, args.verified_missing_us_directory, args.report_dir, verified_now):
                    print(f"{symbol}: {reason}; candidate only")
                return EXIT_DONE
            return print_seed_plan(seed_ticker, cache, args.verified_missing_us_directory, args.report_dir,
                                   args.out, verified_now)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"Verified missing US seed refused: {error}")
            return EXIT_REFUSED
    if args.restatement_report:
        from report_sec_restatements import main as report_main
        report_args = ["--report", args.restatement_report]
        if args.prefer_latest_filing:
            report_args.append("--prefer-latest-filing")
        if args.restatement_cache:
            report_args += ["--cache-dir", args.restatement_cache]
        if args.report_dir:
            report_args += ["--report-dir", args.report_dir]
        return report_main(report_args)
    user_agent = None
    if not args.dry_run:
        reason = refusal_reason(environ)
        if reason:
            print(f"Refusing to run: {reason}", flush=True)
            return EXIT_REFUSED
        try:
            user_agent = resolve_user_agent(environ)
        except UserAgentError as error:
            print(f"Refusing to run: {error}", flush=True)
            return EXIT_REFUSED
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    today_iso = (now.astimezone(timezone.utc) if now.tzinfo else now).date().isoformat()
    report_dir = args.report_dir or os.path.join(REPO_ROOT, "docs", "report")
    data_dir = args.data_dir or os.path.join(REPO_ROOT, "data")
    out_dir = args.out or os.path.join(REPO_ROOT, "docs", "report", "financials")
    clock = clock or time.monotonic
    progress, state, state_path = None, None, None
    if args.foreign:
        try:
            progress = sec_ifrs.load_progress(os.path.join(report_dir, "fundamentals", "us-market-progress.json"))
        except ValueError as error:
            print(f"Refusing to run: {error}", flush=True)
            return EXIT_REFUSED
        state_path = args.state or sec_ifrs.default_state_path()
        state = sec_ifrs.load_state(state_path)

    scan = None
    if args.due:
        keys, rejected, scan = plan_due(args, out_dir, report_dir, data_dir, parse_day(today_iso))
        print_due_scan(scan, out_dir)
        if args.dry_run:
            for text, result in rejected:
                print(f"[-] {text} {result}", flush=True)
            if args.limit:
                keys = keys[:args.limit]
            print("Dry run: nothing fetched or written. Due files, oldest check first:", flush=True)
            print(textwrap.fill(" ".join(keys), width=100) if keys else "  (none)", flush=True)
            return EXIT_DONE
        if scan["index"] != "ok":
            print(f"Refusing to run: {os.path.join(out_dir, 'index.json')} is {scan['index']}; the SEC check "
                  "dates are kept there (run the Yahoo refresh once, or restore the file)", flush=True)
            return EXIT_REFUSED
    elif args.foreign and args.upgrade:
        plan_keys, rejected = None, []
        if args.tickers is not None:
            plan_keys, rejected = choose_symbols(args, report_dir, data_dir)
        plan = sec_ifrs.plan_upgrade(read_json(os.path.join(report_dir, "universe.json")), progress, out_dir, state,
                                     keys=plan_keys)
        keys = [key for key, _ in plan["todo"]]
        by_status = ", ".join(f"{name} {count}" for name, count in sorted(plan["byStatus"].items())) or "none"
        print(f"--foreign --upgrade: {len(plan['candidates'])} candidate ticker(s) ({by_status}); "
              f"{len(plan['noFile'])} without a file (run --foreign first); {len(plan['upgraded'])} already hold SEC "
              f"periods; {len(plan['checked'])} answered earlier with no SEC data (state {state_path}); "
              f"{len(plan['unreadable'])} unreadable; {len(keys)} Yahoo-only to merge with SEC", flush=True)
        if plan["unreadable"]:
            print(f"  unreadable: {', '.join(plan['unreadable'])}", flush=True)
        if args.dry_run:
            print(f"Dry run: {len(keys)} ticker(s) would be merged with their SEC document (about {len(keys)} "
                  f"requests, one per ticker); no network, nothing written. Tickers:", flush=True)
            print(textwrap.fill(" ".join(keys), width=100) if keys else "  (none)", flush=True)
            return EXIT_DONE
    elif args.foreign:
        plan_keys, rejected = None, []
        if args.tickers is not None:
            plan_keys, rejected = choose_symbols(args, report_dir, data_dir)
        plan = sec_ifrs.plan_foreign(read_json(os.path.join(report_dir, "universe.json")), progress, out_dir,
                                     state, keys=plan_keys)
        keys = [key for key, _ in plan["todo"]]
        by_status = ", ".join(f"{name} {count}" for name, count in sorted(plan["byStatus"].items())) or "none"
        retry = (f" ({len(plan['retry'])} of them asked again, rules {sec_ifrs.FOREIGN_RULES})"
                 if plan["retry"] else "")
        print(f"--foreign: {len(plan['candidates'])} candidate ticker(s) ({by_status}); "
              f"{len(plan['hasFile'])} already have a file; {len(plan['checked'])} checked before "
              f"(state {state_path}); {len(keys)} to check{retry}", flush=True)
        if args.dry_run:
            print(f"Dry run: {len(keys)} ticker(s) would be checked against SEC (about {len(keys)} requests, "
                  f"one per ticker); no network, nothing written.", flush=True)
            return EXIT_DONE
    else:
        keys, rejected = choose_symbols(args, report_dir, data_dir)
    due_total = len(keys)
    if args.limit:
        keys = keys[:args.limit]
    total = len(keys)
    client = client or SecClient(user_agent)
    # --due / --foreign: the first HTTP 403 stops the run at once (SecForbidden)
    client.stop_on_forbidden = bool(args.due or args.foreign)
    splits = None if args.no_splits else SplitChecker(yahoo_factory, sleep)

    counts = {name: 0 for name in RESULTS}
    reasons = Counter()
    for text, result in rejected:
        counts[result] += 1
        print(f"[-] {text} {result}", flush=True)
    if not keys:
        print("Nothing is due for a re-check." if args.due else
              ("Nothing to upgrade." if args.upgrade else "No US symbols to process."), flush=True)
        return EXIT_DONE
    if args.due:
        print(f"{total} due file(s) -> {out_dir}; oldest check first; index.json and written files are saved "
              f"as the run goes", flush=True)
    else:
        estimate = total * 2 * ESTIMATE_SECONDS_PER_REQUEST
        print(f"{total} tickers -> {out_dir}", flush=True)
        print(f"Reminder: estimated duration about {format_duration(estimate)} "
              f"({total} tickers x 2 requests x ~{ESTIMATE_SECONDS_PER_REQUEST} s); local manual use only; "
              f"stop with Ctrl+C, files already written are kept.", flush=True)

    written, bytes_written, exit_code, processed = {}, 0, EXIT_DONE, 0
    checks, paused, started = {}, None, clock()
    fetched, with_events, adjusted, pending, nulled = [], [], [], [], Counter()
    dirty = False
    try:
        try:
            # --foreign: the CIKs of the progress file's SEC ticker map (no extra request, works offline)
            cik_map = sec_ifrs.progress_cik_map(progress) if args.foreign else client.ticker_map()
        except FetchError as error:
            raise TooManyFailures(f"company_tickers.json unavailable: {error}") from error
        print(f"SEC ticker map: {len(cik_map)} US tickers", flush=True)
        for number, key in enumerate(keys, 1):
            if args.budget is not None and clock() - started >= args.budget:
                paused = f"time budget of {args.budget} s used up"
                break
            if args.upgrade:
                outcome = seed_upgrade(key, cik_map, client, out_dir, now, splits)
            else:
                outcome = seed_ticker(key, cik_map, client, out_dir, args.force or args.due, now, splits,
                                      foreign=args.foreign)
            processed += 1
            result = outcome["result"]
            counts[result] += 1
            recorded = UPGRADE_FINAL if args.upgrade else FOREIGN_FINAL
            if state is not None and result in recorded:
                if args.upgrade:
                    sec_ifrs.record_upgrade(state, key, result, outcome["detail"], today_iso)
                else:
                    sec_ifrs.record_checked(state, key, result, outcome["detail"], today_iso)
                dirty = True
                if processed % 20 == 0:
                    sec_ifrs.save_state(state_path, state)
                    dirty = False
            line = f"[{number}/{total}] {key} {result}"
            if result in ("written", "unchanged") + UPGRADE_RESULTS:
                line += (f" annual={outcome['counts'].get('annual')} quarters={outcome['counts'].get('quarterly')}"
                         f" level={outcome['level']}")
                if result == "written":
                    line += " (new file)" if outcome["new"] else " (merged into existing file)"
                if result in UPGRADE_RESULTS:
                    line += f" ({outcome['detail']})"
                implausible = sum(count for name, count in outcome["dropped"].items() if name != "unitRefiled")
                if implausible:
                    nulled[key] = implausible
                    line += f" [{implausible} implausible value(s) left null]"
                split = outcome["split"] or {}
                if split.get("chart") == "fetched":
                    fetched.append(key)
                    if split.get("events"):
                        with_events.append(key)
                if split.get("adjusted"):
                    adjusted.append(key)
                    line += f" [split-adjusted, {split.get('events')} event(s)]"
                if outcome["note"]:
                    pending.append(key)
                    line += f" [{outcome['note']}]"
                    if split.get("chartError"):
                        line += f" (split events unavailable: {split['chartError']})"
            elif result == "skipped":
                reasons[outcome["detail"]] += 1
                line += f" ({outcome['detail']})"
            elif outcome["detail"]:
                line += f" ({outcome['detail']})"
            print(line, flush=True)
            if outcome["document"] is not None:
                written[key] = outcome["document"]
                bytes_written += outcome["bytes"]
            if args.due:
                # every answer counts as a check (a 404, an unchanged file, a skipped one, a failed fetch):
                # only a 403 stop and a failure of the whole run leave a file unrecorded
                checks[key] = today_iso
                if len(checks) % DUE_SAVE_EVERY == 0:
                    update_index(out_dir, written, today_iso, checks)
    except SecForbidden as error:
        exit_code = EXIT_STOPPED
        print(f"STOPPED: {error}. Stopped at once: no further SEC request in this run, and the file in progress "
              "was not recorded as checked. Files already written and checked are kept; re-run later.", flush=True)
    except TooManyFailures as error:
        exit_code = EXIT_STOPPED
        print(f"STOPPED: {error}. Files already written are kept; re-run later (finished tickers are skipped).",
              flush=True)
    except KeyboardInterrupt:
        exit_code = EXIT_STOPPED
        print("STOPPED: interrupted. Files already written are kept.", flush=True)
    finally:
        index_state, index_count, index_bytes = update_index(out_dir, written, today_iso, checks)
        bytes_written += index_bytes
        if state is not None and dirty:
            sec_ifrs.save_state(state_path, state)

    counts["not-processed"] += total - processed
    if paused:
        print(f"PAUSED: {paused}; {total - processed} not processed yet, re-run the same command to continue.",
              flush=True)
    print("Summary", flush=True)
    print(f"  processed: {processed} of {total} ticker(s)", flush=True)
    if args.due:
        print(f"  due at start: {due_total}", flush=True)
    for name in RESULTS:
        if counts[name]:
            print(f"  {name}: {counts[name]}", flush=True)
    for reason_text, count in sorted(reasons.items()):
        print(f"  skip reason {reason_text}: {count}", flush=True)
    print(f"  index.json: {index_state}" + (f" ({index_count} entries)" if index_count else ""), flush=True)
    if args.due:
        print(f"  remaining due: {due_total - processed}", flush=True)
    print(f"  requests: {getattr(client, 'requests', '?')}, received "
          f"{getattr(client, 'bytes_received', 0)} bytes, written {bytes_written} bytes", flush=True)
    if splits is None:
        print("  split checks: disabled (--no-splits)", flush=True)
    else:
        print(f"  split checks: Yahoo {splits.state()}, {splits.requests} chart request(s)", flush=True)
    print(f"  split events fetched: {len(fetched)} ticker(s), {len(with_events)} with split events"
          + (f" ({', '.join(with_events)})" if with_events else ""), flush=True)
    print(f"  split-adjusted: {len(adjusted)} ticker(s)" + (f" ({', '.join(adjusted)})" if adjusted else ""),
          flush=True)
    print(f"  {PENDING}: {len(pending)} ticker(s)" + (f" ({', '.join(pending)})" if pending else ""), flush=True)
    print(f"  implausible values left null: {sum(nulled.values())} in {len(nulled)} ticker(s)", flush=True)
    return exit_code


__all__ += [
    "DEFAULT_USER_AGENT", "FetchError", "MIN_INTERVAL", "SecClient", "SecForbidden", "SplitChecker",
    "SplitUnavailable", "TooManyFailures", "UserAgentError",
    "due_reason", "main", "parse_ticker_map", "read_index", "resolve_user_agent", "seed_ticker", "select_due",
    "update_index",
]

def _install_legacy_bindings():
    """Expose the original single-module namespace and keep its patch points working."""
    bindings = {}
    for component in (_sec_parse, _sec_merge, _sec_client):
        for name, value in vars(component).items():
            if not name.startswith("__"):
                globals().setdefault(name, value)
                bindings.setdefault(name, []).append(component)

    class LegacySeedModule(type(sys)):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            for component in bindings.get(name, ()):
                setattr(component, name, value)

        def __delattr__(self, name):
            super().__delattr__(name)
            for component in bindings.get(name, ()):
                delattr(component, name)

    module = sys.modules.get(__name__)
    if module is not None and vars(module) is globals():
        module.__class__ = LegacySeedModule


_install_legacy_bindings()


if __name__ == "__main__":
    sys.exit(main())
