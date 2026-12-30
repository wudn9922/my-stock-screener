"""Quarterly revenue and net income that a foreign issuer printed in its own results announcements (6-K); pure, no network.

SEC's structured data holds only the annual report of these companies, so their older quarters exist nowhere but in the
tables of the announcements. A number is worth nothing until the audited year that the file already holds proves it:
- the line that is read as net income must show, in the companies' own full-year columns, the stored annual net income
  (reading_lines): that keeps out the profit of another accounting standard, of continuing operations, before minorities;
- "year": four quarters, each printed in the announcement of that quarter and again on another day, add up to the stored
  year in revenue and in net income;
- "nine-months": three quarters, each from its own announcement, add up to the nine months printed with the third one,
  and the announcement a year later repeats those nine months (nothing was restated or left out since). The fourth
  quarter is then the stored year minus the nine months. If the fourth quarter is printed anywhere it must agree.
Two different answers for a year are no answer. EPS is never computed; foreign_release_eps reads it.
"""
from collections import Counter, defaultdict
from datetime import date
import html
import itertools
import re

MAX_COLUMNS = 16                                    # a wider row is a segment matrix
MAX_REVENUE_ROWS = 3
SCALES = (1e6, 1e3, 1e9, 1e8, 1)                    # 1e8: "in 100 millions" of Japanese filers
MIN_PRINTED = 400                                   # a smaller printed annual revenue is too coarse to prove anything
OWN_REPORT_DAYS = (5, 80)
NEXT_REPORT_DAYS = (330, 460)
AFTER_YEAR_DAYS = (9, 460)
QUARTER_SHARE = (.08, .5)                           # of the year's revenue
NINE_MONTHS_SHARE = (.5, .93)
PRELIMINARY = .015                                  # the release before the audit may differ by this much
YEAR_LINE_WRONG, NINE_LINE_WRONG = .2, .1           # share of full-year columns that contradict a line
MONTHS_BEFORE = (9, 6, 3, 0)

REVENUE = re.compile(r"^(total |group |consolidated |net |company )*(net )?(sales|revenues?|turnover)\b"
                     r"(?!.*(per |%|growth|cost|as a |other))", re.I)
OWNERS = re.compile(r"(share|stock)\s?-?holders|owners|equity holders|holders of|parent|attributable to (?!non|minor)", re.I)
PROFIT = re.compile(r"^(consolidated |group |total )?(net )?(income|profit|earnings|\(?loss\)?|result)\b", re.I)
ANOTHER_LINE = (r"non-?\s?controlling|minority|comprehensive|per |adjusted|non-?gaap|non-?ifrs|dividend|before|operating|%|"
                r"underlying|normali[sz]ed|organic|pro ?forma|core")
NOT_OWNERS = re.compile(ANOTHER_LINE + r"|equity attributable|number|weighted|funds", re.I)
NOT_PROFIT = re.compile(ANOTHER_LINE + r"|margin|from |tax expense", re.I)

TAG = re.compile(r"<[^>]+>")
TABLE = re.compile(r"<table.*?</table>", re.S | re.I)
ROW = re.compile(r"<tr.*?</tr>", re.S | re.I)
CELL = re.compile(r"<t[dh]([^>]*)>(.*?)</t[dh]>", re.S | re.I)
SPAN = re.compile(r"colspan\s*=\s*[\"']?(\d+)", re.I)
NUMBER = re.compile(r"^\(?[-–—]?\s*[€$£¥]?\s*\(?\d[\d,.\s]*\)?\s*\)?$")


def cell_text(raw):
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", raw))).replace("\u200b", "").strip()


def number(text):
    """A printed amount; None for words, percentages and empty cells. "1,234.5", "1.234.567", "5,3" and "(12)" are read."""
    if not NUMBER.match(text) or ")" in text and "(" not in text:      # "1)" is a footnote
        return None
    negative = text[0] in "-–—" or "(" in text
    digits = re.sub(r"[^\d.,]", "", text)
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", digits):
        digits = digits.replace(",", "")
    elif "," in digits:
        digits = digits.replace(",", ".") if digits.count(",") == 1 and "." not in digits else digits.replace(",", "")
    if digits.count(".") > 1:
        digits = digits.replace(".", "")
    try:
        value = float(digits)
    except ValueError:
        return None
    return -value if negative else value


def headed_rows(table):
    """[(label, the last row above it without numbers, {grid column: number})]; the column is where the cell ends, so
    spanned headers do not shift it."""
    rows, heading = [], ""
    for row in ROW.findall(table):
        position, label, numbers = 0, [], {}
        for attributes, raw in CELL.findall(row):
            span = SPAN.search(attributes)
            text = cell_text(raw)
            value = number(text) if text else None
            position += int(span[1]) if span else 1
            if value is not None and (numbers or label):
                numbers[position - 1] = value
            elif not numbers and len(text) > 1:
                label.append(text)
        name = " ".join(label)[:160].strip(" .:*")
        if label and numbers:
            rows.append((name, heading, numbers))
        elif name:
            heading = name
    return rows


def rows_of(table):
    return [(label, numbers) for label, _, numbers in headed_rows(table)]


def beside(numbers, column):
    """The number of another row in the same column; a currency sign or bracket cell moves it by at most two."""
    return next((numbers[column + step] for step in (0, 1, -1, 2, -2) if column + step in numbers), None)


def line_name(label):
    return re.sub(r"[^a-z]+", " ", re.sub(r"\(.*?\)", "", label.lower())).strip()


class Pair(tuple):
    """(revenue, net income) as printed in one column. day: filed; line: name of the net income row; row: its place."""
    __slots__ = ()
    day = property(lambda self: self[0])
    source = property(lambda self: self[1])
    amounts = property(lambda self: self[2])
    line = property(lambda self: self[3])
    row = property(lambda self: self[4])


def pairs_of(day, source, text):
    """Every (revenue, net income) column of one document. day: filing date; source: names the document."""
    found = []
    for at, table in enumerate(TABLE.findall(text)):
        rows = rows_of(table)
        revenue = [numbers for label, numbers in rows if len(numbers) <= MAX_COLUMNS and REVENUE.search(label)]
        income = [(line_name(label), (source, at, index), numbers) for index, (label, numbers) in enumerate(rows)
                  if (OWNERS.search(label) and not NOT_OWNERS.search(label))
                  or (PROFIT.search(label) and not NOT_PROFIT.search(label))]
        for sales in revenue[:MAX_REVENUE_ROWS]:
            for line, row, numbers in income:
                for column, value in sales.items():
                    profit = beside(numbers, column)
                    if value > 0 and profit is not None:
                        found.append(Pair((day, source, (value, profit), line, row)))
    return found


def days_after(day, end):
    return (date.fromisoformat(day) - end).days


def quarter_end(end, months):
    """Last day of the month `months` before a fiscal year end; the end itself for 0."""
    if not months:
        return end
    month = end.year * 12 + end.month - months              # the month after the wanted one, counted from 0
    return date.fromordinal(date(month // 12, month % 12 + 1, 1).toordinal() - 1)


def rounding(value):
    return .5 if value == int(value) else .05


def years_of(annual):
    values = annual.get("values") or {}
    count = len(annual["end"])
    revenue, income = (values.get(name) or [None] * count for name in ("revenue", "netIncome"))
    return [(date.fromisoformat(end), sales, profit) for end, sales, profit in
            zip(annual["end"], revenue, income, strict=False) if sales and sales > 0 and profit is not None]


def reading_lines(pairs, years):
    """
    {line: (documents whose full-year column shows the stored net income, documents where it shows something else)}.
    One document counts once per year: it is right when any of its columns is. A figure within PRELIMINARY of the stored
    one is the release before the audit: no evidence either way.
    """
    right, wrong = defaultdict(set), defaultdict(set)
    for end, sales, profit in years:
        for scale in SCALES:
            if sales / scale < MIN_PRINTED:
                continue
            shown = defaultdict(set)
            for pair in pairs:
                value, income = pair.amounts
                if (abs(value - sales / scale) <= rounding(value) + .1
                        and AFTER_YEAR_DAYS[0] <= days_after(pair.day, end) <= AFTER_YEAR_DAYS[1]):
                    shown[pair.line, pair.source].add(income)
            for (line, source), values in shown.items():
                if any(abs(value - profit / scale) <= 2 * rounding(value) + .1 for value in values):
                    right[line].add((end, source))
                elif not any(abs(value - profit / scale) <= PRELIMINARY * abs(profit / scale) for value in values):
                    wrong[line].add((end, source))
    return {line: (len(right[line]), len(wrong[line]), len({end for end, _ in right[line]})) for line in {*right, *wrong}}


def trusted(lines, share):
    """Lines that showed the stored net income in two years (one is enough when the line names the owners)."""
    return {line for line, (right, wrong, years) in lines.items()
            if years >= (1 if OWNERS.search(line) else 2) and wrong <= share * right}


class Announcements:
    """The pairs of one company, by filing day."""

    def __init__(self, pairs):
        self.pairs = sorted(pairs, key=lambda pair: pair.day)
        self.first = {}
        for pair in self.pairs:
            self.first.setdefault(pair.amounts, pair.day)

    def filed(self, end, days):
        return [pair for pair in self.pairs if days[0] <= days_after(pair.day, end) <= days[1]]

    def own(self, end, sales):
        """Pairs of the size of a quarter in the announcement of the quarter that ended then, and in none before it."""
        low, high = (share * sales for share in QUARTER_SHARE)
        return [pair for pair in self.filed(end, OWN_REPORT_DAYS)
                if low < pair.amounts[0] < high and self.first[pair.amounts] > end.isoformat()]


def by_year(announcements, end, sales, profit, trusted_lines):
    """{four (revenue, net income)}: they add up to the year, under one line, see the module docstring."""
    ends = [quarter_end(end, months) for months in MONTHS_BEFORE]
    own = [announcements.own(day, sales) for day in ends]
    if not all(own):
        return set()
    places, days = defaultdict(set), defaultdict(set)
    for pair in announcements.pairs:
        places[pair.line, pair.amounts].add(pair.row)
        days[pair.line, pair.amounts].add(pair.day)
    in_one_row, found = set(), set()
    for line in {pair.line for pair in own[0]}:
        choices = [sorted({pair.amounts for pair in part if pair.line == line and len(days[line, pair.amounts]) > 1})
                   for part in own]
        if not all(choices):
            continue
        halves = defaultdict(list)
        for second in itertools.product(choices[2], choices[3]):
            halves[round(second[0][0] + second[1][0])].append(second)
        for first in itertools.product(choices[0], choices[1]):
            rest = sales - first[0][0] - first[1][0]
            for key in range(int(rest) - 3, int(rest) + 5):
                for second in halves.get(key, ()):
                    four = first + second
                    slack = sum(rounding(amounts[0]) for amounts in four) + .1
                    if (abs(sum(amounts[0] for amounts in four) - sales) > slack
                            or abs(sum(amounts[1] for amounts in four) - profit) > slack):
                        continue
                    rows = Counter(row for amounts in four for row in places[line, amounts])
                    if max(rows.values()) == 4:
                        in_one_row.add(four)
                    elif line in trusted_lines:
                        found.add(four)
    return in_one_row or found


def by_nine_months(announcements, end, sales, profit):
    """{four (revenue, net income)}: the last one is the year minus the printed nine months, see the module docstring."""
    ends = [quarter_end(end, months) for months in MONTHS_BEFORE]
    own = [sorted({pair.amounts for pair in announcements.own(day, sales)}) for day in ends[:3]]
    if not all(own):
        return set()
    low, high = (share * sales for share in NINE_MONTHS_SHARE)
    repeated = {pair.amounts for pair in announcements.filed(ends[2], NEXT_REPORT_DAYS)}
    nine_months = {pair.amounts for pair in announcements.filed(ends[2], OWN_REPORT_DAYS)
                   if low < pair.amounts[0] < high and pair.amounts in repeated}
    after = [pair.amounts for pair in announcements.filed(end, AFTER_YEAR_DAYS)]

    def near(a, b):
        return abs(a - b) <= max(1.6, PRELIMINARY * abs(profit))
    printed, found = set(), set()
    for total in nine_months:
        last = (round(sales - total[0], 6), round(profit - total[1], 6))
        if not QUARTER_SHARE[0] * sales < last[0] < QUARTER_SHARE[1] * sales:
            continue
        fourth = [income for value, income in after if abs(value - last[0]) <= max(1.1, .001 * sales)]
        if fourth and not any(near(income, last[1]) for income in fourth):
            continue
        # the same line shows yet another profit for the year: continuing operations, or a restatement
        if any(not near(income, profit) and not near(income, last[1])
               for value, income in after if abs(value - sales) <= .6):
            continue
        for three in itertools.product(*own):
            slack = sum(map(rounding, (total[0], *(amounts[0] for amounts in three)))) - .3 * rounding(total[0])
            if all(abs(sum(amounts[at] for amounts in three) - total[at]) <= slack for at in (0, 1)):
                (printed if fourth else found).add((*three, last))
    return printed or found


def quarters(annual, pairs):
    """
    annual: the section of the stored file. → ({year end: (proof, [(quarter end, revenue, net income, printed)])},
    {year end: reason}). Amounts are in units of the currency; printed is False for a fourth quarter that was subtracted.
    """
    years = years_of(annual)
    lines = reading_lines(pairs, years)
    for_year, for_nine = trusted(lines, YEAR_LINE_WRONG), trusted(lines, NINE_LINE_WRONG)
    every, sure = Announcements(pairs), Announcements([pair for pair in pairs if pair.line in for_nine])
    found, reasons = {}, {}
    for end, sales, profit in years:
        reason = "no-proof" if for_nine else "no-line"
        for scale in SCALES:
            if sales / scale < MIN_PRINTED:
                continue
            whole = by_year(every, end, sales / scale, profit / scale, for_year)
            nine = by_nine_months(sure, end, sales / scale, profit / scale)
            answers = whole | nine
            if not answers:
                continue
            if len(whole) == 1 and any(agree(next(iter(whole)), other) for other in nine) or len(whole) == 1 and not nine:
                proof, four = "year", next(iter(whole))
            elif len(nine) == 1 and not whole:
                proof, four = "nine-months", next(iter(nine))
            else:
                reason = "ambiguous"
                break
            shown = {pair.amounts for pair in pairs}
            found[end.isoformat()] = (proof, [
                (quarter_end(end, months).isoformat(), round(amounts[0] * scale), round(amounts[1] * scale), amounts in shown)
                for months, amounts in zip(MONTHS_BEFORE, four, strict=True)])
            break
        if end.isoformat() not in found:
            reasons[end.isoformat()] = reason
    # An announcement repeats the quarters of the year before: the same three quarters cannot belong to two years
    for end in sorted(found):
        three = [quarter[1:3] for quarter in found[end][1][:3]]
        if any(other < end and [quarter[1:3] for quarter in found[other][1][:3]] == three for other in found):
            del found[end]
            reasons[end] = "ambiguous"
    return found, reasons


def agree(one, other):
    """The same quarters up to rounding (one release prints millions, another one a decimal more)."""
    return all(abs(a - b) <= 2.1 for mine, theirs in zip(one, other, strict=True) for a, b in zip(mine, theirs, strict=True))
