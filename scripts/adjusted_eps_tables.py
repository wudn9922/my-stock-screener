"""Strict, read-only evidence for an issuer's printed quarterly adjusted diluted EPS."""

from datetime import date
import math
import re

from atlas.scripts import backfill_q4_eps_8k as q4

ADJUSTED = re.compile(r"\b(?:non[ -]?gaap|adjusted|core)\b", re.I)
DILUTED = re.compile(r"\b(?:diluted|assuming dilution)\b", re.I)
PER_SHARE = re.compile(
    r"\b(?:eps|per\s+(?:(?:diluted|common|ordinary)\s+)*share)\b", re.I
)
GAAP = re.compile(r"\b(?:gaap|reported|as reported)\b", re.I)
VARIANT = re.compile(
    r"\b(?:constant (?:currency|exchange rates?)|currency.neutral|(?:exclud\w*|excluding the)\s+(?:the\s+)?(?:53(?:rd)?|extra|additional)\s*(?:week)?|(?:53(?:rd)?|extra|additional)[ -]week|guidance|outlook|forecast|projected|estimated)\b",
    re.I,
)
NOT_TOTAL = re.compile(
    r"\b(?:weighted.average|shares outstanding|share count|shares used|number of shares|adjustment(?:s)?|impact|effect|bonus|dividend|continuing operations|discontinued operations|dilutive securities|margin|percent|numerator|denominator|a?ffo|nareit|funds from operations|funds available|ebitda\w*|cash flow|book value|used (?:to|in) (?:comput|calculat)\w*)\b",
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
    r"\b(?:year(?:s)? (?:ended|to date)|full year|fiscal year|annual|ytd|(?:six|nine|twelve|6|9|12) months|(?:26|39|52|53) weeks)\b",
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
UNITS = re.compile(r"\b(?:in|\$\s*in)\s+(thousands|millions|billions)\b", re.I)
PERCENT = re.compile(r"(?:%|percent|change|(?:incr|decr)\.)", re.I)


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def clean(text):
    text = re.sub(r"(?<=\w)\(\d+\)", "", text)
    # A line break inside a header cell can disappear: "Three Months EndedDecember 31, 2024".
    text = re.sub(rf"(?<=[a-z])(?=(?:{MONTH_WORD})\b)", " ", text)
    return " ".join(text.replace("–", "-").replace("—", "-").split())


def dates(text):
    out = []
    for m, d, y in DATE.findall(text):
        month = next(
            i for i, name in enumerate(q4.MONTHS, 1) if name.startswith(m.lower()[:3])
        )
        try:
            out.append(date(int(y), month, int(d)))
        except ValueError:
            pass
    return out


def period(header, target, filed):
    header = clean(header)
    if VARIANT.search(header) or NOT_QUARTER.search(header) or PERCENT.search(header):
        return False
    short = SHORT_Q.search(header)
    if not QUARTER.search(header) and not short:
        return False
    end = date.fromisoformat(target.get("secEnd") or target["end"])
    stated = dates(header)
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
        super().handle_endtag(tag)
        if tag == "table" and in_table and self._table is None:
            self.tables[-1].caption = self._caption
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
    if len(caption) <= 160 and (
        NOT_USD.search(caption)
        or re.search(
            r"\b(?:constant (?:currency|exchange rates?)|currency.neutral|exclud\w*\s+(?:the\s+)?(?:53(?:rd)?|extra|additional)\s*(?:week)?)\b",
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


def grid_rows(table):
    # Re-use the same span-aware SEC grid as Q4, but refuse unsupported rowspan.
    if table.rowspan:
        return []
    return q4._grid(table)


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
    section, data = 0, False
    for i, row in enumerate(grid[:index]):
        texts = " ".join(t for t, _, _ in row)
        numeric = list(numeric_cells(row))
        years_only = bool(numeric) and all(
            1900 <= n <= 2099 and n == int(n) for _, _, n, _ in numeric
        )
        period_header = bool(
            QUARTER.search(texts) or NOT_QUARTER.search(texts) or dates(texts)
        )
        if period_header and (not numeric or years_only):
            if data:
                section, data = i, False
        elif numeric and not years_only:
            data = True
    return section


def header_for(grid, index, point):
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
    return " ".join(out)


def labels_match(label, kind):
    if (
        VARIANT.search(label)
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


def extract(html, target, filed, factor=1):
    """Return all distinct printed values and their same-column evidence; never impute."""
    if target.get("currency") != "USD" or (
        factor is not None and (not finite(factor) or factor <= 0)
    ):
        return [], "usd-or-split-basis-unverified"
    hits = {}
    had_basis_conflict = False
    tables = issuer_tables(html)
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
    for table in tables:
        if guidance_table(table):
            continue
        grid = grid_rows(table)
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
        grid = grid_rows(table)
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
                    previous = grid_rows(tables[ti - 1])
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
                    hits.setdefault(
                        value,
                        {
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
                        },
                    )
    result = list(hits.values())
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
