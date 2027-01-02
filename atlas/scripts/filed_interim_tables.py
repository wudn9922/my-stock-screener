"""Read dated columns of statutory consolidated 6-K tables. Pure: no HTTP or files.

Coordinates, not ordinal positions, bind values to headers. An annual or nine-month
column cannot be mistaken for a half-year, even when it is the leftmost column.
"""

import re
from datetime import date
from decimal import Decimal
from html import unescape

import backfill_q4_eps_8k as html
import filed_interim_positioned

MONTHS = {
    m[:3].lower(): i
    for i, m in enumerate(
        [
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ],
        1,
    )
}
MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = re.compile(
    rf"\b(?:(\d{{1,2}})\s+({MONTH})\.?|({MONTH})\.?\s+(\d{{1,2}})),?\s+(20\d\d)\b",
    re.IGNORECASE,
)
NONDAY = re.compile(
    r"(?:adjusted|non[- ](?:GAAP|IFRS)|underlying|core (?:profit|earnings|income|revenue|results?)|constant currency|segment information|excluding exceptional|parent company only|individual financial|pro forma|continuing operations only|discontinued operations only|forecast|guidance)",
    re.IGNORECASE,
)
TITLES = re.compile(
    r"\b(?:(?:condensed |consolidated |interim |unaudited |group )*(?:consolidated|group) (?:condensed |interim |summari[sz]ed )*(?:statements? of (?:financial position|income|operations|cash flows?|profit (?:or|and) loss)|income statements?|balance sheets?|cash flow statements?))\b",
    re.IGNORECASE,
)
LENGTH = re.compile(
    r"\b(half[- ]year|(?:six|6)[- ]months?|(?:twenty[- ]six|26)[- ]weeks?|quarter|(?:three|3)[- ]months?|(?:thirteen|13)[- ]weeks?|(?:nine|9|twelve|12)[- ]months?|year)\s+(?:period\s+)?(?:ended|to)\b",
    re.IGNORECASE,
)
MASK = re.compile(r"\((?:notes?\s+[\d, and]+|unaudited)\)|\[\d+\]", re.IGNORECASE)
FIELDS = {
    "revenue": r"(?:total |group )?(?:revenue|revenues|net sales|sales|operating revenue|revenue from contracts with customers|turnover)",
    "operatingIncome": r"operating (?:profit|income|loss)|profit from operations",
    "pretaxIncome": r"(?:income|profit|loss)(?:/\(loss\)| \(loss\))? before (?:income )?tax(?:es|ation)?",
    "netIncome": r"(?:net (?:income|profit|loss)|profit(?:/\(loss\))?|earnings|loss)(?: for the (?:period|half year|quarter))? attributable to (?:the )?(?:owners of the parent|shareholders(?: of the group)?|parent shareholders|equity shareholders of the parent|ordinary shareholders of the parent)|attributable profit(?: for the period)?",
    "operatingCashFlow": r"net (?:operating cash flows?|cash (?:flows? |inflow )?(?:from|used in|provided by|generated from) operating activities)",
    "capex": r"(?:purchases? of|payments for(?: acquisition of)?) property,? plant and equipment",
    "cash": r"cash and cash equivalents",
    "totalAssets": r"total assets",
    "totalLiabilities": r"total liabilities",
    "equity": r"equity attributable to (?:the )?owners of (?:the )?parent|equity attributable to (?:the )?parent shareholders",
}
INSTANT = {"cash", "totalAssets", "totalLiabilities", "equity"}
FLOW_BY_TITLE = {
    "cash": {"operatingCashFlow", "capex"},
    "balance": INSTANT,
    "income": {
        "revenue",
        "operatingIncome",
        "pretaxIncome",
        "netIncome",
        "epsBasic",
        "epsDiluted",
    },
}
EPS = re.compile(
    r"(basic|diluted) (?:earnings|loss|income) per (ordinary share|common share|ads|american depositary share|share)(?: attributable to equity holders of the parent)?(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)
CURRENCIES = {
    "US$": "USD",
    "A$": "AUD",
    "C$": "CAD",
    "HK$": "HKD",
    "€": "EUR",
    "£": "GBP",
    "RMB": "CNY",
}
UNIT = re.compile(
    r"(?<!\w)(US\$|HK\$|A\$|C\$|[$£€]|[A-Z]{3})\s*(?:in\s+)?(millions?|thousands?|billions?|m|mn|bn|000s)\b",
    re.IGNORECASE,
)
UNITS = {
    "m": 10**6,
    "mn": 10**6,
    "million": 10**6,
    "thousand": 10**3,
    "000": 10**3,
    "billion": 10**9,
    "bn": 10**9,
}
MAGNITUDE = r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?"
NUM = re.compile(rf"(?:\({MAGNITUDE}\)|[-−]?{MAGNITUDE})")
MONTH_DAY = re.compile(
    rf"\b(?:\d{{1,2}}\s+{MONTH}|{MONTH}\s+\d{{1,2}})\b", re.IGNORECASE
)


def clean(v):
    return " ".join(v.replace("\u200b", "").replace("\ufeff", "").split())


class Captions(html._TableParser):
    """Keep headings immediately preceding tables, discarding footnote superscripts."""

    def __init__(self):
        super().__init__()
        self.captions = []
        self.before = ""
        self.sup = False
        self.heights = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.before = clean(self._before_table)
        if tag == "table":
            self.heights = []
        elif tag == "tr":
            self.heights.append([])
        elif tag in ("td", "th") and self.heights and self._row is not None:
            value = dict(attrs).get("rowspan", "1")
            self.heights[-1].append(
                int(value) if value and value.isdigit() and len(value) < 4 else 0
            )
        if tag == "sup":
            self.sup = True
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "sup":
            self.sup = False
        start = len(self.tables)
        super().handle_endtag(tag)
        if len(self.tables) != start:
            self.captions.append(self.before)
            self.tables[-1].heights = self.heights

    def handle_data(self, data):
        if not self.sup:
            super().handle_data(data)


def grid(table):
    occupied = {}
    result = []
    for i, (row, spans) in enumerate(zip(table, table.spans, strict=True)):
        carry = {col: cell for col, cell in occupied.items() if cell[0] > i}
        occupied = dict(carry)
        left, line = 0, sorted({entry[1] for entry in carry.values() if entry[1][2]})
        heights = (
            table.heights[i]
            if table.rowspan and i < len(table.heights)
            else [1] * len(row)
        )
        if len(heights) != len(row):
            return
        for val, width, height in zip(row, spans, heights, strict=True):
            while left in occupied:
                left += 1
            if (
                not 1 <= height <= 200
                or left + width > 512
                or any(col in occupied for col in range(left, left + width))
            ):
                return
            cell = (left, left + width, clean(val))
            if cell[2]:
                line.append(cell)
            if height > 1:
                if i + height > len(table):
                    return
                for col in range(left, left + width):
                    occupied[col] = i + height, cell
            left += width
        out = []
        for lo, hi, v in sorted(line):
            if (
                v == ")"
                and out
                and out[-1][1] == lo
                and re.fullmatch(r"\([0-9][0-9,.]*", out[-1][2])
            ):
                a, b, prefix = out.pop()
                out.append((a, b, prefix + ")"))
            else:
                out.append((lo, hi, v))
        result.append(out)
    yield from result


def dates(text):
    answer = set()
    for day1, m1, m2, day2, y in DATE.findall(text):
        try:
            answer.add(date(int(y), MONTHS[(m1 or m2)[:3].lower()], int(day1 or day2)))
        except ValueError:
            return set()
    return answer


def unit(text, file_currency, *, plain_dollar=False):
    matches = set()
    for money, scale in UNIT.findall(text):
        amount = UNITS.get(scale.lower().rstrip("s"))
        code = CURRENCIES.get(money.upper(), money.upper())
        if money == "$" and plain_dollar:
            code = "USD"
        if code != file_currency or amount is None:
            return None
        matches.add(amount)
    return next(iter(matches)) if len(matches) == 1 else None


def duration(header):
    kinds = set()
    if re.search(
        r"\b(?:half[- ]year|1H\s+20\d\d|six[- ]months?|6[- ]months?)\b",
        header,
        re.IGNORECASE,
    ):
        kinds.add("halfYear")
    if re.search(
        r"\b(?:full[- ]year|nine months|second quarter)\b", header, re.IGNORECASE
    ):
        kinds.add("other")
    if re.search(r"\byear ended(?=\d)", header, re.IGNORECASE):
        kinds.add("other")
    for match in LENGTH.findall(header):
        m = match.lower()
        kinds.add(
            "quarterly"
            if m.startswith(("quarter", "3", "three", "13", "thirteen"))
            else "halfYear"
            if m.startswith(("half", "6", "six", "26", "twenty"))
            else "other"
        )
    return kinds.pop() if len(kinds) == 1 else None


def field_name(label):
    key = clean(MASK.sub("", label)).lower().strip(" :")
    eps = EPS.fullmatch(key)
    if eps:
        return ("epsBasic" if eps[1] == "basic" else "epsDiluted", eps)
    return next(
        ((k, None) for k, pattern in FIELDS.items() if re.fullmatch(pattern, key)),
        (None, None),
    )


def numeric(raw):
    if not NUM.fullmatch(raw):
        return None
    raw = raw.replace(",", "").replace("−", "-")
    return Decimal("-" + raw[1:-1] if raw.startswith("(") else raw)


def read(body, accession, filename, filed, currency, *, issuer_symbol=None):
    """Each result is a literal annotated cell, including prior-period comparative cells."""
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not re.fullmatch(
        r"[\w.-]+\.html?", filename, re.IGNORECASE
    ):
        return []
    # '$m' alone can also denote CAD, AUD etc. A separate affirmative US dollar statement is required.
    plain = bool(
        re.search(
            r"(?:presented|expressed|stated|reported) in (?:millions of )?(?:US dollars|United States dollars|U\.S\. dollars)|(?:presentation|reporting) currency (?:is|of the group is) (?:the )?(?:US dollar|United States dollar)|(?:amounts|figures) in (?:millions of )?(?:US dollars|United States dollars)",
            " ".join(re.sub(r"<[^>]{1,180}>", " ", body).split()),
            re.IGNORECASE,
        )
    )
    full_text = clean(unescape(re.sub(r"<[^>]+>", " ", body)))
    full_text = re.sub(
        rf"({MONTH})(?=20\d{{2}})", r"\1 ", full_text, flags=re.IGNORECASE
    )
    plain = plain or bool(
        re.search(
            r"presentation(?:al)? currency of the Group[, ]+(?:is |of )?US dollars|"
            r"translation of currencies into US dollars that have the most significant impact on the group results|"
            r"\$m US dollars unless otherwise stated|all results are presented in US dollars",
            full_text,
            re.IGNORECASE,
        )
    )
    # Date evidence in the document may resolve a year-only heading. Do not shift
    # last year's 52/53-week closing date to the current year's calendar day.
    report_dates = set()
    for m in re.finditer(
        r"(?:half[- ]year|six[- ]months?|first half)(?: period)? (?:ended|ending|to)\s+("
        + DATE.pattern
        + r")",
        full_text,
        re.IGNORECASE,
    ):
        report_dates.update(dates(m[1]))
    all_dates = {d for match in DATE.finditer(full_text) for d in dates(match[0])}
    statement_dates = set()

    def dated_half(header, heading, year):
        # A year-only column is bound to a date already printed by the issuer.
        # Never shift the day/month across years (52/53-week reporters).
        anchors = {
            d
            for d in (report_dates | dates(heading))
            if 0 <= (date.fromisoformat(filed) - d).days <= 120
        }
        months = {
            MONTHS[m[:3].lower()] for m in re.findall(MONTH, header, re.IGNORECASE)
        }
        if months:
            # A labelled calendar month with a matching explicit date.
            candidates = {d for d in all_dates if d.year == year and d.month in months}
            matches = candidates & report_dates
            return matches or {d for d in candidates if d.day in (28, 29, 30, 31)}
        if len(anchors) != 1:
            return set()
        anchor = next(iter(anchors))
        if year == anchor.year:
            return {anchor}
        try:
            target = anchor.replace(year=year)
        except ValueError:
            return set()
        candidates = {d for d in all_dates if abs((d - target).days) <= 7}
        return candidates & report_dates or candidates & statement_dates or candidates

    # A prior RF/IFRS paragraph in an unrelated table is not a licence to interpret local GAAP.
    parser = Captions()
    parser.feed(body)
    parser.close()
    # Exact date rows in statutory equity and balance statements disambiguate
    # a trade/repurchase date close to an actual comparative fiscal close.
    for cap, table in zip(parser.captions, parser.tables, strict=True):
        if re.search(
            r"(?:consolidated|group) (?:interim )?statements? of changes in equity",
            cap,
            re.IGNORECASE,
        ):
            for row in table:
                for label in row:
                    if re.match(r"^(?:At|On|As at) ", label, re.IGNORECASE):
                        statement_dates.update(dates(label))
        elif re.search(
            r"(?:consolidated|group) (?:balance sheet|statement of financial position)",
            cap,
            re.IGNORECASE,
        ):
            header_rows = list(grid(table))[:8]
            for lo, hi, _ in (v for row in header_rows for v in row):
                head = " ".join(
                    v for row in header_rows for l, r, v in row if (l, r) == (lo, hi)
                )
                statement_dates.update(dates(head))

    # An exchange-rate quote alone cannot establish a statement's dollar.
    # A summary with the explicitly identified US$ conversion must reproduce
    # the exact statutory total-revenue row and the same year-labelled $m
    # columns, rather than just having an incidental exchange-rate reference.
    def revenue_columns(rows):
        for i, row in enumerate(rows):
            if not any(
                re.fullmatch(
                    r"total revenue(?: \(notes? [\d, and]+\))?", v, re.IGNORECASE
                )
                for _, _, v in row
            ):
                continue
            result = set()
            for lo, hi, v in row:
                amount = numeric(v)
                if amount is None:
                    continue
                header = " ".join(
                    v for hdr in rows[:i] for l, r, v in hdr if l <= lo and hi <= r
                )
                ys = set(re.findall(r"\b20\d\d\b", header))
                if len(ys) == 1 and re.search(
                    r"(?<![A-Za-z])\$m\b", header, re.IGNORECASE
                ):
                    result.add((next(iter(ys)), amount))
            return result
        return set()

    if not plain and currency == "USD":
        summaries = []
        statutory = []
        for cap, table in zip(parser.captions, parser.tables, strict=True):
            if not re.search(r"income statement", cap, re.IGNORECASE):
                continue
            rows = list(grid(table))
            if not rows:
                continue
            cols = revenue_columns(rows)
            if len(cols) != 2:
                continue
            if re.search(r"income statement summary\s*$", cap, re.IGNORECASE):
                if any(
                    len([v for _, _, v in row if re.fullmatch(r"\$1:\s*£[0-9.]+", v)])
                    == 2
                    and any(
                        re.fullmatch(
                            r"Average US dollar to sterling exchange rate",
                            v,
                            re.IGNORECASE,
                        )
                        for _, _, v in row
                    )
                    for row in rows
                ):
                    summaries.append(cols)
            elif TITLES.search(cap) and not NONDAY.search(cap):
                statutory.append(cols)
        plain = bool(summaries and any(cols in statutory for cols in summaries))

    cells = []
    for cap, table in zip(parser.captions, parser.tables, strict=True):
        rows = list(grid(table))
        if not rows or len(rows) > 2000:
            continue
        first = next(
            (
                i
                for i, row in enumerate(rows)
                if any(
                    field_name(v)[0]
                    or re.fullmatch(
                        r"Insurance revenue|Revenue from fee business|Interest revenue|Investment return",
                        v,
                        re.IGNORECASE,
                    )
                    for _, _, v in row
                )
            ),
            None,
        )
        if first is None:
            continue
        headers = rows[:first]
        heading = " ".join([cap] + [v for row in headers for _, _, v in row])
        titles = list(TITLES.finditer(heading))
        if (
            not titles
            or NONDAY.search(heading[titles[-1].end() :])
            or re.search(
                r"(?:adjusted|underlying|non[- ](?:gaap|ifrs)|core|segment(?: information| results?)?|constant currency)"
                r"(?:\s*[:–-]?\s*(?:unaudited|audited|summary|condensed|group|consolidated|statutory|financial|interim|profit|results?|metrics?)){0,10}\s*[:–-]?\s*$",
                heading[max(0, titles[-1].start() - 100) : titles[-1].start()],
                re.IGNORECASE,
            )
            or re.search(
                r"\b(?:continuing|discontinued) operations\b", heading, re.IGNORECASE
            )
        ):
            continue
        title = titles[-1].group(0)
        at = heading[titles[-1].end() :]
        remaining = [val for row in headers for _, _, val in row]
        family = (
            "cash"
            if "cash flow" in title.lower()
            else "balance"
            if any(t in title.lower() for t in ("balance", "financial position"))
            else "income"
        )
        # Some IFRS statements (e.g. RTO) do not prefix the revenue row with
        # "continuing operations", but the later profit subtotals clarify that
        # those flow lines cover continuing operations only. Do not use them
        # as full-entity revenue/profit when both scopes are present.
        partial_income = (
            family == "income"
            and any(
                re.search(
                    r"\b(?:profit|loss|income|results?) from (?:discontinued|continuing) operations\b",
                    v,
                    re.IGNORECASE,
                )
                for row in rows[first:]
                for _, _, v in row
            )
            and any(
                re.search(r"\bdiscontinued operations\b", v, re.IGNORECASE)
                for row in rows[first:]
                for _, _, v in row
            )
        )
        attribution = False
        per_share = None
        for row in rows[first:]:
            # Never carry headers through another table/section. In particular a
            # continuing-operations breakdown often repeats 'Revenue' or 'Operating profit'.
            joined = " ".join(v for _, _, v in row)
            if not joined.strip(" _¯"):
                continue
            if (
                LENGTH.search(joined)
                or re.search(
                    r"\b(?:other comprehensive income|total comprehensive income)\b",
                    joined,
                    re.IGNORECASE,
                )
                or TITLES.search(joined)
                or re.fullmatch(
                    r"(?:continuing|discontinued) operations[: ]*",
                    joined,
                    re.IGNORECASE,
                )
                or (
                    NONDAY.search(joined)
                    and not any(numeric(v) is not None for _, _, v in row)
                )
            ):
                break
            # Some filings put the minus/parentheses in *adjacent cells*. Refuse
            # this row rather than treating the unsigned digits as positive.
            if any(v in ("(", ")", "−") for _, _, v in row):
                continue
            names = [
                (name, eps, label)
                for _, _, label in row
                for name, eps in [field_name(label)]
                if name
            ]
            if family == "income":
                labels = [
                    clean(MASK.sub("", v)).strip(" _¯:")
                    for _, _, v in row
                    if numeric(v) is None and v.strip(" _¯")
                ]
                # The statutory income table may introduce its EPS rows with
                # a unit-bearing heading. Notes/blank separator rows are not data.
                eps_heading = next(
                    (
                        m
                        for label in labels
                        if (
                            m := re.fullmatch(
                                r"earnings per (ordinary share|common share|share|ADS)(?:\s*\(([^)]+)\))?",
                                label,
                                re.IGNORECASE,
                            )
                        )
                    ),
                    None,
                )
                if eps_heading:
                    per_share = eps_heading.groups()
                    attribution = False
                    continue
                # A label such as "Shareholders" alone is NOT a profit line. It must be directly
                # below the attribution heading of this income statement. Never cross into OCI.
                if not any(
                    numeric(v) is not None or re.fullmatch(r"[-−]?[0-9,.]+[¢p]", v)
                    for _, _, v in row
                ):
                    attribution = bool(
                        re.fullmatch(
                            r"(?:(?:\(loss\)/profit|profit/\(loss\)|profit|loss|net result|net income\s*/\s*\(loss\)) (?:for the (?:period|half year) )?)?attributable to:?",
                            re.sub(r"[¯_]+", "", joined).strip(),
                            re.IGNORECASE,
                        )
                    )
                    per_share = None
                    continue
                owner = next(
                    (
                        v
                        for _, _, v in row
                        if attribution
                        and re.fullmatch(
                            r"(?:equity holders of the (?:company|parent)|shareholders|owners of the parent|equity holders of the parent company)",
                            v,
                            re.IGNORECASE,
                        )
                        or issuer_symbol
                        and re.fullmatch(
                            r"attributable to "
                            + re.escape(issuer_symbol)
                            + r" shareholders",
                            v,
                            re.IGNORECASE,
                        )
                    ),
                    None,
                )
                if not owner and issuer_symbol:
                    owner = next(
                        (
                            v
                            for _, _, v in row
                            if (
                                attribution
                                and re.match(r"(?:- )?Owners of ", v, re.IGNORECASE)
                                or v.startswith("Net result attributable to owners of ")
                            )
                            and v.split(" of ")[-1].strip() in full_text[:5000]
                        ),
                        None,
                    )
                if owner and not names:
                    names = [("netIncome", None, owner)]
                if per_share:
                    eps_rows = [
                        (
                            label,
                            re.fullmatch(
                                r"(basic|diluted)(?: earnings per (?:ordinary |common )?share)?",
                                label,
                                re.IGNORECASE,
                            ),
                        )
                        for _, _, label in row
                    ]
                    found = [(label, m) for label, m in eps_rows if m]
                    if len(found) == 1:
                        label, match = found[0]
                        basis, eunit = per_share
                        existing = names[0][1] if len(names) == 1 else None
                        if basis.lower() == "share" and existing:
                            basis = existing[2]
                        elif basis.lower() == "share":
                            basis = ""
                        if (
                            not eunit
                            and currency == "USD"
                            and match[1].lower() == "basic"
                        ):
                            declared = re.findall(
                                r"(?<![A-Za-z])Basic earnings per (?:ordinary )?share(?: \([^)]*\))? (?:was (?:up [\d.]+% to )?|up [\d.]+% to )([\d.]+)¢",
                                full_text,
                                re.IGNORECASE,
                            )
                            if (
                                declared
                                and len(set(declared)) == 1
                                and any(v == declared[0] for _, _, v in row)
                            ):
                                eunit = "cents"
                                per_share = (basis, eunit)
                        suffix = {
                            v[-1]
                            for _, _, v in row
                            if re.fullmatch(r"[-−]?[0-9,.]+[¢p]", v)
                        }
                        if len(suffix) == 1:
                            eunit = {"¢": "cents", "p": "pence"}[next(iter(suffix))]
                        expr = f"{match[1]} earnings per {basis}" + (
                            f" ({eunit})" if eunit else ""
                        )
                        match = EPS.fullmatch(expr)
                        names = (
                            [
                                (
                                    "epsBasic"
                                    if match[1].lower() == "basic"
                                    else "epsDiluted",
                                    match,
                                    label,
                                )
                            ]
                            if match
                            else []
                        )
                    else:
                        per_share = None
                attribution = False
            if len(names) != 1:
                continue
            name, eps, label = names[0]
            if partial_income and name in {
                "revenue",
                "operatingIncome",
                "pretaxIncome",
            }:
                continue
            if name not in FLOW_BY_TITLE[family] or any(
                NONDAY.search(v) for _, _, v in row
            ):
                continue
            for lo, hi, raw in row:
                val = (
                    numeric(raw[:-1])
                    if eps and raw.endswith(("¢", "p"))
                    else numeric(raw)
                )
                if val is None:
                    continue
                # Bind a header only when it covers THIS value. Do not infer a missing final column.
                h = " ".join(
                    v for header in headers for l, r, v in header if l <= lo and hi <= r
                )
                h = re.sub(r"(20\d{2})(?=[A-Z$£€])", r"\1 ", h)
                h = re.sub(rf"({MONTH})(?=20\d{{2}})", r"\1 ", h, flags=re.IGNORECASE)
                if re.search(r"\bnotes?\b", h, re.IGNORECASE):
                    continue
                # Some releases split "31 December" and "2025" across different rows.
                year = set(re.findall(r"\b20\d\d\b", h))
                ds = dates(h)
                if (
                    not ds
                    and len(year) == 1
                    and not re.search(r"\b20\d\d\b.*\b20\d\d\b", h)
                ):
                    ds = dates(re.sub(r"\b20\d\d\b", "", h) + " " + next(iter(year)))
                if not ds and len(year) == 1:
                    column_kind = duration(h)
                    if column_kind == "halfYear" or (
                        not column_kind and duration(at) == "halfYear"
                    ):
                        ds = dated_half(h, at, int(next(iter(year))))
                if len(ds) != 1:
                    continue
                end = ds.pop()
                if end.isoformat() > filed:
                    continue
                kind = "instant" if name in INSTANT else duration(h)
                # Allow a single shared duration above every column only when NO competing
                # column duration occurs anywhere in the heading.
                if (
                    not kind
                    and not re.search(
                        r"\b(?:annual|full[- ]year|year ended|nine months|twelve months|quarter|three months)\b",
                        h,
                        re.IGNORECASE,
                    )
                    and duration(at) in ("halfYear", "quarterly")
                ):
                    kind = duration(at)
                if kind not in ("halfYear", "quarterly", "instant"):
                    continue
                scale = unit(h, currency, plain_dollar=plain)
                if scale is None and not UNIT.search(h):
                    scale = unit(" ".join(remaining), currency, plain_dollar=plain)
                if scale is None and re.search(
                    r"Figures are in millions", at, re.IGNORECASE
                ):
                    col_units = set(re.findall(r"US dollar|SA rand", h, re.IGNORECASE))
                    if (
                        len(col_units) == 1
                        and {"us dollar": "USD", "sa rand": "ZAR"}[
                            col_units.pop().lower()
                        ]
                        == currency
                    ):
                        scale = 10**6
                if scale is None:
                    continue
                basis = None
                if eps:
                    basis = (
                        "ADS"
                        if eps[2].lower() in ("ads", "american depositary share")
                        else "ordinary"
                    )
                    eunit = (eps[3] or "").lower()
                    if eps[2].lower() == "share" and not re.search(
                        r"attributable to equity holders of the parent",
                        label,
                        re.IGNORECASE,
                    ):
                        continue
                    if (
                        eunit in ("p", "pence", "pence per share")
                        and currency == "GBP"
                        or eunit in ("us cents", "us¢", "cents")
                        and currency == "USD"
                        or eunit == "cents"
                        and currency in ("ZAR", "EUR")
                    ):
                        scale = 0.01
                    elif eunit in (currency.lower(), currency.lower() + " per share"):
                        scale = 1
                    else:
                        continue
                value = val * Decimal(str(scale))
                value = (
                    int(value) if value == value.to_integral_value() else float(value)
                )
                if name in ("totalLiabilities", "cash", "totalAssets") and value < 0:
                    # Some net-asset presentations show liabilities as deductions.
                    # Do not publish a negative balance or guess which sign to change.
                    continue
                if name == "capex":
                    value = abs(value)
                cells.append(
                    dict(
                        field=name,
                        kind=kind,
                        end=end.isoformat(),
                        value=value,
                        accession=accession,
                        file=filename,
                        filed=filed,
                        title=title,
                        label=label,
                        raw=raw,
                        scale=scale,
                        currency=currency,
                        **({"epsBasis": basis} if basis else {}),
                        **(
                            {"restated": True}
                            if re.search(
                                r"\b(?:restated|re[- ]?presented|reclassified|revised)\b",
                                h,
                                re.IGNORECASE,
                            )
                            else {}
                        ),
                    )
                )
    return cells + filed_interim_positioned.read(
        body, accession, filename, filed, currency, issuer_symbol=issuer_symbol
    )
