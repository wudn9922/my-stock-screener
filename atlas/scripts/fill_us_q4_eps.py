"""
Fill the empty fourth-quarter EPS of US companies from their own earnings releases (8-K Item 2.02, Exhibit 99).

  python scripts/fill_us_q4_eps.py
  Env: SEC_USER_AGENT (required), ATLAS_REPORT_DIR, US_Q4_EPS_LEDGER, JOB_STARTED (epoch seconds: the time that is left
  of the job limits the run).

A 10-K has no fourth quarter, so its EPS is only filed in the release. The tables are read by backfill_q4_eps_8k; here a
value is taken only when the column of the quarter shows the stored net income and one more thing ties it to the file:
- year: the same two rows show the stored net income and EPS of the full year (GAAP, share class and split basis), or
- quarters: the stored first three quarters and this EPS add up to the stored year.
Nothing is computed. The ledger keeps why a cell stayed empty and what it was compared with: it is asked again only when
those stored figures or the rules change, or while the release may still come. New quarters go first, then newest first.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
from pathlib import Path
import time
import zlib

import backfill_q4_eps_8k as releases
import build_financials as fin
from build_valuation_us import write_atomic
from refresh_sec_eps_gaps import eligible
import sec_client

RULES = 1                       # raise it when a change of the parser can answer cells it refused
LEDGER = "../.cache/us-q4-eps.json"
EPS = ("epsDiluted", "epsBasic")
MAX_REQUESTS = 2400             # a run; backfill_q4_eps_8k.Sec sends at most 5 a second
BUDGET_SECONDS = 600
JOB_SECONDS = 60 * 60           # of the job's 75 minutes: the steps after this one need the rest
SAVE_EVERY = 25
WAIT_DAYS, RETRY_DAYS = 3, 30
COARSE = 0.1                    # a smaller full-year EPS cannot show that the file has the right split basis
MAX_FAILURES = 3                # companies in a row: SEC is not reachable, or answers something else
RELEASED_DAYS = releases.FILING_DAYS[1] + 10
NO_YEAR, NO_RELEASE, NO_TICKER, UNREADABLE = "no-year-eps", "no-release", "no-sec-ticker", "exhibit-unavailable"
CODES = {
    releases.NO_FILING_REASON: NO_RELEASE,
    releases.GENERIC_REASON: "no-quarter-table",
    releases.OTHER_ROW_REASON: "other-per-share-row",
    "filing index not available": UNREADABLE,
    "no EX-99 exhibit in the filing": "no-exhibit",
    "tables disagree on diluted EPS": "tables-disagree",
    "net income divided by shares differs from EPS": "shares-differ",
    "EPS sign differs from net income": "sign-differs",
}


class Sec(releases.Sec):
    """With a time limit: after it the budget is spent, also in the middle of a company."""

    def __init__(self, user_agent, seconds, **options):
        super().__init__(user_agent, budget=MAX_REQUESTS, **options)
        self.stop = self.clock() + seconds

    def get(self, url):
        if self.clock() >= self.stop:
            raise releases.OutOfBudget(url)
        return super().get(url)


def load_ledger(path):
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ledger = None
    if not isinstance(ledger, dict) or not isinstance(ledger.get("items"), dict):
        return {"version": 1, "items": {}}
    return ledger


def year_of(document, index):
    """(net income, diluted EPS, basic EPS) stored for the fiscal year of a quarter, or None when the first two are not."""
    fiscal, annual = document["quarterly"]["fy"][index], document.get("annual") or {}
    if (annual.get("fy") or []).count(fiscal) != 1:
        return None
    at = annual["fy"].index(fiscal)
    found = tuple((annual.get("values") or {}).get(name, [None] * (at + 1))[at] for name in ("netIncome", *EPS))
    return found if found[0] and found[1] is not None else None


def cells(document):
    """The fourth quarters with net income and an empty EPS that no release was the source of yet."""
    basic = (document["quarterly"].get("values") or {}).get("epsBasic") or []
    receipts = document.get("q4EpsSources") or {}
    for quarter in releases.q4_periods(document):
        known = basic[quarter["index"]] if quarter["index"] < len(basic) else None
        if (quarter["eps"] is None or known is None) and quarter["end"] not in receipts:
            yield {**quarter, "basic": known, "year": year_of(document, quarter["index"])}


def compared_with(document, cell):
    """A short mark of the stored figures an answer depends on."""
    fiscal = document["quarterly"]["fy"][cell["index"]]
    quarters = [value for year, value in zip(document["quarterly"]["fy"], document["quarterly"]["values"].get("epsDiluted") or [],
                                             strict=False) if year == fiscal]
    events = [event for event in (document.get("split") or {}).get("events") or [] if event[0] > cell["end"]]
    return zlib.crc32(json.dumps([RULES, cell["target"], cell["basic"], cell["year"], quarters, events]).encode())


def due(entry, mark, end, today):
    if not entry or entry["of"] != mark:
        return True
    asked = (today - datetime.fromisoformat(entry["on"]).date()).days
    if entry["why"] == NO_RELEASE and fin.days_between(end, entry["on"]) <= RELEASED_DAYS:
        return asked >= WAIT_DAYS
    return entry["why"] in (UNREADABLE, NO_TICKER) and asked >= RETRY_DAYS


def answer(document, cell, found):
    """(what to fill, None) from a table of the quarter, or (None, why not)."""
    factor = releases.split_factor(document, found["filingDate"])
    value, basic = (None if found[name] is None else round(found[name] / factor, 6) for name in EPS)
    # half a cent before a reverse split: at most a cent today, or 1% of the EPS
    if factor != 1 and abs(cell["year"][1] * factor) < COARSE or .005 / factor > max(.01, .01 * abs(value)):
        return None, "too-coarse"
    slack = releases.YEAR_EPS_SLACK / min(factor, 1)
    proof = found.get("proof")
    if proof is None:
        check = releases.annual_eps_check(document, cell["index"], value)
        if not check:
            return None, "year-differs" if check is False else "basis-unproven"
        proof = "quarters"
        if basic is not None and not releases.annual_eps_check(document, cell["index"], basic, "epsBasic"):
            basic = None
    for stored, new in ((cell["eps"], value), (cell["basic"], basic)):
        if stored is not None and new is not None and abs(stored - new) > slack:
            return None, "other-eps-differs"
    if cell["eps"] is not None and basic is None:
        return None, "basic-not-stated"
    if any(fin.refuted(document, "quarterly", cell["end"], name, new) for name, new in zip(EPS, (value, basic), strict=True)):
        return None, "refuted"          # sec_eps_correction took this very value out
    reported = {"epsLabel": found["epsLabel"], "epsDiluted": found["epsDiluted"], "epsBasic": found["epsBasic"],
                "netLabel": found["netLabel"], "netIncome": found["net"]}
    shares = found["dilutedShares"]
    return {**found, "epsDiluted": value, "epsBasic": basic, "dilutedShares": shares and round(shares * factor, 1), "proof": proof,
            "receipt": {"proof": proof, "reported": reported, **({"splitFactor": factor} if factor != 1 else {})}}, None


def windows(ends):
    return [tuple((datetime.fromisoformat(end) + timedelta(days=days)).date().isoformat() for days in releases.FILING_DAYS)
            for end in ends]


def ask_company(sec, cik, document, asked, note):
    """Fills document in place; note(cell, why, fields) after each answered quarter: a later failure keeps the answers."""
    filings = releases.filing_rows(sec, cik, windows=windows(cell["end"] for cell in asked))
    for cell in asked:
        def basis(day, year=cell["year"]):
            factor = releases.split_factor(document, day)
            return (year[0], *(None if eps is None else eps * factor for eps in year[1:]))
        found, why = releases.find_quarter(sec, cik, filings, cell["end"], cell["target"], annual=cell["year"][0], year_of=basis)
        found, why = answer(document, cell, found) if found else (None, CODES.get(why, "table-refused"))
        fields = []
        if found:
            fields = [name for name, known in zip(EPS, (cell["eps"], cell["basic"]), strict=True)
                      if known is None and found[name] is not None]
            releases.apply_fill(document, {cell["end"]: found})
        note(cell, why, fields)


def queue(out, ledger, today):
    """[(symbol, quarters to ask)], the one with the newest quarter first; drops what is no longer empty from the ledger."""
    waiting, items = [], ledger["items"]
    present = set()
    for path in sorted(out.glob("*.json")):
        symbol = path.stem
        state, document = fin.load_document(path, symbol) if symbol != "index" else ("no", None)
        if state != "ok" or not eligible(document, symbol) or not (document.get("quarterly") or {}).get("end"):
            continue
        present.add(symbol)
        old, kept, asked = items.get(symbol) or {}, {}, []
        for cell in cells(document):
            end, mark = cell["end"], compared_with(document, cell)
            if cell["year"] is None:            # nothing in the file could prove a value
                kept[end] = {"on": today.isoformat(), "why": NO_YEAR, "of": mark} if (old.get(end) or {}).get("of") != mark else old[end]
            else:
                if old.get(end):
                    kept[end] = old[end]
                if due(old.get(end), mark, end, today):
                    asked.append(cell)
        items[symbol] = kept
        if asked:
            waiting.append((symbol, sorted(asked, key=lambda cell: cell["end"], reverse=True)))
    ledger["items"] = {symbol: found for symbol, found in items.items() if found and symbol in present}
    return sorted(waiting, key=lambda item: item[1][0]["end"], reverse=True)


def run(sec, out, ledger, save, now):
    """→ ([(symbol, end, fields)], reasons of this run, quarters left, why it stopped early or None)."""
    today, done, reasons, failures = now.date(), [], Counter(), 0
    waiting = queue(out, ledger, today)
    left = sum(len(asked) for _, asked in waiting)
    ciks = releases.seed.parse_ticker_map(sec.get_json(releases.TICKERS_URL) or {}) if waiting else {}
    if waiting and not ciks:
        return done, reasons, left, "no ticker list"
    for at, (symbol, asked) in enumerate(waiting):
        path = out / f"{symbol}.json"
        document = fin.load_document(path, symbol)[1]
        items = ledger["items"].setdefault(symbol, {})
        answered, filled = set(), []

        def note(cell, why, fields=(), items=items, document=document, answered=answered, filled=filled, symbol=symbol):
            answered.add(cell["end"])
            if why:
                reasons[why] += 1
                items[cell["end"]] = {"on": today.isoformat(), "why": why, "of": compared_with(document, cell)}
            else:
                items.pop(cell["end"], None)
                filled.append((symbol, cell["end"], fields))

        stopped, failed = None, None
        try:
            if symbol in ciks:
                ask_company(sec, ciks[symbol], document, asked, note)
            else:
                for cell in asked:
                    note(cell, NO_TICKER)
        except (releases.OutOfBudget, releases.Forbidden) as error:
            stopped = "budget used" if isinstance(error, releases.OutOfBudget) else "SEC refused the request (403)"
        except (releases.NetworkError, OSError, http.client.HTTPException) as error:
            failed = type(error).__name__
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as error:
            failed = type(error).__name__
            for cell in asked:
                if cell["end"] not in answered:
                    note(cell, UNREADABLE)
        if filled:
            fin.read_sections(document)
            document["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            write_atomic(str(path), document)
            done += filled
        left -= len(answered)
        failures = failures + 1 if failed else 0
        if failed:
            print(f"{symbol}: release not read ({failed})")
        if failures >= MAX_FAILURES:
            stopped = f"{failures} companies in a row not read"
        if stopped:
            return done, reasons, left, stopped
        if not at % SAVE_EVERY:
            save()
    return done, reasons, left, None


def time_left(environ, now):
    """The step's seconds: less than its budget when the steps before it took most of the job."""
    started = environ.get("JOB_STARTED") or ""
    return min(BUDGET_SECONDS, int(started) + JOB_SECONDS - now) if started.isdecimal() else BUDGET_SECONDS // 4


def main(environ):
    agent, budget = (environ.get(sec_client.USER_AGENT_ENV) or "").strip(), time_left(environ, time.time())
    if not agent or budget < 30:
        print("US Q4 EPS from earnings releases: " + ("no time left in this job" if agent else "SEC_USER_AGENT is not set") + "; nothing done")
        return
    path = Path(environ.get("US_Q4_EPS_LEDGER", LEDGER))
    out = Path(environ.get("ATLAS_FINANCIALS_DIR", Path(environ.get("ATLAS_REPORT_DIR", "../docs/report")) / "financials"))
    ledger = load_ledger(path)

    def save():
        ledger["items"] = {symbol: found for symbol, found in ledger["items"].items() if found}
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(str(path), ledger)

    sec = Sec(agent, budget)
    try:
        done, reasons, left, stopped = run(sec, out, ledger, save, datetime.now(timezone.utc))
    except Exception as error:  # noqa: BLE001 - the other steps and the publication go on without it
        print(f"::warning::US Q4 EPS from earnings releases stopped ({type(error).__name__}); trying again on the next run")
        return
    save()
    for symbol, end, fields in done:
        print(f"{symbol} {end}: {' '.join(fields)}")
    print(f"US Q4 EPS from earnings releases: {len(done)} quarters filled, not provable {dict(reasons)}, {left} still to ask, "
          f"{sec.requests} requests{f', stopped: {stopped}' if stopped else ''}")


if __name__ == "__main__":
    main(os.environ)
