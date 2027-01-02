"""Bounded, resumable SEC refresh of the stored foreign files (20-F / 40-F / 6-K issuers) and their gap ledger.

Runs in financials.yml after the domestic SEC steps. Every run classifies all listed foreign files
(foreign_statements.find_gaps) and asks SEC companyfacts, one request per company, about those with a gap that is due.
A file whose reporting currency changed is only marked "currency-ready" when SEC's newest annual report and Yahoo
agree: the rebuild replaces stored values, so it is written only with REBUILD_CURRENCY.

With SEC's nightly archive on disk every file is then searched for annual years SEC has and the file lacks
(foreign_older_years.py), gap or not, again after SETTLED_DAYS; never with a request. The same pass first corrects
stored values that the filings prove wrong (foreign_corrections.py), and last keeps the years under another accounting
standard or currency in their own block (foreign_breaks.py).

Ledger: financials/index.json "foreignCoverage" (build_financials.FOREIGN_COVERAGE_KEY, kept by its index rebuild):
  {"version": 1, "checkedOn", "status", "states": {state: files}, "run": {...}, "files": {KEY: entry},
   "olderRules": OLDER_RULES behind the "olderAt" days}
  entry = {"freq": "quarterly" | "semiannual" | "annual" | null, "state", "gaps"?: {code: count}, "reason"?,
           "secAt"?: last SEC answer, "failedAt"?: last unanswered request, "olderAt"?: last search for older years}
  state: "ok" no gap; "pending" not asked yet, or the period may still be reported (weekly);
         "none" the sources were asked and have nothing (every SETTLED_DAYS); "person" the evidence conflicts,
         no automatic fill (same slow recheck). An annual report newer than the file makes any of them due again.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time

import build_financials as fin
import foreign_half_years as half_years
from build_valuation_us import read_json, write_atomic
import foreign_breaks as breaks
import foreign_filed_eps
import foreign_corrections as corrections
import foreign_filing_basis as filing_basis
import foreign_history_fill as history_fill
import foreign_period_review as period_review
import foreign_presentation_periods as presentation_periods
import foreign_older_years as older_years
import foreign_statements as foreign
from refresh_financials_us_rotation import MARKET_SEC_GAP, cohort, market_caps
from sec_client import FetchError, SecClient, SecForbidden, TooManyFailures, facts_archive, resolve_user_agent
from sec_merge import read_index

STATE = fin.FOREIGN_COVERAGE_KEY
BUDGET_SECONDS = 150
MAX_FACTS = 180                      # about 0.85 s per company
ARCHIVE_LIMITS = {"max_facts": 1000, "budget": 360}     # SEC's nightly archive on disk: no request per company
PENDING_DAYS = 7
SETTLED_DAYS = 45
OLDER_RULES = 6                  # raised when the archive pass can find or correct more: every file is searched again
EVIDENCE_DAYS = 3                    # SEC frames show a newer annual report
NEW_REPORT_DAYS = 45
FRAMES_DAYS = 14                     # the foreign part of us-sec.json is refreshed weekly
MAX_UNREACHED = 3
REBUILD_CURRENCY = False             # replacing a stored series needs the owner's approval
SAVE_EVERY = 50
FREQUENCIES = ("quarterly", "semiannual", "annual")
# Reasons that no source will settle by itself; every other reason only explains why SEC added nothing
CONFLICTS = ("issuer-differs", "anchor-conflict", "fiscal-year-changed", "currency-unconfirmed",
             "currency-ready", "currency-short-history", "quarters-exceed-year", "quarter-annual-mismatch", "annual-off-cycle")


class SecondSourceUnavailable(Exception):
    """Yahoo could not confirm a currency change now: not an answer about the company."""


PAYLOAD_ERRORS = (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError)


def newest_reports(report, today):
    """{key: newest annual period end in SEC frames} from fundamentals/us-sec.json; {} when it is old."""
    doc = read_json(report / "fundamentals/us-sec.json")
    stamp = fin.parse_day((doc.get("foreignAt") or doc.get("asOf"))) if isinstance(doc, dict) else None
    if not stamp or not 0 <= (today - stamp).days <= FRAMES_DAYS:
        return {}
    fields = doc.get("fields") or []
    if "symbol" not in fields or "yEnd" not in fields:
        return {}
    name, end = fields.index("symbol"), fields.index("yEnd")
    return {fin.financials_key(row[name]): row[end] for row in doc.get("rows") or []
            if isinstance(row, list) and len(row) == len(fields) and fin.parse_day(row[end])}


def assess(document, entry, today):
    """The ledger entry of a file as it is stored now; keeps the dates and the last SEC reason."""
    sections = fin.read_sections(document)
    reported = foreign.frequency(sections, today)
    if reported in (None, "annual") and entry.get("freq") in FREQUENCIES:
        reported = entry["freq"]            # what the 6-K facts showed; the file itself has no interim period
    gaps, fresh = foreign.find_gaps(sections, reported, today)
    conflict = foreign.data_conflict(document, sections)
    asked, reason = fin.parse_day(entry.get("secAt")), entry.get("reason")
    result = {"freq": reported}
    if conflict:
        result.update(state="person", reason=conflict)
    elif not gaps:
        result["state"] = "ok"
    elif asked is None:
        result["state"] = "pending"
    elif reason in CONFLICTS:
        result.update(state="person", reason=reason)
    else:
        result.update(state="pending" if fresh else "none", **({"reason": reason} if reason else {}))
    if gaps:
        result["gaps"] = gaps
    for name in ("secAt", "failedAt", "olderAt"):
        if fin.parse_day(entry.get(name)):
            result[name] = entry[name]
    if isinstance(entry.get("historyHolds"), dict):
        result["historyHolds"] = entry["historyHolds"]
    return result


def due(entry, document, newer, switched, today):
    """Queue rank of a file (lower first), or None. newer: SEC's newest annual end; switched: Yahoo's currency differs."""
    def waited(name):
        day = fin.parse_day(entry.get(name))
        return (today - day).days if day else None

    if waited("failedAt") == 0:
        return None
    asked = waited("secAt")
    stored = (document["annual"].get("end") or [None])[-1]
    evidence = switched or (newer and (not stored or fin.days_between(stored, newer) > NEW_REPORT_DAYS))
    if evidence and (asked is None or asked >= (PENDING_DAYS if entry.get("reason") else EVIDENCE_DAYS)):
        return 0
    if not entry.get("gaps"):
        return None
    if asked is None:
        return 1
    return 2 if asked >= (PENDING_DAYS if entry["state"] == "pending" else SETTLED_DAYS) else None


def apply_basis(document, facts, cik, today):
    if not facts or not (basis := foreign.basis_of(document)):
        return None
    checked = deepcopy(document)
    changes = filing_basis.apply(checked, facts, basis, cik, today.isoformat())
    return (checked, changes) if changes else None


ARCHIVED_RULES = 2  # also check the two-statement, repeatedly filed annual unit proof


def audit_off_roster(index, listed, out, tickers, archive, now, clock, stop, checkpoint):
    """Correct proved attribution/annual scaling on existing off-roster documents. No request, new listing, field fill or EPS change."""
    today = now.date()
    last = fin.parse_day(checkpoint.get("doneOn"))
    if last and (today - last).days < SETTLED_DAYS:
        return None
    after = checkpoint.get("after") or ""
    updated = cells = examined = 0
    for key in sorted(set(index["items"]) - set(listed)):
        item = index["items"][key]
        if (key <= after or key not in tickers or fin.financials_key(key) != key
                or not isinstance(item, dict) or item.get("market") != "US"):
            continue
        if clock() >= stop:
            break
        status, document = fin.load_document(out / f"{key}.json", key)
        if status == "ok" and fin.foreign_filer(document) and (basis := foreign.basis_of(document)):
            try:
                facts = archive.company_facts(tickers[key])  # local bulk archive; no client/API fallback
                changes = filing_basis.apply(document, facts, basis, tickers[key], today.isoformat(),
                                             archived_attribution=True)
            except OSError:
                break  # resume this file next time, never use a live request for an unavailable archive
            except PAYLOAD_ERRORS:
                changes = []  # malformed or ambiguous data are not evidence to overwrite a stored number
            examined += 1
            if changes:
                document["generatedAt"] = now.isoformat().replace("+00:00", "Z")
                write_atomic(str(out / f"{key}.json"), document)
                updated += 1
                cells += len(changes)
                # Deliberately leave index.items[key], lastListed and the daily refresh roster unchanged.
        checkpoint["after"] = key
    else:
        checkpoint.clear()
        checkpoint["doneOn"] = today.isoformat()
    return {"examined": examined, "issuers": updated, "cells": cells}


def described(done):
    return ", ".join(f"{'+' if new else ''}{kind} {end} {'/'.join(names)}" for kind, end, names, new in done)


def check(key, document, cik, facts, target, fetch, now):
    """One company's facts → (document or None, log text or None, reason). fetch: Yahoo's timeseries, on demand."""
    if facts is None:
        return None, None, "no-facts"
    if target and presentation_periods.receipt(cik, document.get("currency"), target):
        rebuilt, reason = presentation_periods.rebuild(document, cik, facts, target, now)
        return rebuilt, rebuilt and f"filed presentation currency {document['currency']} -> {target}", reason
    if target:
        rebuilt, reason = foreign.rebuild_currency(document, key, cik, facts, None, target, now)
        if reason is None:
            try:
                payload = fetch(key)
            except Exception as error:  # noqa: BLE001 - any transport failure; the stored series stays
                raise SecondSourceUnavailable(str(error)) from error
            rebuilt, reason = foreign.rebuild_currency(document, key, cik, facts, payload, target, now)
        return rebuilt, rebuilt and f"rebuilt {document['currency']} -> {target}", reason
    updated, done, reason = foreign.refresh(document, key, cik, facts, now)
    if not reason and (result := apply_basis(updated or document, facts, cik, now.date())):
        updated, changes = result
        updated["generatedAt"] = now.isoformat().replace("+00:00", "Z")
        done += [(r["period"], r["end"], [r["field"]], False) for r in changes]
    return updated, described(done), reason


def run(report, out, now, client, fetch, clock=time.monotonic, max_facts=MAX_FACTS, budget=BUDGET_SECONDS,
        rebuild=REBUILD_CURRENCY):
    """client: SecClient or None (ledger only); fetch(key): Yahoo's timeseries payload; rebuild: see REBUILD_CURRENCY."""
    today, stop = now.date(), clock() + budget
    keys = cohort(report, today)
    status, index = read_index(out)
    if not keys or status != "ok":
        return {"status": "no-index" if keys else "no-list"}
    previous = index.get(STATE)
    known = previous.get("files") if isinstance(previous, dict) and isinstance(previous.get("files"), dict) else {}
    if known and previous.get("olderRules") != OLDER_RULES:
        known = {key: {name: value for name, value in entry.items() if name != "olderAt"}
                 for key, entry in known.items() if isinstance(entry, dict)}
    archived_checkpoint = dict(previous.get("archivedAttribution") or {}) if (
        isinstance(previous, dict) and previous.get("olderRules") == OLDER_RULES
        and previous.get("archivedRules") == ARCHIVED_RULES
        and isinstance(previous.get("archivedAttribution"), dict)) else {}
    observations = index.get("currencyObservations") if isinstance(index.get("currencyObservations"), dict) else {}
    caps, newest = market_caps(report), newest_reports(report, today)
    documents, files, queue = {}, {}, []

    def target_of(key):
        seen = observations.get(key)
        currency = seen.get("to") if isinstance(seen, dict) else None
        if key == "DEO" and documents[key]["currency"] == "GBP":
            # The issuer filed a presentation-currency change notice. Do not wait
            # for a vendor discrepancy to rediscover it. check() verifies CIK + filing.
            return "USD"
        return currency if currency != documents[key]["currency"] else None

    for key in keys:
        state, document = fin.load_document(out / f"{key}.json", key)
        if state != "ok" or not fin.foreign_filer(document) or not document.get("currency"):
            continue
        documents[key] = document
        entry = files[key] = assess(document, known.get(key) if isinstance(known.get(key), dict) else {}, today)
        rank = due(entry, document, newest.get(key), bool(target_of(key)), today)
        if rank is not None:
            queue.append((rank, entry.get("secAt") or "", -caps.get(key, 0), key))
    stats = {"listed": len(files), "due": len(queue), "requested": 0, "updated": 0, "rebuilt": 0, "cells": 0,
             "periods": 0, "corrected": 0}

    # Keep this feature's adds separate from older correction passes which can remove cells.
    history_touched = set()
    history_stats = stats["historyFill"] = {"issuers": 0, "periods": 0, "cells": 0, "byField": {}}

    # Check the nightly ZIP directory locally: a new interim filing should not
    # wait for the historical 45-day sweep. The CIK map is local; don't invoke
    # client.ticker_map/company_facts (both may fall back to network).
    half_crcs = dict((previous or {}).get("halfYearCrc") or {})

    def save(text):
        index[STATE] = {"version": 1, "checkedOn": today.isoformat(), "status": text, "olderRules": OLDER_RULES,
                        "states": dict(sorted(Counter(entry["state"] for entry in files.values()).items())),
                        "run": stats, "files": dict(sorted(files.items()))}
        if half_crcs:
            index[STATE]["halfYearCrc"] = half_crcs
        if archived_checkpoint:
            index[STATE]["archivedAttribution"] = archived_checkpoint
            index[STATE]["archivedRules"] = ARCHIVED_RULES
        write_atomic(str(out / "index.json"), index)

    def store(key, updated, log, rebuilt=False, source="SEC"):
        document = documents[key]
        if any(r.get("kind") in (period_review.Q4_KIND, period_review.CURRENCY_KIND) or
               r.get("why") == "filed-interim-not-fiscal-year" for r in
               (updated.get("quality") or {}).get("revisions", ())):
            period_review.protect(updated, document)
            if updated == document:
                return
        foreign_filed_eps.protect(updated, document)
        half_years.preserve(updated, document)
        write_atomic(str(out / f"{key}.json"), updated)
        print(f"{key}: {source} {log}")
        stats["updated"] += 1
        if rebuilt:
            stats["rebuilt"] += 1
            observations.pop(key, None)
        else:
            before, after = fin.read_sections(document), fin.read_sections(updated)
            for kind in fin.PERIOD_TYPES:
                stats["periods"] += len(after[kind]) - len(before[kind])
                ends = {item["end"]: item["values"] for item in after[kind]}
                stats["cells"] += sum(len(ends[item["end"]]) - len(item["values"])
                                      for item in before[kind] if item["end"] in ends)
        documents[key] = updated
        item = index["items"].get(key) or {}
        item.update(fin.index_item(updated, item.get("checkedAt"), item.get("lastListed") or today.isoformat()))
        index["items"][key] = item

    # Taiwan mirrors are local assets. The SEC archive pass below uses only the
    # existing archive/ticker map/time budget. Neither path adds network requests.
    def fill_history(key, lane, facts=None, cik=None, tw=None):
        updated, done, holds = history_fill.extend(
            documents[key], tw, facts, cik, now, adr=lane == "adr", q4=lane == "q4")
        if updated:
            store(key, updated, described(done), source="TW mirror" if lane == "adr" else "SEC")
            history_touched.add(key)
            history_stats["issuers"] = len(history_touched)
            for _, _, names, new in done:
                history_stats["periods"] += int(new)
                history_stats["cells"] += len(names)
                for name in names:
                    counts = history_stats["byField"]
                    counts[name] = counts.get(name, 0) + 1
        record = dict(files[key].get("historyHolds") or {})
        if holds:
            record[lane] = {"counts": dict(sorted(holds.items())), "periods": dict(sorted(holds.periods.items()))}
        else:
            record.pop(lane, None)
        if record:
            files[key]["historyHolds"] = record
        else:
            files[key].pop("historyHolds", None)
        return updated

    for key in sorted(documents.keys() & history_fill.TWINS.keys()):
        symbol = history_fill.TWINS[key][0]
        status, tw = fin.load_document(out / f"{symbol}.json", symbol)
        fill_history(key, "adr", tw=tw if status == "ok" else None)
        files[key] = assess(documents[key], files[key], today)

    text, unreached, tickers = "checked" if client else "no-contact", 0, {}
    archive = getattr(client, "archive", None)

    if archive and callable(getattr(archive, "checksum", None)):
        local = read_json(report / "fundamentals/us-market-progress.json") or {}
        # Bound time including archive reads. Keep most of the existing job
        # budget for normal rotations; skipped/failed CIKs resume next night.
        half_stop = min(stop, clock() + budget / 8)
        for key in sorted(documents):
            if clock() >= half_stop:
                break
            cik = (local.get("tickerMap") or {}).get(key)
            if not cik:
                continue
            checksum = archive.checksum(cik)
            if checksum is None:
                continue
            basis = foreign.basis_of(documents[key])
            signature = [str(cik), checksum, documents[key].get("currency"), basis and basis.code, half_years.local_inputs(documents[key])]
            if half_crcs.get(key) == signature:
                continue
            try:
                packet = archive.company_facts(cik)
                if not packet:
                    continue
                half, _ = half_years.apply(documents[key], cik, packet, now)
                if half:
                    store(key, half, "filed half-years; outside quarterly and TTM")
            except (OSError, *PAYLOAD_ERRORS):
                continue
            signature[-1] = half_years.local_inputs(documents[key])
            half_crcs[key] = signature

    def unsearched(key):
        looked = fin.parse_day(files[key].get("olderAt"))
        changed = fin.parse_day(str(documents[key].get("generatedAt") or "")[:10])
        return not looked or (today - looked).days >= SETTLED_DAYS or bool(changed and changed > looked)

    try:
        tickers = client.ticker_map() if client and (queue or archive and any(map(unsearched, files))) else {}
        for _, _, _, key in sorted(queue) if tickers else ():
            if clock() >= stop or stats["requested"] >= max_facts:
                break
            document, target, cik = documents[key], target_of(key), tickers.get(key)
            updated, reason = None, "no-cik"
            if cik:
                try:
                    facts = client.company_facts(cik)
                except FetchError as error:
                    files[key]["failedAt"] = today.isoformat()
                    unreached += 1
                    if error.status in (403, 429) or unreached > MAX_UNREACHED:
                        raise
                    continue
                stats["requested"] += 1
                try:
                    updated, log, reason = check(key, document, cik, facts, target, fetch, now)
                    basis = foreign.basis_of(document)
                    if facts and basis and files[key]["freq"] in (None, "annual"):
                        files[key]["freq"] = foreign.filed_frequency(
                            facts, basis, document["currency"], today) or files[key]["freq"]
                except SecondSourceUnavailable:
                    files[key]["failedAt"] = today.isoformat()
                    print(f"{key}: the currency change waits for Yahoo")
                    continue
                except PAYLOAD_ERRORS as error:
                    updated, reason = None, "invalid-facts"
                    print(f"::warning::{key}: unusable SEC facts ({type(error).__name__}); file kept")
            if updated and target and not rebuild and not presentation_periods.receipt(cik, document.get("currency"), target):
                updated, reason = None, "currency-ready"
                print(f"::notice::{key}: {log} confirmed by SEC and Yahoo; the stored series waits for approval")
            if updated:
                store(key, updated, log, bool(target))
            entry = {**({"historyHolds": files[key]["historyHolds"]} if "historyHolds" in files[key] else {}),
                     "freq": files[key]["freq"], "secAt": today.isoformat(), "reason": reason,
                     "olderAt": files[key].get("olderAt")}
            files[key] = assess(documents[key], entry, today)
            if stats["requested"] and stats["requested"] % SAVE_EVERY == 0:
                save("running")
    except (FetchError, SecForbidden, TooManyFailures) as error:
        text = "source-hold"
        print(f"::warning::Foreign SEC refresh held ({type(error).__name__}); files already written kept")
    # Produced by the existing bounded SEC cover step. No new requests.
    cover_state = read_json(Path(__file__).resolve().parents[2] / ".cache/us-cap-covers.json") or {}
    reviewed = set()

    def review_eps(key, facts, cik):
        seen = ((cover_state.get("issuers") or {}).get(str(int(cik))) or {}).get("foreignEps") or {}
        covers = {a: recs[key] for a, recs in seen.items() if key in recs}
        corrected, holds = foreign_filed_eps.review(documents[key], facts, cik, covers, today.isoformat())
        if corrected:
            old_revisions = len((documents[key].get("quality") or {}).get("revisions") or ())
            stats["corrected"] += max(0, len((corrected.get("quality") or {}).get("revisions") or ()) - old_revisions)
            corrected["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            store(key, corrected, "per-listed-instrument EPS matched to its source/standard")
        files[key].setdefault("historyHolds", {})["eps"] = {"counts": dict(sorted(holds.items()))}

    for key in sorted(files) if archive and tickers else ():
        if key not in tickers or not unsearched(key):
            continue
        if clock() >= stop:
            break
        facts = None
        try:
            facts = archive.company_facts(tickers[key])
            updated, wrong = corrections.correct(documents[key], key, tickers[key], facts, now)
            if updated:
                stats["corrected"] += len(wrong)
                store(key, updated, "corrected " + ", ".join(
                    f"{end} {name} {old} -> {new} ({why})" for _, end, name, old, new, why in wrong))
            updated, years = older_years.extend(documents[key], key, tickers[key], facts, now)
            if updated:
                store(key, updated, described(years))
            updated = presentation_periods.preserve_archived_currency(
                documents[key], breaks.extend(documents[key], tickers[key], facts, now))
        except PAYLOAD_ERRORS as error:
            print(f"::warning::{key}: archive not read ({type(error).__name__}); file kept")
            updated = None
        if updated:
            store(key, updated, "earlier years: " + ", ".join(
                f"{block['annual']['end'][0]}..{block['annual']['end'][-1]} {block['standard']} {block['currency']}"
                for block in updated[breaks.KEY]))
        try:
            basis_changes = apply_basis(documents[key], facts, tickers[key], today)
        except PAYLOAD_ERRORS as error:
            print(f"::warning::{key}: basis evidence unusable ({type(error).__name__}); file remains due")
            continue
        if basis_changes:
            checked, changes = basis_changes
            checked["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            stats["corrected"] += len(changes)
            store(key, checked, f"filing basis: {len(changes)} monetary cells")
        try:
            checked, _ = period_review.review_annual(documents[key], tickers[key], facts, now)
            if checked:
                store(key, checked, "reviewed fiscal durations")
            half = (None if documents[key].get("halfYear") else
                    presentation_periods.update_halves(documents[key], tickers[key], facts, now))
            if half:
                store(key, half, "filed half-years; never single quarters")
            fill_history(key, "q4", facts, tickers[key])
        except PAYLOAD_ERRORS as error:
            print(f"{key}: foreign history evidence unusable ({type(error).__name__}); file remains due")
            continue
        review_eps(key, facts, tickers[key])
        reviewed.add(key)
        files[key] = assess(documents[key], {**files[key], "olderAt": today.isoformat()}, today)
    # A checked-in primary receipt and the saved SEC ticker map require neither HTTP nor a bulk ZIP.
    directory = (read_json(report / "fundamentals/us-market-progress.json") or {}).get("tickerMap") or {}
    for key in sorted(documents.keys() & foreign_filed_eps.evidence.COLUMNS.keys() - reviewed):
        if key in directory and clock() < stop:
            review_eps(key, None, directory[key])
    # Only spare time and a ticker map ALREADY obtained by the regular lane; never spend a new request here.
    if archive and tickers and text == "checked" and clock() < stop:
        off = audit_off_roster(index, keys, out, tickers, archive, now, clock, stop, archived_checkpoint)
        if off and off["examined"]:
            stats["archivedAttribution"] = off
            stats["updated"] += off["issuers"]
            stats["corrected"] += off["cells"]
    save(text)
    return {"status": text, **stats, "states": index[STATE]["states"]}


def yahoo_timeseries(now):
    """fetch(key) with build_financials' own request; the session opens on the first use."""
    session = []

    def fetch(key):
        if not session:
            session.append(None)            # one connection attempt per run
            session[0] = fin.connect_yahoo(sleep=lambda period: time.sleep(min(period, 5)))
        if session[0] is None:
            raise RuntimeError("no Yahoo session")
        time.sleep(fin.REQUEST_DELAY)
        start = now - timedelta(days=fin.HISTORY_YEARS * 366)
        return session[0].get_json(fin.TIMESERIES_URL.format(symbol=key), {
            "symbol": key, "type": fin.REQUEST_TYPES, "period1": int(start.timestamp()),
            "period2": int(now.timestamp())})
    return fetch


if __name__ == "__main__":
    report_dir = Path(os.environ.get("ATLAS_REPORT_DIR", "../docs/report"))
    out_dir = Path(os.environ.get("ATLAS_FINANCIALS_DIR", report_dir / "financials"))
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    # An HTTP refusal stops the run rather than retrying the same service.
    sec = SecClient(resolve_user_agent({"SEC_USER_AGENT": agent}), backoff=(), stop_on_forbidden=True,
                    sleeper=lambda period: time.sleep(max(period, MARKET_SEC_GAP)),
                    archive=facts_archive(os.environ)) if agent else None
    moment = datetime.now(timezone.utc).replace(microsecond=0)
    print("Foreign statements:", json.dumps(run(report_dir, out_dir, moment, sec, yahoo_timeseries(moment),
                                            **(ARCHIVE_LIMITS if sec and sec.archive else {}))))
