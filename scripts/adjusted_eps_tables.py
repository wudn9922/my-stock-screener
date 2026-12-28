"""Strict, read-only evidence for an issuer's printed quarterly adjusted diluted EPS."""

from datetime import date
from functools import cached_property
import math
import re

from atlas.scripts import backfill_q4_eps_8k as q4

ADJUSTED = re.compile(r"\b(?:non[ -]?gaap|adjusted|core)\b", re.I)
DILUTED = re.compile(r"\b(?:diluted|assuming dilution)\b", re.I)
PER_SHARE = re.compile(
    r"\b(?:eps|per\s+(?:(?:diluted|common|ordinary)\s+)*share)\b", re.I
)
GAAP = re.compile(r"\b(?:gaap|reported|as reported)\b", re.I)
FX_VARIANT = r"\b(?:excluding currency|constant currency|currency.neutral)(?=\b|\d)"
# Special-item exclusions qualify individual EPS labels. A broad section
# heading can also introduce the issuer's only adjusted measure.
SECONDARY = re.compile(
    FX_VARIANT + r"|\bexcluding (?:unlocking|(?:total )?notable items)\b", re.I
)
OTHER_ENTITY = re.compile(
    # "may differ from that used by other companies" is a disclaimer, not whose table it is.
    r"\b(?:segment|division|competitor|peer|(?<!used by )other compan(?:y|ies)|acquired company)\b",
    re.I,
)
VARIANT = re.compile(
    FX_VARIANT
    + "|"
    + r"\b(?:constant (?:currency|exchange rates?)|currency.neutral|in\s+cc(?=\b)|(?:exclud\w*|excluding the)\s+(?:the\s+)?(?:53(?:rd)?|extra|additional)\s*(?:week)?|(?:53(?:rd)?|extra|additional)[ -]week|guidance|outlook|forecast|projected|estimated)\b",
    re.I,
)
NOT_TOTAL = re.compile(
    r"\b(?:weighted.average|shares outstanding|share count|shares used|number of shares|adjustment(?:s)?|impact|effect|bonus|dividend|continuing operations|discontinued operations|dilutive securities|margin|percent|numerator|denominator|a?ffo|nareit|funds from operations|funds available|ebitda\w*|cash flows?|(?:net )?(?:revenues?|sales|gross profit|working capital|operating income) per (?:[a-z]+ ){0,3}share|(?:free )?cash from operations|pre[ -]?tax|before (?:income )?tax(?:es)?|treating all preferred shares as common(?:[0-9]+)?|book values?|net asset values?|used (?:to|in) (?:comput|calculat)\w*)\b",
    re.I,
)
NET_INCOME = re.compile(r"\bnet\s+(?:income|earnings|profit|loss|\(loss\))\b", re.I)
NOT_NET = re.compile(
    r"\b(?:interest|tax expense|operating|comprehensive|noncontrolling|non.controlling|minority)\b",
    re.I,
)
NOT_USD = re.compile(
    r"(?:\b(?:CAD|EUR|GBP|AUD|JPY|RMB|CNY|HKD|CHF|Canadian dollars|euros|pounds sterling)\b|\b(?:C|CA|A|AU|HK|NZ)\$|[€£¥])",
    re.I,
)
QUARTER = re.compile(
    r"\b(?:quarter(?:ly)?|qtrs?\.?|q[1-4]|[1-4]q|three months|3 months|thirteen weeks|13 weeks|fourteen weeks|14 weeks)\b",
    re.I,
)
NOT_QUARTER = re.compile(
    r"\b(?:years?[ -](?:ended|to[ -]date)|full[ -]year|fiscal[ -]year|annual|ytd|year[ -]to[ -]date|(?:six|nine|twelve|6|9|12)[ -]months|(?:26|27|39|40|52|53)[ -]weeks)\b",
    re.I,
)
YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
SHORT_Q = re.compile(r"\bq([1-4])\s*(?:fy\s*)?['’]?\s*(\d{2,4})(?!\d)", re.I)
ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4}
Q_ORDINAL = re.compile(
    r"\b(first|second|third|fourth|[1-4](?:st|nd|rd|th))[- ]quarter\b|\bq([1-4])\b",
    re.I,
)
MONTH_WORD = "|".join(m.capitalize() for m in q4.MONTHS)
MONTH = "|".join(q4.MONTHS + [m[:3] for m in q4.MONTHS])
DATE = re.compile(rf"\b({MONTH})\.?\s+(\d{{1,2}}),?\s*(19\d{{2}}|20\d{{2}})\b", re.I)
NUMERIC_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
FISCAL_MONTH = re.compile(
    rf"\bquarter ended (?:fiscal )?({MONTH})\.?\s+((?:19|20)\d{{2}})\b", re.I
)
REVERSED_Q = re.compile(r"\b([1-4])Q['’]?(\d{4}|\d{2})\b", re.I)
UNITS = re.compile(r"\b(?:in|\$\s*in)\s+(thousands|millions|billions)\b", re.I)
PERCENT = re.compile(r"(?:%|percent|change|(?:incr|decr)\.)", re.I)


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def clean(text):
    text = re.sub(r"(?<=\w)\(\d+\)", "", text)
    # A line break inside a header cell can disappear: "Three Months EndedDecember 31, 2024".
    text = re.sub(rf"(?<=[a-z])(?=(?:{MONTH_WORD})\b)", " ", text)
    # Keep a constrained set of filing-layout repairs, not arbitrary word splits.
    text = re.sub(r"\b(Thirteen|Fourteen|13|14)(Weeks)\b", r"\1 \2", text, flags=re.I)
    text = re.sub(r"\b(Weeks)(Ended)\b", r"\1 \2", text, flags=re.I)
    return " ".join(text.replace("–", "-").replace("—", "-").split())


def dates(text, *, expanded=True):
    out = []
    for m, d, y in DATE.findall(text):
        month = next(
            i for i, name in enumerate(q4.MONTHS, 1) if name.startswith(m.lower()[:3])
        )
        try:
            out.append(date(int(y), month, int(d)))
        except ValueError:
            pass
    if not expanded:
        return out
    for m, d, y in NUMERIC_DATE.findall(text):
        year = int(y) + (
            2000 if len(y) == 2 and int(y) < 70 else 1900 if len(y) == 2 else 0
        )
        try:
            out.append(date(year, int(m), int(d)))
        except ValueError:
            pass
    return out


def period(header, target, filed, *, expanded=True):
    header = clean(header)
    if (
        VARIANT.search(header)
        or OTHER_ENTITY.search(header)
        or NOT_QUARTER.search(header)
        or PERCENT.search(header)
    ):
        return False
    short = SHORT_Q.search(header) or (REVERSED_Q.search(header) if expanded else None)
    if not QUARTER.search(header) and not short:
        return False
    end = date.fromisoformat(target.get("secEnd") or target["end"])
    numeric_dates = NUMERIC_DATE.findall(header) if expanded else []
    if numeric_dates and len(dates(header)) != len(numeric_dates) + len(
        DATE.findall(header)
    ):
        return False
    stated = dates(header, expanded=expanded)
    if stated:
        # For month-end-normalized fiscal dates, accept only a uniquely stated
        # actual date within 14 days; exact filed dates must agree exactly.
        if (
            len(set(stated)) != 1
            or not 0 <= (date.fromisoformat(filed) - stated[0]).days <= 150
        ):
            return False
        return stated[0] == end or (
            not target.get("secEnd")
            and abs((stated[0] - end).days) <= 14
            and all(
                other == target["end"]
                or abs((date.fromisoformat(other) - stated[0]).days) > 14
                for other in target.get("neighbourEnds", [])
            )
        )
    months = FISCAL_MONTH.findall(header) if expanded else []
    if (
        len(months) == 1
        and not target.get("neighbourEnds")
        and len(set(YEAR.findall(header))) == 1
    ):
        month, year = months[0]
        if (
            q4.MONTHS[end.month - 1].startswith(month.lower()[:3])
            and end.year == int(year)
            and 0 <= (date.fromisoformat(filed) - end).days <= 150
        ):
            return True
    q = None
    ordinal = Q_ORDINAL.search(header)
    if ordinal:
        q = (
            int(ordinal.group(2))
            if ordinal.group(2)
            else ORDINAL.get(ordinal.group(1).lower()) or int(ordinal.group(1)[0])
        )
    years = {int(y) for y in YEAR.findall(header)}
    if short:
        q = int(short.group(1))
        y = int(short.group(2))
        years.add(2000 + y if y < 100 else y)
    return bool(
        q == target.get("fq")
        and len(years) == 1
        and next(iter(years)) == (target.get("fy") or end.year)
        and 0 <= (date.fromisoformat(filed) - end).days <= 150
    )


GUIDANCE_CAPTION = re.compile(
    r"\b(?:guidance|outlook|forecasts?|projections?|estimated|expected results)\b", re.I
)
TABLE_REFERENCE = re.compile(r"\b(?:table|following|below|summarized)\b", re.I)


class CaptionedTables(q4._TableParser):
    """Capture only the nearest outside block, never an arbitrary prior paragraph."""

    def __init__(self):
        super().__init__()
        self._block = ""
        self._previous = ""
        self._caption = ""

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._heights, self._height_row = [], None
            self._invalid_span = False
        if tag == "tr" and self._table is not None:
            self._height_row = []
        if tag in ("th", "td") and self._row is not None:
            span = dict(attrs).get("rowspan", "1")
            if not span or not re.fullmatch(r"[1-9]\d{0,2}", span.strip()):
                self._invalid_span = True  # zero extends to row-group end; don't guess
            self._height = q4._attr_count(attrs, "rowspan")
        if tag == "table" and self._table is None:
            self._caption = clean(self._block) or self._previous
            self._block = self._previous = ""
        super().handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self._table is None:
            self._block = (self._block + " " + data)[-500:]
        super().handle_data(data)

    def handle_endtag(self, tag):
        in_table = self._table is not None
        if (
            tag in ("td", "th")
            and self._cell is not None
            and self._height_row is not None
        ):
            self._height_row.append(self._height)
        if tag == "tr" and self._row is not None:
            self._heights.append(self._height_row)
        super().handle_endtag(tag)
        if tag == "table" and in_table and self._table is None:
            self.tables[-1].caption = self._caption
            self.tables[-1].heights = self._heights
            self.tables[-1].invalid_span = self._invalid_span
        elif self._table is None and tag in ("p", "div", "h1", "h2", "h3", "h4", "li"):
            if clean(self._block):
                self._previous = clean(self._block)
            self._block = ""


def issuer_tables(html):
    parser = CaptionedTables()
    parser.feed(html)
    parser.close()
    return parser.tables


def guidance_table(table):
    caption = getattr(table, "caption", "")
    # The last highlight printed before the table is a sentence, not its title.
    highlight = caption.startswith(("•", "·")) and len(caption.split()) > 9
    if len(caption) <= 160 and (
        NOT_USD.search(caption)
        or (not highlight and OTHER_ENTITY.search(caption))
        or re.search(
            r"\b(?:constant (?:currency|exchange rates?)|currency.neutral|in\s+cc(?=\b)|exclud\w*\s+(?:the\s+)?(?:53(?:rd)?|extra|additional)\s*(?:week)?)\b",
            caption,
            re.I,
        )
    ):
        return True
    # A past-guidance sentence followed by actual results is not a guidance
    # caption. Require the same sentence to attach guidance to this table.
    for sentence in re.split(r"(?<=[.!?])\s+", caption):
        if GUIDANCE_CAPTION.search(sentence):
            if len(sentence.split()) <= 9 and not re.search(r"[.!?]$", sentence):
                return True
            if (
                len(sentence) <= 500
                and TABLE_REFERENCE.search(sentence)
                and not re.search(
                    r"\b(?:prior|previous|past)\s+guidance\b", sentence, re.I
                )
            ):
                return True
    return False


class Grid(list):
    """Expanded columns retain actual table/row provenance; cache headers only for this exhibit."""

    @cached_property
    def starts(self):
        data, start, starts = False, 0, []
        for i, row in enumerate(self):
            starts.append(start)
            texts = clean(" ".join(t for t, _, _ in row))
            nums = list(numeric_cells(row))
            years_only = bool(nums) and all(
                1900 <= n <= 2099 and n == int(n) for _, _, n, _ in nums
            )
            if (
                QUARTER.search(texts) or NOT_QUARTER.search(texts) or dates(texts)
            ) and (not nums or years_only):
                if data:
                    start, data = i, False
            elif nums and not years_only:
                data = True
        return starts + [start]


def grid_rows(table):
    if getattr(table, "invalid_span", False):
        return Grid()
    if not table.rowspan:
        return Grid(q4._grid(table))
    heights = getattr(table, "heights", ())
    if len(heights) != len(table):
        return Grid()
    grid, active = Grid(), {}
    for ri, (row, ws, hs) in enumerate(zip(table, table.spans, heights, strict=True)):
        if len(row) != len(ws) or len(ws) != len(hs):
            return Grid()
        active = {c: x for c, x in active.items() if x[0] > ri}
        occupied = {
            c for start, (_, w, _) in active.items() for c in range(start, start + w)
        }
        # Propagate textual column/section headings; a printed number spanning two rows
        # must never become a second independent number or GAAP witness.
        cells = [
            (txt if re.search("[a-zA-Z]", txt) else "", c, w)
            for c, (_, w, txt) in active.items()
        ]
        col = 0
        for txt, w, h in zip(row, ws, hs, strict=True):
            while col in occupied:
                col += 1
            if (
                col + w > 1024
                or ri + h > len(table)
                or any(c in occupied for c in range(col, col + w))
            ):
                return Grid()
            cells.append((txt, col, w))
            if h > 1:
                active[col] = (ri + h, w, txt)
            col += w
        grid.append(sorted(cells, key=lambda x: x[1]))
    return grid


def numeric_cells(row):
    for i, (text, start, width) in enumerate(row):
        value = q4.number(text)
        if not finite(value):
            continue
        # EDGAR commonly separates accounting parentheses and currency signs
        # into different cells. Refuse orphaned signs rather than flip them.
        left = [
            t.strip()
            for t, _, _ in row[max(i - 2, 0) : i]
            if t.strip() not in ("", "$")
        ]
        right = [
            t.strip() for t, _, _ in row[i + 1 : i + 3] if t.strip() not in ("", "$")
        ]
        opened = "(" in text or bool(left and left[-1] == "(")
        closed = ")" in text or bool(right and right[0] == ")")
        if opened != closed:
            continue
        if opened:
            value = -abs(value)
        elif left and left[-1] in ("−", "-"):
            # A separate dash can be the preceding column's missing value.
            # It is not a proven numeric sign.
            continue
        digits = re.search(r"\.(\d+)", text)
        yield start, width, value, len(digits.group(1)) if digits else 0


def cell_label(row):
    return clean(next((text for text, _, _ in row if re.search("[a-zA-Z]", text)), ""))


def covers(start, width, point):
    return start <= point < start + width


def section_start(grid, index):
    """New period headers after data reset the table section and its witnesses."""
    return grid.starts[index]


def header_parts(grid, index, point):
    out = []
    for row in grid[section_start(grid, index) : index]:
        values = list(numeric_cells(row))
        if values and not all(
            1900 <= n <= 2099 and n == int(n) for _, _, n, _ in values
        ):
            break
        for t, start, width in row:
            if covers(start, width, point) and clean(t):
                out.append(clean(t))
    return out


def header_for(grid, index, point):
    return " ".join(header_parts(grid, index, point))


def labels_match(label, kind):
    if (
        VARIANT.search(label)
        or SECONDARY.search(label)
        or OTHER_ENTITY.search(label)
        or NOT_TOTAL.search(label)
        or NOT_USD.search(label)
        or (re.search(r"\bbasic\b", label, re.I) and not DILUTED.search(label))
    ):
        return False
    if kind == "adjusted":
        return bool(
            ADJUSTED.search(label) and DILUTED.search(label) and PER_SHARE.search(label)
        )
    if ADJUSTED.search(label):
        return False
    if kind == "gaap-eps":
        return bool(DILUTED.search(label) and PER_SHARE.search(label))
    return bool(
        NET_INCOME.search(label)
        and not PER_SHARE.search(label)
        and not NOT_NET.search(label)
    )


def agrees(value, digits, truth, scale):
    return (
        finite(truth)
        and finite(value)
        and abs(value * scale - truth) <= 0.50001 * scale * (10**-digits) + 1e-9
    )


# Only a heading that names a basis, not an adjustment component or a prose mention.
GAAP_COLUMN = re.compile(
    r"(?:u\.?s\.? )?(?:gaap(?: basis)?|as reported|reported(?: results)?)", re.I
)
ADJ_COLUMN = re.compile(
    r"(?:(?:as )?adjusted|(?:non[ -]?gaap)(?: adjusted| results)?|adjusted non[ -]?gaap)",
    re.I,
)
EPS_HEADING = re.compile(
    r"(?:(?:fully )?diluted (?:eps|(?:earnings|income|loss)(?: \(loss\))? per (?:common )?share)|(?:earnings|income|loss) per diluted (?:common )?share):?",
    re.I,
)
OTHER_BASIS = re.compile(
    r"\b(?:pro[ -]?forma|ongoing|normalized|preliminary estimate|per unit|segment|currency impact|before (?:tax|special)|as if)\b",
    re.I,
)
TITLE_EPS = re.compile(
    r"^reconciliation (?:of|between) (?:gaap (?:and|to) non[ -]?gaap|reported (?:and|to) adjusted)\s*[-:]\s*diluted (?:earnings per (?:common )?share|eps)\b",
    re.I,
)
OTHER_METRIC = re.compile(
    r"\b(?:sales|revenues?|operating income|gross profit|pretax|cash flows?|working capital|adjustments?|class [ab]|segment income)\b",
    re.I,
)
UNIT_HEADING = re.compile(
    r"^\s*\(?\s*(?:(?:amounts?|dollars?|usd|u\.s\. dollars?|\$)\s+)*in\s+(?:millions|thousands|billions)\b",
    re.I,
)
DEFINES_DILUTION = re.compile(
    r"\badjusted (?:eps|earnings per (?:common )?share) (?:is|represents|means) (?:our |the company's |the )?diluted (?:earnings|income|loss) per (?:common )?share\b",
    re.I,
)

ADJUSTED_SHARE_DEFINITION = re.compile(
    r"\badjusted (?:eps|earnings per share) reflects the share count of [\d,.]+,? the (?:pro[ -]?forma )?fully diluted share count\b",
    re.I,
)
FULL_DILUTION_SUBTOTAL = re.compile(
    r"fully diluted earnings per share \(non[ -]?gaap\)", re.I
)
FINAL_ADJUSTED_LABEL = re.compile(r"adjusted eps \(non[ -]?gaap\)", re.I)
PER_SHARE_ADJUSTMENT = re.compile(
    r"\b(?:amortization|restructuring|acquisition-related|integration-related|extinguishment of debt|income tax benefit|stock-based compensation)\b",
    re.I,
)


def adjusted_share_definition(prose):
    return ADJUSTED_SHARE_DEFINITION.search(prose)


def is_dilution_subtotal(hit, grids):
    # A fully diluted intermediate followed by printed adjustments and a final
    # explicitly labeled adjusted EPS in the SAME reconciliation is not a
    # second independent result. The final still has to prove its share basis.
    a = hit["evidence"]
    if not FULL_DILUTION_SUBTOTAL.fullmatch(hit["label"]):
        return False
    grid = grids[a["table"]]
    source = next(
        ((c, w) for c, w, _, _ in numeric_cells(grid[a["row"]]) if c == a["column"]),
        None,
    )
    if not source:
        return False
    for ri in range(a["row"] + 1, len(grid)):
        if section_start(grid, a["row"]) != section_start(grid, ri):
            break
        if not FINAL_ADJUSTED_LABEL.fullmatch(cell_label(grid[ri])):
            continue
        if any(
            PER_SHARE_ADJUSTMENT.search(cell_label(row))
            for row in grid[a["row"] + 1 : ri]
        ) and any(
            (covers(*source, c) or covers(c, w, source[0]))
            and header_for(grid, ri, c) == a["header"]
            for c, w, _, _ in numeric_cells(grid[ri])
        ):
            return True
    return False


def field_basis(parts):
    kinds = set()
    for t in parts:
        t = re.sub(r"\s*\(\d+\)\s*$", "", t).strip(" :*†‡")
        if GAAP_COLUMN.fullmatch(t):
            kinds.add("gaap")
        if ADJ_COLUMN.fullmatch(t):
            kinds.add("adjusted")
    return next(iter(kinds)) if len(kinds) == 1 else "ambiguous" if kinds else None


def same_stated_period(left, right, target):
    """Both columns separately passed period(); no fuzzy-date joins between tables."""
    a, b = set(dates(left)), set(dates(right))
    if a and b:
        return len(a) == len(b) == 1 and a == b

    # Two explicit fiscal Q/year captions name the same target. Mixing a fiscal
    # caption with a date additionally requires the *exact* target end.
    def explicit_quarter(h):
        return bool(
            SHORT_Q.search(h)
            or REVERSED_Q.search(h)
            or (Q_ORDINAL.search(h) and len(set(YEAR.findall(h))) == 1)
        )

    if a or b:
        day, named = (a, right) if a else (b, left)
        return day == {
            date.fromisoformat(target.get("secEnd") or target["end"])
        } and explicit_quarter(named)
    return explicit_quarter(left) and explicit_quarter(right)


def anchor_relation(coords, t, section, c, w, r, header, named, target):
    ti, si, col, width, role, h = coords
    # Two explicit ends must agree even if each separately passes date normalization.
    if dates(header) and dates(h) and set(dates(header)) != set(dates(h)):
        return None
    if t == ti:
        if section != si:
            return None
        if role == "adjusted":
            return "named-basis-columns" if r == "gaap" else None
        if covers(c, w, col) or covers(col, width, c):
            return "same-quarter-column"
    elif role != "adjusted" and named and same_stated_period(h, header, target):
        return "named-quarter-other-table"
    return None


STATUTORY_INCOME = re.compile(
    r"(?:condensed consolidated|consolidated(?: condensed)?) statements? of (?:operations|earnings|income)(?: \(unaudited\))?",
    re.I,
)


def filed_income_statement(grid, section, until):
    title = None
    for row in grid[section:until]:
        if list(numeric_cells(row)):
            continue
        text = clean(" ".join(t for t, _, _ in row if t))
        if STATUTORY_INCOME.fullmatch(text):
            title = text
        elif ADJUSTED.search(text) or OTHER_BASIS.search(text) or VARIANT.search(text):
            title = None
    return title


def supplemental(tables, grids, target, filed, factor, prose, operational_currency):
    """Additional proofs. No ordinal column joins, EPS calculations, or matching a naked number."""
    candidates, witnesses, mismatches, unscaled = [], [], [], []
    # Do not let a definition in an outlook, relative/FX variant or hypothetical
    # paragraph bless an otherwise unlabeled historical number.
    definition = None
    for m in DEFINES_DILUTION.finditer(prose):
        nearby = (
            re.split(r"[;.!?]", prose[max(0, m.start() - 180) : m.start()])[-1] + m[0]
        )
        if not (
            VARIANT.search(nearby)
            or re.search(
                r"\b(?:expected|projected|future|prior|would|might)\b", nearby, re.I
            )
        ):
            definition = m
            break
    share_definition = adjusted_share_definition(prose)
    for ti, (table, grid) in enumerate(zip(tables, grids, strict=True)):
        if not grid or guidance_table(table):
            continue
        caption = getattr(table, "caption", "")
        top = [" ".join(t for t, _, _ in row if t) for row in grid[:8]]
        if NOT_USD.search(" ".join(top[:4]) + " " + caption[:160]):
            continue
        scale_labels = [text for row in grid[:8] for text, _, _ in row] + [caption]
        units = {
            m.lower()
            for text in scale_labels
            if len(text) <= 160 and UNIT_HEADING.match(text)
            for m in UNITS.findall(text)
        }
        scale = q4.UNIT_FACTOR[next(iter(units))] if len(units) == 1 else None
        undeclared_units = (
            not finite(target.get("epsDiluted"))
            and not scale
            and not UNITS.search(
                caption + " " + " ".join(t for row in table for t in row)
            )
        )
        title, prior, subbasis, section = None, "", None, None
        for ri, row in enumerate(grid):
            label, vals = cell_label(row), list(numeric_cells(row))
            # Repeated quarter captions begin a new financial statement/section;
            # its dilution or GAAP/non-GAAP headings may not leak from the last one.
            si = section_start(grid, ri)
            if section != si:
                title, prior, subbasis, section = None, "", None, si
            if not vals:
                if label:
                    prior = label
                    if TITLE_EPS.search(label) and not VARIANT.search(label):
                        title = label
                    # Scope a horizontal sub-statement to its own heading. Rows
                    # that introduce some other group do not inherit its basis.
                    if re.fullmatch(
                        r"(?:u\.?s\.? )?gaap financial results:?", label, re.I
                    ):
                        subbasis = "gaap"
                    elif re.fullmatch(r"non[ -]?gaap financial results:?", label, re.I):
                        subbasis = "adjusted"
                    elif not (
                        QUARTER.search(label)
                        or dates(label)
                        or UNIT_HEADING.match(label)
                    ):
                        subbasis = None
                continue
            if not label or (
                not PER_SHARE.search(label)
                and not NET_INCOME.search(label)
                and label.lower()
                not in ("basic", "diluted", "eps", "as reported", "as adjusted")
            ):
                continue
            raw_label = label
            if prior and (
                label.lower() in ("basic", "diluted")
                or (
                    EPS_HEADING.fullmatch(prior)
                    and (
                        NET_INCOME.search(label)
                        or re.fullmatch(r"(?:as )?(?:adjusted|reported)", label, re.I)
                    )
                )
            ):
                label = prior + " - " + label
            if (
                (operational_currency and re.search(r"\boperational\b", label, re.I))
                or VARIANT.search(label)
                or SECONDARY.search(label)
                or OTHER_ENTITY.search(label)
                or VARIANT.search(prior)
                or NOT_TOTAL.search(label)
                or OTHER_BASIS.search(label)
                or NOT_USD.search(label)
                or (re.search(r"\bbasic\b", label, re.I) and not DILUTED.search(label))
            ):
                continue
            for col, width, value, digits in vals:
                parts = header_parts(grid, ri, col)
                header = " ".join(parts)
                if not period(header, target, filed):
                    continue
                role = field_basis(parts)
                if role == "ambiguous" or re.search(r"\bclass [ab]\b", header, re.I):
                    continue
                if any(
                    re.fullmatch(
                        r"(?:adjustments?|difference|change|variance|impact|effect)[:* ]*",
                        part,
                        re.I,
                    )
                    for part in parts
                ):
                    continue
                # A row comparing GAAP and non-GAAP cannot label all its
                # numeric cells non-GAAP. Their basis must be named explicitly.
                mixed_basis = bool(
                    re.search(
                        r"^.*?\bgaap\b.*?[/|].*?\b(?:non[ -]?gaap|adjusted)\b",
                        raw_label,
                        re.I,
                    )
                )
                if mixed_basis and role != "adjusted":
                    continue
                # A repeating column can name a measure (CNMD); an EPS row in
                # that column is a GAAP EPS, not the income/numerator above it.
                measure = next((t for t in parts if EPS_HEADING.fullmatch(t)), "")
                full = label
                if raw_label.lower() == "eps" and measure:
                    full = measure
                explicit_share = (
                    share_definition
                    if FINAL_ADJUSTED_LABEL.fullmatch(raw_label)
                    and any(
                        FULL_DILUTION_SUBTOTAL.fullmatch(cell_label(r))
                        for r in grid[si:ri]
                    )
                    else None
                )
                if (
                    not DILUTED.search(full)
                    and PER_SHARE.search(full)
                    and (
                        title
                        or (definition and ADJUSTED.search(full))
                        or explicit_share
                    )
                ):
                    full = "Diluted - " + full
                if (
                    (subbasis == "adjusted" or role == "adjusted")
                    and GAAP.search(full)
                    and not ADJUSTED.search(full)
                ):
                    continue  # explicitly GAAP row inside an adjusted group is ambiguous
                if subbasis == "adjusted" and not ADJUSTED.search(full):
                    full = "Non-GAAP - " + full
                is_eps = bool(
                    PER_SHARE.search(full)
                    and DILUTED.search(full)
                    and not OTHER_METRIC.search(full)
                    and re.search(
                        r"\b(?:eps|income|earnings|loss|profit)\b", full, re.I
                    )
                )
                is_adj = bool(ADJUSTED.search(full))
                meta = {"table": ti, "row": ri, "column": col, "header": header}
                if raw_label != full and not DILUTED.search(raw_label):
                    meta["dilutionEvidence"] = (
                        prior
                        if DILUTED.search(prior)
                        else (
                            (explicit_share[0] if explicit_share else None)
                            or title
                            or (definition[0] if definition else measure)
                        )
                    )
                if is_eps and digits >= 2 and (is_adj or role == "adjusted"):
                    if role != "gaap":
                        candidates.append((value, meta, role, raw_label, width, si))
                    continue
                if (
                    role == "adjusted"
                    or is_adj
                    or subbasis == "adjusted"
                    or OTHER_BASIS.search(full)
                ):
                    continue
                # A neutral GAAP row can corroborate its own section, but for a
                # different table require an explicitly reported/GAAP source.
                cross_ok = (
                    role == "gaap" or subbasis == "gaap" or bool(GAAP.search(full))
                )
                if is_eps and digits >= 2:
                    if factor is None or not finite(target.get("epsDiluted")):
                        continue
                    if not agrees(value, digits, target["epsDiluted"], 1 / factor):
                        mismatches.append((ti, si, col, width, role, header, cross_ok))
                        continue
                    kind = "gaap-diluted-eps"
                elif (
                    not is_eps
                    and scale
                    and labels_match(full, "net-income")
                    and agrees(value, digits, target.get("netIncome"), scale)
                ):
                    kind = "gaap-net-income"
                elif (
                    undeclared_units
                    and not is_eps
                    and value != 0
                    and re.match(r"^GAAP net ", raw_label, re.I)
                    and labels_match(full, "net-income")
                ):
                    unscaled.append(
                        (
                            ti,
                            si,
                            col,
                            width,
                            role,
                            {
                                **meta,
                                "printed": value,
                                "digits": digits,
                                "kind": "gaap-net-income",
                                "label": raw_label,
                            },
                        )
                    )
                    continue
                else:
                    continue
                witness = {
                    **meta,
                    "kind": kind,
                    "label": full,
                    "printed": value,
                    "digits": digits,
                }
                if kind == "gaap-net-income":
                    witness["scale"] = scale
                witnesses.append((ti, si, col, width, role, cross_ok, witness))

    # A reconciliation may repeat a GAAP amount without repeating its units.
    # Never infer a scale by magnitude. Match the *same printed nonzero amount
    # and attribution label* to this exhibit's explicitly scaled, dated statutory
    # statement. This narrowly handles a missing local EPS, not a contradictory one.
    for ti, si, col, width, role, mirror in unscaled:
        name = mirror["label"].removeprefix("GAAP ").casefold()
        sources = []
        for t, section, _, _, _, _, z in witnesses:
            if t == ti or z["kind"] != "gaap-net-income" or "unitSource" in z:
                continue
            if (
                z["label"].casefold() != name
                or z["printed"] != mirror["printed"]
                or z["digits"] != mirror["digits"]
                or not same_stated_period(z["header"], mirror["header"], target)
            ):
                continue
            if title := filed_income_statement(grids[t], section, z["row"]):
                sources.append({**z, "statement": title})
        if len({z["scale"] for z in sources}) == 1:
            witnesses.append(
                (
                    ti,
                    si,
                    col,
                    width,
                    role,
                    False,
                    {**mirror, "scale": sources[0]["scale"], "unitSource": sources[0]},
                )
            )

    for value, meta, role, raw, width, si in candidates:
        ti, ri, col = (meta[k] for k in ("table", "row", "column"))
        h = meta["header"]
        coords = ti, si, col, width, role, h

        if any(
            anchor_relation(coords, t, section, c, w, r, header, named, target)
            for t, section, c, w, r, header, named in mismatches
        ):
            continue
        anchors = [
            (
                anchor_relation(
                    coords, t, section, c, w, r, z["header"], named, target
                ),
                z,
            )
            for t, section, c, w, r, named, z in witnesses
        ]
        anchors = [(method, z) for method, z in anchors if method]
        if not anchors:
            continue
        # A spanning witness that can prove two candidate columns is not uniquely aligned.
        if any(
            z["table"] == ti
            and kind == "same-quarter-column"
            and sum(
                covers(s, sw, vc) or covers(vc, vw, s)
                for s, sw, n, d in numeric_cells(grids[ti][z["row"]])
                if s == z["column"]
                for vc, vw, _, _ in numeric_cells(grids[ti][ri])
            )
            != 1
            for kind, z in anchors
        ):
            continue
        method, anchor = next(
            ((m, w) for m, w in anchors if w["table"] == ti), anchors[0]
        )
        # Keep both independent GAAP measures when available; project() revalidates
        # the saved witnesses after a subsequent amendment or share-basis change.
        checks = {anchor["kind"]: anchor}
        for _, witness in anchors:
            checks.setdefault(witness["kind"], witness)
        # Keep the issuer's words rather than manufacturing a diluted label.
        yield (
            value,
            {
                "printed": value,
                "label": raw,
                "evidence": {
                    **meta,
                    "method": method,
                    "sourceEnd": next(
                        (
                            d.isoformat()
                            for text in (h, anchor["header"])
                            for d in dates(text)
                        ),
                        None,
                    ),
                    "witnesses": list(checks.values()),
                },
            },
        )


# Match complete metric names. A reconciliation component mentioning EPS
# or a specially adjusted measure cannot become a second headline result.
SUMMARY_EPS = (
    r"(?:eps|(?:net )?(?:earnings|income|loss) per (?:diluted )?(?:common )?share)"
)
ACTUAL = re.compile(
    rf"(?:(?:gaap|reported) (?:diluted )?|diluted ){SUMMARY_EPS}"
    rf"(?:, diluted| - diluted| \(gaap\)| attributable to .+)?|{SUMMARY_EPS} (?:- diluted|\(diluted\))|eps, as reported|eps as reported, diluted",
    re.I,
)
HEADLINE = re.compile(
    rf"(?:non[ -]?gaap|adjusted|core) (?:diluted )?{SUMMARY_EPS}"
    r"(?:, diluted| - diluted| \(diluted\)| \(non[ -]?gaap(?: measure)?\)| that excludes (?:certain items|items listed below))?|eps, adjusted",
    re.I,
)
DILUTED_UNITS = re.compile(
    r"per-share amounts in dollars, diluted|diluted, per-share amounts in dollars", re.I
)
UNSAFE_CONTEXT = re.compile(
    r"\b(?:subsidiary|estimates?|expects?|projected|range|basic|prior guidance|target)\b",
    re.I,
)


def summary_header(table, grid, row, col, target, filed):
    parts = header_parts(grid, row, col)
    # A reconciliation title can describe several bases. Only a specific
    # period header below that title, and the actual labels, select the basis.
    parts = [
        p for p in parts if not re.match(r"^(?:and )?reconciliation of .* to ", p, re.I)
    ]
    header = re.sub(
        r"\bQuarters?\s*Ended\b", "Quarter Ended", " ".join(parts), flags=re.I
    )
    if (
        Q_ORDINAL.search(header)
        and not YEAR.search(header)
        and not SHORT_Q.search(header)
    ):
        if not period(table.caption, target, filed):
            return None
        header += " " + table.caption
    if not period(header, target, filed) or UNSAFE_CONTEXT.search(header):
        return None
    if any(
        not period(q.group() + " " + str(target["fy"]), target, filed)
        for q in Q_ORDINAL.finditer(header)
    ):
        return None
    return header


def summary_cell(ti, ri, col, header, label, amount, digits):
    return dict(
        table=ti,
        row=ri,
        column=col,
        header=header,
        label=label,
        printed=amount,
        digits=digits,
    )


def summary_hit(candidate, proof):
    stated = dates(candidate["header"])
    evidence = {
        k: candidate[k]
        for k in ("header", "table", "row", "column", "quote")
        if k in candidate
    }
    evidence.update(
        sourceEnd=stated[0].isoformat() if stated else None, witnesses=[proof]
    )
    return dict(
        printed=candidate["printed"], label=candidate["label"], evidence=evidence
    )


def summary_hits(tables, grids, target, filed, factor, prose):
    if not factor:
        return
    certified, reconciled, abbreviated = [], [], []
    for ti, (table, grid) in enumerate(zip(tables, grids, strict=True)):
        # Also handle a mixed "Total Company Results & Guidance" caption,
        # but only for columns which independently identify historical results.
        if (
            guidance_table(table)
            and not re.fullmatch(
                r"(?:total company )?(?:financial )?results (?:and|&) guidance",
                table.caption,
                re.I,
            )
            or UNSAFE_CONTEXT.search(table.caption)
            or NOT_USD.search(table.caption)
        ):
            continue
        actuals, candidates = [], []
        for ri, row in enumerate(grid):
            labels = [
                (clean(label), start)
                for label, start, _ in row
                if re.search(r"\b(?:eps|per (?:diluted |common )*share)", label, re.I)
            ]
            for raw, start in labels:
                raw = re.sub(r"\s+\(\d+\)$", "", raw)
                label = re.sub(r"(?:[*,\d†‡]+|(?<=share)[a-z])$", "", raw, flags=re.I)
                if (
                    VARIANT.search(label)
                    or UNSAFE_CONTEXT.search(label)
                    or NOT_USD.search(label)
                    or not (ACTUAL.fullmatch(label) or HEADLINE.fullmatch(label))
                ):
                    continue
                # Both panels must name their own metric and period. A single
                # centered stub instead labels amounts on either side of it.
                for col, width, amount, digits in numeric_cells(row):
                    if digits < 2 or (
                        len(labels) > 1
                        and max((s for _, s in labels if s < col), default=None)
                        != start
                    ):
                        continue
                    header = summary_header(table, grid, ri, col, target, filed)
                    if not header or any(
                        v.strip() == "%" and c == col + width for v, c, _ in row
                    ):
                        continue
                    si = section_start(grid, ri)
                    if any(
                        OTHER_ENTITY.search(cell_label(r))
                        or UNSAFE_CONTEXT.search(cell_label(r))
                        or VARIANT.search(cell_label(r))
                        for r in grid[si:ri]
                        if not list(numeric_cells(r))
                        and len([x for x, _, _ in r if x]) == 1
                        and not re.match(
                            r"^(?:and )?reconciliation of .* to ", cell_label(r), re.I
                        )
                    ):
                        continue
                    cell = summary_cell(ti, ri, col, header, raw, amount, digits)
                    if ACTUAL.fullmatch(label):
                        actuals.append((si, width, cell))
                    else:
                        candidates.append((si, width, cell))
        for si, width, cell in candidates:
            matches = [
                a
                for section, w, a in actuals
                if width == w
                and (
                    si == section
                    and a["header"] == cell["header"]
                    or section < si
                    and DILUTED.search(cell["label"])
                    and DILUTED.search(a["label"])
                    and SHORT_Q.search(a["header"])
                    and SHORT_Q.search(cell["header"])
                    and ADJUSTED.search(cell["header"])
                    and not ADJUSTED.search(a["header"])
                    and same_stated_period(a["header"], cell["header"], target)
                )
                and (
                    a["column"] == cell["column"]
                    or a["row"] == cell["row"]
                    and a["column"] < cell["column"]
                )
            ]
            if matches:
                # A second diluted subtotal signals a different denominator.
                # Only the explicit share-definition path can resolve that.
                if any(
                    FULL_DILUTION_SUBTOTAL.fullmatch(cell_label(row))
                    for row in grid[si : cell["row"]]
                ):
                    continue
                if not all(
                    agrees(a["printed"], a["digits"], target["epsDiluted"], 1 / factor)
                    for a in matches
                ):
                    continue
                # Don't silently extend a GAAP-only dilution qualifier to
                # a differently labelled, unspecified adjusted basis.
                if (
                    DILUTED.search(matches[0]["label"])
                    and not DILUTED.search(cell["label"])
                    and not re.search(r"non[ -]?gaap", cell["label"], re.I)
                    and matches[0]["row"] != cell["row"]
                ):
                    abbreviated.append((cell, matches[0]))
                    continue
                yield summary_hit(cell, dict(matches[0], kind="gaap-diluted-eps"))
            elif any(
                DILUTED_UNITS.search(cell_label(r)) for r in grid[si : cell["row"]]
            ):
                certified.append(cell)
        # When the summary has continuing EPS rather than total GAAP EPS,
        # require a second independent diluted EPS column in a reconciliation.
        if any(DILUTED_UNITS.search(cell_label(r)) for r in grid[:4]):
            for ri, row in enumerate(grid):
                if not re.fullmatch(
                    r"adjusted net (?:income|earnings)(?: \(loss\))? \(non-gaap\)",
                    cell_label(row),
                    re.I,
                ):
                    continue
                for col, _, amount, digits in numeric_cells(row):
                    header = summary_header(table, grid, ri, col, target, filed)
                    if header and digits >= 2 and re.search(r"\bEPS$", header, re.I):
                        reconciled.append(
                            summary_cell(
                                ti, ri, col, header, cell_label(row), amount, digits
                            )
                        )
    for cell, proof in abbreviated:
        if any(
            other["table"] != cell["table"]
            and same_stated_period(other["header"], cell["header"], target)
            and other["printed"] == cell["printed"]
            for other, _ in abbreviated
        ):
            yield summary_hit(cell, dict(proof, kind="gaap-diluted-eps"))
    for cell in certified:
        confirmations = [
            a
            for a in reconciled
            if a["table"] != cell["table"]
            and same_stated_period(a["header"], cell["header"], target)
        ]
        if confirmations and all(
            c["printed"] == cell["printed"] for c in confirmations
        ):
            yield summary_hit(
                cell, dict(confirmations[0], kind="diluted-reconciliation")
            )
    yield from prose_hits(prose, target, filed, factor)


PAIR = re.compile(
    r"\bGAAP (?:diluted )?EPS\d* (?:of|was) \$(\d+\.\d{2,3})\s*(?:;|,|and)\s*"
    r"((?:Adjusted|Non-GAAP) (?:diluted )?EPS\d*) (?:of|was) \$(\d+\.\d{2,3})(?![\d%])",
    re.I,
)


def prose_hits(prose, target, filed, factor):
    for match in PAIR.finditer(prose):
        before = prose[: match.start()]
        prefix = re.split(r"[•\n]|(?<=[.!?])\s+", before)[-1]
        suffix = re.split(r"[•\n]|(?<=[.!?])\s+", prose[match.end() :], maxsplit=1)[0]
        quote = (prefix + match.group() + suffix).strip()
        if (
            VARIANT.search(quote)
            or NOT_USD.search(quote)
            or NOT_QUARTER.search(quote)
            or OTHER_ENTITY.search(quote)
            or UNSAFE_CONTEXT.search(quote)
            or re.search(
                r"\b(?:to|through|versus|vs|excluding)\b|[-–]\s*\$", suffix, re.I
            )
            or re.search(r"non[- ]?$", prefix, re.I)
        ):
            continue
        header = prefix.strip()
        if header and not re.fullmatch(
            rf"(?:for (?:the )?)?(?:q[1-4] (?:fy ?)?['’]?\d{{2,4}}|(?:first|second|third|fourth)[ -]quarter (?:of )?(?:fiscal )?\d{{4}}|(?:three months|quarter) ended (?:{MONTH}) \d{{1,2}},? \d{{4}})[:, -]*",
            header,
            re.I,
        ):
            continue
        if not period(header, target, filed):
            # A headline bullet may omit the year. Require both a matching
            # results title and an explicit fiscal quarter/year in the release.
            title = re.search(
                r"\breports ((?:first|second|third|fourth)[ -]quarter) results\b",
                before[:350],
                re.I,
            )
            if (
                prefix.strip()
                or match.start() > 800
                or not title
                or not before.rstrip().endswith("•")
                or not period(title[1] + " " + str(target["fy"]), target, filed)
            ):
                continue
            header = next(
                (
                    q.group()
                    for q in SHORT_Q.finditer(prose)
                    if period(q.group(), target, filed)
                ),
                None,
            )
            if not header:
                continue
        gaap, label, adj = match.groups()
        digits = len(gaap.split(".")[1])
        if agrees(float(gaap), digits, target["epsDiluted"], 1 / factor):
            yield summary_hit(
                dict(header=header, label=label, printed=float(adj), quote=quote),
                dict(
                    kind="gaap-diluted-eps",
                    printed=float(gaap),
                    digits=digits,
                    label="GAAP EPS",
                ),
            )


def extract(html, target, filed, factor=1):
    """Return all distinct printed values and their same-column evidence; never impute."""
    if target.get("currency") != "USD" or (
        factor is not None and (not finite(factor) or factor <= 0)
    ):
        return [], "usd-or-split-basis-unverified"
    hits, ranks = {}, {}
    had_basis_conflict = False
    tables = issuer_tables(html)
    grids = [grid_rows(t) for t in tables]
    prose = q4.visible_text(html)
    operational_currency = bool(
        re.search(
            r"\boperational\b[^.!?;]{0,100}\b(?:exclud\w*|exclude\w*|without)\b[^.!?;]{0,90}\b(?:currenc\w*|exchange rates?)\b",
            prose,
            re.I,
        )
    )

    # Some filings print a reconciliation as "GAAP net income / earnings
    # per share" and "Non-GAAP net income / earnings per share" with separate
    # cells. Accept that abbreviated label only when the exact EPS amount
    # also occurs in a diluted-per-share row for this same quarter.
    diluted_amounts = set()
    for table, grid in zip(tables, grids, strict=True):
        if guidance_table(table):
            continue
        for ri, row in enumerate(grid):
            label = cell_label(row)
            if (
                not DILUTED.search(label)
                or not PER_SHARE.search(label)
                or NOT_TOTAL.search(label)
                or VARIANT.search(label)
                or NOT_USD.search(label)
            ):
                continue
            for col, _, value, _ in numeric_cells(row):
                if period(header_for(grid, ri, col), target, filed):
                    diluted_amounts.add(value)
    for ti, table in enumerate(tables):
        if guidance_table(table):
            continue
        grid = grids[ti]
        if not grid:
            continue
        text = " ".join(t for row in table for t in row)
        # A reported reconciliation table may contain explanations of variants;
        # only exclude variants from the actual period or candidate labels.
        if NOT_USD.search(" ".join(t for row in table[:4] for t in row)):
            continue
        units = {m.lower() for m in UNITS.findall(text)}
        scale = q4.UNIT_FACTOR[next(iter(units))] if len(units) == 1 else None
        rows = []
        prior_heading = ""
        for ri, row in enumerate(grid):
            label = cell_label(row)
            vals = list(numeric_cells(row))
            if not vals:
                if label:
                    prior_heading = label
                continue
            if (
                label.lower() in ("basic", "diluted")
                or re.fullmatch(
                    r"(?:non[ -]?gaap|gaap|reported|adjusted|core)[*†‡]*", label, re.I
                )
            ) and prior_heading:
                label = prior_heading + " - " + label
            if VARIANT.search(prior_heading):
                label = prior_heading + " - " + label
            rows.append((ri, label, vals))
        sections = {ri: section_start(grid, ri) for ri, _, _ in rows}
        for ri, label, vals in rows:
            if operational_currency and re.search(r"\boperational\b", label, re.I):
                continue
            explicit = labels_match(label, "adjusted")
            shortened = bool(
                ADJUSTED.search(label)
                and PER_SHARE.search(label)
                and not NOT_TOTAL.search(label)
                and not VARIANT.search(label)
                and not NOT_USD.search(label)
                and re.search(
                    r"\bnet\s+(?:income|earnings|loss)\s*/\s*(?:earnings|income|loss)\s+per\s+share\b",
                    label,
                    re.I,
                )
            )
            if not explicit and not shortened:
                continue
            for col, width, value, digits in vals:
                if digits < 2:
                    continue  # a per-share amount is printed to the cent; an income line is not
                header = header_for(grid, ri, col)
                if not period(header, target, filed):
                    # SEC releases sometimes paginate one reconciliation table.
                    # Only its immediately preceding page can supply headers,
                    # and only if the exact numeric column grid is unchanged.
                    if (
                        ti == 0
                        or QUARTER.search(header)
                        or NOT_QUARTER.search(header)
                        or VARIANT.search(header)
                    ):
                        continue
                    previous = grids[ti - 1]
                    previous_text = " ".join(
                        t for row in tables[ti - 1][:10] for t in row
                    )
                    if (
                        not re.search(
                            r"reconciliation of (?:gaap to non.gaap|non.gaap)",
                            previous_text,
                            re.I,
                        )
                        or not previous
                    ):
                        continue
                    signature = tuple(s for s, _, _, _ in vals)
                    if len(signature) < 2 or not any(
                        tuple(s for s, _, _, _ in numeric_cells(row)) == signature
                        for row in previous
                    ):
                        continue
                    if max(sum(w for _, _, w in row) for row in previous) != max(
                        sum(w for _, _, w in row) for row in grid
                    ):
                        continue
                    header = header_for(previous, len(previous), col)
                    if not period(header, target, filed):
                        continue
                if any(
                    re.fullmatch(
                        r"(?:adjustments?|difference|change|variance|impact|effect)[:* ]*",
                        part,
                        re.I,
                    )
                    for part in header_parts(grid, ri, col)
                ):
                    continue
                if re.search(
                    r"^.*?\bgaap\b.*?[/|].*?\b(?:non[ -]?gaap|adjusted)\b", label, re.I
                ):
                    continue
                if not explicit and value not in diluted_amounts:
                    continue
                evidence = []
                basis_conflict = False
                for wi, witness_label, wvals in rows:
                    if wi == ri:
                        continue
                    # A true same cell start (currency-only columns can differ, but
                    # arbitrary offsets / ordinal matching could align annual or % data).
                    candidates = [
                        (s, w, n, d)
                        for s, w, n, d in wvals
                        if covers(s, w, col) or covers(col, width, s)
                    ]
                    if len(candidates) != 1:
                        continue
                    start, span, n, d = candidates[0]
                    witness_header = header_for(grid, wi, start)
                    if sections[wi] != sections[ri]:
                        if (
                            not period(witness_header, target, filed)
                            or clean(witness_header).lower() != clean(header).lower()
                        ):
                            continue
                    elif (
                        period(witness_header, target, filed)
                        and clean(witness_header).lower() != clean(header).lower()
                    ):
                        continue
                    if (
                        sum(
                            covers(start, span, other)
                            or covers(other, other_width, start)
                            for other, other_width, _, _ in vals
                        )
                        != 1
                    ):
                        continue
                    if labels_match(witness_label, "gaap-eps") or (
                        shortened
                        and not explicit
                        and GAAP.search(witness_label)
                        and not ADJUSTED.search(witness_label)
                        and PER_SHARE.search(witness_label)
                        and not NOT_TOTAL.search(witness_label)
                        and not VARIANT.search(witness_label)
                        and n in diluted_amounts
                    ):
                        if factor is None or not finite(target.get("epsDiluted")):
                            continue
                        if not agrees(n, d, target.get("epsDiluted"), 1 / factor):
                            basis_conflict = True
                            continue
                        evidence.append(
                            {
                                "kind": "gaap-diluted-eps",
                                "label": witness_label,
                                "printed": n,
                                "digits": d,
                                "row": wi,
                            }
                        )
                    elif (
                        explicit
                        and scale
                        and labels_match(witness_label, "net-income")
                        and agrees(n, d, target.get("netIncome"), scale)
                    ):
                        evidence.append(
                            {
                                "kind": "gaap-net-income",
                                "label": witness_label,
                                "printed": n,
                                "digits": d,
                                "scale": scale,
                                "row": wi,
                            }
                        )
                if basis_conflict:
                    had_basis_conflict = True
                    continue
                if evidence:
                    # A new layout may repeat a value previously proved elsewhere.
                    # Keep the first originally supported proof ahead of a new
                    # rowspan or new period-token proof; still collect every
                    # distinct number to detect actual disagreements.
                    rank = int(
                        table.rowspan
                        or not period(header, target, filed, expanded=False)
                    )
                    if value not in hits or rank < ranks[value]:
                        ranks[value] = rank
                        hits[value] = {
                            "printed": value,
                            "label": label,
                            "evidence": {
                                "table": ti,
                                "row": ri,
                                "column": col,
                                "header": header,
                                "sourceEnd": dates(header)[0].isoformat()
                                if dates(header)
                                else None,
                                "witnesses": evidence,
                            },
                        }
    for value, proven in supplemental(
        tables, grids, target, filed, factor, prose, operational_currency
    ):
        hits.setdefault(value, proven)
    for hit in summary_hits(tables, grids, target, filed, factor, prose):
        hits.setdefault(hit["printed"], hit)
    all_hits = list(hits.values())
    result = [hit for hit in all_hits if not is_dilution_subtotal(hit, grids)]
    return (
        result,
        "conflicting-adjusted-values"
        if len(result) > 1
        else "proven"
        if result
        else "contradictory-gaap-eps"
        if had_basis_conflict
        else "no-proven-quarter-adjusted-diluted-eps",
    )
