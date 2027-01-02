"""Read dated columns of statutory consolidated 6-K tables. Pure: no HTTP or files.

Coordinates, not ordinal positions, bind values to headers. An annual or nine-month
column cannot be mistaken for a half-year, even when it is the leftmost column.
"""

import re
from datetime import date
from decimal import Decimal

import backfill_q4_eps_8k as html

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
    r"(?:adjusted|non[- ](?:GAAP|IFRS)|underlying|constant currency|segment information|excluding exceptional|parent company only|individual financial|pro forma|continuing operations only|discontinued operations only|forecast|guidance)",
    re.IGNORECASE,
)
TITLES = re.compile(
    r"\b(?:(?:condensed |consolidated |interim |unaudited |group )*(?:consolidated|group) (?:condensed |interim |summari[sz]ed )*(?:statements? of (?:financial position|income|operations|cash flows?|profit (?:or|and) loss)|income statements?|balance sheets?|cash flow statements?))\b",
    re.IGNORECASE,
)
LENGTH = re.compile(
    r"\b(half[- ]year|(?:six|6)[- ]months?|(?:twenty[- ]six|26)[- ]weeks?|quarter|(?:three|3)[- ]months?|(?:thirteen|13)[- ]weeks?|(?:nine|9|twelve|12)[- ]months?|year)\s+(?:period\s+)?ended\b",
    re.IGNORECASE,
)
MASK = re.compile(r"\((?:notes?\s+[\d, and]+|unaudited)\)|\[\d+\]", re.IGNORECASE)
FIELDS = {
    "revenue": r"(?:total |group )?(?:revenue|revenues|net sales|turnover)",
    "operatingIncome": r"operating (?:profit|income|loss)|profit from operations",
    "pretaxIncome": r"(?:income|profit|loss)(?:/\(loss\)| \(loss\))? before (?:income )?tax(?:es|ation)?",
    "netIncome": r"(?:net (?:income|profit|loss)|profit(?:/\(loss\))?|earnings|loss)(?: for the (?:period|half year|quarter))? attributable to (?:the )?(?:owners of the parent|parent shareholders|equity shareholders of the parent|ordinary shareholders of the parent)",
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
    r"(basic|diluted) (?:earnings|loss|income) per (ordinary share|common share|ads|american depositary share)(?:\s*\(([^)]+)\))?",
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
MONTH_DAY = re.compile(rf"\b(?:\d{{1,2}}\s+{MONTH}|{MONTH}\s+\d{{1,2}})\b", re.I)


def clean(v):
    return " ".join(v.replace("\u200b", "").replace("\ufeff", "").split())


class Captions(html._TableParser):
    """Keep headings immediately preceding tables, discarding footnote superscripts."""

    def __init__(self):
        super().__init__()
        self.captions = []
        self.before = ""
        self.sup = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.before = clean(self._before_table)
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

    def handle_data(self, data):
        if not self.sup:
            super().handle_data(data)


def grid(table):
    for row, spans in zip(table, table.spans, strict=True):
        left, line = 0, []
        for val, width in zip(row, spans, strict=True):
            if val := clean(val):
                line.append((left, left + width, val))
            left += width
        yield line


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
            r"(?:presented|expressed|stated) in (?:millions of )?(?:US dollars|United States dollars|U\.S\. dollars)",
            " ".join(re.sub(r"<[^>]{1,180}>", " ", body).split()),
            re.IGNORECASE,
        )
    )
    # A prior RF/IFRS paragraph in an unrelated table is not a licence to interpret local GAAP.
    parser = Captions()
    parser.feed(body)
    parser.close()
    cells = []
    for cap, table in zip(parser.captions, parser.tables, strict=True):
        rows = list(grid(table))
        if table.rowspan or not rows or len(rows) > 2000:
            continue
        first = next(
            (
                i
                for i, row in enumerate(rows)
                if any(field_name(v)[0] for _, _, v in row)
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
            or NONDAY.search(heading)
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
        attribution = False
        for row in rows[first:]:
            # Never carry headers through another table/section. In particular a
            # continuing-operations breakdown often repeats 'Revenue' or 'Operating profit'.
            joined = " ".join(v for _, _, v in row)
            if (
                LENGTH.search(joined)
                or re.search(
                    r"\b(?:other comprehensive income|total comprehensive income)\b",
                    joined,
                    re.I,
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
            if any(v in ("(", ")", "-", "−") for _, _, v in row):
                continue
            names = [
                (name, eps, label)
                for _, _, label in row
                for name, eps in [field_name(label)]
                if name
            ]
            if family == "income":
                # A label such as "Shareholders" alone is NOT a profit line. It must be directly
                # below the attribution heading of this income statement. Never cross into OCI.
                if not any(numeric(v) is not None for _, _, v in row):
                    attribution = bool(
                        re.fullmatch(
                            r"(?:profit (?:for the period )?)?attributable to:?",
                            joined,
                            re.I,
                        )
                    )
                    continue
                owner = next(
                    (
                        v
                        for _, _, v in row
                        if attribution
                        and re.fullmatch(
                            r"(?:equity holders of the (?:company|parent)|shareholders|owners of the parent)",
                            v,
                            re.I,
                        )
                        or issuer_symbol
                        and re.fullmatch(
                            r"attributable to "
                            + re.escape(issuer_symbol)
                            + r" shareholders",
                            v,
                            re.I,
                        )
                    ),
                    None,
                )
                if owner and not names:
                    names = [("netIncome", None, owner)]
                attribution = False
            if len(names) != 1:
                continue
            name, eps, label = names[0]
            if name not in FLOW_BY_TITLE[family] or any(
                NONDAY.search(v) for _, _, v in row
            ):
                continue
            for lo, hi, raw in row:
                val = numeric(raw)
                if val is None:
                    continue
                # Bind a header only when it covers THIS value. Do not infer a missing final column.
                h = " ".join(
                    v for header in headers for l, r, v in header if l <= lo and hi <= r
                )
                if re.search(r"\bnotes?\b", h, re.IGNORECASE):
                    continue
                # Some releases split "31 December" and "2025" across different rows.
                year = set(re.findall(r"\b20\d\d\b", h))
                ds = dates(h)
                if not ds:
                    if len(year) == 1 and not re.search(r"\b20\d\d\b.*\b20\d\d\b", h):
                        ds = dates(
                            re.sub(r"\b20\d\d\b", "", h) + " " + next(iter(year))
                        )
                if not ds and len(year) == 1:
                    # Some statutory tables put the shared day/month in their title.
                    # A second, competing fiscal month makes this shortcut unsafe.
                    day_months = set(MONTH_DAY.findall(heading[titles[-1].start() :]))
                    if len(day_months) == 1 and not MONTH_DAY.search(h):
                        ds = dates(f"{next(iter(day_months))} {next(iter(year))}")
                if len(ds) != 1:
                    continue
                end = ds.pop()
                if end.isoformat() > filed:
                    continue
                kind = "instant" if name in INSTANT else duration(h)
                # Allow a single shared duration above every column only when NO competing
                # column duration occurs anywhere in the heading.
                if not kind and duration(at) in ("halfYear", "quarterly"):
                    kind = duration(at)
                if kind not in ("halfYear", "quarterly", "instant"):
                    continue
                scale = unit(h, currency, plain_dollar=plain)
                if scale is None and not UNIT.search(h):
                    scale = unit(" ".join(remaining), currency, plain_dollar=plain)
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
                    if (
                        eunit in ("p", "pence")
                        and currency == "GBP"
                        or eunit in ("us cents", "us¢", "cents")
                        and currency == "USD"
                    ):
                        scale = 0.01
                    elif eunit == currency.lower():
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
                    )
                )
    return cells
