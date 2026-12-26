"""Small, fail-closed reader for loss-per-common-share evidence in the issuer's inline XBRL footnote."""

from collections import defaultdict
from html.parser import HTMLParser
from math import isfinite
import re

from financial_basis_evidence import EPS, NET, SH, day
from filed_eps_sign import verified


class Inline(HTMLParser):
    def __init__(self, *, allow_plain=False):
        self.allow_plain = allow_plain
        super().__init__(convert_charrefs=True)
        self.context = self.unit = self.text_tag = self.row = None
        self.contexts, self.units, self.rows, self.numbers = {}, {}, [], []
        self.label, self.td, self.hidden, self.part = [], 0, 0, "measure"

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "ix:hidden":
            self.hidden += 1
        if tag == "xbrli:context":
            self.context = {"id": a.get("id"), "members": [], "typed": False}
        elif tag == "xbrli:unit":
            self.unit = {"id": a.get("id")}
        elif tag in ("xbrli:unitnumerator", "xbrli:unitdenominator"):
            self.part = tag.split(":")[1]
        elif self.context is not None and tag in (
            "xbrli:identifier",
            "xbrli:startdate",
            "xbrli:enddate",
            "xbrldi:explicitmember",
        ):
            self.text_tag = (tag, a, [])
        elif self.context is not None and tag == "xbrldi:typedmember":
            self.context["typed"] = True
        elif self.unit is not None and tag == "xbrli:measure":
            self.text_tag = (tag, a, [])
        elif tag == "tr":
            self.row, self.label, self.td = [], [], 0
        elif tag == "td" and self.row is not None:
            self.td += 1
        elif tag == "ix:nonfraction":
            self.numbers.append((a, []))

    def handle_data(self, data):
        if self.text_tag:
            self.text_tag[2].append(data)
        if self.row is not None and self.td == 1:
            self.label.append(data)
        for _, buf in self.numbers:
            buf.append(data)

    def handle_endtag(self, tag):
        if self.text_tag and self.text_tag[0] == tag:
            _, a, chunks = self.text_tag
            s = "".join(chunks).strip()
            if tag == "xbrli:measure" and self.unit is not None:
                self.unit.setdefault(self.part, []).append(s)
            elif self.context is not None:
                if tag == "xbrldi:explicitmember":
                    self.context["members"].append((a.get("dimension"), s))
                elif tag != "xbrli:identifier" or a.get("scheme") == "http://www.sec.gov/CIK":
                    self.context[tag.split(":")[1]] = s
            self.text_tag = None
        if tag == "xbrli:context" and self.context is not None:
            self.contexts[self.context["id"]] = self.context
            self.context = None
        elif tag == "xbrli:unit" and self.unit is not None:
            self.units[self.unit["id"]] = self.unit
            self.unit = None
        elif tag in ("xbrli:unitnumerator", "xbrli:unitdenominator"):
            self.part = "measure"
        elif tag == "ix:hidden":
            self.hidden = max(self.hidden - 1, 0)
        elif tag == "ix:nonfraction" and self.numbers:
            a, text = self.numbers.pop()
            if (
                self.row is not None
                and not self.hidden
                and not a.get("continuedat")
                and (a.get("format", "").split(":")[-1] == "num-dot-decimal"
                     or self.allow_plain and not a.get("format") and "," not in "".join(text))
            ):
                digits = "".join(text).strip().replace(",", "")
                if (
                    re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", digits)
                    and a.get("sign", "") in ("", "-")
                    and re.fullmatch(r"-?\d{1,2}", a.get("scale", "0"))
                ):
                    v = float(digits) * 10 ** int(a.get("scale", 0)) * (-1 if a.get("sign") == "-" else 1)
                    if isfinite(v):
                        self.row.append((a.get("contextref"), a.get("name"), a.get("unitref"), v))
        elif tag == "tr" and self.row is not None:
            label = " ".join("".join(self.label).lower().split())
            self.rows.extend((label, *f) for f in self.row)
            self.row = None


def extract(body, accn, cik, url):
    parser = Inline()
    if len(body) > 15_000_000:
        return []
    parser.feed(body)
    parser.close()
    by = defaultdict(lambda: defaultdict(set))
    for label, ctx, tag, uid, val in parser.rows:
        c, u = parser.contexts.get(ctx, {}), parser.units.get(uid, {})
        if (
            str(c.get("identifier")).lstrip("0") != str(cik).lstrip("0")
            or c.get("typed")
            or not day(c.get("startdate"))
            or not day(c.get("enddate"))
            or not str(tag).startswith("us-gaap:")
        ):
            continue
        common = c.get("members") == [("us-gaap:StatementClassOfStockAxis", "us-gaap:CommonStockMember")]
        if c.get("members") and not common:
            continue
        tag = tag.split(":")[1]
        if tag == SH and u.get("measure") == ["xbrli:shares"]:
            by[ctx]["shares"].add(val)
        if tag == EPS and u.get("unitnumerator") == ["iso4217:USD"] and u.get("unitdenominator") == ["xbrli:shares"]:
            if common and val < 0:
                by[ctx]["eps"].add(val)
            elif not common and re.search(
                r"\bbasic and diluted (?:net )?loss per (?:share of common stock|common (?:stock|share))\b",
                label,
            ):
                by[ctx]["eps"].add(-abs(val))
        if u.get("measure") != ["iso4217:USD"]:
            continue
        if common and tag in NET:
            by[ctx]["numerator"].add(val)
        # This tag by itself has NO sign semantics. Require the issuer's *entire* declarative row heading.
        if (
            not common
            and tag == "UndistributedEarnings"
            and re.fullmatch(
                r"net loss attributable to common stock(?:holders| shareholders) used in computing (?:basic|basic and diluted) net loss per share",
                label,
            )
        ):
            by[ctx]["numerator"].add(-abs(val))
    notes = []
    for ctx, fields in sorted(by.items()):
        if any(len(fields[k]) != 1 for k in ("shares", "eps", "numerator")):
            continue
        f = {k: next(iter(v)) for k, v in fields.items()}
        if not verified(f["eps"], f["numerator"], f["shares"]):
            continue
        c = parser.contexts[ctx]
        notes.append(
            {
                **f,
                "start": c["startdate"],
                "end": c["enddate"],
                "cik": str(int(cik)).zfill(10),
                "accession": accn,
                "url": url,
                "context": ctx,
                "mode": "signed-common-class" if c["members"] else "labelled-common-loss",
            }
        )
    return notes
