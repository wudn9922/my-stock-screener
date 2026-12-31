"""
Bounded, resumable SEC catch-up of existing domestic US files (sec_history_heal): newest quarters first, then files with
gaps in their history with what is left of the budget. Every payload repairs the whole file it was fetched for.
"""
from collections import Counter
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import time

import build_financials as fin
from build_valuation_us import read_json, write_atomic
from refresh_sec_eps_gaps import eligible
from revenue_consistency import repair_document
import eps_sign
import filed_eps_sign
from sec_client import FactsArchive, FetchError, SecClient, SecForbidden, SplitChecker, TooManyFailures
from sec_client import facts_archive, resolve_user_agent
from sec_bank_revenue import with_bank_revenue
from sec_combined_reports import CombinedReports
import sec_history_heal as history
import sec_parent_exhibit
import sec_q4_repair
import sec_older_periods as older
from sec_merge import read_index
from sec_parent_income import mixed, with_parent_income
from sec_quarter_append import append_quarters
import sec_total_debt
import split_follow
from us_history_freshness import domestic_quarter_stale, quarter_observation

MARKET_SEC_GAP = 0.4            # at most 2.5 requests/s (SEC allows 10)
MAX_FACTS = 400                 # about 6 minutes at 0.85 s per company
BUDGET_SECONDS = 480
# With SEC's nightly archive on disk a company costs no request, only about 0.3 s of reading
ARCHIVE_FACTS = 6000
ARCHIVE_BUDGET_SECONDS = 1500
RECHECK_DAYS = 7
FRESH_INVENTORY_DAYS = 7
FRAMES_DAYS = 7                 # us-sec.json older than this proves nothing about newer quarters
NEW_QUARTER_DAYS = 45           # a SEC quarter end this much later is another quarter, not a relabelled one
CURRENT_RECHECK_DAYS = 30       # files SEC frames show as current, or unknown: a slow, capped second look
FALLBACK_FACTS = 60
SMALL_SHARE = 0.25              # slots by waiting time instead of market cap, so small companies also move
RETRY_SHARE = 0.2               # slots for files a previous check could not prove
SAVE_EVERY = 50
SPLIT_QUESTIONS = 25            # Yahoo charts per run for files whose share count jumps by a split ratio
SPLIT_RECHECK_DAYS = 30
GAP_QUESTIONS = 60              # ... and for files whose market value says the share count changed since the newest report
CORRECTION_RULES = 4            # includes the same-filing total-debt audit
MAX_UNREACHED = 3               # single companies SEC did not answer for; a refusal (403 / 429) stops at once
ATTEMPT = fin.SEC_MARKET_ATTEMPT_KEY
OUTCOME = fin.SEC_MARKET_OUTCOME_KEY
HELD = fin.SEC_MARKET_HELD_KEY
STATUS = fin.SEC_MARKET_STATUS_KEY
GAPS = fin.SEC_GAPS_KEY
PAYLOAD_ERRORS = (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError)


def follow_splits(docs, out, index, splits, caps, today, stop, clock, stated=None):
    """Restate files on two share bases: by the split events they hold, then by asking Yahoo, largest companies first.
    stated: {key: valuation/us.json entry}, Yahoo's EPS of the last year. → symbols restated"""
    asked, stated = index.setdefault(fin.SPLIT_CHECKS_KEY, {}), stated or {}
    restated = []

    def store(key, moved):
        history.coverage().regrade(moved, set())
        write_atomic(str(out / f"{key}.json"), moved)
        docs[key] = moved
        restated.append(key)
        print(f"{key}: periods before the split of {moved['split']['events'][-1][0]} restated")

    for key, doc in docs.items():
        if key in stated and (moved := split_follow.by_year(doc, stated[key])):
            store(key, moved)
    if splits is None:
        return restated
    waiting = [key for key, doc in docs.items() if split_follow.unexplained(doc) or split_follow.whole_dispute(doc, stated.get(key))]
    asked = index[fin.SPLIT_CHECKS_KEY] = {key: asked[key] for key in waiting if key in asked}
    due = [key for key in waiting if not (last := fin.parse_day(asked.get(key))) or (today - last).days >= SPLIT_RECHECK_DAYS]
    for key in sorted(due, key=lambda key: (key in asked, -caps.get(key, 0)))[:SPLIT_QUESTIONS]:
        if clock() >= stop:
            break
        try:
            events = fin.parse_splits(splits.fetch_chart(key))
            moved = split_follow.follow(docs[key], events) or split_follow.by_year(docs[key], stated.get(key), events)
        except Exception as error:  # noqa: BLE001 - without Yahoo's events the file waits for the next run
            print(f"{key}: split events not available ({type(error).__name__})")
            if splits.failed:
                break
            continue
        asked[key] = today.isoformat()
        if moved:
            store(key, moved)
    return restated


def stated_years(report):
    """{key: entry} of the US valuation file: each company's last annual EPS as Yahoo states it."""
    doc = read_json(report.parent / "atlas/valuation/us.json")
    items = doc.get("items") if isinstance(doc, dict) else None
    return {fin.financials_key(key): entry for key, entry in items.items()} if isinstance(items, dict) else {}


def carry_splits(docs, out, index, splits, values, today, stop, clock):
    """Move files over splits newer than their newest report, largest companies first. → symbols moved"""
    stored = index.get(fin.SHARE_GAPS_KEY)
    asked = {key: entry for key, entry in (stored if isinstance(stored, dict) else {}).items()
             if isinstance(entry, list) and len(entry) == 2 and fin.parse_day(entry[0]) and (fin.finite_number(entry[1]) or 0) > 0}
    index[fin.SHARE_GAPS_KEY] = asked
    moved, due = [], []
    for key, doc in docs.items() if splits is not None else ():
        cap, price = values.get(key, (0, None))
        gap, before = split_follow.share_gap(doc, cap, price), asked.get(key, (None, None))
        fresh = split_follow.worth_asking(gap, before[1])
        if fresh or before[0] and split_follow.worth_asking(gap, None) and (
                today - fin.parse_day(before[0])).days >= SPLIT_RECHECK_DAYS:
            due.append((not fresh, -cap, key, gap, before[1] if fresh else None))
    for _, _, key, gap, before in sorted(due, key=lambda entry: entry[:3])[:GAP_QUESTIONS]:
        if clock() >= stop:
            break
        try:
            carried = split_follow.carry(docs[key], fin.parse_splits(splits.fetch_chart(key)), gap, before)
        except Exception as error:  # noqa: BLE001 - without Yahoo's events the file waits for the next run
            print(f"{key}: split events not available ({type(error).__name__})")
            if splits.failed:
                break
            continue
        if carried is None:
            asked[key] = [today.isoformat(), round(gap, 4)]
            continue
        asked.pop(key, None)
        history.coverage().regrade(carried, set())
        write_atomic(str(out / f"{key}.json"), carried)
        docs[key] = carried
        moved.append(key)
        print(f"{key}: every period restated for the split of {carried['split']['carried']}, newer than its last report")
    return moved


def cohort(report, today):
    doc = read_json(report / "universe.json") or {}
    us = (doc.get("markets") or {}).get("US") or {}
    observed = fin.parse_day(us.get("asOf"))
    if us.get("scope") != "full" or not observed or not 0 <= (today - observed).days <= FRESH_INVENTORY_DAYS:
        return []
    return fin.universe_us_keys(report)


def frame_quarters(report, today):
    """{key: newest quarter end SEC frames show, or None} from fundamentals/us-sec.json; None without a fresh file."""
    doc = read_json(report / "fundamentals/us-sec.json")
    observed = fin.parse_day(doc.get("asOf")) if isinstance(doc, dict) and doc.get("version") == 1 else None
    if not observed or not 0 <= (today - observed).days <= FRAMES_DAYS:
        return None
    fields = doc.get("fields") or []
    rows = [dict(zip(fields, row, strict=True)) for row in doc.get("rows") or []
            if isinstance(row, list) and len(row) == len(fields)]
    return {row["symbol"]: row.get("qEnd") if fin.parse_day(row.get("qEnd")) else None
            for row in rows if isinstance(row.get("symbol"), str)}


def market_values(report):
    """{key: (market value or 0, price or None)} of the US list."""
    doc = read_json(report / "universe.json") or {}
    fields = doc.get("fields") or []
    if "marketCap" not in fields or "symbol" not in fields:
        return {}
    at, name = fields.index("marketCap"), fields.index("symbol")
    price = fields.index("close") if "close" in fields else None
    return {fin.financials_key(row[name]): (fin.finite_number(row[at]) or 0, None if price is None else fin.finite_number(row[price]))
            for row in ((doc.get("markets") or {}).get("US") or {}).get("rows") or []
            if isinstance(row, list) and len(row) > max(at, name, price or 0)}


def market_caps(report):
    return {key: cap for key, (cap, _) in market_values(report).items()}


def scenario_keys(report):
    """US stocks with a published conservative P/E scenario."""
    stress = read_json(report / "conservative-pe-stress.json")
    rows = stress.get("rows") if isinstance(stress, dict) else None
    return {path.stem for path in (report / "conservative-pe").glob("*.json")} | set(rows if isinstance(rows, dict) else ())


def scenario_candidate(document):
    """Ten years of positive EPS, or five rising ones: about the rule of conservativePe.ts assessEligibility. A missing
    quarter withdraws the scenario (scripts/build_conservative_pe.py), so the published list alone would forget it."""
    values = document["annual"]["values"]
    pairs = list(zip(*(values.get(name) or [None] * len(document["annual"]["end"]) for name in ("epsDiluted", "epsBasic")),
                     strict=False))[-10:]
    eps = [diluted if diluted is not None else basic for diluted, basic in pairs]
    if len(eps) < 5 or any(value is None or value <= 0 for value in eps[-5:]):
        return False
    return (all(old < new for old, new in zip(eps[-5:], eps[-4:], strict=False))
            or len(eps) == 10 and all(value is not None and value > 0 for value in eps))


def order_behind(behind, retry, first=frozenset()):
    """
    Files behind SEC: the stocks in `first`, then mostly the largest companies with a share by waiting time, and a
    share of retries.
    behind / retry: [(market cap, last attempt, stored quarter end, key)] → keys.
    """
    def mixed(entries):
        large = [entry[-1] for entry in sorted(entries, key=lambda entry: (-entry[0], entry[-1]))]
        waiting = [entry[-1] for entry in sorted(entries, key=lambda entry: entry[1:])]
        return list(dict.fromkeys(fin.interleave(large, waiting, SMALL_SHARE)))

    urgent = [entry[-1] for entry in sorted([*behind, *retry], key=lambda entry: (-entry[0], entry[-1])) if entry[-1] in first]
    return list(dict.fromkeys([*urgent, *fin.interleave(mixed(behind), mixed(retry), RETRY_SHARE)]))


def gap_items(index):
    state = index.get(GAPS)
    items = state.get("items") if isinstance(state, dict) and state.get("version") == 1 else None
    return {key: entry for key, entry in items.items() if isinstance(entry, dict) and isinstance(entry.get("gaps"), dict)
            } if isinstance(items, dict) else {}


def gap_summary(open_gaps, items, documents):
    """Open gaps by what they need: SEC has none, wait for SEC, a person, or not checked yet."""
    groups = {code: name for name, codes in (("sourceHasNone", fin.SEC_GAPS_NONE), ("pending", fin.SEC_GAPS_PENDING),
                                             ("needsPerson", fin.SEC_GAPS_HELD)) for code in codes}
    counts = dict.fromkeys(("sourceHasNone", "pending", "needsPerson", "unchecked"), 0)
    for key, targets in open_gaps.items():
        known = history.codes_of(items.get(key), documents[key]) if targets else {}
        for target in targets:
            counts[groups.get(known.get(target), "unchecked")] += 1
    return {"files": sum(bool(targets) for targets in open_gaps.values()), **counts}


def history_changed(before, after):
    """More than new periods at the end: a period or a value inside the stored history is different."""
    for kind in ("annual", "quarterly"):
        columns = {"end": before[kind]["end"], "src": before[kind].get("src", []), **before[kind]["values"]}
        newer = {"end": after[kind]["end"], "src": after[kind].get("src", []), **after[kind]["values"]}
        if any(newer.get(name, [])[:len(column)] != column for name, column in columns.items()):
            return True
    return False


def run(report, out, now, client, clock=time.monotonic, max_facts=None, splits=None):
    bulk = isinstance(getattr(client, "archive", None), FactsArchive)
    stop = clock() + (ARCHIVE_BUDGET_SECONDS if bulk else BUDGET_SECONDS)
    if max_facts is None:
        max_facts = ARCHIVE_FACTS if bulk else MAX_FACTS
    today = now.date()
    keys = cohort(report, today)
    funding = sec_total_debt.market_funding_basis(read_json(report / "universe.json") or {}) if keys else set()
    stats = {"listed": len(keys), "due": 0, "requested": 0, "updated": 0, "available": 0, "held": 0, "status": "unchecked"}
    state, index = read_index(out)
    if not keys or state != "ok":
        return stats
    frames, values = frame_quarters(report, today), market_values(report)
    caps = {key: cap for key, (cap, _) in values.items()}
    behind, retry, fallback, incomplete = [], [], [], []
    docs, open_gaps, known_gaps = {}, {}, gap_items(index)
    items = index["items"]
    unreadable, listed = 0, set(keys)
    # Every file is held against SEC's own figures once more whenever a rule that corrects stored values is new
    stored = index.get(fin.PARENT_INCOME_KEY) if index.get(fin.CORRECTION_RULES_KEY) == CORRECTION_RULES else None
    index[fin.CORRECTION_RULES_KEY] = CORRECTION_RULES
    income_checked = index[fin.PARENT_INCOME_KEY] = {key: day for key, day in (stored if isinstance(stored, dict) else {}).items()
                                                    if key in listed}
    asked = older.asked(index)
    for key in keys:
        status, doc = fin.load_document(out / f"{key}.json", key)
        if status != "ok":
            unreadable += 1
            continue
        if doc.get("statementBasis") == "bdc-investment-operations":
            continue  # the dedicated SEC lane owns this non-commercial basis
        if corrected := repair_document(doc, today.isoformat()):
            # Before anything is compared with SEC: a revenue in the wrong scale would block the newest quarter.
            history.coverage().regrade(corrected, set())
            write_atomic(str(out / f"{key}.json"), corrected)
            doc = corrected
            if key in items:
                items[key].update(fin.index_item(doc, items[key].get("checkedAt"), items[key].get("lastListed")))
            stats["revenueCorrected"] = stats.get("revenueCorrected", 0) + 1
            print(f"{key}: revenue corrected from the file's own statements")
        if corrected := filed_eps_sign.restore_document(doc, today.isoformat()) or eps_sign.repair_document(doc, today.isoformat()):
            history.coverage().regrade(corrected, set())
            write_atomic(str(out / f"{key}.json"), corrected)
            doc = corrected
            stats["lossSignCorrected"] = stats.get("lossSignCorrected", 0) + 1
            print(f"{key}: losses per share filed without their minus sign corrected")
        docs[key] = doc
        item = items.setdefault(key, fin.index_item(doc))
        end, _ = quarter_observation(doc)
        stale = domestic_quarter_stale(doc, today)
        item[STATUS] = ("independent-basis" if fin.foreign_filer(doc) else
                        "stale" if stale else "usable" if end else "unavailable")
        if not fin.foreign_filer(doc):
            open_gaps[key] = history.gaps(doc)
        if not eligible(doc, key) or not end:
            if open_gaps.get(key):
                known_gaps[key] = history.gap_entry(doc, dict.fromkeys(open_gaps[key], "unsupported-basis"), today)
            continue  # Foreign/ADR and unknown share bases keep their existing dedicated workflow.
        recheck = key not in income_checked and (bulk or mixed(doc) or sec_q4_repair.candidate(doc))
        if history.due(doc, known_gaps.get(key), today) or recheck \
                or bulk and (key not in asked or older.corrected(doc, item.get(ATTEMPT))) and (older.short(doc) or open_gaps.get(key)):
            incomplete.append(((known_gaps.get(key) or {}).get("on") or "", -caps.get(key, 0), key))
        last = fin.parse_day(item.get(ATTEMPT))
        waited = (today - last).days if last else None
        timely = fin.parse_day(end)
        filed = (frames or {}).get(key)
        if filed and timely and fin.days_between(end, filed) > NEW_QUARTER_DAYS:
            held = HELD in item or item.get(OUTCOME) == "no-verified-new-quarter"
            if waited is None or waited >= (RECHECK_DAYS if held else 1):
                (retry if held and last else behind).append((caps.get(key, 0), last or datetime.min.date(), end, key))
            continue
        annual = doc.get("annual") or {}
        annual_end = fin.parse_day((annual.get("end") or [None])[-1])
        pending_annual_date = (annual_end and (annual.get("src") or [None])[-1] == "yahoo"
                               and not (annual.get("secEnd") or [None])[-1]
                               and 0 <= (today - annual_end).days <= 150)
        provisional = (doc["quarterly"].get("src") or [None])[-1] == "yahoo"
        if provisional:
            # Frames matching the Yahoo label still need a 10-Q check. Keep a refusal
            # visible between attempts, and revisit even when the file has no gaps.
            if last is None or waited >= RECHECK_DAYS or item.get(HELD) == "no-newer-quarter":
                fallback.append((False, last or datetime.min.date(), not stale, key))
            continue
        if filed:
            item.pop(HELD, None)        # another writer brought the file to SEC's newest quarter
        if (timely and ((today - timely).days >= fin.REPORT_DUE_DAYS or pending_annual_date)
                and (last is None or waited >= (1 if bulk and stale else
                                                CURRENT_RECHECK_DAYS if filed and not pending_annual_date
                                                else RECHECK_DAYS))):
            fallback.append((bool(filed), last or datetime.min.date(), not stale, key))
    if restated := follow_splits(docs, out, index, splits, caps, today, stop, clock, stated_years(report)):
        stats["splitRestated"] = len(set(restated))
    if carried := carry_splits(docs, out, index, splits, values, today, stop, clock):
        stats["splitCarried"] = len(carried)
    first = scenario_keys(report) | {entry[-1] for entry in (*behind, *retry) if scenario_candidate(docs[entry[-1]])}
    queue, rest = order_behind(behind, retry, first), [entry[-1] for entry in sorted(fallback)]
    gapped = [entry[-1] for entry in sorted(incomplete)]
    stats.update(due=len(behind) + len(retry) + len(fallback), behind=len(behind) + len(retry), annualReceipts=0,
                 gapsDue=len(gapped), healed=0)
    if frames is None:
        del stats["behind"]

    def save(status):
        summary = Counter(items[k][STATUS] for k in docs)
        stats["available"] = summary["usable"]
        stats["independentBasis"] = summary["independent-basis"]
        stats["held"] = unreadable + summary["stale"] + summary["unavailable"]
        stats["heldReasons"] = dict(sorted(Counter(items[k][HELD] for k in docs if items[k].get(HELD)).items()))
        items_left = {key: entry for key, entry in known_gaps.items() if open_gaps.get(key)}
        stats["gaps"] = gap_summary(open_gaps, items_left, docs)
        index[fin.OLDER_PERIODS_KEY] = {"rules": older.RULES, "asked": sorted(key for key in asked if key in docs)}
        index[GAPS] = {"version": 1, "items": dict(sorted(items_left.items()))}
        stats["status"] = status or ("checked" if stats["requested"] else "no-request" if client else "no-contact")
        index[fin.SEC_MARKET_ROTATION_KEY] = {"checkedOn": today.isoformat(), **stats}
        write_atomic(str(out / "index.json"), index)

    def check(key, cik, facts):
        if facts and key in funding:
            facts = {**facts, sec_total_debt.FINANCIAL: True}
        item = items[key]
        item[ATTEMPT] = today.isoformat()
        try:
            exhibit = sec_parent_exhibit.reader(client, cik, today.isoformat(), lambda: clock() < stop)
            updated, reason, codes = history.heal(docs[key], key, cik, facts, now, splits, exhibit=exhibit, defer_recent_q4=True)
        except PAYLOAD_ERRORS as error:
            print(f"{key}: SEC facts not usable for the history ({type(error).__name__}: {error})")
            codes = dict.fromkeys(open_gaps[key], "invalid-facts")
            try:                # a gap that cannot be repaired must not cost the newest quarter
                updated, reason = append_quarters(docs[key], key, cik, facts, now)
            except PAYLOAD_ERRORS:
                updated, reason = None, "invalid-facts"
        income_checked[key] = today.isoformat()
        if updated and older.figures(updated) > older.figures(docs[key]):
            asked.discard(key)          # the figures just added can prove more: asked again until nothing is
        else:
            asked.add(key)
        known_gaps[key] = history.gap_entry(updated or docs[key], codes, today)
        open_gaps[key] = history.gaps(updated or docs[key])
        item.pop(HELD, None)
        # Rechecking older gaps does not undo a successful same-quarter verification.
        if reason == "no-newer-quarter" and (docs[key]["quarterly"].get("secQuarterVerified") or [None])[-1]:
            if not updated:
                return
            reason = None
        # Filling older cells cannot advance a Yahoo tail that failed verification.
        advanced = updated and (updated["quarterly"].get("src") or [None])[-1] != "yahoo"
        item[OUTCOME] = "advanced" if advanced else "no-verified-new-quarter"
        if reason:
            item[HELD] = reason
        if not updated:
            return
        write_atomic(str(out / f"{key}.json"), updated)
        prior = docs[key]
        docs[key] = updated
        item.update(fin.index_item(updated, item.get("checkedAt"), item.get("lastListed")))
        item[STATUS] = "stale" if domestic_quarter_stale(updated, today) else "usable"
        stats["updated"] += updated["quarterly"]["end"][-1:] != prior["quarterly"]["end"][-1:]
        stats["healed"] += history_changed(prior, updated)
        stats["annualReceipts"] += updated["annual"].get("secEnd") != prior["annual"].get("secEnd")

    status = None
    unreached = 0
    try:
        ciks = client.ticker_map() if client and (queue or rest or gapped) and clock() < stop else {}
        for key in (*queue, *rest) if ciks else ():
            if not ciks.get(key):
                items[key].update({ATTEMPT: today.isoformat(), OUTCOME: "no-verified-new-quarter", HELD: "no-sec-ticker"})
        for key in gapped if ciks else ():
            if not ciks.get(key):
                known_gaps[key] = history.gap_entry(docs[key], dict.fromkeys(open_gaps[key], "no-sec-ticker"), today)
        rest = [key for key in rest if ciks.get(key)]
        queue = [key for key in queue if ciks.get(key)] + (rest if frames is None or bulk else rest[:FALLBACK_FACTS])
        queue = list(dict.fromkeys([*queue, *(key for key in gapped if ciks.get(key))]))
        combined = CombinedReports(client.archive, ciks.values()) if bulk else None
        siblings = {}
        for key in queue:
            siblings.setdefault(ciks[key], []).append(key)
        done = set()
        for key in queue:
            if clock() >= stop or stats["requested"] >= max_facts:
                break
            if key in done:
                continue
            cik = ciks[key]
            done.update(siblings[cik])
            try:
                facts = client.company_facts(cik)
                facts = with_bank_revenue(with_parent_income(combined.with_reports(cik, facts) if combined else facts))
            except FetchError as exc:
                unreached += 1
                if exc.status in (403, 429) or unreached > MAX_UNREACHED:
                    raise
                continue        # not an answer about this company: it stays due
            stats["requested"] += 1
            for share_class in siblings[cik]:       # classes of one issuer share its facts (BRK-A / BRK-B)
                check(share_class, cik, facts)
            if stats["requested"] % SAVE_EVERY == 0:
                save(None)
    except (FetchError, SecForbidden, TooManyFailures) as exc:
        status = "source-hold"
        print(f"::warning::SEC full-market financial history held ({type(exc).__name__}); existing statements retained")
    save(status)
    return stats


if __name__ == "__main__":
    report = Path(os.environ.get("ATLAS_REPORT_DIR", "../docs/report"))
    out = Path(os.environ.get("ATLAS_FINANCIALS_DIR", report / "financials"))
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if agent:
        agent = resolve_user_agent({"SEC_USER_AGENT": agent})
        if not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", agent):
            raise ValueError("SEC_USER_AGENT must include a contact email")
    # An HTTP refusal stops the run rather than retrying the same service.
    client = SecClient(agent, backoff=(), stop_on_forbidden=True,
                       sleeper=lambda period: time.sleep(max(period, MARKET_SEC_GAP)),
                       archive=facts_archive(os.environ)) if agent else None
    splits = SplitChecker(sleep=lambda period: time.sleep(min(period, 5)))
    print("SEC full-market financial history:",
          json.dumps(run(report, out, datetime.now(timezone.utc), client, splits=splits)))
