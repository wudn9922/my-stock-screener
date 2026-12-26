"""An additional bounded lane of the existing US rotation. No archive => no network fan-out.

Index cursors survive fresh runners; old outcomes expire. Production and offline replay share run().
"""

import argparse
import json
import os
import time
import zlib
from collections import Counter
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import filed_quarter_recovery as recovery
import filed_quarter_sources as src
import sec_client
from build_financials import SEC_MARKET_ROTATION_KEY
from build_valuation_us import write_atomic
from refresh_sec_eps_gaps import eligible

KEY = "usQuarterRecovery"
NET, ISSUERS, LP_ISSUERS, SECONDS = 16, 8, 160, 90
ROOT = Path(__file__).resolve().parents[2]
SIG = tuple(x.encode() for tags in src.LP.values() for x in tags)


class Stop(Exception):
    """Do not advance the interrupted issuer or create a negative filing receipt."""


class Source:
    def __init__(
        self, cache=None, *, fetch=urlopen, clock=time.monotonic, sleep=time.sleep, seconds=SECONDS, user_agent=None
    ):
        self.cache, self.fetch, self.clock, self.sleep = cache, fetch, clock, sleep
        self.deadline, self.next, self.n = clock() + seconds, 0, 0
        self.memo, self.held, self.not_before = {}, False, 0
        try:
            self.ua = user_agent if user_agent else (None if cache else sec_client.resolve_user_agent(os.environ))
        except sec_client.UserAgentError:
            self.ua, self.held = None, True  # no declared contact: local bulk facts only

    def hold(self, headers):
        self.held = True
        hint = (headers or {}).get("Retry-After")
        if hint:
            try:
                until = time.time() + int(hint) if str(hint).isdigit() else parsedate_to_datetime(hint).timestamp()
                self.not_before = max(self.not_before, int(until))
            except (TypeError, ValueError, OverflowError):
                pass  # Still stop for the whole run even if the server did not give a usable deadline.
        raise Stop("source-hold")

    def get(self, name, url, mime):
        if name in self.memo:
            return self.memo[name]
        if self.cache is not None:  # strictly offline: nothing is ever downloaded
            path = self.cache / name
            if path.is_file() and path.stat().st_size <= src.LIMIT:
                return path.read_bytes()
            return None
        if self.held:
            raise Stop("source-hold")
        if self.n >= NET or self.clock() + max(0, self.next - self.clock()) + 2 >= self.deadline:
            raise Stop("budget")
        self.sleep(max(0, self.next - self.clock()))
        self.next = self.clock() + 1.05  # slower than one request/s; source-wide refusal stops immediately
        self.n += 1
        try:
            request = sec_client.sec_request(url, self.ua, mime)
            request.remove_header("Accept-encoding")  # no unbounded decompression
            with self.fetch(request, timeout=min(12, self.deadline - self.clock())) as response:
                data = response.read(src.LIMIT + 1)
                if response.headers.get("Retry-After"):
                    self.hold(response.headers)
                if len(data) > src.LIMIT:
                    return None
        except HTTPError as exc:
            if exc.code in (403, 429) or exc.headers.get("Retry-After"):
                self.hold(exc.headers)
            if exc.code != 404:
                raise Stop("source-pending") from exc
            data = None
        except (URLError, OSError, TimeoutError) as exc:
            raise Stop("source-pending") from exc
        self.memo[name] = data
        return data

    def listing(self, cik):
        raw = self.get(f"sub-{cik}", f"https://data.sec.gov/submissions/CIK{cik:010d}.json", "application/json")
        try:
            return src.Listing(json.loads(raw) if raw else None, cik)
        except (TypeError, ValueError):
            return src.Listing(None, cik)

    def original(self, f):
        return self.get(f.accession + ".xml", f.url(True), "application/xml")


class ClassCheck:
    """SEC cover class *at the economic period and at the source filing*, not just a unique ticker in today's map."""

    def __init__(self, source, cik, key, certificates):
        self.source, self.cik, self.key = source, cik, key
        self.filings, self.by_end, self.certificates = None, {}, certificates

    def issuer_class(self, filing):
        key = f"{self.cik}/{self.key}/{filing.accession}"
        cached = self.certificates.get(key)
        if isinstance(cached, bool):
            return cached
        if not self.source.cache and src.day(cached) and src.day(cached) > date.today():
            return False  # unreadable earlier; not a class determination or a permanent stop
        if not self.source.cache and (self.source.held or self.source.n >= 4):
            return False  # reserve at least twelve live requests for other lanes
        blob = self.source.original(filing)
        result = src.common_lp_symbol(blob, filing, self.key)
        if result is not None:
            # A validated immutable original can confirm or rule out the class. A failed fetch cannot.
            self.certificates[key] = result
        elif not self.source.cache:
            # An old EDGAR instance may be 404. Don't burn every slot on it for each subsequent
            # issuer visit: recheck quarterly while letting other filed periods progress.
            self.certificates[key] = (date.today() + timedelta(days=90)).isoformat()
        if len(self.certificates) > 512:
            del self.certificates[next(iter(self.certificates))]
        return bool(result)

    def __call__(self, fact):
        if self.filings is None:
            if not self.source.cache and (self.source.held or self.source.n >= 4):
                return None
            listed = self.source.listing(self.cik)
            self.filings = {f.accession: f for f in listed.rows if listed.valid and src.PRIMARY.fullmatch(f.primary)}
            for f in listed.rows:
                self.by_end.setdefault(f.end, []).append(f)
        f = self.filings.get(fact.accession)
        if not f or f.form != fact.form or f.filed != fact.filed or not self.issuer_class(f):
            return None
        period = f
        if f.end != fact.end:
            options = self.by_end.get(fact.end) or []
            if len(options) != 1 or options[0].form not in ("10-Q", "10-K"):
                return None  # no original or amendment/transition; cannot carry predecessor units across
            period = options[0]
            if period.accession not in self.filings or not self.issuer_class(period):
                return None
        return {
            "symbol": self.key,
            "securityClass": "common-partnership-units",
            "classSource": f.url(),
            "periodClassSource": period.url(),
            "periodClassAccession": period.accession,
        }


def cycle(values, after):
    values = sorted(values)
    return [v for v in values if v > after] + [v for v in values if v <= after]


def run(directory, archive, mapping, source, today, *, all_issuers=False, diagnostics=None):
    index_path = directory / "index.json"
    index = json.loads(index_path.read_bytes())
    state = index.get(KEY) or {}
    next_state = {**state, "version": 1}
    certificates = dict(state.get("unitClassProofsV1") or {})
    earlier = index.get(SEC_MARKET_ROTATION_KEY) or {}
    held_today = source.cache is None and (
        float(state.get("notBefore", 0)) > time.time()
        or earlier.get("checkedOn") == today.isoformat()
        and earlier.get("status") == "source-hold"
    )
    if held_today:
        source.held = True
    elif "notBefore" in next_state:
        del next_state["notBefore"]
    can_check = source.cache is not None or source.clock() < source.deadline
    if not archive or not can_check:
        return {"unavailable": 1}
    symbols, needed = {}, set()
    multiple = Counter(mapping.values())
    for path in sorted(directory.glob("*.json")):
        key = path.stem
        cik = mapping.get(key)
        if not cik:
            continue
        try:
            doc = json.loads(path.read_bytes())
        except (ValueError, OSError):
            continue
        if not eligible(doc, key):
            continue
        symbols[key] = path
        if recovery.holes(doc) or recovery.wrong_scope_candidates(doc):
            needed.add(key)
    totals, changed_symbols, quarter_symbols, lp_symbols = Counter(), set(), set(), set()
    # Separate finite local/HTTP work. The local lane also audits direct-vs-YTD revenue in all recent US statements.
    for lane, candidates, cap in (("units", symbols, LP_ISSUERS), ("periods", needed, ISSUERS)):
        ordered = cycle(candidates, state.get(lane, ""))
        local_until = min(source.deadline, source.clock() + 42)
        for key in ordered if all_issuers else ordered[:cap]:
            if not all_issuers and lane == "units" and source.clock() >= local_until:
                break
            if not all_issuers and source.clock() + 2 >= source.deadline:
                break
            path, cik = symbols[key], int(mapping[key])
            doc = json.loads(path.read_bytes())
            before = json.dumps(doc, sort_keys=True)
            facts = None
            counters = Counter()
            reasons = {}
            try:
                if lane == "units":
                    name = f"CIK{cik:010d}.json"
                    if name in archive.names:
                        buf = archive.members.read(name)
                        is_lp = any(tag in buf for tag in SIG)
                        if is_lp or recovery.potential_duration(doc):
                            payload = json.loads(buf)
                            raw = (payload.get("facts") or {}).get("us-gaap") or {}
                            # Only these tags can explain a stored direct/YTD mismatch. Other hundreds of
                            # thousands of issuer facts do not need numeric or date conversion.
                            relevant = raw if is_lp else {k: raw[k] for k in src.AMOUNTS["revenue"] if k in raw}
                            facts = src.company_facts({"cik": payload.get("cik"), "facts": {"us-gaap": relevant}}, cik)
                            counters["durationCorrections"] += recovery.correct_duration(doc, facts, cik)
                        if is_lp:
                            verify = ClassCheck(source, cik, key, certificates)
                            n = recovery.supplement_units(doc, facts, verify)
                            counters["unitCells"] += n
                            if n:
                                lp_symbols.add(key)
                else:
                    facts = src.company_facts(archive.company_facts(cik), cik)
                    multi = multiple[mapping[key]] > 1
                    if held_today and not recovery.local_complete(doc, facts, cik, multi):
                        raise Stop("source-hold")
                    listing = (
                        src.Listing(None, cik)
                        if recovery.local_complete(doc, facts, cik, multi)
                        else source.listing(cik)
                    )
                    counters, reasons, absence = recovery.recover(doc, facts, listing, source.original, multi, cik)
                    if counters["quarters"]:
                        quarter_symbols.add(key)
                        added_units = recovery.supplement_units(doc, facts, ClassCheck(source, cik, key, certificates))
                        if added_units:
                            counters["unitCells"] += added_units
                            lp_symbols.add(key)
                    # Only verified negatives persist. Older receipts are removed when an issuer actually files.
                    if listing.valid:
                        old = doc.get("secAbsentPeriods") or {}
                        current = {
                            **{
                                k: v
                                for k, v in old.items()
                                if k not in reasons and k in {f"q:{a[0]}/{b[0]}" for a, b in recovery.holes(doc)}
                            },
                            **absence,
                        }
                        if current:
                            doc["secAbsentPeriods"] = current
                        elif "secAbsentPeriods" in doc:
                            del doc["secAbsentPeriods"]
                    if diagnostics is not None:
                        diagnostics[key] = {"counts": dict(+counters), "reasons": reasons}
            except Stop as stop:
                if source.not_before:
                    next_state["notBefore"] = source.not_before
                if str(stop) == "source-pending" and not all_issuers:
                    next_state[lane] = key  # rotates back; do not let one 5xx starve other issuers
                totals[str(stop)] += 1
                break
            except (OSError, BadZipFile, zlib.error, ValueError, ParseError):
                # Failed parsing/ZIP is not a negative answer, and no partial file is published.
                totals["unreadable"] += 1
                continue
            if before != json.dumps(doc, sort_keys=True):
                write_atomic(str(path), doc)
                changed_symbols.add(key)
            if lane == "periods" and (entry := ((index.get("usSecGaps") or {}).get("items") or {}).get(key)):
                # Keep other fields/older periods. Do not present an already filled or not-yet-checked gap as absent.
                remaining = {f"q:{a[0]}/{b[0]}" for a, b in recovery.holes(doc)}
                groups = {
                    code: [
                        t
                        for t in targets
                        if not (
                            t.startswith("q:")
                            and "/" in t
                            and t.split("/")[-1] >= recovery.START
                            and (t not in remaining or t in reasons)
                        )
                    ]
                    for code, targets in (entry.get("gaps") or {}).items()
                }
                for t, code in reasons.items():
                    if t in remaining:
                        groups.setdefault(code, []).append(t)
                entry["gaps"] = {c: sorted(set(ts)) for c, ts in groups.items() if ts}
            totals.update(counters)
            if not all_issuers:
                next_state[lane] = key
    if not all_issuers:
        if certificates:
            next_state["unitClassProofsV1"] = certificates
        index[KEY] = next_state
    if json.loads(index_path.read_bytes()) != index:
        write_atomic(str(index_path), index)
    return {
        **dict(+totals),
        "changedSymbols": len(changed_symbols),
        "quarterSymbols": len(quarter_symbols),
        "unitSymbols": len(lp_symbols),
        "sampledUniverse": len(symbols),
        "scopeSymbols": len(needed),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "docs/report/financials")
    parser.add_argument("--archive", type=Path, default=os.environ.get("SEC_FACTS_ARCHIVE"))
    parser.add_argument("--tickers", type=Path, default=os.environ.get("ATLAS_GROSS_TICKER_FILE"))
    parser.add_argument("--offline-cache", type=Path)
    parser.add_argument("--replay-all", action="store_true", help="only permitted without HTTP")
    parser.add_argument("--diagnostics", type=Path, help="optional offline reason list")
    args = parser.parse_args()
    if args.replay_all and args.offline_cache is None:
        parser.error("--replay-all requires an offline cache")
    if args.diagnostics and not args.offline_cache:
        parser.error("--diagnostics requires offline replay")
    if not args.archive or not args.archive.is_file() or not args.tickers or not args.tickers.is_file():
        print("已排隊：SEC 整包檔或已核對的代號名單未就緒")
        return
    start = float(os.environ.get("JOB_STARTED") or time.time())
    seconds = min(SECONDS, start + 60 * 60 - time.time())
    if not args.offline_cache and seconds < 4:
        print("已排隊：本輪工作沒有剩餘時間")
        return
    raw = json.loads(args.tickers.read_bytes())
    mapping = sec_client.parse_ticker_map(raw)
    source = Source(args.offline_cache, seconds=seconds)
    archive = sec_client.FactsArchive(args.archive)
    why = {}
    try:
        result = run(args.dir, archive, mapping, source, date.today(), all_issuers=args.replay_all, diagnostics=why)
    finally:
        archive.members.close()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if args.diagnostics:
        args.diagnostics.write_text(json.dumps(why, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
