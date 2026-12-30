"""Exact totals on the primary income statement in an already-open SEC FSDS quarterly ZIP.

companyfacts omits custom tags. PRE contains the filing's own label, statement/report and
tag version; NUM its values. Inspect only the issuer's current report period, consolidated
single-quarter USD, a literal total label, and GAAP net income on the same primary statement.
One pass alongside class EPS: no new download, retry, per-company lookup or HTTP client.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re

CACHE = "recentQuarterRevenueFaces"
TOTAL = {"total revenue", "total revenues", "total net revenue", "total net revenues",
         "total operating revenue", "total operating revenues"}
NI = {"NetIncomeLoss", "ProfitLoss"}
ACC = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
MONEY = re.compile(rb"[+-]?[0-9]+(?:\.[0-9]+)?")


class Faces:
    def __init__(self, archive, scopes):
        self.scopes = scopes
        self.lines = defaultdict(dict)
        self.values = defaultdict(lambda: defaultdict(set))
        self.blocked = set()
        self.issuer_total = defaultdict(set)
        self.tags = {}
        if not scopes or "pre.txt" not in archive.namelist():
            return
        # PRE is considerably smaller than NUM. NUM is scanned only once by the caller.
        with archive.open("pre.txt") as f:
            cols = next(f, b"").decode("utf-8").strip().split("\t")
            required = ("adsh", "report", "stmt", "inpth", "rfile", "tag", "version", "plabel", "negating")
            if cols[:1] != ["adsh"] or not set(required) <= set(cols):
                return
            at = {name: cols.index(name) for name in required}
            for raw in f:
                adsh = raw.partition(b"\t")[0]
                if adsh not in scopes:
                    continue
                row = raw.decode("utf-8").rstrip("\r\n").split("\t")
                if len(row) != len(cols):
                    raise ValueError("incomplete SEC presentation row")
                if (row[at["stmt"]] != "IS" or row[at["inpth"]] != "0" or row[at["negating"]] != "0"
                        or row[at["rfile"]] != "H"):
                    continue
                printed = row[at["plabel"]]
                label = " ".join(printed.lower().strip().rstrip(":").split())
                tag, v, report = row[at["tag"]], row[at["version"]], row[at["report"]]
                if not report.isdecimal() or not 1 <= int(report) <= 999:
                    continue
                if tag in NI and v.startswith("us-gaap/"):
                    role = "ni"
                elif label in TOTAL and (v.startswith("us-gaap/") or v == adsh.decode("ascii")):
                    role = "total"
                    if v == adsh.decode("ascii"):
                        self.issuer_total[adsh, report].add(tag)
                else:
                    continue
                key = (tag.encode(), v.encode())
                self.lines[adsh].setdefault(key, set()).add((report, role, printed))

        issuers = {adsh for adsh, _ in self.issuer_total}
        self.lines = {a: v for a, v in self.lines.items() if a in issuers}
        self.tags = {a: {t for t, _ in v} for a, v in self.lines.items()}

    def observe(self, adsh, tag, row):
        by_tag = self.lines.get(adsh)
        if not by_tag or tag not in self.tags[adsh]:
            return
        # num.txt: adsh tag version ddate qtrs uom segments coreg value ...
        cells = row.rstrip(b"\r\n").split(b"\t", 9)
        if len(cells) < 9:
            self.blocked.add(adsh)
            return
        _, _, v, end, qtrs, unit, segment, coreg, val = cells[:9]
        lines = by_tag.get((tag, v))
        if not lines or end != self.scopes[adsh][1] or qtrs != b"1" or segment or coreg:
            return
        if unit != b"USD":
            self.blocked.add(adsh)
            return
        try:
            if not MONEY.fullmatch(val):
                raise ValueError("invalid reported amount")
            x = Decimal(val.decode("ascii"))
            if x != x.to_integral_value() or abs(x) >= 10**16:
                raise ValueError("not a whole reported USD amount")
        except (InvalidOperation, UnicodeError, ValueError):
            self.blocked.add(adsh)
            return
        for report, role, label in lines:
            self.values[adsh, report][role].add((int(x), tag.decode(), label))

    def receipts(self):
        result, by_filing = defaultdict(list), defaultdict(list)
        for (adsh, report), values in self.values.items():
            if adsh in self.blocked or (adsh, report) not in self.issuer_total:
                continue
            revenue = values["total"]
            ni = values["ni"]
            parent = {v for v, tag, _ in ni if tag == "NetIncomeLoss"}
            ni = parent or {v for v, _, _ in ni}
            if len(ni) != 1 or len({v for v, _, _ in revenue}) != 1:
                continue
            custom = sorted(row for row in revenue if row[1] in self.issuer_total[adsh, report])
            if not custom:
                continue
            value, tag, label = custom[0]
            if value < 0:  # Commercial losses are plausible; they need independent filed cost evidence.
                continue
            cik, end, filed = self.scopes[adsh]
            try:
                end, filed = date.fromisoformat(end.decode()), date.fromisoformat(filed)
            except ValueError:
                continue
            if not 0 < (filed-end).days <= 150:
                continue
            accession = adsh.decode("ascii")
            if not ACC.fullmatch(accession):
                continue
            p = {"cik": int(cik), "accn": accession, "end": end.isoformat(), "filed": filed.isoformat(),
                 "currency": "USD", "method": "sec-face-extension", "tag": tag, "label": label,
                 "value": value, "netIncome": next(iter(ni)),
                 "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/R{report}.htm"}
            by_filing[adsh].append(p)
        tables = defaultdict(set)
        for adsh, report in self.issuer_total:
            tables[adsh].add(report)
        for adsh, ps in by_filing.items():
            # Do not select a consolidated-vs-parent or successor-vs-predecessor table by numeric best fit.
            if len(ps) == 1 and len(tables[adsh]) == 1:
                result[str(ps[0]["cik"])].append(ps[0])
        return {k: sorted(v, key=lambda p: (p["end"], p["accn"])) for k, v in result.items()}


def read_store(store):
    rows = defaultdict(list)
    groups = store.get(CACHE) if isinstance(store, dict) else None
    for quarter in (groups if isinstance(groups, dict) else {}).values():
        for cik, ps in (quarter if isinstance(quarter, dict) else {}).items():
            if isinstance(ps, list):
                rows[str(cik)].extend(p for p in ps if isinstance(p, dict) and p.get("method") == "sec-face-extension"
                                      and {"value", "end", "filed", "accn", "netIncome", "cik", "url"} <= p.keys())
    return rows
