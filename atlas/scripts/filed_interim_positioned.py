"""Literal statutory income rows in SEC image-page accessibility text.

Some issuers furnish reviewed statements as slide images, with a single searchable
text block per page rather than table cells. Support only the identified layouts,
not arbitrary documents, narrative figures or OCR guesses. Preserve exact column
count and reject rows with more than one possible grouping of spaced thousands.
"""

import re
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser


class SlideText(HTMLParser):
    """Workiva page images have a following FONT with white, one-point text."""

    def __init__(self):
        super().__init__()
        self.pages = []
        self.slide = None
        self.text = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            self.slide = (
                a.get("title")
                if re.fullmatch(r"slide\d+", a.get("title", ""))
                else None
            )
            # Some issuers use a table containing a page image and its text.
            if (
                self.slide is None
                and a.get("alt") == "GRAPHIC"
                and re.fullmatch(r"[\w.-]+img\d+\.jpg", a.get("src", ""), re.IGNORECASE)
            ):
                self.slide = a["src"]
        elif tag == "font" and self.slide and a.get("size") == "1":
            style = re.sub(r"\s+", "", a.get("style", "")).lower()
            if style == "font-size:1pt;color:white" or (
                a.get("color") == "white" and style == "color:white;font-size:1.0pt;"
            ):
                self.text = []

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "font" and self.text is not None:
            self.pages.append((self.slide, unescape("".join(self.text))))
            self.text = None
            self.slide = None


NUM = r"(?:\d{1,3}(?:[, \u00a0]\d{3})+|\d+)(?:\.\d+)?"
VALUE = re.compile(rf"(?:\({NUM}\)|[-−]?{NUM}|—)")


def amounts(raw, count):
    """Return the one possible segmentation; an ambiguous space stays ambiguous."""
    raw = raw.strip()
    # nbsp is part of a printed number, not a separator between columns.
    tokens = raw.split(" ")
    tokens = [t for t in tokens if t]
    if not tokens or len(tokens) > 16:
        return []
    choices = set()

    def split(at, group):
        if len(choices) > 1:
            return
        if len(group) == count:
            if at == len(tokens):
                choices.add(tuple(group))
            return
        for stop in range(at + 1, len(tokens) + 1):
            cell = " ".join(tokens[at:stop])
            if VALUE.fullmatch(cell):
                group.append(cell)
                split(stop, group)
                group.pop()

    split(0, [])
    if len(choices) != 1:
        return []
    return list(next(iter(choices)))


def values(raw):
    vals = []
    for token in raw:
        if token == "—":
            vals.append(None)
            continue
        n = (
            token.replace(" ", "")
            .replace("\xa0", "")
            .replace(",", "")
            .replace("−", "-")
        )
        vals.append(Decimal("-" + n[1:-1] if n.startswith("(") else n))
    return vals


def hmy_rows(text):
    # The three columns are explicitly two reviewed six-months and audited annual.
    # Annual column is used only for grouping/consistency, never emitted.
    header = re.match(
        r"(?:\d+ )?Harmony Gold Mining Company Limited \| Interim results(?: FY\d+)? "
        r"for the six-month period ended 31[ \xa0]December (20\d\d)(?: \d+)? "
        r"(?:CONDENSED CONSOLIDATED INCOME STATEMENT \(RAND\) )?"
        r"Six months ended Year ended Figures in million Notes "
        r"31 December (20\d\d) \(Reviewed\) 31 December (20\d\d) \(Reviewed\)\d? "
        r"30 June (20\d\d) \(Audited\) Revenue 2 ",
        text,
    )
    if not header:
        return None
    y, a, b, c = map(int, header.groups())
    if (a, b, c) != (y, y - 1, y):
        return None
    block = text[header.end() - len("Revenue 2 ") :]
    # Require intact income statement, proof of common-share cents, and attribution.
    if not all(
        mark in block
        for mark in (
            "Cost of sales",
            "Attributable to:",
            "Earnings per ordinary share (cents)",
            "The accompanying notes are an integral part of these condensed consolidated financial statements.",
        )
    ):
        return None
    block = block.split("The accompanying notes are an integral part", 1)[0]
    labels = {
        "revenue": "Revenue 2",
        "operatingIncome": "Operating profit",
        "pretaxIncome": "Profit before taxation",
        "total": "Net profit for the period",
        "minority": "Non-controlling interest",
        "netIncome": "Owners of the parent",
        "epsBasic": "Basic earnings",
        "epsDiluted": "Diluted earnings",
    }
    rows = {}
    for k, label in labels.items():
        matches = list(
            re.finditer(
                rf"(?<![\w-]){re.escape(label)} (?P<raw>[\d.,()−— \u00a0-]+)(?=[A-Za-z])",
                block,
            )
        )
        if len(matches) != 1:
            continue
        raw = amounts(matches[0]["raw"], 3)
        if raw:
            rows[k] = label, raw, values(raw)
    for k in ("total", "minority", "netIncome"):
        if k not in rows or any(v is None for v in rows[k][2]):
            return None
    if any(
        abs(t - n - m) > 1
        for t, n, m in zip(
            rows["total"][2], rows["netIncome"][2], rows["minority"][2], strict=True
        )
    ):
        return None
    del rows["total"], rows["minority"]
    return [f"{a}-12-31", f"{b}-12-31"], rows


def gfi_rows(text, page_text):
    # Footer metadata is printed on the same page as the statutory income table.
    start = "The financial statements are presented on a condensed consolidated basis. Income statement "
    if text.count(start) != 1:
        return None
    block = text.split(start, 1)[1]
    footer = re.search(
        r"United States Dollars Six months ended Figures in millions unless otherwise stated Notes June (20\d\d) June (20\d\d) ",
        block,
    )
    if not footer or int(footer[1]) != int(footer[2]) + 1:
        return None
    # June month-only columns require exact half-year end corroboration elsewhere in the
    # issued report itself (prior month-end need not be guessed from a calendar).
    if not re.search(
        rf"(?:six months|periods) ended 30\s+June\s+{footer[1]}\b",
        page_text,
        re.IGNORECASE,
    ):
        return None
    if not re.search(rf"30\s+June\s+{footer[2]}\b", page_text, re.IGNORECASE):
        return None
    block = block[: footer.start()].split("Non-IFRS measures and other disclosures", 1)[
        0
    ]
    if not all(
        s in block
        for s in ("Cost of sales", "Profit attributable to owners of the parent")
    ):
        return None
    if not re.match(
        r"(?:continuing operations )?revenue [\d.]+ {2,}", block, re.IGNORECASE
    ):
        return None
    cont = bool(
        re.search(r"\b(?:continuing|discontinued) operations?\b", block, re.IGNORECASE)
    )
    labels = {"netIncome": "Profit attributable to owners of the parent"}
    if not cont:
        labels.update(revenue="Revenue", pretaxIncome="Profit before taxation")
    rows = {}
    # Two cells separated by the original multiple spaces; a note reference is
    # separated from its label by one space (and from first value by two).
    for k, label in labels.items():
        pattern = rf"(?<![\w-]){re.escape(label)}(?: [\d.]+)? {{2,}}(?P<a>{NUM}) {{2,}}(?P<b>{NUM}) {{2,}}(?=[A-Z])"
        matches = list(re.finditer(pattern, block))
        if k == "netIncome":
            # The same exact words may be part of "Diluted profit..." or a
            # continuing/discontinued line; use only the unqualified parent row.
            matches = [
                m
                for m in matches
                if not re.search(r"Diluted $", block[: m.start()], re.IGNORECASE)
            ]
        if len(matches) == 1:
            raw = [matches[0]["a"], matches[0]["b"]]
            rows[k] = label, raw, values(raw)
    # The separately printed note explicitly identifies the same statutory EPS
    # as based on ordinary shares. Match both literal cents in the main table;
    # never derive EPS from the numerator or denominator.
    if "netIncome" in rows:
        for key, prefix in (("epsBasic", "Basic"), ("epsDiluted", "Diluted")):
            qualifiers = (
                r"(?:Basic earnings|Profit)"
                if prefix == "Basic"
                else r"Diluted (?:earnings|profit)"
            )
            table_label = rf"{qualifiers} per share \(cents\) attributable to owners of the parent"
            printed = list(
                re.finditer(
                    rf"(?<![\w-])(?<!Diluted )(?P<label>{table_label}) [\d.]+ {{2,}}(\d+) {{2,}}(\d+) {{2,}}",
                    block,
                    re.IGNORECASE,
                )
            )
            # Decimal points in net profit can be within the note; bind its
            # entire ordinary-share declaration up to the next labelled note.
            notes = list(
                re.finditer(
                    rf"{prefix} earnings per share – cents {{2,}}(\d+) {{2,}}(\d+) {{2,}}{prefix} earnings per share is calculated by dividing the (?:diluted )?profit attributable to owners of the\s+parent\b.{{0,260}}?by the (?:diluted )?weighted average number of ordinary shares",
                    page_text,
                )
            )
            if (
                len(printed) == len(notes) == 1
                and printed[0].groups()[1:] == notes[0].groups()
            ):
                raw = list(notes[0].groups())
                rows[key] = printed[0]["label"], raw, values(raw)
    return [f"{footer[1]}-06-30", f"{footer[2]}-06-30"], rows


def puk_rows(text, page_text):
    """Statutory half-year and annual columns in line-preserving image text.
    Insurance revenue is a component: collect only the consolidated parent profit.
    """
    header = re.match(
        r"Condensed consolidated income statement\n(20\d\d) \$m (20\d\d) \$m\n"
        r"Note Half year Half year Full year\n",
        text,
    )
    if not header or int(header[1]) != int(header[2]) + 1:
        return None
    if (
        not re.search(
            r"presentation currency of the Group, US dollars \(USD\)",
            page_text,
            re.IGNORECASE,
        )
        or not re.search(
            rf"USD : local currency 30 Jun {header[1]} 30 Jun {header[2]} 31 Dec {header[2]} Half year {header[1]} Half year {header[2]} Full year {header[2]}",
            page_text,
        )
        or not re.search(
            rf"interim financial statements for the period ended 30\s+June {header[1]}",
            page_text,
            re.IGNORECASE,
        )
    ):
        return None
    body = text[header.end() :].split("\nEarnings per share", 1)[0]
    match = re.search(
        r"^Attributable to:\nEquity holders of the Company (?P<owner>[^\n]+)\n"
        r"Non-controlling interests (?P<minority>[^\n]+)\n"
        r"Profit for the period (?P<total>[^\n]+)\n?$",
        body,
        re.MULTILINE,
    )
    if not match:
        return None
    vals = [amounts(match[k], 3) for k in ("owner", "minority", "total")]
    if not all(vals):
        return None
    own, minority, total = map(values, vals)
    if any(
        a is None or b is None or c is None or abs(a + b - c) > 1
        for a, b, c in zip(own, minority, total, strict=True)
    ):
        return None
    rows = {"netIncome": ("Equity holders of the Company", vals[0], own)}
    # A B3 note directly reconciles the adjusted and statutory EPS rows to a
    # common share denominator. Link all three independent declarations:
    # ordinary shares definition, B3 note, C7 ordinary issued share capital.
    eps_table = re.search(
        rf"\nEarnings per share \(in cents\) {header[1]} {header[2]}\n"
        r"Note Half year Half year Full year\n"
        r"Based on profit attributable to equity holders of the Company: B3\n"
        r"Basic ([\d.]+)¢ ([\d.]+)¢ ([\d.]+)¢\n"
        r"Diluted ([\d.]+)¢ ([\d.]+)¢ ([\d.]+)¢\n",
        text,
    )
    if eps_table and all(
        re.search(pattern, page_text, re.IGNORECASE)
        for pattern in (
            r"weighted average number of ordinary shares\s+outstanding during the period, excluding those held in employee share trusts, which are treated as cancelled\.\s+See note B3 to the IFRS financial results",
            r"C7 Share capital, share premium and own shares[\s\S]{0,130}Issued shares of 5p\s+each fully paid Number of\s+ordinary shares",
            rf"For half year {header[1]}, the weighted average number of shares for calculating basic earnings per share[\s\S]{{0,550}}weighted average number of shares for calculating diluted\s+earnings per share",
        )
    ):
        notes = re.search(
            rf"B3 Earnings per share\s+Half year {header[1]}[\s\S]{{0,1800}}?Based on profit for the period [^\n]* ([\d.]+)¢ ([\d.]+)¢\s+Half year {header[2]}[\s\S]{{0,1800}}?Based on profit for the period [^\n]* ([\d.]+)¢ ([\d.]+)¢\s+Full year {header[2]}",
            page_text,
        )
        if notes and notes.groups() == (
            eps_table[1],
            eps_table[4],
            eps_table[2],
            eps_table[5],
        ):
            for key, raw in (
                ("epsBasic", [eps_table[1], eps_table[2]]),
                ("epsDiluted", [eps_table[4], eps_table[5]]),
            ):
                rows[key] = (
                    ("Basic" if key == "epsBasic" else "Diluted")
                    + " earnings per share (in cents) B3",
                    raw,
                    values(raw),
                )
    return [f"{header[1]}-06-30", f"{header[2]}-06-30"], rows


def read(body, accession, filename, filed, currency, *, issuer_symbol=None):
    if (issuer_symbol, currency) not in (
        ("HMY", "ZAR"),
        ("GFI", "USD"),
        ("PUK", "USD"),
    ):
        return []
    parser = SlideText()
    parser.feed(body)
    parser.close()
    all_text = " ".join(t for _, t in parser.pages)
    out = []
    for i, (page, text) in enumerate(parser.pages):
        if issuer_symbol == "HMY":
            title = "CONDENSED CONSOLIDATED INCOME STATEMENT (RAND)"
            prev = parser.pages[i - 1][1] if i else ""
            if title + " " not in text and not prev.rstrip(" ›‹").endswith(title):
                continue
            parsed = hmy_rows(text)
        elif issuer_symbol == "PUK":
            title = "Condensed consolidated income statement"
            parsed = puk_rows(text, all_text)
        else:
            title = "Income statement"
            parsed = gfi_rows(text, all_text)
        if not parsed:
            continue
        ends, rows = parsed
        for field, (label, raw, vals) in rows.items():
            scale = Decimal("0.01") if field.startswith("eps") else Decimal(1_000_000)
            for end, printed, val in zip(ends, raw[:2], vals[:2], strict=True):
                if val is None or end > filed:
                    continue
                amount = val * scale
                out.append(
                    dict(
                        field=field,
                        kind="halfYear",
                        end=end,
                        value=int(amount)
                        if amount == amount.to_integral_value()
                        else float(amount),
                        accession=accession,
                        file=filename,
                        filed=filed,
                        title=f"{title} ({page})",
                        label=label,
                        raw=printed,
                        scale=float(scale),
                        currency=currency,
                        **({"epsBasis": "ordinary"} if field.startswith("eps") else {}),
                    )
                )
    return out
