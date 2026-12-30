"""
Fill the empty EPS of US companies that report it per share class, from SEC's quarterly data sets (sec_class_eps).

  python scripts/fill_us_class_eps.py
  Env: SEC_USER_AGENT (nothing is requested without it), ATLAS_REPORT_DIR, US_CLASS_EPS_STORE, RUNNER_TEMP.

Every run reads the data sets it has not read yet, the newest first and as many as fit in the time budget, and keeps only
the per-class facts of listed companies (STORE: about 65 KB a quarter). So the 15-year history is complete after a few
runs, and a newly published quarter is picked up by itself. Then all files are filled from the stored facts, which costs
no request; the cover page of a company's newest report is asked for once a year, before its first cell is filled. A download that fails is tried
again on the next run. The step never fails the job.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import gzip
import os
from pathlib import Path
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

import build_financials as fin
import filed_cashflow_covers as cashflow_covers
from build_valuation_us import read_json, write_atomic
from refresh_sec_eps_gaps import eligible
import sec_class_eps as classes
import sec_client
import recent_revenue_faces as revenue_faces

DATA_URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/{quarter}.zip"
COVER_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/R1.htm"
STORE = "../.cache/us-class-eps.json"
VERSION = 1                     # a new reading rule reads every quarter again
HISTORY_QUARTERS = 61           # 15 years of filings, and the reports of the oldest periods
PATIENCE_DAYS = 14              # the first fill waits this long for data sets that cannot be read
BUDGET_SECONDS = 210            # no data set is begun that would end after this
DOWNLOAD_SECONDS = 120          # one file (60-130 MB)
MAX_COVERS, COVER_SECONDS = 150, 60
COVER_DAYS, COVER_RETRY_DAYS = 365, 30
COVERS_SINCE = "2019-10-01"     # cover pages carry tickers from here on
CHUNK = 1 << 20


class Unusable(RuntimeError):
    """The download is not the whole file."""


def quarters(today):
    """Names of the data sets that can exist, the newest first."""
    index = today.year * 4 + (today.month - 1) // 3
    return [f"{at // 4}q{at % 4 + 1}" for at in range(index - 1, index - 1 - HISTORY_QUARTERS, -1)]


def empty_store():
    return {"version": VERSION, "done": {}, "companies": {}, "newest": {}, "covers": {}, "proven": {}}


def load_store(path):
    store = read_json(path) if path.is_file() else None
    return store if isinstance(store, dict) and store.get("version") == VERSION else empty_store()


def download(url, user_agent, target, opener=urllib.request.urlopen, clock=time.monotonic):
    stop = clock() + DOWNLOAD_SECONDS
    with opener(sec_client.sec_request(url, user_agent, accept="application/zip"), timeout=60) as response, target.open("wb") as out:
        size = int(response.headers.get("Content-Length") or 0)
        while block := response.read(CHUNK):
            out.write(block)
            if clock() > stop:
                raise Unusable("too slow")
    if not size or target.stat().st_size != size:
        raise Unusable(f"{target.stat().st_size} of {size} bytes")


def issuer_sics(quarter):
    """Issuer industry declared in the same SEC dataset we already read, not a name guess."""
    out = {}
    with zipfile.ZipFile(quarter) as archive:
        lines = classes.table(archive, "sub.txt")
        at = {name: i for i, name in enumerate(next(lines))}
        if not {"sic", "cik", "filed", "form"} <= at.keys():
            return out
        for line in lines:
            row = line.decode("utf-8", "replace").rstrip("\r\n").split("\t")
            if row[at["form"]].removesuffix("/A") not in {"10-Q", "10-K", "20-F", "40-F", "6-K"}:
                continue
            cik, sic, filed = (row[at[k]] for k in ("cik", "sic", "filed"))
            if cik.isdigit() and sic.isdigit() and len(sic) == 4:
                out[cik] = max(out.get(cik, ["", ""]), [filed, sic])
    return out


def read_new_quarters(store, ciks, user_agent, now, save, opener=urllib.request.urlopen, clock=time.monotonic,
                      budget=BUDGET_SECONDS):
    """Read the data sets the store does not know → how many. The first real failure ends the run's downloads."""
    stop, read, names = clock() + budget, 0, quarters(now.date())
    slowest = 0
    # The 20-F for many brokers arrives only once per year. Reuse newly read
    # SEC sets first; for a long-established EPS cache populate at most one
    # of the most recent four quarters on an otherwise idle run, never all 15 years.
    unseen = [n for n in names if n not in store["done"]]
    bootstrap = next((n for n in names[:4] if n in store["done"] and not store["done"][n].get("sicRead")), None)
    for name in unseen + ([bootstrap] if bootstrap else []):
        if name == bootstrap and read:
            break
        started = clock()
        if started + slowest >= stop:
            break
        with tempfile.TemporaryDirectory(dir=os.environ.get("RUNNER_TEMP") or None) as folder:
            target = Path(folder) / "quarter.zip"
            try:
                download(DATA_URL.format(quarter=name), user_agent, target, opener, clock)
                # Keep only new issuer-specific totals alongside numbers already read. Never
                # bootstrap or re-download a data set for revenue; class EPS has priority.
                faces = {} if name in names[:6] and name != bootstrap else None
                found, newest = classes.read_quarter(target, ciks, recent_revenue=faces) if name != bootstrap else ({}, {})
                if faces:
                    old = store.get(revenue_faces.CACHE) or {}
                    store[revenue_faces.CACHE] = {k: v for k, v in {**old, name: faces}.items() if k in names[:6]}
                sics = issuer_sics(target)
                # No additional downloads, bootstrap flag or schedule. Eight recent FSDS
                # quarters supplement a small fixed ledger of historical EDGAR filing headers.
                if name in names[:8]:
                    headers = cashflow_covers.from_quarter(target, ciks)
                    if headers:
                        old = store.get(cashflow_covers.CACHE, {})
                        store[cashflow_covers.CACHE] = {
                            k: v for k, v in {**old, name: headers}.items() if k in names[:8]
                        }
            except urllib.error.HTTPError as error:
                error.close()
                if error.code in (403, 404) and name in names[:2]:
                    print(f"SEC data set {name}: not published yet")
                    continue
                print(f"::warning::SEC data set {name} not read (HTTP {error.code}); trying again on the next run")
                break
            except Exception as error:  # noqa: BLE001 - a cut or changed file: the stored statements stay as they are
                print(f"::warning::SEC data set {name} not read ({type(error).__name__}: {error}); trying again on the next run")
                break
        registry = store.setdefault("industrySic", {})
        for cik, receipt in sics.items():
            registry[cik] = max(registry.get(cik, ["", ""]), receipt)
        if name == bootstrap:
            # Don't change when the EPS data were read or how many companies it yielded.
            store["done"][name]["sicRead"] = True
            save()
            break
        for cik, filings in found.items():
            store["companies"].setdefault(str(cik), {}).update(filings)
        for cik, report in newest.items():
            store["newest"][str(cik)] = max(store["newest"].get(str(cik), ["", ""]), report)
        store["done"][name] = {"on": now.date().isoformat(), "companies": len(found), "sicRead": True}
        save()
        read += 1
        slowest = max(slowest, clock() - started)
    return read


def fetch_text(client, url):
    status, body = client._request(url)
    if status != 200:
        raise sec_client.FetchError(f"HTTP {status} for {url}", status)
    return (gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body).decode("utf-8", "replace")


def cover_page(client, cik, report):
    """The securities on the cover page of the company's newest report ([filed, accession]); no rows when it lists none."""
    if not report or report[0] < COVERS_SINCE:
        return {"rows": []}
    try:
        html = fetch_text(client, COVER_URL.format(cik=int(cik), accession=report[1].replace("-", "")))
    except sec_client.FetchError as error:
        if error.status != 404:
            raise
        html = ""
    return {"accession": report[1], "rows": classes.parse_cover(html)}


def cover_due(entry, today):
    checked = fin.parse_day((entry or {}).get("on"))
    return not checked or (today - checked).days >= (COVER_DAYS if entry.get("rows") else COVER_RETRY_DAYS)


def company_files(out, ciks_of):
    """{cik: [ticker]} of the stored files."""
    found = {}
    for path in sorted(out.glob("*.json")):
        if path.stem in ciks_of and path.stem not in fin.FOREIGN_MANUAL:
            found.setdefault(str(int(ciks_of[path.stem])), []).append(path.stem)
    return found


def fill_company(out, symbols, filings, cover, now, proven, unlisted=False):
    """
    → (cells filled, Counter of reasons, whether the cover page has to be asked first). unlisted: no cover page was
    asked for yet, so nothing is written that rests on equal figures alone (a file can hold another class's EPS).
    """
    documents = []
    for symbol in symbols:
        state, document = fin.load_document(out / f"{symbol}.json", symbol)
        if state == "ok" and eligible(document, symbol):
            documents.append(document)
    filled, reasons = [], Counter()
    if not documents:
        return filled, reasons, False
    single = classes.one_line(documents, filings, any(classes.ONE_LINE in proven.get(symbol, ()) for symbol in symbols))
    results = [(document["symbol"], *classes.fill(document, filings, cover, len(symbols), single, proven.get(document["symbol"])))
               for document in documents]
    if unlisted and any(cells or {"class-unproven", "classes-differ"} & set(held.values()) for _, _, cells, held in results):
        return filled, reasons, True
    for symbol, updated, cells, held in results:
        reasons.update(held.values())
        if updated:
            updated["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            write_atomic(str(out / f"{symbol}.json"), updated)
            filled += [(symbol, *cell) for cell in cells]
            classes.remember(proven, symbol, cells, single)
    return filled, reasons, False


def fill_files(store, out, ciks_of, now, client=None, clock=time.monotonic):
    """Fill every stored file from the facts → ([cells], reasons). client: asks for missing cover pages."""
    files, cells, reasons = company_files(out, ciks_of), [], {}

    def one(cik, unlisted=False):
        """→ whether the company waits for its cover page."""
        cover = (store["covers"].get(cik) or {}).get("rows")
        try:
            filled, reasons[cik], waits = fill_company(out, files[cik], store["companies"][cik], cover, now, store["proven"], unlisted)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as error:
            print(f"::warning::{'/'.join(files[cik])}: class EPS not used ({type(error).__name__}); file kept")
            return False
        cells.extend(filled)
        return waits

    def due(cik):
        return client is not None and cover_due(store["covers"].get(cik), now.date())

    waiting = [cik for cik in sorted(set(files) & set(store["companies"])) if one(cik, unlisted=due(cik))]
    stop, failed = clock() + COVER_SECONDS, 0
    for number, cik in enumerate(waiting):
        if number >= MAX_COVERS or clock() >= stop or failed >= 3:
            print(f"SEC class EPS: {len(waiting) - number} cover pages left for the next run")
            break
        try:
            cover = cover_page(client, cik, store["newest"].get(cik))
        except sec_client.FetchError as error:
            print(f"::warning::SEC class EPS: cover page of {'/'.join(files[cik])} not read ({error}); trying again on the next run")
            failed += 1
            continue
        store["covers"][cik] = {"on": now.date().isoformat(), **cover}
        one(cik)
    return cells, sum(reasons.values(), Counter())


def run(out, path, now, client, ciks_of, opener=urllib.request.urlopen, clock=time.monotonic, budget=BUDGET_SECONDS):
    started = clock()
    store = load_store(path)

    def save():
        write_atomic(str(path), store)

    read = read_new_quarters(store, {int(cik) for cik in ciks_of.values()}, client.user_agent, now, save, opener, clock, budget)
    oldest = (now.date() - timedelta(days=366 * 16)).isoformat()
    for cik in list(store["companies"]):        # filings no stored period needs any more
        kept = {name: filing for name, filing in store["companies"][cik].items() if filing["filed"] >= oldest}
        store["companies"][cik] = kept
        if not kept:
            del store["companies"][cik]
    cells, reasons = [], Counter()
    names = quarters(now.date())
    left = sum(name not in store["done"] for name in names)
    # Older reports can show a split or a wrong tag, and a filled cell stays: the first fill waits for the whole history
    # (the two newest sets may not be published yet), but not for ever for one that cannot be read
    begun = min((fin.parse_day(entry["on"]) for entry in store["done"].values()), default=now.date())
    if any(name not in store["done"] for name in names[2:]) and (now.date() - begun).days < PATIENCE_DAYS:
        save()
        print(f"SEC class EPS: {read} data sets read, {left} to go before the first fill; {clock() - started:.0f} s")
        return cells, reasons
    try:
        cells, reasons = fill_files(store, out, ciks_of, now, client, clock)
    finally:
        save()
    print(f"SEC class EPS: {read} data sets read, {left} to go; {len(cells)} cells in {len({cell[0] for cell in cells})} files; "
          f"left empty: {dict(reasons.most_common())}; {path.stat().st_size / 1e6:.1f} MB; {clock() - started:.0f} s")
    return cells, reasons


def main(environ):
    if not (environ.get(sec_client.USER_AGENT_ENV) or "").strip():
        print("SEC class EPS: no contact set, nothing requested")
        return
    report = Path(environ.get("ATLAS_REPORT_DIR", "../docs/report"))
    out = Path(environ.get("ATLAS_FINANCIALS_DIR", report / "financials"))
    path = Path(environ.get("US_CLASS_EPS_STORE", STORE))
    try:
        client = sec_client.SecClient(sec_client.resolve_user_agent(environ), backoff=(), stop_on_forbidden=True)
        run(out, path, datetime.now(timezone.utc), client, client.ticker_map())
    except Exception as error:  # noqa: BLE001 - an extra source: the other steps and the publication go on without it
        print(f"::warning::SEC class EPS stopped ({type(error).__name__}: {error}); trying again on the next run")


if __name__ == "__main__":
    main(os.environ)
