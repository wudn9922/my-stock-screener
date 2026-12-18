"""Bounded SEC check for existing domestic US files outside the Yahoo core."""
from collections import Counter
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import time

import build_financials as fin
from build_valuation_us import read_json, write_atomic
from refresh_sec_eps_gaps import eligible, repair
from sec_client import FetchError, SecClient, SecForbidden, TooManyFailures
from sec_client import resolve_user_agent
from sec_merge import read_index
from us_history_freshness import domestic_quarter_stale, quarter_observation

MARKET_SEC_GAP = 0.7
MAX_FACTS = 32
BUDGET_SECONDS = 150
RECHECK_DAYS = 7
FRESH_INVENTORY_DAYS = 7
ATTEMPT = fin.SEC_MARKET_ATTEMPT_KEY
OUTCOME = fin.SEC_MARKET_OUTCOME_KEY
STATUS = fin.SEC_MARKET_STATUS_KEY


def cohort(report, today):
    doc = read_json(report / "universe.json") or {}
    us = (doc.get("markets") or {}).get("US") or {}
    observed = fin.parse_day(us.get("asOf"))
    if us.get("scope") != "full" or not observed or not 0 <= (today - observed).days <= FRESH_INVENTORY_DAYS:
        return []
    return fin.universe_us_keys(report)


def run(report, out, now, client, clock=time.monotonic, max_facts=MAX_FACTS):
    stop = clock() + BUDGET_SECONDS
    today = now.date()
    keys = cohort(report, today)
    stats = {"listed": len(keys), "due": 0, "requested": 0, "updated": 0, "available": 0, "held": 0, "status": "unchecked"}
    state, index = read_index(out)
    if not keys or state != "ok":
        return stats
    queue = []
    docs = {}
    items = index["items"]
    for key in keys:
        status, doc = fin.load_document(out / f"{key}.json", key)
        if status != "ok":
            stats["held"] += 1
            continue
        docs[key] = doc
        item = items.setdefault(key, fin.index_item(doc))
        end, _ = quarter_observation(doc)
        stale = domestic_quarter_stale(doc, today)
        item[STATUS] = ("independent-basis" if fin.foreign_filer(doc) else
                        "stale" if stale else "usable" if end else "unavailable")
        if not eligible(doc, key) or not end:
            continue  # Foreign/ADR and unknown share bases keep their existing dedicated workflow.
        last = fin.parse_day(item.get(ATTEMPT))
        timely = fin.parse_day(end)
        annual = doc.get("annual") or {}
        annual_end = fin.parse_day((annual.get("end") or [None])[-1])
        pending_annual_date = (annual_end and (annual.get("src") or [None])[-1] == "yahoo"
                               and not (annual.get("secEnd") or [None])[-1]
                               and 0 <= (today - annual_end).days <= 150)
        if (timely and ((today - timely).days >= fin.REPORT_DUE_DAYS or pending_annual_date)
                and (last is None or (today - last).days >= RECHECK_DAYS)):
            queue.append((last or datetime.min.date(), not stale, key))
    queue.sort()
    stats["annualReceipts"] = 0
    stats["due"] = len(queue)
    facts_cache = {}
    try:
        ciks = client.ticker_map() if client and queue and clock() < stop else {}
        for _, _, key in queue:
            if clock() >= stop or stats["requested"] >= max_facts:
                break
            cik = ciks.get(key)
            if not cik:
                continue
            if cik not in facts_cache:
                facts_cache[cik] = client.company_facts(cik)
                stats["requested"] += 1
            facts = facts_cache[cik]
            item = items[key]
            item[ATTEMPT] = today.isoformat()
            try:
                updated = repair(docs[key], key, cik, None, facts, now, append_only=True)
            except (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError):
                updated = None
            item[OUTCOME] = "advanced" if updated else "no-verified-new-quarter"
            if updated:
                write_atomic(str(out / f"{key}.json"), updated)
                doc_ends = docs[key]["quarterly"]["end"]
                prior_annual_receipt = (docs[key]["annual"].get("secEnd") or [None])[-1]
                docs[key] = updated
                item.update(fin.index_item(updated, item.get("checkedAt"), item.get("lastListed")))
                item[STATUS] = "stale" if domestic_quarter_stale(updated, today) else "usable"
                if updated["quarterly"]["end"] != doc_ends:
                    stats["updated"] += 1
                if (updated["annual"].get("secEnd") or [None])[-1] != prior_annual_receipt:
                    stats["annualReceipts"] += 1
    except (FetchError, SecForbidden, TooManyFailures) as exc:
        stats["status"] = "source-hold"
        print(f"::warning::SEC full-market financial history held ({type(exc).__name__}); existing statements retained")
    summary = Counter(items[k][STATUS] for k in docs)
    stats["available"] = summary["usable"]
    stats["independentBasis"] = summary["independent-basis"]
    stats["held"] += summary["stale"] + summary["unavailable"]
    if stats["status"] != "source-hold":
        stats["status"] = ("checked" if stats["requested"] else "no-request" if client else "no-contact")
    index[fin.SEC_MARKET_ROTATION_KEY] = {"checkedOn": today.isoformat(), **stats}
    write_atomic(str(out / "index.json"), index)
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
                       sleeper=lambda period: time.sleep(max(period, MARKET_SEC_GAP))) if agent else None
    print("SEC full-market financial history:", json.dumps(run(report, out, datetime.now(timezone.utc), client)))
