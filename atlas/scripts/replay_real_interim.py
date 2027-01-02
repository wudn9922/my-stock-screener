"""Offline end-to-end 6-K review using the owner's real source pack.

First fetch the pack ref outside this program, then run from the repository:
  python atlas/scripts/replay_real_interim.py --pack-ref FETCH_HEAD \
    --submissions /path/to/submissions.zip --as-of 2027-01-02
Or supply --pack-dir /path/to/extracted-pack instead. Git object reads disable
network protocols and lazy fetch. --reports defaults to docs/report/financials.
A source pack lists 6-Ks, selected directory entries and original bodies
with byte counts and SHA-256. An omitted directory or body is recorded as
unavailable in the pack, not as an unfiled report. It has no document-type/description metadata, so the offline
index contains only the supplied paths, lengths and a neutral 6-K type.
No network, report publication, or changes to the original financials.
The submissions archive can be a compact subset containing the authentic
20-F/40-F fiscal anchors (CIK JSON schema); without it, only annual receipts
with a known form, currency and accounting basis in existing files are used.
Operator-managed issuers and issuers outside foreign coverage stay excluded.
The real production reviewer and writer run in a temporary copy, then replay
independently from a clean cursor to prove that a second run changes nothing.
One JSON result per issuer (including all added cells, receipts and reasons).
Optional --candidate-cells adds literal/inline evidence for independently
auditing proposals; an unverified candidate is never a saved financial value.
"""

import argparse
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import audit_filed_interim
import build_financials as fin
import filed_cadence_release as review
import filed_interim_owners
import fill_foreign_release_quarters as lane

REQUEST_LIMIT = 48
SEC = "https://www.sec.gov"
ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
SYMBOL = re.compile(r"[A-Z0-9.-]{1,32}")


def file_reader(root):
    def read(name):
        return (root / name).read_bytes()

    return read


def git_reader(repo, ref):
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
    command = ["git", "-C", str(repo), "-c", "protocol.allow=never"]
    rev = subprocess.check_output(
        [*command, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
        env=env,
        text=True,
    ).strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", rev):
        raise ValueError("invalid pack commit")

    def read(name):
        return subprocess.check_output([*command, "show", rev + ":" + name], env=env)

    return read, rev


def directory_url(cik, acc):
    return (
        f"{SEC}/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
    )


def validate_document_url(cik, acc, url):
    return isinstance(url, str) and re.fullmatch(
        rf"{SEC.replace('.', r'\.')}/Archives/edgar/data/{int(cik)}/"
        rf"{acc.replace('-', '')}/[\w.-]+\.html?",
        url,
        re.ASCII | re.IGNORECASE,
    )


def checked_day(raw):
    if not isinstance(raw, str) or date.fromisoformat(raw).isoformat() != raw:
        raise ValueError("invalid filing date")
    return raw


def load_pack(read):
    issuers = json.loads(read("filings.json"))
    manifest = json.loads(read("manifest.json"))
    rows_by_issuer, catalogs = {}, {}
    bodies, missing = defaultdict(dict), {}
    for symbol, issuer in issuers.items():
        cik = issuer["cik"]
        if (
            not SYMBOL.fullmatch(symbol)
            or not re.fullmatch(r"\d{10}", cik)
            or not int(cik)
        ):
            raise ValueError("invalid issuer identity")
        filings = {}
        for filed, form, accession, size in issuer["sixK"]:
            checked_day(filed)
            if (
                form not in ("6-K", "6-K/A")
                or not ACC.fullmatch(accession)
                or not isinstance(size, int)
                or size <= 0
                or accession in filings
            ):
                raise ValueError("malformed filing row")
            filings[accession] = (filed, accession, size)
        eligible = {entry[2] for entry in issuer["sixK"] if entry[1] in lane.FORMS}
        rows_by_issuer[symbol] = sorted(
            r for acc, r in filings.items() if acc in eligible
        )
        docs = {}
        for row in issuer["documents"]:
            acc, url, size = (row[k] for k in ("accession", "url", "bytes"))
            if (
                acc not in filings
                or row["filed"] != filings[acc][0]
                or not validate_document_url(cik, acc, url)
                or not isinstance(size, int)
                or size <= 0
                or url in docs
            ):
                raise ValueError("filing directory entry does not match issuer")
            docs[url] = row
        catalogs[symbol] = docs
        missing[symbol] = {
            "listed6K": len(filings),
            "eligible6K": len(eligible),
            "directoryEntries": len(docs),
            "directoriesAvailable": len({r["accession"] for r in docs.values()}),
        }
    seen = set()
    for entry in manifest:
        symbol, url, name, digest = (
            entry[key] for key in ("symbol", "url", "path", "sha256")
        )
        catalog = catalogs.get(symbol, {})
        row = catalog.get(url)
        if (
            row is None
            or any(entry[key] != row[key] for key in ("filed", "accession", "bytes"))
            or not re.fullmatch(r"html/[\w.-]+\.html?\.gz", name, re.ASCII)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or name in seen
            or url in bodies[symbol]
        ):
            raise ValueError("manifest entry does not match supplied directory")
        seen.add(name)
        raw = gzip.decompress(read(name))
        if len(raw) != entry["bytes"] or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("manifest byte length or SHA-256 mismatch: " + name)
        bodies[symbol][url] = raw
    for symbol in issuers:
        missing[symbol]["verifiedBodies"] = len(bodies[symbol])
    return issuers, rows_by_issuer, catalogs, bodies, missing


class OfflineSec:
    """The same reader consumes index/exhibit responses, but only from this pack."""

    def __init__(self, cik, catalog, bodies):
        self.cik = cik
        self.budget = REQUEST_LIMIT
        self.requests = 0
        self.events = []
        self.bodies = bodies
        index = defaultdict(list)
        self.known = set(catalog)
        for url, row in catalog.items():
            index[directory_url(cik, row["accession"])].append(
                '<tr><td>1</td><td></td><td><a href="'
                + html.escape(url.removeprefix(SEC), quote=True)
                + '">'
                + html.escape(url.rsplit("/", 1)[-1])
                + "</a></td><td>6-K</td><td>"
                + str(row["bytes"])
                + "</td></tr>"
            )
        self.directories = {
            url: "<table>" + "".join(rows) + "</table>" for url, rows in index.items()
        }
        self.stop = lane.COMPANY_SECONDS

    def clock(self):
        return 0

    def left(self):
        return self.stop - self.clock()

    def get_text(self, url):
        if self.requests >= self.budget:
            raise lane.releases.OutOfBudget(url)
        prefix = f"{SEC}/Archives/edgar/data/{int(self.cik)}/"
        if not url.startswith(prefix) or not re.fullmatch(
            r"\d{18}/[\w.-]+\.html?", url.removeprefix(prefix), re.ASCII
        ):
            raise ValueError("offline reader rejected an unapproved URL")
        self.requests += 1
        if url in self.directories:
            payload, outcome = self.directories[url], "directory"
        elif url in self.bodies:
            payload, outcome = self.bodies[url].decode("utf-8", "replace"), "body"
        else:
            payload, outcome = (
                None,
                (
                    "body-not-in-pack"
                    if url in self.known or not url.endswith("-index.htm")
                    else "directory-not-in-pack"
                ),
            )
        self.events.append({"url": url, "result": outcome})
        return payload


def saved_annual_ends(doc, asof):
    """No unverified stored fiscal labels may substitute for filed annual receipts."""
    annual = doc.get("annual") or {}
    anchors = {}
    for end, receipt in zip(
        annual.get("end", ()), annual.get("secPeriodReceipt", ()), strict=False
    ):
        if (
            isinstance(receipt, dict)
            and receipt.get("end") == end
            and receipt.get("currency") == doc["currency"]
            and receipt.get("form") in ("20-F", "40-F")
            and receipt.get("standard") in ("IFRS", "US GAAP")
            and ACC.fullmatch(receipt.get("accn") or "")
            and fin.parse_day(receipt.get("filed"))
            and end <= receipt["filed"] <= asof
        ):
            anchors[end] = receipt["accn"]
    return anchors


def cells(doc):
    result = {}
    for section in ("annual", "quarterly", "halfYear", "semiannual"):
        rows, _ = fin.read_section(doc.get(section))
        for row in rows:
            for name, value in row["values"].items():
                key = (section, row["end"], name)
                if key in result:
                    raise ValueError("duplicate date and field in financial file")
                result[key] = value
    return result


def added_values(before, after):
    old = cells(before)
    new = cells(after)
    drift = [
        (key, value, new.get(key))
        for key, value in old.items()
        if new.get(key) != value
    ]
    if drift:
        raise ValueError(
            f"replay changed or removed previously stored values: {drift[:8]}"
        )
    changes = []
    for section in ("quarterly", "halfYear"):
        a = after.get(section) or {}
        b = before.get(section) or {}
        for i, end in enumerate(a.get("end", ())):
            old_i = b.get("end", ()).index(end) if end in b.get("end", ()) else None
            for column in ("filedInterim", "reportedPerShare"):
                now = (a.get(column) or [None] * len(a["end"]))[i] or {}
                prior = (
                    ((b.get(column) or [None] * len(b["end"]))[old_i] or {})
                    if old_i is not None
                    else {}
                )
                for field, proof in now.items():
                    if field not in prior:
                        changes.append(
                            {
                                "section": section,
                                "end": end,
                                "field": field,
                                "previous": old.get((section, end, field)),
                                "value": new.get((section, end, field)),
                                "evidence": proof,
                            }
                        )
                    elif prior[field] != proof:
                        raise ValueError("prior receipt changed")
    # Inline-XBRL and other existing proof lanes need not use a table receipt.
    recorded = {(r["section"], r["end"], r["field"]) for r in changes}
    for key, value in sorted(new.items()):
        if key not in old and key not in recorded:
            section, end, field = key
            change = {
                "section": section,
                "end": end,
                "field": field,
                "previous": None,
                "value": value,
            }
            sec = after[section]
            idx = sec["end"].index(end)
            receipt = (sec.get("secPeriodReceipt") or [None] * len(sec["end"]))[
                idx
            ] or {}
            proof = (receipt.get("fields") or {}).get(field)
            if proof:
                change["evidence"] = {
                    **proof,
                    "standard": receipt.get("standard"),
                    "currency": receipt.get("currency"),
                    **(
                        {"epsBasis": receipt.get("epsBasis")}
                        if field.startswith("eps")
                        else {}
                    ),
                }
            changes.append(change)
    return changes


def run_pass(out, symbol, cik, rows, catalog, bodies, annual, asof, *, issuer_names=(), candidates=False):
    """Reset the ledger each replay; do not mistake a retained cursor for idempotence."""
    status, initial = fin.load_document(out / f"{symbol}.json", symbol)
    if status != "ok":
        raise ValueError(f"{symbol}: invalid financial file during replay")
    doc = initial
    state, events, round_requests = {}, [], []
    meta = json.loads((out / "index.json").read_text())
    if not annual:
        state = {"complete": True, "tableReasons": {"no-verified-annual-anchor": 1}}
    else:
        # A round mimics the existing nightly issuer slice. The offline driver can
        # advance many slices, never increase the limit of any online slice.
        for _ in range(2 * len(rows) + 4):
            sec = OfflineSec(cik, catalog, bodies)
            previous = json.dumps(state, sort_keys=True)
            updated, state = review.review_issuer(
                sec, cik, rows, doc, annual, asof, state, issuer_names=issuer_names
            )
            events.extend(sec.events)
            round_requests.append(sec.requests)
            if sec.requests > REQUEST_LIMIT:
                raise AssertionError("issuer slice exceeded existing request cap")
            if updated is not None and updated != doc:
                added_values(doc, updated)
                lane.store(out, meta, symbol, updated, asof)
                doc = fin.load_document(out / f"{symbol}.json", symbol)[1]
                if doc != updated:
                    raise ValueError(
                        "production writer did not preserve projected document"
                    )
            if state.get("complete"):
                break
            if json.dumps(state, sort_keys=True) == previous:
                raise RuntimeError(f"{symbol}: continuation cursor did not advance")
        else:
            raise RuntimeError(f"{symbol}: continuation never completed")
    changes = added_values(initial, doc)
    read_urls = {e["url"] for e in events if e["result"] == "body"}
    for change in changes:
        proof = change.get("evidence")
        if not proof:
            continue
        accession = proof.get("accession") or proof.get("accn")
        if accession and ACC.fullmatch(accession):
            proof["readDocuments"] = sorted(
                url for url in read_urls if f"/{accession.replace('-', '')}/" in url
            )
    return {
        "changes": changes,
        **({"candidateCells": state.get("cells", []), "secIssuerNames": issuer_names} if candidates else {}),
        "reasons": state.get("tableReasons", {}),
        "stateReason": state.get("reason"),
        "unreadFilings": state.get("unread", {}),
        "roundRequests": round_requests,
        "requests": dict(Counter(e["result"] for e in events)),
        "documentsRead": sorted({e["url"] for e in events if e["result"] == "body"}),
        "attempts": events,
    }


def replay_symbol(out, symbol, issuer, rows, catalog, bodies, annual, asof, *, issuer_names=(), candidates=False):
    path = out / (symbol + ".json")
    initial = path.read_bytes()
    result = run_pass(out, symbol, issuer["cik"], rows, catalog, bodies, annual, asof, issuer_names=issuer_names, candidates=candidates)
    first_bytes = path.read_bytes()
    first_index = (out / "index.json").read_bytes()
    repeat = run_pass(out, symbol, issuer["cik"], rows, catalog, bodies, annual, asof, issuer_names=issuer_names)
    if (
        repeat["changes"]
        or path.read_bytes() != first_bytes
        or (out / "index.json").read_bytes() != first_index
    ):
        raise AssertionError(f"{symbol}: second replay changed the file or index")
    result.update(
        annualAnchors=annual,
        beforeBytes=len(initial),
        afterBytes=len(first_bytes),
        repeatChanges=0,
        repeatRoundRequests=repeat["roundRequests"],
        repeatFileUnchanged=True,
    )
    return result


def drive(pack, report, asof, submissions=None, selected=None, *, candidates=False):
    issuers, rows, catalogs, bodies, counts = pack
    if selected and not selected <= issuers.keys():
        raise ValueError("requested symbol not in fixture")
    with tempfile.TemporaryDirectory(prefix="real-interim-replay-") as temp:
        out = Path(temp)
        shutil.copyfile(report / "index.json", out / "index.json")
        index = json.loads((out / "index.json").read_text())
        coverage = (index.get(fin.FOREIGN_COVERAGE_KEY) or {}).get("files") or {}
        for symbol, issuer in issuers.items():
            if selected and symbol not in selected:
                continue
            file = report / (symbol + ".json")
            status, doc = fin.load_document(file, symbol)
            result = dict(symbol=symbol, cik=issuer["cik"], **counts[symbol])
            if status != "ok":
                yield {**result, "reasons": {"financial-file-" + status: 1}}
                continue
            if not fin.foreign_filer(doc):
                yield {**result, "reasons": {"not-foreign-filer": 1}}
                continue
            candidate = coverage.get(symbol)
            if not candidate or candidate.get("state") == "person":
                yield {
                    **result,
                    "currency": doc.get("currency"),
                    "coverage": candidate,
                    "eligibleForProduction": False,
                    "documentsRead": [],
                    "changes": [],
                    "reasons": {
                        "operator-review-" + (candidate.get("reason") or "pending")
                        if candidate
                        else "not-in-foreign-coverage": 1
                    },
                    "repeatChanges": 0,
                    "repeatFileUnchanged": True,
                }
                continue
            shutil.copyfile(file, out / file.name)
            annual = (
                audit_filed_interim.annual_ends(
                    submissions, issuer["cik"], asof.isoformat()
                )
                if submissions is not None
                else saved_annual_ends(doc, asof.isoformat())
            )
            verified_names = ()
            if submissions is not None:
                try:
                    record = json.loads(submissions.read(f'CIK{int(issuer["cik"]):010d}.json'))
                except KeyError:
                    record = None
                verified_names = filed_interim_owners.issuer_names(record, issuer["cik"])
            yield {
                **result,
                "currency": doc.get("currency"),
                "coverage": candidate,
                "eligibleForProduction": True,
                **replay_symbol(
                    out,
                    symbol,
                    issuer,
                    [r for r in rows[symbol] if r[0] <= asof.isoformat()],
                    catalogs[symbol],
                    bodies[symbol],
                    annual,
                    asof,
                    issuer_names=verified_names, candidates=candidates,
                ),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pack-ref", help="already-fetched local git ref or SHA")
    source.add_argument("--pack-dir", type=Path)
    root = Path(__file__).resolve().parents[2]
    parser.add_argument("--reports", type=Path, default=root / "docs/report/financials")
    parser.add_argument(
        "--submissions", type=Path, help="local official SEC submissions.zip"
    )
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--symbol", action="append", help="optional subset for debugging"
    )
    parser.add_argument("--candidate-cells", action="store_true", help="include underlying proof cells for the offline receipt audit")
    args = parser.parse_args()
    if args.pack_ref:
        read, rev = git_reader(root, args.pack_ref)
    else:
        read = file_reader(args.pack_dir)
        rev = None
    pack = load_pack(read)
    for result in _with_submissions(pack, args):
        print(json.dumps({"packRef": rev, **result}, ensure_ascii=False), flush=True)


def _with_submissions(pack, args):
    selected = set(args.symbol or ())
    if args.submissions:
        with ZipFile(args.submissions) as archive:
            yield from drive(pack, args.reports, args.as_of, archive, selected, candidates=args.candidate_cells)
    else:
        yield from drive(pack, args.reports, args.as_of, selected=selected, candidates=args.candidate_cells)


if __name__ == "__main__":
    main()
