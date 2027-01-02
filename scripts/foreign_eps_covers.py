"""Parse the listed instrument from a foreign filing's R1, using the caller's existing reader.
Never treat a preferred security, unregistered underlying or a different class/ticker as common.
"""
import re
from collections import defaultdict
from fractions import Fraction

FORMS = {"20-F", "40-F", "20-F/A", "40-F/A"}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8,
         "ten": 10, "twenty": 20, "half": .5, "one-tenth": .1, "one-half": .5, "one-fifth": .2, "three-fifths": .6}


def instrument(title):
    text = " ".join(title.lower().split()).rstrip(" *.")
    if re.search(r"preferred|preference|warrant|notes? due|debenture|rights to|\bcpo\b|\bunits?\b", text):
        return None
    # Remove only the *printed par value*, never a second class or depositary term.
    text = re.sub(r"(?:,| with (?:a )?) (?:par|nominal) value (?:us\$|\$|eur|€|gbp|£|dkk|cny|rmb|nt\$)?\s*"
                  r"[0-9.,]+(?: (?:pesos?|dollars?|euros?))?(?: per share)?$", "", text)
    if re.fullmatch(r"(?:class [a-z] )?(?:common stock|(?:ordinary|common|subordinate voting) shares?)", text):
        return "direct", 1
    match = re.fullmatch(r"(?:american depositary (?:shares?|receipts?))(?: \(ads[s]?\))?,? "
                         r"each (?:of which )?(?:representing|represents) (?:an? )?"
                         r"([\w./-]+)(?: of (?:one|a))? (?:shares? of )?(?:common stock|ordinary shares?)", text)
    if not match:
        return None
    word = match[1]
    try:
        n = float(WORDS[word] if word in WORDS else Fraction(word))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return ("ordinary", n) if 0 < n <= 10000 else None


def read_cover(rows, filing, wanted, date_of):
    groups = defaultdict(lambda: defaultdict(set))
    group = ""
    for row in rows:
        if not row:
            continue
        tag, vals = row[0].strip(), {v.strip() for v in row[1:] if v.strip()}
        if tag.startswith(("- Definition", "Definition ")):
            break
        if not vals:
            if tag and not tag.startswith("^") and not re.search(r"\[(?:abstract|axis|line items|table)\]$", tag, re.IGNORECASE):
                group = tag
            continue
        if tag in {"Entity Central Index Key", "Document Type", "Document Period End Date"}:
            groups["__identity"][tag].update(vals)
        elif tag in {"Title of 12(b) Security", "Security 12(b) Title"}:
            groups[group]["titles"].update(vals)
        elif tag == "Trading Symbol":
            groups[group]["symbols"].update(vals)
    identity = groups.pop("__identity", {})
    cik = str(int(filing["cik"]))
    if ({str(int(n)) for n in identity.get("Entity Central Index Key", ()) if n.isdigit()} != {cik}
            or identity.get("Document Type") != {filing["form"]} or filing["form"] not in FORMS):
        return {}
    ends = {date_of(d) for d in identity.get("Document Period End Date", ())}
    if len(ends) != 1 or None in ends:
        return {}
    found = {}
    for fields in groups.values():
        if len(fields.get("titles", ())) != 1 or len(fields.get("symbols", ())) != 1:
            continue
        sym = next(iter(fields["symbols"])).replace(".", "-").upper()
        title = next(iter(fields["titles"]))
        units = instrument(title)
        if sym in wanted and units:
            if sym in found:  # multiple listed classes cannot share this receipt
                return {}
            found[sym] = {"cik": cik, "symbol": sym, "title": title, "underlying": units[0], "factor": units[1],
                          "end": next(iter(ends)), "filed": filing["filed"], "accession": filing["accession"]}
    return found


def printed_units(body, cik):
    """Index unambiguous audited row *labels* by the XBRL concept + period it actually contains.
    A generic per-share label, multiclass preferred numerator, or contradictory unit is not evidence.
    No positional guesses, values parsed from prose, estimated EPS or extra HTTP calls.
    """
    from scripts.us_market_cap_inline import Inline
    class Rows(Inline):
        def __init__(self):
            super().__init__()
            self.row, self.cell, self.inside = None, None, 0
            self.filed = []
            self.omissions = []
            self.possible_other_eps = False
        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "tr":
                self.row, self.cell = [[], []], None
            elif tag in {"td", "th"} and self.row is not None:
                self.cell = []
                self.row[0].append(self.cell)
            elif tag == "ix:nonfraction" and self.row is not None:
                a = dict(attrs)
                self.row[1].append((a.get("name", "").lower(), a.get("contextref")))
        def handle_data(self, value):
            super().handle_data(value)
            if self.cell is not None:
                self.cell.append(value)
        def handle_endtag(self, tag):
            super().handle_endtag(tag)
            if tag in {"td", "th"}:
                self.cell = None
            elif tag == "tr" and self.row is not None:
                cells, entries = self.row
                # The descriptor is the first nonempty cell; later numeric columns cannot name the unit.
                label = next((" ".join("".join(c).lower().split()) for c in cells if "".join(c).strip()), "")
                label = label.strip(": .")
                pattern = (r"(?:(?:basic|diluted|basic and diluted) )?(?:net )?"
                           r"(?:earnings|income|loss|income \(loss\)|earnings \(loss\)) per "
                           r"(ordinary share|common share|ads|american depositary share)"
                           r"(?:[, (–—-]+(?:basic|diluted|basic and diluted)\)?)?")
                m = re.fullmatch(pattern, label)
                if m:
                    basis = "ordinary" if m[1] in {"ordinary share", "common share"} else "ads"
                    self.filed.extend((name, ctx, basis, "basic and diluted" in label) for name, ctx in entries)
                # Missing tags alone do not prove a filing omitted EPS. Require an explicit
                # omission in the SAME row as the annual ordinary-share denominator, and
                # reject other numeric EPS rows anywhere in the primary document.
                omission = re.fullmatch(
                    r"(?:diluted weighted[- ]average (?:number of )?(?:ordinary|common) shares(?: outstanding)?|"
                    r"weighted[- ]average diluted (?:ordinary|common) shares(?: outstanding)?)"
                    r"[ (;:–—-]+(?:basic and diluted )?(?:earnings|loss) per share "
                    r"(?:is |are |was |were )?not (?:reported|presented|disclosed)\)?", label)
                if omission:
                    self.omissions.extend(entries)
                elif re.search(r"\b(?:per share|per ordinary share|per ads|eps)\b", label) and (
                        entries or any(re.search(r"\d", "".join(cell)) for cell in cells[1:])):
                    self.possible_other_eps = True
                self.row, self.cell = None, None
    p = Rows()
    p.feed(body)
    found = defaultdict(set)
    for tag, ref, unit, equal in p.filed:
        if tag not in {"ifrs-full:basicearningslosspershare", "ifrs-full:dilutedearningslosspershare",
                       "us-gaap:earningspersharebasic", "us-gaap:earningspersharediluted",
                       "ifrs-full:basicanddilutedearningslosspershare", "us-gaap:earningspersharebasicanddiluted"}:
            continue
        ctx = p.contexts.get(ref, {})
        if ctx.get("members") or ctx.get("identifier", "").lstrip("0") != str(int(cik)) or not (ctx.get("startdate") and ctx.get("enddate")):
            continue
        key = f"{tag}|{ctx['startdate']}|{ctx['enddate']}"
        found[key].add(unit)
        if equal:
            found[key + "|basicEqualsDiluted"].add(unit)
    out = {key: next(iter(vals)) for key, vals in found.items() if len(vals) == 1}
    if not p.possible_other_eps:
        for name, ref in p.omissions:
            if name not in {"us-gaap:weightedaveragenumberofdilutedsharesoutstanding","ifrs-full:adjustedweightedaverageshares"}:
                continue
            ctx = p.contexts.get(ref,{})
            if (ctx.get("members") or ctx.get("identifier","").lstrip("0") != str(int(cik))
                    or not ctx.get("startdate") or not ctx.get("enddate")):
                continue
            key = f"{name}|{ctx['startdate']}|{ctx['enddate']}"
            out[key] = "ordinary"
            out[f"{name.split(':')[0]}|{ctx['startdate']}|{ctx['enddate']}|epsNotReported"] = "explicit"
    return out
