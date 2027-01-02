"""
Fill the older quarters of quarterly-reporting foreign issuers from their own results announcements (6-K).

  python scripts/fill_foreign_release_quarters.py
  Env: SEC_USER_AGENT (required), ATLAS_REPORT_DIR, FOREIGN_RELEASE_LEDGER, JOB_STARTED (epoch seconds: the time that is
  left of the job limits the run).

Yahoo has the last five quarters and SEC's structured data only the years of these companies. foreign_release_quarters
reads the announcements and says which quarters the stored, audited years prove; here only empty cells of revenue and net
income, and the diluted EPS that foreign_release_eps reads beside them, are filled and missing quarters added. A stored
number never changes: a year whose announcement differs from a stored quarter is left alone.

One company at a time, the largest first: the biggest 6-K after each quarter end is read (three after a year end), and
only for the years that they did not prove the second and third biggest. The ledger keeps why a year stayed empty; it is asked again after RETRY_DAYS,
or when the stored year or the rules change.

The years up to 2026 were read in one pass; foreign_release_receipts holds what it proved and is applied before SEC is asked.
"""
import http.client
import json
import os
import re
import time
import zlib
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import backfill_q4_eps_8k as releases
import build_financials as fin
import filed_cadence_release as cadence_release
import filed_interim_receipts as interim_receipts
import foreign_release_eps as per_share
import foreign_release_quarters as announced
import foreign_release_receipts as receipts
import foreign_statements as foreign
import sec_client
from build_valuation_us import write_atomic
from refresh_financials_us_rotation import market_caps

RULES = 1                       # raise it when a change of the parser can prove years it refused
LEDGER = "../.cache/foreign-release-quarters.json"
COLUMN = "releaseQuarter"       # receipt of a filled quarter: proof, filing, what was subtracted
FIELDS = ("revenue", "netIncome")
EPS = "epsDiluted"
OLDEST = "2010-06-30"           # 15 years; 6-Ks before it are mostly PDF or plain text
MAX_REQUESTS = 6000             # a run; backfill_q4_eps_8k.Sec sends at most 5 a second
BUDGET_SECONDS = 1200
JOB_SECONDS = 60 * 60           # of the job's 75 minutes: the steps after this one need the rest
COMPANY_SECONDS = 240           # a company is read in one run or not at all: none is started with less time left
RETRY_DAYS = 120
ROUNDS = 3                      # filings per quarter
EXHIBITS = 3                    # documents per filing
DOCUMENT_BYTES = (15_000, 6_000_000)
FILED_DAYS = (9, 75)            # after the quarter end
MAX_FAILURES = 3                # companies in a row: SEC is not reachable, or answers something else
# The quarter ends whose announcements bear on a fiscal year: its own, those of the year before (whose figures the
# year's announcements repeat) and the nine months of the year after (which repeat this year's)
AROUND = (21, 18, 15, 9, 6, 3, 0, -9)
SAME = 0.002                    # a stored figure and a printed one: rounding to millions
FORMS = ("6-K",)


class Sec(releases.Sec):
    """With a time limit: after it the budget is spent, also in the middle of a company."""

    def __init__(self, user_agent, seconds, **options):
        super().__init__(user_agent, budget=MAX_REQUESTS, **options)
        self.stop = self.clock() + seconds
        open_once = self.opener

        def open_obey_cooldown(request):
            try:
                return open_once(request)
            except HTTPError as error:
                if error.code == 429:
                    raise releases.Forbidden("SEC rate limited; stop this run") from error
                raise
        self.opener = open_obey_cooldown

    def left(self):
        return self.stop - self.clock()

    def get(self, url):
        if self.left() <= 0:
            raise releases.OutOfBudget(url)
        return super().get(url)


def announcements(sec, cik, since, coverage=None):
    """[(filing day, accession, bytes)] of the company's 6-Ks."""
    main = sec.get_json(releases.SUBMISSIONS_URL.format(cik=int(cik)))
    filings = (main or {}).get("filings") or {}
    blocks = [filings.get("recent") or {}]
    for page in filings.get("files") or []:
        if not (isinstance(page.get("filingTo"), str) and page["filingTo"] < since):
            blocks.append(sec.get_json("https://data.sec.gov/submissions/" + page["name"]) or {})
    if coverage is not None and isinstance(main, dict) and str(main.get("cik", "")).zfill(10) == str(cik).zfill(10):
        import filed_interim_owners
        if names := filed_interim_owners.issuer_names(main, cik):
            coverage["issuerNames"] = names
        fields = ("form", "filingDate", "accessionNumber", "reportDate")
        if all(block.get("form") and all(isinstance(block.get(k), list)
               and len(block[k]) == len(block["form"]) for k in fields) for block in blocks):
            all_rows = [row for block in blocks for row in zip(*(block[k] for k in fields), strict=True)]
            bounds = [r[1] for r in all_rows if fin.parse_day(r[1])]
            coverage.update(bounds=(max(since,min(bounds)), max(bounds)) if bounds else None,
                annual={r[3]:r[2] for r in all_rows if r[0] in ("20-F","40-F") and fin.parse_day(r[3])},
                interims=[r[3] or r[1] for r in all_rows if r[0] in ("6-K","6-K/A","10-Q","10-Q/A")])
    return sorted({(day, accession, size or 0) for block in blocks for form, day, accession, size in
                   zip(*(block.get(name) or [] for name in ("form", "filingDate", "accessionNumber", "size")), strict=False)
                   if form in FORMS and day >= since})


def filing_documents(page, *, interim_statement=False):
    """[(path, bytes)] of the readable exhibits and the report itself, from a filing's index page, the largest first."""
    found = []
    for row in announced.ROW.findall(page or ""):
        link = re.search(r'href="(?:/ix\?doc=)?(/Archives/[^"]+\.html?)"', row, re.IGNORECASE)
        cells = [announced.cell_text(raw) for _, raw in announced.CELL.findall(row)]
        if link and cells and any(re.match(r"(EX-99|6-K)", cell) for cell in cells[1:]) and cells[-1].isdecimal():
            size = int(cells[-1])
            if DOCUMENT_BYTES[0] <= size <= DOCUMENT_BYTES[1]:
                # Description and document name often identify the actual interim
                # statement while the large cover/AGM notice is not a statement.
                # Ranking is only for discovery; never accept a figure on this evidence.
                desc = " ".join(cells[:-1]).lower()
                positive = re.search(r"half[- ]?year|interim (?:report|results|statements)|financial statements|(?:h[12]|hy) (?:results|report)", desc)
                nuisance = re.search(r"buy.?back|repurchase|annual general meeting|voting rights|trading update|proxy", desc)
                priority = (2 if nuisance else 0 if positive else 1) if interim_statement else 0
                found.append((priority, link[1], size))
    ordered = [(path, size) for _, path, size in sorted(dict.fromkeys(found), key=lambda item: (item[0], -item[2]))]
    # Under the interim-specific resumable budget inspect remaining eligible
    # documents too. Historical quarterly request limits stay unchanged.
    return ordered if interim_statement else ordered[:EXHIBITS]


def quarter_ends(years):
    return sorted({announced.quarter_end(end, months) for end in years for months in AROUND})


class Reader:
    """The announcements of one company, read on demand and only once."""

    def __init__(self, sec, cik, filings):
        self.sec, self.cik, self.filings, self.pairs, self.eps, self.read = sec, cik, filings, [], [], set()

    def round(self, number, ends):
        """Reads the filing of rank `number` by size after each quarter end."""
        for end in ends:
            low, high = ((end + timedelta(days=days)).isoformat() for days in FILED_DAYS)
            after = sorted((item for item in self.filings if low <= item[0] <= high), key=lambda item: -item[2])
            if len(after) > number and after[number][1] not in self.read:
                day, accession, _ = after[number]
                self.read.add(accession)
                base = releases.ARCHIVE_URL.format(cik=int(self.cik), folder=accession.replace("-", ""))
                for path, _ in filing_documents(self.sec.get_text(f"{base}{accession}-index.htm")):
                    text = self.sec.get_text("https://www.sec.gov" + path)
                    if text:
                        pairs = announced.pairs_of(day, accession + path[path.rfind("/"):], text)
                        self.pairs += pairs
                        self.eps += per_share.readings(pairs, text)


def stored_quarter(document, end):
    """Index of the stored quarter that ended on (about) that day, or None."""
    ends = document["quarterly"].get("end") or []
    return next((i for i, day in enumerate(ends) if abs(fin.days_between(day, end)) <= fin.SAME_PERIOD_DAYS), None)


def value_at(document, name, index):
    column = (document["quarterly"].get("values") or {}).get(name) or []
    return column[index] if index is not None and index < len(column) else None


def open_years(document):
    """[date of the fiscal year end] with both annual figures and a quarter without one of them, newest first."""
    found = []
    for end, _, _ in announced.years_of(document.get("annual") or {"end": []}):
        months = (announced.quarter_end(end, months).isoformat() for months in announced.MONTHS_BEFORE)
        if end.isoformat() >= OLDEST and any(
                value_at(document, name, stored_quarter(document, day)) is None for day in months for name in FIELDS):
            found.append(end)
    return sorted(found, reverse=True)


def mark(document, end):
    """Changes when the stored year or the rules do."""
    year = next(item for item in announced.years_of(document["annual"]) if item[0] == end)
    return zlib.crc32(json.dumps([RULES, year[1], year[2]]).encode())


def due(entry, of, today):
    return not entry or entry.get("of") != of or (today - date.fromisoformat(entry["on"])).days >= RETRY_DAYS


def close(old, value, quarters):
    return abs(old - value) <= max(SAME * abs(value), 2e-4 * abs(quarters[0][1]) + 1)


def agrees(document, quarters):
    """No stored figure of the year differs from the printed ones."""
    for end, *amounts, _ in quarters:
        index = stored_quarter(document, end)
        for name, value in zip(FIELDS, amounts, strict=True):
            old = value_at(document, name, index)
            if old is not None and not close(old, value, quarters):
                return False
    return True


def other_income(document, proven):
    """
    Why the announced net income is not the one of the stored quarters, or None. The stored years of some companies hold
    the profit before minorities (ProfitLoss; JD), which announcements prove just as well, while their stored quarters are
    the owners' profit: filling would mix the two in one series.
    """
    same = other = 0
    for _, quarters in proven.values():
        for end, _, income, _ in quarters:
            index = stored_quarter(document, end)
            old = value_at(document, "netIncome", index)
            receipt = (document["quarterly"].get(COLUMN) or {index: None})[index] if index is not None else None
            if old is not None and "netIncome" not in (receipt or {}).get("fields", ()):
                agreed = close(old, income, quarters)
                same, other = same + agreed, other + (not agreed)
    if other > same:
        return "income-basis-differs"
    whole = "ProfitLoss" in ((document.get("secConcepts") or {}).get("netIncome") or ())
    return "income-basis-unproven" if whole and not same else None


def fill(document, key, proven, now, asked, eps=None):
    """→ (document or None, [(quarter end, fields)], {year end: why not}) of the asked years, whose filings were all read.
    proven: foreign_release_quarters.quarters; its other years only show which net income is stored.
    eps: foreign_release_eps.eps_of. A quarter keeps an EPS it has."""
    sections, filled, refused = fin.read_sections(document), [], {}
    if why := other_income(document, proven):
        return None, [], {end: why for end in proven if end in asked}
    quarterly = [fin.period(p["end"], p["values"], p["src"], p["extra"]) for p in sections["quarterly"]]
    for year, (proof, quarters) in sorted((end, proven[end]) for end in asked if end in proven):
        if not agrees(document, quarters):
            refused[year] = "stored-differs"
            continue
        if any(fin.refuted(document, "quarterly", end, name, value) for end, *amounts, _ in quarters
               for name, value in zip(FIELDS, amounts, strict=True)):
            refused[year] = "refuted"
            continue
        for end, *amounts, printed in quarters:
            target = next((p for p in quarterly if abs(fin.days_between(p["end"], end)) <= fin.SAME_PERIOD_DAYS), None)
            if target is None:
                target = fin.period(end, {}, "sec")
                quarterly.append(target)
            names = {name: value for name, value in zip(FIELDS, amounts, strict=True) if target["values"].get(name) is None}
            value = ((eps or {}).get(year) or {}).get(end)
            if value is not None and target["values"].get(EPS) is None and not fin.refuted(document, "quarterly", end, EPS, value):
                names[EPS] = value
            if not names:
                continue
            target["values"].update(names)
            if target["src"] != "sec":
                target["extra"]["fieldSrc"] = {**(target["extra"].get("fieldSrc") or {}), **dict.fromkeys(names, "sec")}
            before = (target["extra"].get(COLUMN) or {}).get("fields", ())
            target["extra"][COLUMN] = {"proof": proof, "form": "6-K", "fields": sorted({*before, *names}),
                                       **({} if printed else {"subtracted": True})}
            filled.append((target["end"], sorted(names)))
    if not filled:
        return None, [], refused
    quarterly.sort(key=lambda item: item["end"])
    updated = foreign.assemble(document, sections, sections["annual"], quarterly, key, now)
    if not foreign.keeps_stored_values(sections, fin.read_sections(updated)):
        raise ValueError(f"{key}: a stored value would change")
    return updated, filled, refused


def ask_company(sec, cik, document, years):
    """→ (every proven year, {asked year end: why not}, foreign_release_eps.eps_of)."""
    first = min(years)
    ends = quarter_ends(years)
    since = (announced.quarter_end(first, max(AROUND)) + timedelta(days=FILED_DAYS[0])).isoformat()
    filings = announcements(sec, cik, since)
    if not filings:
        return {}, {end.isoformat(): "no-6-K" for end in years}, {}
    reader, asked = Reader(sec, cik, filings), {end.isoformat() for end in years}
    # What could contradict a year (a restated total, a printed fourth quarter) is filed after its end: always read in full
    for number in range(1, ROUNDS):
        reader.round(number, sorted(years))
    for number in range(ROUNDS):
        reader.round(number, ends)
        found, reasons = announced.quarters(document["annual"], reader.pairs)
        missing = asked - set(found)
        if not missing:
            break
        ends = quarter_ends(map(date.fromisoformat, missing))
    return found, {end: reasons[end] for end in missing}, per_share.eps_of(document, found, reader.eps)


def reporter(out, files, key):
    """The document of a quarterly reporting foreign company whose file is not kept by hand, or None."""
    coverage = files.get(key)
    if not isinstance(coverage, dict) or coverage.get("freq") != "quarterly" or coverage.get("state") == "person":
        return None
    state, document = fin.load_document(out / f"{key}.json", key)
    return document if state == "ok" and fin.foreign_filer(document) and document.get("currency") else None


def queue(report, out, ledger, today):
    """[(key, years to ask)] of the quarterly reporters, the largest company first."""
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    files = (index.get(fin.FOREIGN_COVERAGE_KEY) or {}).get("files") or {}
    caps, waiting = market_caps(report), []
    for key in files:
        document = reporter(out, files, key)
        if document is None:
            continue
        known = ledger["items"].get(key) or {}
        years = [end for end in open_years(document) if due(known.get(end.isoformat()), mark(document, end), today)]
        if years:
            waiting.append((key, years))
    ledger["items"] = {key: value for key, value in ledger["items"].items() if key in files}
    return sorted(waiting, key=lambda item: (-caps.get(item[0], 0), item[0]))


def store(out, index, key, document, today):
    write_atomic(str(out / f"{key}.json"), document)
    item = index["items"].get(key) or {}
    item.update(fin.index_item(document, item.get("checkedAt"), item.get("lastListed") or today.isoformat()))
    index["items"][key] = item
    write_atomic(str(out / "index.json"), index)


def apply_receipts(out, ledger, now):
    """Fills what the one-time pass proved → [(key, quarters)], and notes in the ledger what it could not prove."""
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    files = (index.get(fin.FOREIGN_COVERAGE_KEY) or {}).get("files") or {}
    done, book = [], receipts.book()
    for key in sorted({*book["filled"], *book["refused"]}):
        document = reporter(out, files, key)
        if document is None:
            continue
        marks = {end.isoformat(): mark(document, end) for end, _, _ in announced.years_of(document.get("annual") or {"end": []})}
        years = {end.isoformat() for end in open_years(document)}
        items = ledger["items"].get(key) or {}
        for end in years:
            why = receipts.refused(key, end, marks[end])
            if why and (items.get(end) or {}).get("of") != marks[end]:
                items[end] = why
        eps = receipts.eps(key, document)
        without = {year for year, quarters in eps.items()
                   if any(value_at(document, EPS, stored_quarter(document, end)) is None for end in quarters)}
        try:
            updated, filled, _ = fill(document, key, receipts.proven(key, marks.get), now, years | without, eps)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as error:
            print(f"::warning::{key}: stored announcements not applied ({type(error).__name__}); file kept")
            updated = None
        if updated:
            store(out, index, key, updated, now.date())
            done.append((key, filled))
        if items:
            ledger["items"][key] = dict(sorted(items.items()))
    return done


def run(sec, report, out, ledger, save, now):
    """→ ([(key, quarters, years)], reasons of this run, companies left, why it stopped early or None)."""
    today, done, reasons, failures = now.date(), [], Counter(), 0
    waiting = queue(report, out, ledger, today)
    print(f"Foreign quarters from announcements: {len(waiting)} companies with {sum(len(years) for _, years in waiting)} "
          "incomplete years to ask")
    ciks = sec_client.parse_ticker_map(sec.get_json(releases.TICKERS_URL) or {}) if waiting else {}
    if waiting and not ciks:
        return done, reasons, len(waiting), "no ticker list"
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    for at, (key, years) in enumerate(waiting):
        if sec.left() < COMPANY_SECONDS:
            return done, reasons, len(waiting) - at, "budget used"
        document = fin.load_document(out / f"{key}.json", key)[1]
        marks = {end.isoformat(): mark(document, end) for end in years}
        filled, failed = [], None
        try:
            if key not in ciks:
                proven, missing, eps = {}, dict.fromkeys(marks, "no-sec-ticker"), {}
            else:
                proven, missing, eps = ask_company(sec, ciks[key], document, years)
            updated, filled, refused = fill(document, key, proven, now, marks, eps)
            missing.update(refused)
        except releases.OutOfBudget:
            return done, reasons, len(waiting) - at, "budget used"
        except releases.Forbidden:
            return done, reasons, len(waiting) - at, "SEC refused the request (403)"
        except (releases.NetworkError, OSError, http.client.HTTPException) as error:
            failures += 1
            print(f"{key}: announcements not read ({type(error).__name__})")
            if failures >= MAX_FAILURES:
                return done, reasons, len(waiting) - at, f"{failures} companies in a row not read"
            continue
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as error:
            failed, updated = type(error).__name__, None
            missing = dict.fromkeys(marks, "unreadable")
        failures = 0
        if failed:
            print(f"::warning::{key}: unusable announcements ({failed}); file kept")
        if updated:
            store(out, index, key, updated, today)
            done.append((key, filled, sorted({end for end in marks if end not in missing})))
            print(f"{key}: {len(filled)} quarters of {', '.join(end[:4] for end in done[-1][2])}")
        reasons.update(missing.values())
        kept = {end: entry for end, entry in (ledger["items"].get(key) or {}).items() if end not in marks}
        kept.update({end: {"on": today.isoformat(), "why": why, "of": marks[end]} for end, why in missing.items()})
        ledger["items"][key] = dict(sorted(kept.items()))
        save()
    return done, reasons, 0, None


def load_ledger(path):
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ledger = None
    return ledger if isinstance(ledger, dict) and isinstance(ledger.get("items"), dict) else {"version": 1, "items": {}}


def time_left(environ, now):
    """The step's seconds: less than its budget when the steps before it took most of the job."""
    started = environ.get("JOB_STARTED") or ""
    return min(BUDGET_SECONDS, int(started) + JOB_SECONDS - now) if started.isdecimal() else COMPANY_SECONDS


def interim_slice(sec, report, out, ledger, save, now, archive):
    """Use at most one issuer, 48 requests and one company time allowance.
    Restrict the SAME client (including its internal retry counter) and restore
    limits for the historical queue. SEC refusal propagates, never resumes that run.
    """
    old_budget, old_stop = sec.budget, sec.stop
    try:
        sec.budget = min(old_budget, sec.requests + 48)
        # Leave the pre-existing 240 second preflight intact.
        sec.stop = min(old_stop, sec.clock() + COMPANY_SECONDS + 1)
        cadence_release.review_spare(sec, report, out, ledger, save, now, archive=archive)
    except releases.OutOfBudget:
        pass  # no completed issuer, no false success/expiry recorded
    finally:
        sec.budget, sec.stop = old_budget, old_stop


def main(environ):
    agent = (environ.get(sec_client.USER_AGENT_ENV) or "").strip()
    path = Path(environ.get("FOREIGN_RELEASE_LEDGER", LEDGER))
    report = Path(environ.get("ATLAS_REPORT_DIR", "../docs/report"))
    out = Path(environ.get("ATLAS_FINANCIALS_DIR", report / "financials"))
    ledger = load_ledger(path)

    def save():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(str(path), ledger)

    now = datetime.now(UTC).replace(microsecond=0)
    try:
        read = apply_receipts(out, ledger, now)
        save()
        if read:
            print(f"Foreign quarters from the announcements read on {receipts.book()['checkedOn']}: "
                  f"{sum(len(filled) for _, filled in read)} quarters of {len(read)} companies")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"::warning::Stored foreign quarters not applied ({type(error).__name__}); trying again on the next run")
    try:
        halves = interim_receipts.apply(out, now, store)
        if halves:
            print(f"Half-years from the announcements read on {interim_receipts.book()['checkedOn']}: {', '.join(halves)}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"::warning::Stored half-years not applied ({type(error).__name__}); trying again on the next run")
    budget = time_left(environ, time.time())
    if not agent or budget < COMPANY_SECONDS:
        print("Foreign quarters from announcements: "
              + ("no time left in this job" if agent else "SEC_USER_AGENT is not set") + "; SEC not asked")
        return
    sec = Sec(agent, budget)
    try:
        # Reserve one small slice for the largest overdue interim issuer BEFORE the
        # historical quarter queue, which can stay non-empty indefinitely. Both share
        # the same client, request counter, pacing and absolute job deadline.
        archive = sec_client.facts_archive(environ)
        try:
            if sec.left() >= 2 * COMPANY_SECONDS:
                interim_slice(sec, report, out, ledger, save, now, archive)
            done, reasons, left, stopped = run(sec, report, out, ledger, save, now)
            if not stopped and not left and budget < 2 * COMPANY_SECONDS:
                interim_slice(sec, report, out, ledger, save, now, archive)
        finally:
            if archive:
                archive.members.close()
    except Exception as error:  # noqa: BLE001 - the other steps and the publication go on without it
        print(f"::warning::Foreign quarters from announcements stopped ({type(error).__name__}); trying again on the next run")
        return
    save()
    print(f"Foreign quarters from announcements: {sum(len(filled) for _, filled, _ in done)} quarters of {len(done)} companies, "
          f"years without proof {dict(reasons)}, {left} companies still to ask, {sec.requests} requests"
          f"{f', stopped: {stopped}' if stopped else ''}")


if __name__ == "__main__":
    main(os.environ)
