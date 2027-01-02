"""Read dated columns of statutory consolidated 6-K tables. Pure: no HTTP or files.

Coordinates, not ordinal positions, bind values to headers. An annual or nine-month
column cannot be mistaken for a half-year, even when it is the leftmost column.
"""

import re
from datetime import date
from decimal import Decimal
from html import unescape

import backfill_q4_eps_8k as html
import filed_interim_owners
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
    r"(?:adjusted|non[- ](?:GAAP|IFRS)|underlying|core (?:profit|earnings|income|revenue|results?)|constant currency|(?:by (?:reportable )?segments?|segments? (?:information|results?|[a-z]\b))|excluding exceptional|parent company only|individual financial|pro forma|continuing operations only|discontinued operations only|forecast|guidance)",
    re.IGNORECASE,
)
TITLES = re.compile(
    r"\b(?:(?:condensed |consolidated |interim |unaudited |group |semi[- ]annual )*(?:consolidated|group) (?:condensed |interim |summari[sz]ed |semi[- ]annual )*(?:statements? of (?:financial position|income|operations|cash flows?|profit(?: (?:or|and) loss)?(?! (?:appropriation|distribution))|loss|comprehensive (?:income|loss))|income statements?|balance sheets?|cash flow statements?))\b",
    re.IGNORECASE,
)
LENGTH = re.compile(
    r"\b(half[- ]year|(?:six|6)[- ]months?|(?:twenty[- ]six|26)[- ]weeks?|quarter|(?:three|3)[- ]months?|(?:thirteen|13)[- ]weeks?|(?:nine|9|twelve|12)[- ]months?|years?)\s+(?:period\s+)?(?:ended|to)\b",
    re.IGNORECASE,
)
MASK = re.compile(r"\((?:notes?\s+[\d, and]+|unaudited)\)|\[\d+\]", re.IGNORECASE)
FIELDS = {
    "revenue": r"(?:(?:total |group )?(?:net revenues?|revenues?(?:, net)?|net sales|sales|operating revenues?|revenue from contracts with customers|turnover)|consolidated sales revenue)",
    "operatingIncome": r"(?:total )?operating (?:profit|income|loss)|(?:profit|income|loss) from operations",
    "pretaxIncome": r"(?:income|profit|loss)(?:/\(loss\)| \(loss\))? (?:for the period )?before (?:income )?tax(?:es|ation)?(?: expense)?",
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
# Known monetary codes only. An unrestricted three-letter prefix could
# recognize an ordinary word such as "from" as the invented currency FRO
# and magnitude m, poisoning an otherwise clear "£ millions" caption.
ISO_CODES = (
    "USD|EUR|GBP|JPY|CNY|RMB|HKD|AUD|CAD|CHF|SGD|NZD|KRW|TWD|INR|"
    "MYR|IDR|THB|VND|PHP|BRL|ARS|MXN|COP|CLP|PEN|ZAR|ILS|TRY|AED|"
    "SAR|KZT|SEK|NOK|DKK|ISK|PLN|CZK|HUF|RON|BGN|RUB|UAH|QAR|"
    "KWD|OMR|BHD|EGP|NGN|NAD|MUR|PAB|UYU|PKR|BDT|LKR|GHS|XAF|XOF"
)
UNIT = re.compile(
    rf"(?<!\w)(US\$|HK\$|A\$|C\$|[$£€]|{ISO_CODES})\s*(?:in\s+)?(?:['’]\s*)?(millions?|thousands?|billions?|m|mn|bn|000s?)\b",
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
NON_VALUE_COLUMN = re.compile(
    r"(?:\bchange\b|\bvariance\b|\bvs\.?\b|%|\bpercentage\b|\bgrowth\b|\bconvenience\b|\btranslated\b|\bsegments?\b|\b(?:before|excluding) exceptional items\b|\bexceptional items and remeasurements\b|\bnon[- ](?:gaap|ifrs)\b|\badjusted\b|\bunderlying\b)",
    re.IGNORECASE,
)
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


def statement_tables(parser):
    """Some releases print one whole page heading in a separate single-cell table.

    Carry a bare statutory title only to its immediately adjacent table, with no
    intervening text. Never attach titles to later notes or to another statement.
    """
    pending = ""
    dated_title = False
    for cap, table in zip(parser.captions, parser.tables, strict=True):
        rows = list(grid(table))
        labels = [v for row in rows for _, _, v in row]
        bind = (
            not cap.strip()
            and pending
            and (
                not dated_title
                or len(dates(" ".join(v for r in rows[:5] for _, _, v in r))) >= 2
            )
        )
        effective = pending if bind else cap
        pending = ""
        dated_title = False
        if len(labels) == 1 and (
            TITLES.fullmatch(labels[0])
            or re.fullmatch(
                r"(?:consolidated|group) statements? of changes in equity",
                labels[0],
                re.IGNORECASE,
            )
        ):
            pending = labels[0]
            continue
        # LAES 2025: page heading is a literal numbered one-row statutory
        # title. Number is a heading index, never a financial value.
        if (
            len(labels) == 2
            and re.fullmatch(r"[1-9]\d?\.", labels[0])
            and re.fullmatch(
                TITLES.pattern + r"(?:\s*/\s*\(loss\))?",
                labels[1],
                re.IGNORECASE,
            )
            and len([row for row in rows if row]) == 1
        ):
            pending = labels[1]
            continue
        # MOB 2024–2026: one to three title-only rows print the legal
        # issuer, statutory statement heading and exact half-year date.
        # Bind only the immediately next captionless table, and only when
        # that table itself prints both actual comparative dates.
        if 1 <= len(labels) <= 3 and all(len(row) <= 1 for row in rows):
            joined = " ".join(labels)
            matches = list(TITLES.finditer(joined))
            if len(matches) == 1:
                prefix, suffix = (
                    joined[: matches[0].start()].strip(),
                    joined[matches[0].end() :].strip(),
                )
                company = not prefix or bool(
                    re.fullmatch(
                        r"[A-Za-z][A-Za-z0-9&.,’'/ -]{0,100} (?:Limited|Ltd\.?|Inc\.?|PLC|Corp\.?|Corporation|N\.V\.|S\.A\.)",
                        prefix,
                        re.IGNORECASE,
                    )
                )
                if (
                    company
                    and not NONDAY.search(joined)
                    and re.fullmatch(
                        rf"(?:and other comprehensive (?:income|loss) )?for the (?:half[- ]year|(?:six|6)[- ]months?) ended {DATE.pattern}"
                        r"(?:\s*\(in (?:US|U\.?S\.?|United States) dollars, except for EPS data\))?",
                        suffix,
                        re.IGNORECASE,
                    )
                ):
                    pending = joined
                    dated_title = True
                    continue
        yield effective, table, rows


def split_year_blocks(cap, rows):
    """A statutory table may stack distinct year panels rather than use side-by-side years.

    Require a literal common half-year end (month/day), repeated year stubs,
    column labels explicitly identifying the total, and a recognized income
    statement heading. Never infer a year for an unlabeled column or accept
    the before-exceptional-only amounts.
    """
    if not rows:
        return [rows]
    first = next(
        (i for i, row in enumerate(rows) if any(field_name(v)[0] for _, _, v in row)),
        len(rows),
    )
    head = " ".join([cap] + [v for row in rows[:first] for _, _, v in row])
    shared = {
        m[1]
        for text in [cap] + [v for row in rows[:first] for _, _, v in row]
        if (
            m := re.search(
                rf"\b(?:half[- ]year|(?:six|6)[- ]months?) ended\s+({MONTH_DAY.pattern})$",
                text,
                re.IGNORECASE,
            )
        )
    }
    if len(shared) != 1 or not TITLES.search(head):
        return [rows]
    # Only a printed year in the label/stub and a separate monetary total
    # column at the same coordinates in every panel can establish the binding.
    panels = []
    for i, row in enumerate(rows):
        if not row or row[0][0] != 0 or not re.fullmatch(r"20\d\d", row[0][2]):
            continue
        totals = [
            (lo, hi)
            for lo, hi, v in row[1:]
            if re.match(
                r"^total\s*(?:US\$|HK\$|A\$|C\$|[$£€]|[A-Z]{3})", v, re.IGNORECASE
            )
        ]
        if len(totals) == 1 and all(
            v.lower().startswith(
                ("notes", "total", "before exceptional", "exceptional items")
            )
            for _, _, v in row[1:]
        ):
            panels.append((i, int(row[0][2]), totals[0]))
    if (
        len(panels) < 2
        or panels[0][0] >= first
        or len({year for _, year, _ in panels}) != len(panels)
        or len({span for _, _, span in panels}) != 1
    ):
        return [rows]
    # The shared month-day belongs to the explicitly stated six-month period;
    # only the printed year for each panel is added to its own total coordinates.
    result = []
    for n, (i, year, (lo, hi)) in enumerate(panels):
        stop = panels[n + 1][0] if n + 1 < len(panels) else len(rows)
        scoped = [(lo, hi, f"six months ended {next(iter(shared))} {year}")]
        result.append(rows[: panels[0][0]] + [rows[i], scoped] + rows[i + 1 : stop])
    return result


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
    # "Euro thousands" is the same explicit unit as EUR thousands (LANV).
    text = re.sub(
        r"\beuros?(?=\s+(?:thousands?|millions?|billions?)\b)",
        "EUR",
        text,
        flags=re.IGNORECASE,
    )
    # Some statutory headers join the label and currency ("Total£m").
    text = re.sub(
        r"\btotal(?=(?:US\$|HK\$|A\$|C\$|[$£€]|[A-Z]{3}))",
        "Total ",
        text,
        flags=re.IGNORECASE,
    )
    for money, scale in UNIT.findall(text):
        amount = UNITS.get(scale.lower().rstrip("s"))
        code = CURRENCIES.get(money.upper(), money.upper())
        if money == "$" and plain_dollar:
            code = "USD"
        if code != file_currency or amount is None:
            return None
        matches.add(amount)
    return next(iter(matches)) if len(matches) == 1 else None


MONEY_WORD = (
    r"United States dollars?|U\.?S\.? dollars?|US\$|USD|Chinese renminbi|Renminbi|RMB|CNY|"
    r"Hong Kong dollars?|HK\$|HKD|Australian dollars?|A\$|AUD|Canadian dollars?|C\$|CAD|"
    r"Singapore dollars?|SGD|New Zealand dollars?|NZD|British pounds?|pounds sterling|GBP|"
    r"euros?|EUR|£|€|SA rand|ZAR|Japanese yen|JPY|KRW|CHF|INR|MXN|BRL"
)


def header_currencies(value):
    """Explicit currency words, including bare local/convenience column labels."""
    aliases = {
        "unitedstatesdollar": "USD",
        "usdollar": "USD",
        "us$": "USD",
        "chineserenminbi": "CNY",
        "renminbi": "CNY",
        "rmb": "CNY",
        "hongkongdollar": "HKD",
        "hk$": "HKD",
        "australiandollar": "AUD",
        "a$": "AUD",
        "canadiandollar": "CAD",
        "c$": "CAD",
        "singaporedollar": "SGD",
        "newzealanddollar": "NZD",
        "britishpound": "GBP",
        "poundssterling": "GBP",
        "euro": "EUR",
        "£": "GBP",
        "€": "EUR",
        "sarand": "ZAR",
        "japaneseyen": "JPY",
    }
    # Symbols do not require a word boundary after them. Currency abbreviations
    # do, so that 'net income' or a company name never acts as a currency.
    result = set()
    for m in re.finditer(
        rf"(?<![A-Za-z])(?:{MONEY_WORD})(?![A-Za-z])", value, re.IGNORECASE
    ):
        raw = re.sub(r"[ .]", "", m[0]).lower()
        if raw.endswith("s") and raw not in ("poundssterling",):
            raw = raw[:-1]
        result.add(aliases.get(raw, raw.upper()))
    return result


def stated_scale(value):
    """A shared table-level scale printed as 'in thousands [of USD]'.

    Reject share-count-only scales. A caption saying 'all amounts in thousands,
    except share...' establishes a monetary scale; one saying 'thousands of
    shares' does not.
    """
    scales = {
        UNITS[m[1].lower().rstrip("s")]
        for m in re.finditer(
            rf"\b(?:in|stated in|expressed in|amounts in|amount in|figures in)\s+"
            rf"(thousands?|millions?|billions?)(?=\s*(?:[,.)]|$)|\s+of\s+(?:{MONEY_WORD}))",
            value,
            re.IGNORECASE,
        )
    }
    return next(iter(scales)) if len(scales) == 1 else None


def full_money_declaration(value):
    """An affirmative, literal currency declaration with no implied scale."""
    return {
        code
        for m in re.finditer(
            rf"\b(?:in|expressed in|presented in|stated in)\s+({MONEY_WORD})",
            value,
            re.IGNORECASE,
        )
        for code in header_currencies(m[1])
    }


def reporting_currencies(value):
    # The exact statement-wide reporting-currency declaration, never a note
    # about functional currency, a foreign transaction, or a convenience rate.
    return {
        code
        for m in re.finditer(
            rf"(?:financial statements|financial information)\s+(?:are|is|have been|has been)\s+"
            rf"(?:expressed|presented|stated) in\s+({MONEY_WORD})([^.;]{{0,100}})",
            value,
            re.IGNORECASE,
        )
        if not re.search(
            r"except (?:that|in some)|in some instances|convenience|translation for",
            m[2],
            re.IGNORECASE,
        )
        for code in header_currencies(m[1])
    }


def resolved_shared_scale(header, common, currency, document_currency):
    """Only a printed column currency or a single statement-wide currency.

    A dual-currency heading (RMB AND US$) can lend its shared magnitude but
    cannot choose between the two; the actual column must say which one.
    """
    column = header_currencies(header)
    if column and column != {currency}:
        return None
    caption = header_currencies(common)
    chosen = column or caption or document_currency
    if chosen != {currency}:
        return None
    shared = stated_scale(common)
    if shared is not None:
        return shared
    # Full dollars must be explicitly stated (not inferred from '$' or from
    # the absence of thousands in a table). Do not use a mixed currency caption.
    if UNIT.search(common) or re.search(
        r"\b(?:thousands?|millions?|billions?)\b", common, re.IGNORECASE
    ):
        return None
    if caption == {currency} and full_money_declaration(common) == {currency}:
        return 1
    if (
        not caption
        and document_currency == {currency}
        and not re.search(
            r"\b(?:thousands?|millions?|billions?)\b", common, re.IGNORECASE
        )
    ):
        return 1
    return None


def duration(header):
    kinds = set()
    if re.search(
        r"\b(?:half[- ]year|first half|semi[- ]annual|(?:1H|H1)(?:\s+20\d\d)?|six[- ]months?|6[- ]months?)\b",
        header,
        re.IGNORECASE,
    ):
        kinds.add("halfYear")
    if re.search(
        r"\b(?:full[- ]year|annual|(?:nine|9|twelve|12)[- ]months?|rolling|trailing|second quarter|Q[1-4]|[1-4]Q)\b",
        header,
        re.IGNORECASE,
    ):
        kinds.add("other")
    if re.search(r"\byears? ended(?=\d)", header, re.IGNORECASE):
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


def ordinary_cent_rows(pages, currency):
    """Only an exact unadjusted row can identify generic cents as ordinary-share EPS.

    Use the dates and raw amounts in both tables, not a prose mention of
    ordinary shares or ADSs somewhere in the same filing. This note never
    supplies an EPS value to the writer.
    """
    proof = set()
    if currency not in {"USD", "EUR", "ZAR"}:
        return proof
    for _, _, rows in pages:
        for i, row in enumerate(rows):
            labels = [
                (v, m)
                for _, _, v in row
                if (
                    m := re.fullmatch(
                        r"(Basic|Diluted) earnings per (?:ordinary|common) share \((?:(US|Euro|South African) )?cents\)",
                        v,
                        re.I,
                    )
                )
            ]
            if len(labels) != 1:
                continue
            m = labels[0][1]
            declared = {"us": "USD", "euro": "EUR", "south african": "ZAR"}.get(
                (m[2] or "").lower()
            )
            if not declared:
                # A currency printed on this same table's statutory earnings row
                # can qualify unadorned cents. Do not borrow a currency from other tables.
                linked = {
                    unit(v, currency)
                    for r in rows[:i]
                    for _, _, v in r
                    if re.fullmatch(
                        r"(?:Net earnings|Net (?:profit|income)|Profit for the period) \([^)]+\)",
                        v,
                        re.I,
                    )
                }
                if len(linked) != 1 or None in linked:
                    continue
            elif declared != currency:
                continue
            headers = [
                r
                for r in rows[:i]
                if any(
                    re.fullmatch(
                        rf"(?:six months|half[- ]year) ended (?:\d{{1,2}} {MONTH}|{MONTH} \d{{1,2}})",
                        v,
                        re.I,
                    )
                    for _, _, v in r
                )
            ]
            if len(headers) != 1:
                continue
            header = headers[0]
            period = next(v for _, _, v in header if "ended" in v.lower())
            scope = {}
            for a, b, v in header:
                if not re.fullmatch(r"20\d{2}", v):
                    continue
                ds = dates(period + " " + v)
                if len(ds) == 1:
                    scope[(a, b)] = ds.pop().isoformat()
            pairs = [
                (scope[(a, b)], numeric(v))
                for a, b, v in row
                if (a, b) in scope and numeric(v) is not None
            ]
            if len(pairs) >= 2 and len(pairs) == len(scope) == len(
                {d for d, _ in pairs}
            ):
                proof.add((m[1].lower(), tuple(sorted(pairs))))
    return proof


def read(
    body, accession, filename, filed, currency, *, issuer_symbol=None, issuer_names=()
):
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
    stated_reporting_currency = reporting_currencies(full_text)
    if (
        len(stated_reporting_currency) == 1
        and currency not in stated_reporting_currency
    ):
        return []
    # A convenience USD column is not the issuer's reporting currency.
    # The actual filings identify the converted worksheet explicitly. Even
    # if a legacy report file is USD, do not treat these translations as the
    # filed primary monetary amounts.
    if currency == "USD" and re.search(
        r"(?:translations? of[^.;]{1,260}?from (?:RMB|HK\$|Hong Kong dollars?|Renminbi)[^.;]{0,140}?into (?:US\$|USD|U\.?S\.? dollars?)"
        r"[^.;]{0,150}?solely for (?:the )?convenience"
        r"|(?:U\.?S\.? dollars?|United States dollars?|US\$|USD)(?:[”’)\s]+)amounts disclosed in [^.;]{0,120}?financial statements[^.;]{0,100}?solely for (?:the )?convenience)",
        full_text,
        re.IGNORECASE,
    ):
        return []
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
    statement_dates = set()
    half_equity_ends = set()

    def dated_half(header, heading, year):
        # A year-only column is bound to a date already printed by the issuer.
        # Never shift the day/month across years (52/53-week reporters).
        # An explicit first-half equity reconciliation lists both opening and
        # closing dates. The verified six-month duration supplies the date for
        # an otherwise year-only First Half heading.
        if re.search(r"\bfirst half\b", header, re.IGNORECASE):
            equity = {d for d in half_equity_ends if d.year == year}
            if equity:
                return equity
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
            candidates = {
                d
                for d in report_dates | statement_dates
                if d.year == year and d.month in months
            }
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
        candidates = {
            d for d in report_dates | statement_dates if abs((d - target).days) <= 7
        }
        return candidates & report_dates or candidates & statement_dates

    def explicitly_restated(header, adjacent_note):
        if re.search(
            r"\b(?:restated|re[- ]?presented|reclassified|revised)\b",
            header,
            re.IGNORECASE,
        ):
            return True
        marks = re.findall(r"\b(20\d\d)\s*\(([a-z])\)", header, re.IGNORECASE)
        return any(
            re.search(
                rf"^\({re.escape(mark)}\)\s*{year}\s+(?:comparatives?|comparative (?:figures|amounts)|figures)\s+(?:have been |were |are )?(?:restated|re[- ]?presented|reclassified|revised)\b",
                adjacent_note,
                re.IGNORECASE,
            )
            for year, mark in marks
        )

    # A prior RF/IFRS paragraph in an unrelated table is not a licence to interpret local GAAP.
    parser = Captions()
    parser.feed(body)
    parser.close()
    # Exact date rows in statutory equity and balance statements disambiguate
    # a trade/repurchase date close to an actual comparative fiscal close.
    statement_pages = list(statement_tables(parser))
    restatement_notes = {}
    for i, table in enumerate(parser.tables[:-1]):
        note = parser.captions[i + 1]
        # UL's EPS rows continue in a separate adjacent table with no other
        # caption; its comparative note follows that second table.
        if not note.strip() and i + 2 < len(parser.tables):
            labels = [v for row in list(grid(parser.tables[i + 1])) for _, _, v in row]
            if labels and re.fullmatch(r"earnings per share", labels[0], re.IGNORECASE):
                note = parser.captions[i + 2]
        restatement_notes[id(table)] = note
    equity_scope = False
    for cap, table, rows in statement_pages:
        equity_header = re.search(
            r"(?:consolidated|group) (?:interim )?statements? of changes in equity",
            cap,
            re.IGNORECASE,
        )
        # A continuation without its own title can only follow the immediately
        # preceding equity statement and must explicitly identify its half-year.
        first_label = next((row[0][2] for row in rows if row), "")
        continuation = (
            equity_scope
            and not cap.strip()
            and re.fullmatch(
                r"20\d\d half[- ]year|first half\s*[-–:]?\s*20\d\d",
                first_label,
                re.IGNORECASE,
            )
        )
        equity_scope = bool(equity_header or continuation)
        if equity_scope:
            year = None
            endpoints = set()
            for row in rows:
                if not row:
                    continue
                label = row[0][2]
                m = re.fullmatch(
                    r"(?:first half\s*[-–:]?\s*(20\d\d)|(20\d\d) half[- ]year)",
                    label,
                    re.IGNORECASE,
                )
                if m:
                    if year and len(endpoints) == 2:
                        start, end = sorted(endpoints)
                        if (
                            start.year == year
                            and end.year == year
                            and 164 <= (end - start).days <= 199
                        ):
                            half_equity_ends.add(end)
                            statement_dates.add(end)
                    year = int(m[1] or m[2])
                    endpoints = set()
                elif year and DATE.fullmatch(
                    re.sub(r"^(?:At|As at|On)\s+", "", label, flags=re.IGNORECASE)
                ):
                    endpoints.update(dates(label))
                for _, _, label in row:
                    if equity_header and re.match(
                        r"^(?:At|On|As at) ", label, re.IGNORECASE
                    ):
                        statement_dates.update(dates(label))
            if year and len(endpoints) == 2:
                start, end = sorted(endpoints)
                if (
                    start.year == year
                    and end.year == year
                    and 164 <= (end - start).days <= 199
                ):
                    half_equity_ends.add(end)
                    statement_dates.add(end)
        elif re.search(
            r"(?:consolidated|group) (?:balance sheet|statement of financial position)",
            cap,
            re.IGNORECASE,
        ):
            # Date proof is column-bound even in a split year/month-day
            # header (e.g. PUK, 2025 colspan over both "30 Jun" and "31 Dec").
            # Bind only cells that cover the narrower, exact month/day column;
            # never borrow a neighbouring year's label or an unrelated date.
            header_rows = list(grid(table))[:8]
            for lo, hi, _ in (v for row in header_rows for v in row):
                head = " ".join(
                    v for row in header_rows for left, right, v in row if left <= lo and hi <= right
                )
                explicit = dates(head)
                statement_dates.update(explicit)
                if explicit:
                    continue
                year = set(re.findall(r"\b20\d\d\b", head))
                day = set(MONTH_DAY.findall(head))
                if len(year) == 1 and len(day) == 1:
                    statement_dates.update(
                        dates(next(iter(day)) + " " + next(iter(year)))
                    )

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
                    v for hdr in rows[:i] for left, right, v in hdr if left <= lo and hi <= right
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
        for cap, _, rows in statement_pages:
            if not re.search(r"income statement", cap, re.IGNORECASE):
                continue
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

    cent_rows = ordinary_cent_rows(statement_pages, currency)
    cells = []
    for cap, rows, adjacent_note in (
        (caption, block, restatement_notes.get(id(table), ""))
        for caption, table, page in statement_pages
        for block in split_year_blocks(caption, page)
    ):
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
        scoped_header = bool(
            re.search(
                r"\b(?:continuing|discontinued) operations\b", heading, re.IGNORECASE
            )
        )
        has_total_result = any(
            re.fullmatch(
                r"(?:total net (?:profit|loss|income)|(?:total )?(?:profit|loss)(?:/\(loss\)|/profit)? for the period)",
                v,
                re.IGNORECASE,
            )
            for row in rows[first:]
            for _, _, v in row
        )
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
                r"\b(?:reconciliation|breakdown|components|disaggregation|details|analysis|impacts? of[^.;]{0,60}?adjustments)\b[^.;]{0,190}\b(?:in|from|of|on)(?: the)?\s*$",
                heading[max(0, titles[-1].start() - 220) : titles[-1].start()].strip()
                + " ",
                re.IGNORECASE,
            )
            or scoped_header
            and not has_total_result
        ):
            continue
        title = titles[-1].group(0)
        combined_oci = bool(
            re.search(r"statements? of comprehensive (?:income|loss)", title, re.I)
        )
        if combined_oci:
            # In a combined income + OCI statement the statutory P&L appears
            # before a separate explicit OCI heading (e.g. a statutory IAS 1
            # single statement). A pure OCI statement, or one with no clear
            # break, does NOT qualify.
            boundary = next(
                (
                    i
                    for i, row in enumerate(rows[first:], first)
                    if any(
                        re.fullmatch(
                            r"other comprehensive \(?(?:income|loss)\)?(?: */? *\(?(?:income|loss)\)?)?(?:, net of tax)?[: ]*",
                            v,
                            re.I,
                        )
                        for _, _, v in row
                    )
                ),
                None,
            )
            if boundary is None:
                continue
            pre_oci = [
                v
                for row in rows[first:boundary]
                if any(numeric(x) is not None for _, _, x in row)
                for _, _, v in row
                if numeric(v) is None
            ]
            # An OCI-only table can begin with carried-forward net income.
            # Require a distinct statutory P&L line (not a narrative or
            # empty revenue header) AND the labeled total before the boundary.
            reported = {field_name(v)[0] for v in pre_oci}
            statutory_flows = (
                "revenue" in reported or {"operatingIncome", "pretaxIncome"} <= reported
            )
            reported_result = any(
                re.fullmatch(
                    r"(?:(?:total )?net (?:profit|loss|income)|(?:total )?(?:profit|loss)(?:/\(loss\)|/profit)? for (?:the )?(?:financial )?period)",
                    v,
                    re.I,
                )
                or filed_interim_owners.owner_label(
                    v, False, issuer_symbol, issuer_names
                )
                for v in pre_oci
            )
            if not statutory_flows or not reported_result:
                continue
            rows = rows[
                :boundary
            ]  # No row from OCI or a subsequent note belongs to this P&L.
        at = heading[titles[-1].end() :]
        # Shared scale is authoritative only in the statutory caption or
        # its stub/header labels, not a neighbouring convenience columns'
        # currency or a random currency in the document.
        cap_titles = list(TITLES.finditer(cap))
        after_title = cap[cap_titles[-1].end() :] if cap_titles else ""
        common_units = clean(
            " ".join(
                [after_title]
                + [val for row in headers for lo, _, val in row if lo == 0]
            )
        )
        if re.search(
            r"\b(?:appropriation|distribution) of profit\b|statement of profit (?:appropriation|distribution)\b",
            heading,
            re.IGNORECASE,
        ):
            continue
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
        partial_income = family == "income" and (
            scoped_header
            or any(
                re.search(
                    r"\b(?:profit|loss|income|results?)(?: from| for the (?:financial )?period\s*[-–—:]) (?:discontinued|continuing) operations?\b",
                    v,
                    re.IGNORECASE,
                )
                for row in rows[first:]
                for _, _, v in row
            )
            and any(
                re.search(r"\bdiscontinued operations?\b", v, re.IGNORECASE)
                for row in rows[first:]
                for _, _, v in row
            )
        )
        # A statement may print distinct external and related-party revenues
        # and then its statutory total (e.g. China US-GAAP reports). A row
        # merely called "Revenues" is not proof of the combined total when
        # another revenue component is present. Never synthesize the total.
        component_sales = family == "income" and any(
            re.match(
                r"^(?:(?:net )?revenues?|sales)(?: *[-–—,:]| (?:from|to)) *"
                r"(?:related parties|related party|third parties|third party|"
                r"unrelated parties|non[- ]related parties)\b",
                v,
                re.I,
            )
            or re.fullmatch(
                r"(?:related[- ]party|third[- ]party) (?:net )?(?:revenues?|sales)",
                v,
                re.I,
            )
            for row in rows[first:]
            for _, _, v in row
        )
        if family == "income":
            # Protect plain "Sales" when e.g. production service revenue is
            # printed separately and the aggregate is unlabeled. Restrict the
            # test to the primary revenue block before costs/operating income.
            sale_captions = set()
            for revenue_row in rows[first:]:
                labels = [v for _, _, v in revenue_row if v and numeric(v) is None]
                if any(
                    re.match(
                        r"^(?:costs? of|gross (?:profit|loss|margin)|(?:total )?operating (?:income|expenses?|profit|loss)|loss from operations)",
                        v,
                        re.I,
                    )
                    for v in labels
                ):
                    break
                if not any(numeric(v) is not None for _, _, v in revenue_row):
                    continue
                sale_captions.update(
                    v.casefold()
                    for v in labels
                    if re.search(r"\b(?:net sales|sales|revenues?)\b", v, re.I)
                    and not re.search(
                        r"\b(?:costs?|expenses?|taxes?|margin|percent)\b", v, re.I
                    )
                )
            component_sales |= len(sale_captions) > 1
        attribution = False
        total_context = not partial_income
        unsigned_loss_columns = set()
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
                    r"\b(?:(?:other|total) comprehensive\s+\(?(?:income|loss)|"
                    r"comprehensive (?:income|loss) attributable to|"
                    r"(?:income|loss) and comprehensive (?:income|loss))\b",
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
                # Some statutory reports print positive magnitudes for a loss.
                # The caption does not prove which side of zero a parent share
                # of it belongs on. Never turn this into positive earnings.
                if any(
                    re.fullmatch(
                        r"(?:total |net )?loss(?: before (?:income )?tax(?:es|ation)?| (?:for|in) the (?:period|half.year)| after (?:income )?tax(?:es)?| attributable to:?)?",
                        v,
                        re.I,
                    )
                    for _, _, v in row
                ):
                    unsigned_loss_columns.update(
                        (left, right)
                        for left, right, v in row
                        if (n := numeric(v)) is not None and n > 0
                    )
                # A combined total explicitly includes BOTH scopes. AEG, for
                # example, labels it "Net result from continuing and discontinued
                # operations"; its succeeding parent attribution is not the
                # continuing-only amount from the first part of the statement.
                total_line = any(
                    re.fullmatch(
                        r"(?:total net (?:profit|loss|income)|(?:profit(?:/\(loss\))?|loss|net (?:income|profit)|profit after tax) for the (?:(?:financial )?period|half[- ]year)|"
                        r"(?:net result|net profit|profit|loss|net income) from continuing and discontinued operations)",
                        value,
                        re.I,
                    )
                    for _, _, value in row
                )
                if total_line and any(numeric(v) is not None for _, _, v in row):
                    total_context = True
                elif partial_income and re.search(
                    r"\b(?:continuing|discontinued) operations\b", joined, re.I
                ):
                    total_context = False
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
                    numeric(v) is not None or re.fullmatch(r"[-−]?[0-9,.]+[¢pc]", v)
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
                        if filed_interim_owners.owner_label(
                            v, attribution, issuer_symbol, issuer_names
                        )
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
                attribution = attribution and any(
                    re.fullmatch(
                        r"(?:attributable to )?(?:non[- ]?controlling|minority) interests?",
                        v.strip("–—- "),
                        re.I,
                    )
                    for _, _, v in row
                )
            cent_match = None
            if (
                len(names) == 1
                and names[0][1]
                and names[0][1][2].lower() == "share"
                and cent_rows
            ):
                name, eps, label = names[0]
                # Compare printed c/¢ values in at least two dated statutory columns.
                # Do not infer the diluted basis from a basic-only reconciliation.
                pairs = []
                for a, b, v in row:
                    if not re.fullmatch(r"[-−]?[0-9,.]+[c¢]", v, re.I):
                        continue
                    h = " ".join(
                        text
                        for hdr in headers
                        for left, right, text in hdr
                        if left <= a and b <= right
                    )
                    ys = set(re.findall(r"(?<![0-9])20[0-9]{2}(?![0-9])", h))
                    y = ys.pop() if len(ys) == 1 else None
                    if y and (d := dated_half(h, at, int(y))) and len(d) == 1:
                        pairs.append((next(iter(d)).isoformat(), numeric(v[:-1])))
                if (eps[1].lower(), tuple(sorted(pairs))) in cent_rows:
                    cent_match = EPS.fullmatch(
                        f"{eps[1]} earnings per ordinary share (cents)"
                    )
                    names = [(name, cent_match, label)]
            if len(names) != 1:
                continue
            name, eps, label = names[0]
            if (
                component_sales
                and name == "revenue"
                and not re.match(r"^total\b", label, re.I)
            ):
                continue
            if (
                partial_income
                and not total_context
                and name in {"netIncome", "epsBasic", "epsDiluted"}
            ):
                continue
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
                    if eps
                    and (
                        raw.endswith(("¢", "p"))
                        or cent_match
                        and raw.lower().endswith("c")
                    )
                    else numeric(raw)
                )
                if val is None:
                    continue
                if (
                    val > 0
                    and (lo, hi) in unsigned_loss_columns
                    and name in {"netIncome", "epsBasic", "epsDiluted", "pretaxIncome"}
                ):
                    continue
                if val > 0 and (
                    eps
                    and "loss per" in label.lower()
                    or name in {"netIncome", "pretaxIncome", "operatingIncome"}
                    and re.match(
                        r"(?:total )?(?:net |operating )?loss\b(?!/)", label, re.I
                    )
                ):
                    continue
                # Bind a header only when it covers THIS value. Do not infer a missing final column.
                h = " ".join(
                    v for header in headers for left, right, v in header if left <= lo and hi <= right
                )
                h = re.sub(r"(20\d{2})(?=[A-Z$£€])", r"\1 ", h)
                h = re.sub(rf"({MONTH})(?=20\d{{2}})", r"\1 ", h, flags=re.IGNORECASE)
                if re.search(
                    r"\bnotes?\b", h, re.IGNORECASE
                ) or NON_VALUE_COLUMN.search(h):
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
                        not column_kind
                        and duration(title + " " + common_units) == "halfYear"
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
                        r"\b(?:annual|full[- ]year|years? ended|(?:nine|9|twelve|12)[- ]months?|rolling|trailing|Q[1-4]|[1-4]Q|quarter|(?:three|3)[- ]months?)\b",
                        h,
                        re.IGNORECASE,
                    )
                    and duration(title + " " + common_units)
                    in ("halfYear", "quarterly")
                ):
                    kind = duration(title + " " + common_units)
                if kind not in ("halfYear", "quarterly", "instant"):
                    continue
                column_currency = header_currencies(h)
                if column_currency and column_currency != {currency}:
                    continue
                scale = unit(h, currency, plain_dollar=plain)
                if scale is None and UNIT.search(h):
                    # An explicit monetary unit in this column was rejected
                    # (wrong currency or conflicting scales). A shared caption
                    # or reporting-currency note cannot repair that conflict.
                    continue
                if scale is None:
                    # Never borrow a sibling period's unit. Only the section's
                    # explicitly common caption/stub or this column establishes it.
                    scale = unit(common_units, currency, plain_dollar=plain)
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
                    scale = resolved_shared_scale(
                        h, common_units, currency, stated_reporting_currency
                    )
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
                        # These newly recognised combined statements are a
                        # HALF-YEAR extension. A genuine three-month column
                        # is only counter-evidence of half-only cadence; never
                        # use it to fill a new quarter as a side effect.
                        **(
                            {"cadenceOnly": True}
                            if kind == "quarterly" and combined_oci
                            else {}
                        ),
                        **({"epsBasis": basis} if basis else {}),
                        **(
                            {"restated": True}
                            if explicitly_restated(h, adjacent_note)
                            else {}
                        ),
                    )
                )
    return cells + filed_interim_positioned.read(
        body, accession, filename, filed, currency, issuer_symbol=issuer_symbol
    )
