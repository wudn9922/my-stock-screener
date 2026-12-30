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

Last in the queue are the fourth quarters that hold the year minus the first three quarters. That is not what the company
filed (its share counts differ, every quarter is rounded): the filed value replaces it, under the same rules, and the old
one stays in quality.revisions. First among them are those that a second calculation does not agree with (doubtful).

The quarters up to 2026 were read in one pass; us_q4_eps_receipts holds what it found and is applied before SEC is asked.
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
import us_q4_eps_receipts as receipts

RULES = 1                       # raise it when a change of the parser can answer cells it refused
LEDGER = "../.cache/us-q4-eps.json"
EPS = ("epsDiluted", "epsBasic")
KIND = "q4-eps-filed"           # quality.revisions of the derived values a release replaced
RECEIPTS = ("epsFiling", "epsClass", "fieldSrc")
MAX_REQUESTS = 2400             # a run; backfill_q4_eps_8k.Sec sends at most 5 a second
BUDGET_SECONDS = 600
JOB_SECONDS = 60 * 60           # of the job's 75 minutes: the steps after this one need the rest
SAVE_EVERY = 25
WAIT_DAYS, RETRY_DAYS = 3, 30
COARSE = 0.1                    # a smaller full-year EPS cannot show that the file has the right split basis
DOUBT, DOUBT_SHARE = 0.02, 0.05  # what two ways to compute the quarter may differ by (also in FinancialHistory.ts)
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


def derived_eps(document, index, name):
    """
    Whether this Q4 EPS is the year minus the first three quarters and nothing else. The marks (derived, grade Y) are not
    enough: they are also on filed values. It must equal the difference, without a receipt or an earlier correction.
    """
    quarterly, annual, end = document["quarterly"], document.get("annual") or {}, document["quarterly"]["end"][index]

    def at(name):
        column = quarterly.get(name) or []
        return column[index] if index < len(column) else None
    column, fiscal = quarterly["values"].get(name) or [], quarterly["fy"][index]
    if (at("derived") != 1 or (at("epsQuality") or {}).get(name) != "Y" or any((at(note) or {}) for note in RECEIPTS)
            or name in ((document.get("secQ4EpsFacts") or {}).get(end) or {}) or (annual.get("fy") or []).count(fiscal) != 1
            or any((item.get("period"), item.get("end"), item.get("field")) == ("quarterly", end, name)
                   for item in (document.get("quality") or {}).get("revisions") or ())):
        return False
    year = ((annual.get("values") or {}).get(name) or [None] * len(annual["fy"]))[annual["fy"].index(fiscal)]
    first = [value for value, of, number in zip(column, quarterly["fy"], quarterly["fq"], strict=False) if of == fiscal and number in (1, 2, 3)]
    return None not in (year, *first) and len(first) == 3 and abs(year - sum(first) - column[index]) < .0006


def doubtful(document, index):
    """
    Whether a derived Q4 EPS is far from the quarter's net income over its own shares (four times the year's average less
    the first three quarters'). Next to 3,063 fourth quarters that 10-Ks printed, one in seven differs this much, and
    these are three quarters of the derived values that were wrong. Neither figure is ever a filed one: this only says
    which quarters to ask for first.
    """
    quarterly, annual = document["quarterly"], document["annual"]
    fiscal, name = quarterly["fy"][index], "dilutedShares"
    first = [shares for shares, of, number in zip(quarterly["values"].get(name) or [], quarterly["fy"], quarterly["fq"], strict=False)
             if of == fiscal and number in (1, 2, 3)]
    year = ((annual.get("values") or {}).get(name) or [None] * len(annual["fy"]))[annual["fy"].index(fiscal)]
    if len(first) != 3 or None in (year, *first) or 4 * year - sum(first) <= 0:
        return False
    eps = quarterly["values"]["epsDiluted"][index]
    other = quarterly["values"]["netIncome"][index] / (4 * year - sum(first))
    return abs(other - eps) > max(DOUBT, DOUBT_SHARE * abs(eps))


def cells(document):
    """
    The fourth quarters with net income that no release was the source of yet: with an empty EPS, or ("filled") with a
    derived one. eps and basic hold only what was filed, old the derived values.
    """
    basic = (document["quarterly"].get("values") or {}).get("epsBasic") or []
    receipts = document.get("q4EpsSources") or {}
    for quarter in releases.q4_periods(document):
        if quarter["end"] in receipts:
            continue
        index = quarter["index"]
        held = dict(zip(EPS, (quarter["eps"], basic[index] if index < len(basic) else None), strict=True))
        old = {name: value for name, value in held.items() if value is not None and derived_eps(document, index, name)}
        cell = {**quarter, "eps": None if "epsDiluted" in old else held["epsDiluted"],
                "basic": None if "epsBasic" in old else held["epsBasic"],
                "year": year_of(document, index), "old": old, "filled": None not in held.values()}
        cell["doubt"] = cell["filled"] and "epsDiluted" in old and cell["year"] is not None and doubtful(document, index)
        if not cell["filled"] or "epsDiluted" in old and cell["year"]:
            yield cell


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
        if "epsDiluted" in cell["old"]:
            return None, "basis-unproven"           # a sum within a few cents is no reason to change a value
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


def take_out(document, cell, found, today):
    """Empties the derived values of a quarter for the filed ones, and notes what they were."""
    revisions = document.setdefault("quality", {}).setdefault("revisions", [])
    for name, old in cell["old"].items():
        if found[name] is None:
            continue
        document["quarterly"]["values"][name][cell["index"]] = None
        if found[name] != old:
            revisions.append({**fin.revision(KIND, "quarterly", cell["end"], name, old, found[name], today),
                              "why": "derived", "accn": found["accession"], "filed": found["filingDate"]})


def fill(document, cell, found, today):
    """Writes an accepted answer → the names of the fields it filled."""
    fields = [name for name, known in zip(EPS, (cell["eps"], cell["basic"]), strict=True) if known is None and found[name] is not None]
    take_out(document, cell, found, today)
    releases.apply_fill(document, {cell["end"]: found})
    return fields


def store(path, document, now):
    fin.read_sections(document)
    document["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    write_atomic(str(path), document)


def ask_company(sec, cik, document, asked, note, today=None):
    """Fills document in place; note(cell, why, fields) after each answered quarter: a later failure keeps the answers."""
    filings = releases.filing_rows(sec, cik, windows=windows(cell["end"] for cell in asked))
    for cell in asked:
        def basis(day, year=cell["year"]):
            factor = releases.split_factor(document, day)
            return (year[0], *(None if eps is None else eps * factor for eps in year[1:]))
        found, why = releases.find_quarter(sec, cik, filings, cell["end"], cell["target"], annual=cell["year"][0], year_of=basis)
        found, why = answer(document, cell, found) if found else (None, CODES.get(why, "table-refused"))
        note(cell, why, fill(document, cell, found, today or datetime.now(timezone.utc).date().isoformat()) if found else [])


def apply_receipts(out, ledger, now):
    """Fills what the one-time pass read → [(symbol, end, fields)], and notes in the ledger what it could not prove."""
    done, book = [], receipts.book()
    for symbol in sorted({*book["filled"], *book["refused"]}):
        path = out / f"{symbol}.json"
        state, document = fin.load_document(path, symbol)
        if state != "ok" or not eligible(document, symbol) or not (document.get("quarterly") or {}).get("end"):
            continue
        items, answers = ledger["items"].setdefault(symbol, {}), []
        for cell in list(cells(document)):
            end, mark = cell["end"], compared_with(document, cell)
            found, why = receipts.filled(symbol, end, mark), receipts.refused(symbol, end, mark)
            if found and not any(fin.refuted(document, "quarterly", end, name, found[name]) for name in EPS):
                answers.append((cell, found))
            elif why and (items.get(end) or {}).get("of") != mark:
                items[end] = why
        for cell, found in answers:
            done.append((symbol, cell["end"], fill(document, cell, found, now.date().isoformat())))
            items.pop(cell["end"], None)
        if answers:
            store(path, document, now)
    return done


def queue(out, ledger, today):
    """
    [(symbol, quarters to ask)]: the empty ones, then the derived ones a second calculation disagrees with, then the other
    derived ones, each with the newest quarter first. Drops what is none of these from the ledger.
    """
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
        for part in ([cell for cell in asked if not cell["filled"]], [cell for cell in asked if cell["doubt"]],
                     [cell for cell in asked if cell["filled"] and not cell["doubt"]]):
            if part:
                waiting.append((symbol, sorted(part, key=lambda cell: cell["end"], reverse=True)))
    ledger["items"] = {symbol: found for symbol, found in items.items() if found and symbol in present}
    return sorted(waiting, key=lambda item: (not item[1][0]["filled"], item[1][0]["doubt"], item[1][0]["end"]), reverse=True)


def run(sec, out, ledger, save, now):
    """→ ([(symbol, end, fields)], reasons of this run, quarters left, why it stopped early or None)."""
    today, reasons, failures = now.date(), Counter(), 0
    done = apply_receipts(out, ledger, now)
    if done:
        print(f"US Q4 EPS from the releases read on {receipts.book()['checkedOn']}: {len(done)} quarters filled")
    waiting = queue(out, ledger, today)
    left = sum(len(asked) for _, asked in waiting)
    derived = sum(len(asked) for _, asked in waiting if asked[0]["filled"])
    print(f"US Q4 EPS from earnings releases: {left - derived} empty quarters to ask, then {derived} derived ones, "
          f"{sum(len(asked) for _, asked in waiting if asked[0]['doubt'])} of them doubtful and first")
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
                ask_company(sec, ciks[symbol], document, asked, note, today.isoformat())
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
            store(path, document, now)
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
