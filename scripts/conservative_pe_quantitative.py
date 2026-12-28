"""Server-built public evidence for downside ratios, independent of provider claims."""
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path
import json
import math
import re
import statistics
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from scripts.conservative_pe_citation_numbers import cited_number

ROOT = Path(__file__).resolve().parents[1] / "docs/report"
ISSUER_WITNESSES = ROOT.parents[1] / "config/conservative-pe-issuer-evidence.json"
TAIPEI = ZoneInfo("Asia/Taipei")
MAX_FACTS = 8
CUSTOMER_CAP = .15
FILING_ONLY_MAX_SHARE = .5
OFFICIAL_CORROBORATION = {
    "official-monthly": {"https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
                         "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"},
    "official-quarterly": {"https://mops.twse.com.tw/mops/web/t163sb04"},
}
REVENUE_CAP = .10
OFFICIAL_HOSTS = {"www.sec.gov", "mops.twse.com.tw", "mopsov.twse.com.tw", "openapi.twse.com.tw", "www.tpex.org.tw"}
PERCENT = r"(?P<number>[0-9]{1,3}(?:\.[0-9]{1,4})?[%％])"
EXPOSURE = re.compile(
    r"(?P<subject>product(?: line)?|business segment|division|region|major customer|customer)"
    r"[^.!?;。；]{0,56}?\b(?:accounts? for|accounted for|represents?|represented|contributed|made up)\s+"
    + PERCENT + r"\s+of\s+(?:the (?:company's|group's) )?(?:consolidated|total)\s+"
    r"(?:net )?(?:revenue|sales|earnings|income|profit)\b", re.I,
)
EXPOSURE_ZH = re.compile(
    r"(?P<subject>主要客戶|客戶|產品線|產品|部門|地區)[^。；！？]{0,28}?(?:占|佔)(?:公司)?(?:合併|整體|總)"
    r"(?:營業收入|營收|淨利|獲利|銷售額)(?:的|比為|約)?\s*" + PERCENT,
)
DECLINE = re.compile(
    r"(?:\b(?:revenue|sales|orders?|capacity|profits?|earnings|price guidance|guidance)\b[^.!?;。；]{0,35}?"
    r"\b(?:fell|down|declined|cut|dropped|decreased|reduced)\s+(?:by\s+)?|"
    r"(?:營收|營業收入|訂單|產能|獲利|盈餘|財測)[^。；！？]{0,18}?(?:下降|減少|下滑|衰退|下修|減幅)\s*)"
    + PERCENT, re.I,
)
MONEY = re.compile(r"(?<!\d)(\d[\d,]{0,28}(?:\.\d{1,4})?)\s+(?:USD|TWD|EUR|JPY|GBP|CAD|CHF|CNY|KRW|AUD)\b")
PASSAGE_DATE = re.compile(r"(?<![\d-])([0-9]{4})-(0[1-9]|1[0-2])(?:-([0-9]{2}))?(?![\d-])")
HOST = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


class EvidenceNews(list):
    def __init__(self, rows, quantitative=(), *, risks=(), announcements=(), announcement_coverage=None, window=30,
                 unavailable=None, guidance=None, bank_discussion=None):
        super().__init__(rows)
        self.window = window
        self.unavailable = unavailable  # why the public news search gave no answer, or None when it was read
        self.quantitative = list(quantitative)
        self.risks = list(risks)
        self.announcements = list(announcements)
        self.announcement_coverage = announcement_coverage
        self.guidance = guidance  # latest quantified issuer outlook, linked to its news item
        self.bank_discussion = bank_discussion  # verified lender SIC and the filing's prompt-only excerpt


def iso_day(value):
    try:
        day = date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except (TypeError, ValueError):
        return None


def public_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096 or not value.isascii():
        return None
    if re.search(r"[\x00-\x20\\]", value):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        if (url.scheme != "https" or url.username is not None or url.password is not None
                or url.port not in (None, 443) or not HOST.fullmatch(host)
                or not re.search(r"[A-Za-z]", host.rsplit(".", 1)[-1])
                or host.endswith((".local", ".internal", ".localhost")) or (url.path in ("", "/") and not url.query)):
            return None
        return host
    except ValueError:
        return None


def sec_filing_url(value):
    return public_url(value) == "www.sec.gov" and bool(re.fullmatch(r"/Archives/edgar/[^ ]+\.(?:html?|txt)", urlsplit(value).path, re.I))


def contextual_number(text, number):
    """Exact visible literal, not 5% as a substring of 15% or part of an identifier."""
    if not isinstance(text, str) or not isinstance(number, str) or not number:
        return False
    return re.search(r"(?<![0-9.,%％])" + re.escape(number) + r"(?![0-9,%％]|\.[0-9])", text) is not None


def source_row(kind, source, url, day, quote, number, cap, *, period=None, corroborates=False):
    return {"kind": kind, "source": source, "url": url, "date": day,
            "excerpt": quote, "number": number, "cap": cap, "period": period,
            "corroborates": corroborates}


def comparable_statement(data, *, latest_scope=True):
    """Private calculation view. Preserve dates and positions so a gap cannot shorten a TTM window."""
    if not isinstance(data, dict):
        return data
    result = dict(data)
    for kind in ("annual", "quarterly"):
        block = data.get(kind)
        if not isinstance(block, dict) or not isinstance(block.get("yearBasis"), list):
            continue
        marks = block["yearBasis"]
        # Stress scenarios compare with the latest presentation. A co-filed
        # YoY denominator must never enter any rolling sum or margin.
        scope = (marks[-1] or {}).get("revenueScope") if marks else None

        def blocked(name, i, marks=marks, scope=scope):
            mark = (marks[i] or {}) if i < len(marks) else {}
            return mark.get(name) or (latest_scope and name == "revenue" and mark.get("revenueScope") != scope)

        values = block.get("values")
        if isinstance(values, dict):
            result[kind] = dict(block, values={
                name: [None if blocked(name, i) else x for i, x in enumerate(col)]
                if isinstance(col, list) else col for name, col in values.items()
            })
    return result


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("version") == 1 else {}
    except (OSError, ValueError):
        return {}


def curated_issuer_receipts(public, today, *, path=ISSUER_WITNESSES):
    """Reviewed public rows by exact issuer, real publication date and time basis."""
    if public.get("market") != "TW":
        return []
    trusted = {"2330.TW": "www.sec.gov", "2308.TW": "www.deltaww.com"}
    symbol = public.get("symbol")
    if symbol not in trusted:
        return []
    data = read_json(path)
    issuers = data.get("issuers")
    selected = issuers.get(symbol, []) if isinstance(issuers, dict) else []
    if not isinstance(selected, list):
        return []
    output = []
    for row in selected[:6]:
        if not isinstance(row, dict):
            continue
        kind, source, url, published, period, number, excerpt = (
            row.get(k) for k in ("kind", "source", "url", "date", "period", "number", "excerpt"))
        allowed_source = ("official-filing" if symbol == "2330.TW" else "official-issuer-release")
        if (public_url(url) != trusted[symbol] or source != allowed_source or kind not in ("customer", "product")
                or not isinstance(excerpt, str) or len(excerpt) > 160 or not isinstance(number, str)
                or not re.fullmatch(PERCENT, number) or not contextual_number(excerpt, number)):
            continue
        day, end = iso_day(published), iso_day(period)
        if source == "official-issuer-release" and isinstance(period, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}", period):
            first = iso_day(period + "-01")
            end = first.replace(day=monthrange(first.year, first.month)[1]) if first else None
        if not day or not end or not end <= day <= today:
            continue
        if (today - end).days > (540 if source == "official-filing" else 90):
            continue
        share = float(number[:-1]) / 100
        if 0 < share <= 1:
            output.append(source_row(kind, source, url, published, excerpt, number,
                                     min(share, CUSTOMER_CAP) if kind == "customer" else share, period=period))
    return output


def operating_drop(current, prior):
    if not all(type(v) in (int, float) and 0 < v < 2**53 and math.isfinite(v) for v in (current, prior)):
        return None
    change = (prior - current) / prior
    return min(REVENUE_CAP, change) if change > 0 else None


# Earnings momentum ("財報慣性"): two straight quarters of year-over-year decline, carried into the next one.
# Backtest on the project's own quarterly statements (2010-2026, TTM net income one quarter ahead):
# after two declines of 10% or more, carrying 75% of the latest decline cut the median error from
# about 18% to 13% of TTM in both markets; one lone decline did not help, so it is not carried.
TREND_DECLINE = -0.10
TREND_CARRY = 0.75
TREND_CAP = 0.5
TREND_MAX_AGE_DAYS = 135  # past this the next report is due; the carry ends there
TREND_SOURCE = "official-quarterly-trend"
RELEASE_AGE_DAYS = 100  # a quarter's own results release comes out within about three months of its end
ONE_TIME_GAIN = (r"tariff refunds?|insurance (?:recover(?:y|ies)|proceeds|settlement gains?)|"
                 r"gains? (?:on|from) (?:the )?(?:sale|disposal|disposition|divestiture)s?(?: of [a-z ,'-]{1,60}?)?")
GAIN_AMOUNT = r"\$(?P<amount>[0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,3})?)\s+(?P<scale>million|billion)\b"
NOTE_MARK = r"(?:\s*\([0-9a-z]\))?"
GAINS = (re.compile(rf"\b(?:{ONE_TIME_GAIN}){NOTE_MARK}\s+(?:of|totall?ing|was|were)\s+{GAIN_AMOUNT}", re.I),
         re.compile(rf"{GAIN_AMOUNT}\s+(?:of|in|from)\s+(?:pre-?tax\s+)?(?:{ONE_TIME_GAIN})", re.I))
OPERATING_WORDS = re.compile(r"gross (?:margin|profit)|operating (?:margin|income|profit)|income from operations|"
                             r"cost of (?:goods sold|sales|revenue)", re.I)
# A sentence about another period, or one that leaves the item out already, says nothing about this quarter's income.
OTHER_PERIOD = re.compile(r"nine months|six months|first (?:two|three) quarters|year[- ]to[- ]date|prior[- ]year|"
                          r"previous year|last year|compared (?:to|with) (?:a|an|the)\b.{0,40}\bgain|exclud|"
                          r"\bexpect|outlook|guidance", re.I)
YEAR_EPS = re.compile(r"\bdiluted (?:earnings|net income) per (?:common )?share\b(?P<words>[^$]{0,120}?\bexpected\b[^$]{0,60}?)"
                      r"\$(?P<low>[0-9]{1,4}\.[0-9]{2}) (?:to|and|-|–) \$(?P<high>[0-9]{1,4}\.[0-9]{2}) for the (?:fiscal |full |full fiscal )?year\b",
                      re.I)


def trend_url(public):
    code, _, venue = public.get("symbol", "").partition(".")
    if public.get("market") == "TW":
        return "https://mops.twse.com.tw/mops/web/t163sb04" if code.isdigit() and venue in ("TW", "TWO") else None
    return (f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={code}&type=10-Q"
            if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", code) else None)


def quarter_release(releases, end):
    """The issuer's own results release for the quarter that ended on `end`."""
    for release in releases or ():
        day = iso_day(release.get("date"))
        if day and 0 <= (day - end).days <= RELEASE_AGE_DAYS and isinstance(release.get("body"), str):
            return release["body"]
    return ""


def one_time_gain(text):
    """The largest single one-time gain the release places inside this quarter's operating income, in dollars.

    The largest, not the sum: releases repeat the same item for the margin, the segment and the footnote.
    """
    found = [0.0]
    for sentence in re.split(r"\n+|(?<=[a-z0-9)%])\.\s+(?=[A-Z\"“])", text):
        if OPERATING_WORDS.search(sentence) and not OTHER_PERIOD.search(sentence):
            found += [millions(match) * 1e6 for pattern in GAINS for match in pattern.finditer(sentence)]
    return max(found)


def guided_year_drop(text, eps):
    """How far the low end of the company's own full-year EPS guidance sits below its trailing four quarters."""
    text = " ".join(text.split())
    match = YEAR_EPS.search(text)
    if (not match or re.search(r"adjusted|non-gaap|exclud", text[max(0, match.start() - 60):match.end()], re.I)
            or None in eps or len(eps) != 4 or sum(eps) <= 0):
        return None
    low = float(match["low"])
    drop = 1 - low / sum(eps)
    return (low, drop) if 0 < drop < 1 else None


def earnings_trend_receipts(public, today, *, financials=None, releases=()):
    """One computed row when the latest two quarters both fell 10%+ year over year, sized as a TTM share.

    Uses operating income (no non-operating one-offs) when it is reported, else net income; the
    share is of the trailing four quarters' net income the report's TTM baseline is built on.
    A one-time gain that the issuer's own release puts in the latest operating income (a tariff refund,
    an insurance recovery) is taken out first, and lower full-year guidance replaces the carry, never adds to it.
    """
    baseline = public.get("baseline") or {}
    url = trend_url(public)
    if url is None or baseline.get("basis") != "ttm" or not isinstance(baseline.get("end"), str):
        return []
    try:
        data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json")
                          .read_text(encoding="utf-8")))
        ends, values = data["quarterly"]["end"], data["quarterly"]["values"]
    except (OSError, ValueError, KeyError, TypeError):
        return []

    def column(name):
        raw = values.get(name) if isinstance(values, dict) else None
        if not isinstance(raw, list) or len(raw) != len(ends):
            return None
        return [v if type(v) in (int, float) and math.isfinite(v) else None for v in raw]

    if not isinstance(ends, list) or len(ends) < 8:
        return []
    net, operating = column("netIncome"), column("operatingIncome")
    if net is None:
        return []
    days = [iso_day(v) for v in ends[-8:]]
    if None in days or days[-1].isoformat() != baseline["end"] or not 0 <= (today - days[-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    if not all(80 <= (b - a).days <= 100 for a, b in zip(days, days[1:], strict=False)):
        return []  # a missing quarter would compare the wrong periods
    i = len(ends) - 1

    def declines(series):
        points = [series[j] for j in (i, i - 1, i - 4, i - 5)]
        if None in points or points[2] <= 0 or points[3] <= 0:
            return None
        latest, previous = points[0] / points[2] - 1, points[1] / points[3] - 1
        return (max(-1.0, latest), previous) if latest <= TREND_DECLINE and previous <= TREND_DECLINE else None

    release = quarter_release(releases, days[-1]) if public.get("market") == "US" and data.get("currency", "USD") == "USD" else ""
    gain = one_time_gain(release)
    if operating is None or operating[i] is None or not 0 < gain < operating[i]:
        gain = 0.0
    if gain:
        operating[i] -= gain
    label, pair = "營業利益", declines(operating) if operating is not None else None
    if pair is None and (operating is None or None in [operating[j] for j in (i, i - 1, i - 4, i - 5)]):
        label, pair, gain = "稅後淨利", declines(net), 0.0
    window = net[i - 3:i + 1]
    if pair is None or None in window or net[i - 3] is None:
        return []
    ttm, base = sum(window), net[i - 3]
    if ttm <= 0 or base <= 0:
        return []
    latest, previous = pair
    # Rounded like the printed number: a ratio copied from "9.4%" must not exceed the cap.
    carried = TREND_CARRY * -latest * base / ttm
    eps = column("epsDiluted")
    guided = guided_year_drop(release, eps[i - 3:i + 1]) if eps else None
    leads = bool(guided) and guided[1] > carried
    share = round(min(TREND_CAP, guided[1] if leads else carried), 3)
    if share < 0.005:
        return []
    number = f"{share * 100:.1f}%"
    end = days[-1]
    def fall(change):
        return "由盈轉虧" if change <= -1 else f"年減 {-change * 100:.1f}%"

    excerpt = (f"截至 {end.isoformat()} 的最近兩季，{label}分別{fall(latest)}、{fall(previous)}"
               f"（程式依公司季報計算"
               + (f"，最近一季已扣除公司新聞稿所列一次性收益 {gain / 1e6:,.1f} 百萬美元" if gain else "") + "）。")
    if leads:
        excerpt += (f"公司全年每股盈餘財測低標 {guided[0]:.2f} 美元，比近四季合計少 {number}，"
                    "比延續最近一季年減幅度更保守，因此採用財測，兩者不相加；")
    else:
        excerpt += f"假設下一季延續最近一季年減幅度的 75%，近四季淨利約少 {number}；"
        if guided:
            excerpt += f"公司全年每股盈餘財測低標 {guided[0]:.2f} 美元低於近四季合計，但幅度較小，兩者不相加；"
    excerpt += "下一次財報公布後重算。"
    return [source_row("earnings-trend", TREND_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


# The company's own bad years ("歷史壞年份"): a size for the downside when nothing cited measures the risk itself.
# Average of (a) the one-year change in TTM net income that its worst fifth of comparisons fell below and
# (b) today's net margin going back to its own five-year low fifth, shrunk 20% toward the market-wide figure.
# Backtest (scripts/backtest_earnings_history.py, one year ahead): the actual change was worse than this
# 22-25% of the time in both markets, before and after 2020, and it beat either part alone on pinball loss.
HISTORY_SHRINK = 0.8
HISTORY_MARKET = 0.4  # about the worst fifth of all one-year changes, TW and US
HISTORY_CAP = 0.5
HISTORY_QUARTERS = 40
HISTORY_MIN = 16
HISTORY_MARGINS = 20
HISTORY_MIN_MARGINS = 12
HISTORY_MAX_AGE_DAYS = 200  # a fourth quarter is filed up to three months after it ends
HISTORY_SOURCE = "official-quarterly-history"
# A statement file with holes in its quarters still has the yearly figures. Same formula on fiscal years,
# backtested the same way (one year ahead worse 23-25% of the time in the US, 24-29% in Taiwan).
HISTORY_YEARS = 10
HISTORY_MIN_YEARS = 5
HISTORY_MARGIN_YEARS = 5
# Non-operating income (pre-tax minus operating) well above the company's own five-year norm: land or stake sales,
# currency gains, settlements. Taken off before the bad year when it is 10%+ of net income. Backtest: at 10%+ the
# plain size was too mild (26-50% worse), and taking it off lowered the pinball loss in both markets and eras;
# below 10% it changed nothing. Companies without an operating income line (most banks) get no such step.
UNUSUAL_MIN = 0.10
UNUSUAL_MAX = 0.9
UNUSUAL_NORM = (20, 4)  # quarter ends 20 to 4 back: five years, leaving out the four quarters being judged
UNUSUAL_MIN_NORM = 8
HISTORY_YEAR_MAX_AGE_DAYS = 460  # the next annual statement is filed up to three months after its year ends


def low_fifth(values):
    """Linear 20th percentile."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * 0.2
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def trailing_sums(days, series):
    """Trailing four consecutive quarters at each position, None where a quarter is missing."""
    sums = [None] * len(days)
    for i in range(3, len(days)):
        window = series[i - 3:i + 1]
        if None not in window and None not in days[i - 3:i + 1] and 260 <= (days[i] - days[i - 3]).days < 290:
            sums[i] = sum(window)
    return sums


def history_downside(days, net, revenue):
    """(share, own bad year, margin change, margin now, low margin, comparisons) at the last quarter, or None."""
    i = len(days) - 1
    ttm = trailing_sums(days, net)
    if i < 4 or ttm[i] is None or ttm[i] <= 0:
        return None
    changes = [max(-1.0, ttm[j] / ttm[j - 4] - 1) for j in range(max(4, i + 1 - HISTORY_QUARTERS), i + 1)
               if ttm[j] is not None and ttm[j - 4] is not None and ttm[j - 4] > 0
               and 350 < (days[j] - days[j - 4]).days < 380]
    if len(changes) < HISTORY_MIN:
        return None
    own = low_fifth(changes)
    parts, margin_change, now, low = [min(own, 0.0)], None, None, None
    sales = trailing_sums(days, revenue) if revenue is not None else [None] * len(days)
    margins = [ttm[j] / sales[j] for j in range(max(0, i + 1 - HISTORY_MARGINS), i + 1)
               if ttm[j] is not None and sales[j] is not None and sales[j] > 0]
    if sales[i] is not None and sales[i] > 0 and len(margins) >= HISTORY_MIN_MARGINS:
        now, low = ttm[i] / sales[i], low_fifth(margins)
        margin_change = max(-1.0, min(0.0, low / now - 1))
        parts.append(margin_change)
    share = HISTORY_SHRINK * -sum(parts) / len(parts) + (1 - HISTORY_SHRINK) * HISTORY_MARKET
    return share, own, margin_change, now, low, len(changes)


def unusual_gain(days, net, pretax, operating):
    """After-tax share of the last four quarters' net income from unusually high non-operating income, or 0."""
    i = len(days) - 1
    if pretax is None or operating is None:
        return 0.0
    outside = trailing_sums(days, [a - b if a is not None and b is not None else None
                                   for a, b in zip(pretax, operating, strict=True)])
    profit, before_tax = trailing_sums(days, net), trailing_sums(days, pretax)
    if i < 0 or outside[i] is None or not profit[i] or not before_tax[i] or profit[i] <= 0 or before_tax[i] <= 0:
        return 0.0
    # At least 16 of the last 20 quarter-end TTM comparisons must be usable.
    # If operating income was less than half of positive pre-tax income in 90%+
    # of these years, non-operating income is part of the ordinary business.
    operating_ttm = trailing_sums(days, operating)
    comparable = [(op, pre) for op, pre in zip(operating_ttm[-20:], before_tax[-20:], strict=True)
                  if op is not None and pre is not None and pre > 0]
    if len(comparable) >= 16 and 10 * sum(op < pre / 2 for op, pre in comparable) >= 9 * len(comparable):
        return 0.0
    first, last = UNUSUAL_NORM
    norm = [value for value in outside[max(0, i - first):max(0, i - last + 1)] if value is not None]
    if len(norm) < UNUSUAL_MIN_NORM:
        return 0.0
    share = (outside[i] - statistics.median(norm)) * min(1.0, profit[i] / before_tax[i]) / profit[i]
    return min(UNUSUAL_MAX, share) if share >= UNUSUAL_MIN else 0.0


SOLD_MIN = 0.2  # of the last four quarters' net income, and
SOLD_ALONE = 0.25  # the other quarters may hold at most this part of it: a steady gap is minority interests or tax
SOLD_CAP = 0.8


def sold_business(public, today, financials=None):
    """(share of the last four quarters' net income, its amount, quarter end) booked outside continuing operations, or None.

    Net income far above pre-tax income less tax in a single quarter is a sold or spun-off business (Martin Marietta's
    2026 asset swap was 62% of its year), and it will not be earned again."""
    found = quarter_columns(public, ("netIncome", "pretaxIncome", "taxProvision"), financials)
    if found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return None
    net, pretax, tax = (column[1:] for column in found[1])
    if None in net + pretax + tax or sum(net) <= 0 or sum(pretax) <= sum(tax):
        return None
    extra = [n - (p - t) for n, p, t in zip(net, pretax, tax, strict=True)]
    i = max(range(4), key=extra.__getitem__)
    if extra[i] < SOLD_MIN * sum(net) or max(abs(value) for j, value in enumerate(extra) if j != i) > SOLD_ALONE * extra[i]:
        return None
    return extra[i] / sum(net), extra[i], found[0][i + 1]


def sold_business_receipts(public, today, *, financials=None):
    """The one computed row for a year swollen by a sold business: that profit gone, then dearer debt if it came with it."""
    url, sold = trend_url(public), sold_business(public, today, financials)
    if url is None or sold is None:
        return []
    gone, amount, day = sold
    net, end = quarter_columns(public, ("netIncome",), financials)[1][0][1:], quarter_columns(public, ("netIncome",), financials)[0][-1]
    unit = "百萬美元" if public["baseline"].get("currency") == "USD" else "百萬元"
    text = [f"依公司截至 {end} 的季報計算（程式計算）：近四季淨利 {sum(net) / 1e6:,.0f} {unit}，其中 {amount / 1e6:,.0f} {unit}"
            f"（{gone * 100:.1f}%）是截至 {day} 那季來自繼續營業以外的一次性利益（通常是賣掉或分拆業務），不會每年都有"]
    raw, interest = gone, new_interest(public, financials)
    if interest and gone < 1 and (part := interest[0] / (1 - gone)) >= INTEREST_MIN_SHARE and part < 1:
        raw = without_unusual(part, gone)
        text.append(f"最近一季利息費用 {interest[1] / 1e6:,.0f} {unit}，照這樣付一整年，會再讓其餘淨利少 {part * 100:.1f}%")
    share = round(min(SOLD_CAP, raw), 3)
    number = f"{share * 100:.1f}%"
    text.append(f"假設一次性利益不再發生{'、新增的利息付滿一年' if len(text) > 1 else ''}，淨利約少 {number}"
                + ("（以八成為上限）" if raw > SOLD_CAP else ""))
    return [source_row("other-income", OTHER_INCOME_SOURCE, url, end.isoformat(),
                       "；".join(text) + "。這還沒算本業變差。", number, share, period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


def without_unusual(share, unusual):
    """The bad year applied to what is left once the unusual gain is gone."""
    return 1 - (1 - share) * (1 - unusual)


def annual_downside(days, net, revenue):
    """history_downside() on fiscal years, for a company whose quarters can't be added up."""
    i = len(days) - 1
    if i < HISTORY_MIN_YEARS or None in days or net[i] is None or net[i] <= 0:
        return None
    changes = [max(-1.0, net[j] / net[j - 1] - 1) for j in range(max(1, i + 1 - HISTORY_YEARS), i + 1)
               if net[j] is not None and net[j - 1] is not None and net[j - 1] > 0
               and 350 < (days[j] - days[j - 1]).days < 380]
    if len(changes) < HISTORY_MIN_YEARS:
        return None
    own = low_fifth(changes)
    parts, margin_change, now, low = [min(own, 0.0)], None, None, None
    sales = revenue if revenue is not None else [None] * len(days)
    margins = [net[j] / sales[j] for j in range(max(0, i + 1 - HISTORY_MARGIN_YEARS), i + 1)
               if net[j] is not None and sales[j] is not None and sales[j] > 0]
    if sales[i] is not None and sales[i] > 0 and len(margins) >= HISTORY_MARGIN_YEARS - 1:
        now, low = net[i] / sales[i], low_fifth(margins)
        margin_change = max(-1.0, min(0.0, low / now - 1))
        parts.append(margin_change)
    share = HISTORY_SHRINK * -sum(parts) / len(parts) + (1 - HISTORY_SHRINK) * HISTORY_MARKET
    return share, own, margin_change, now, low, len(changes)


def earnings_history_receipts(public, today, *, financials=None):
    """One computed row: how much this company's yearly profit falls in its own bad years."""
    baseline = public.get("baseline") or {}
    url = trend_url(public)
    if url is None or not isinstance(baseline.get("end"), str):
        return []
    try:
        data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json")
                          .read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []

    def table(name):
        """(days, net income, revenue, pre-tax, operating) with unusable numbers as None, or None."""
        part = data.get(name) if isinstance(data, dict) else None
        ends, values = (part.get("end"), part.get("values")) if isinstance(part, dict) else (None, None)
        if not isinstance(ends, list) or not ends or not isinstance(values, dict):
            return None
        columns = [[v if type(v) in (int, float) and math.isfinite(v) else None for v in raw]
                   if isinstance(raw := values.get(key), list) and len(raw) == len(ends) else None
                   for key in ("netIncome", "revenue", "pretaxIncome", "operatingIncome")]
        days = [iso_day(v) if isinstance(v, str) else None for v in ends]
        return (days, *columns) if columns[0] is not None and days[-1] is not None else None

    found, yearly, unusual = None, False, 0.0
    if quarters := table("quarterly"):
        days, net, revenue, pretax, operating = quarters
        latest = trailing_sums(days, net)[-1]
        if latest is not None and latest <= 0:
            return []  # already losing money: last year's profit says nothing about today
        if (newest_quarters(baseline, days[-1].isoformat())
                and 0 <= (today - days[-1]).days <= HISTORY_MAX_AGE_DAYS):
            found = history_downside(days, net, revenue)
            unusual = unusual_gain(days, net, pretax, operating) if found else 0.0
    if found is None and (years := table("annual")):
        days, net, revenue = years[:3]
        if days[-1].isoformat() <= baseline["end"] and 0 <= (today - days[-1]).days <= HISTORY_YEAR_MAX_AGE_DAYS:
            found, yearly = annual_downside(days, net, revenue), True
    if found is None:
        return []
    raw, own, margin_change, now, low, count = found
    ordinary, raw = raw, without_unusual(raw, unusual)
    share = round(min(HISTORY_CAP, raw), 3)
    number = f"{share * 100:.1f}%"
    text = [f"依公司截至 {days[-1]} 的{'年報' if yearly else '季報'}計算（程式計算）：{count} 次"
            f"「{'全年' if yearly else '近四季'}淨利和前一年相比」中，最差的五分之一"
            + (f"年減 {-own * 100:.1f}% 以上" if own < -0.0005 else "也沒有明顯衰退")]
    if margin_change is not None:
        text.append(f"目前淨利率 {now * 100:.1f}%"
                    + (f"，若回到近五年偏低的 {low * 100:.1f}%，淨利約少 {-margin_change * 100:.1f}%" if margin_change < -0.0005
                       else "已在近五年偏低的水準"))
    if unusual:
        text.append(f"近四季業外收益比過去五年的常態高，多出的部分稅後約占淨利 {unusual * 100:.1f}%，未必會再發生，先扣掉，"
                    f"其餘淨利再以壞年份減少 {ordinary * 100:.1f}% 估算")
    text.append(("兩步合計，" if unusual else "合併後以全市場經驗微調，壞年份") + f"假設淨利減少 {number}"
                + ("（以五成為上限，實際可能更差）" if raw > HISTORY_CAP else "（回測中約四次有一次實際更差）"))
    return [source_row("earnings-history", HISTORY_SOURCE, url, days[-1].isoformat(),
                       "；".join(text) + "。這是歷史幅度，不代表風險已經發生。這個幅度是所有原因合計，不是單一原因造成的。", number, share,
                       period=f"{days[-1].year}FY" if yearly else f"{days[-1].year}Q{(days[-1].month - 1) // 3 + 1}")]


INTEREST_SOURCE = "official-quarterly-debt"
INTEREST_MIN_SHARE = 0.05  # below this, dearer debt is not this company's main risk
INTEREST_MAX_SHARE = 0.5  # above this, net income is too thin for the sum to mean anything
LENDER_LEVERAGE = 5  # with no cost of revenue, total assets above this many times equity mean a bank or insurer


INTEREST_DEBT_GROWTH = 1.2  # a jump in interest without more debt is a reclassified line or a one-off


def new_interest(public, financials=None):
    """(share of net income, latest quarter's interest, a year ago's, extra a year) once new debt is paid for a full year.

    Martin Marietta borrowed 7 billion in August 2026; its last four quarters hold two months of that interest."""
    found = quarter_columns(public, ("netIncome", "pretaxIncome", "interestExpense", "totalDebt"), financials)
    if found is None:
        return None
    net, pretax, interest, debt = found[1]
    if None in net[1:] + interest or min(interest) <= 0 or None in (debt[0], debt[-1]) or debt[0] <= 0 or sum(net[1:]) <= 0:
        return None
    extra = 4 * interest[-1] - sum(interest[1:])
    if debt[-1] < INTEREST_DEBT_GROWTH * debt[0] or interest[-1] < INTEREST_DEBT_GROWTH * interest[0] or extra <= 0:
        return None
    before_tax = sum(pretax[1:]) if None not in pretax[1:] else 0
    # Net income above pre-tax income holds a sale or a tax credit, and says nothing about the tax on interest.
    kept = max(.6, sum(net[1:]) / before_tax) if before_tax >= sum(net[1:]) else .8
    return extra * kept / sum(net[1:]), interest[-1], interest[0], extra


def interest_receipts(public, today, *, financials=None):
    """One computed row for a company that owes a lot: a year of one more point of interest on all its debt."""
    url = trend_url(public)
    names = ("netIncome", "pretaxIncome", "totalDebt", "equity", "totalAssets", "costOfRevenue")
    found = quarter_columns(public, names, financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    net, pretax, debt, equity, assets, cost = (column[1:] for column in found[1])
    if None in net or sum(net) <= 0 or not debt[-1] or debt[-1] <= 0:
        return []
    # A lender earns more when rates rise, so the sum would be wrong for it.
    if cost[-1] is None and (None in (equity[-1], assets[-1]) or equity[-1] <= 0 or assets[-1] > LENDER_LEVERAGE * equity[-1]):
        return []
    before_tax = sum(pretax) if None not in pretax else 0
    kept = min(1.0, max(.6, sum(net) / before_tax)) if before_tax > 0 else .8
    end = found[0][-1]
    unit = "百萬美元" if public["baseline"].get("currency") == "USD" else "百萬元"
    if (new := new_interest(public, financials)) and INTEREST_MIN_SHARE <= round(new[0], 3) <= INTEREST_MAX_SHARE:
        share = round(new[0], 3)
        number = f"{share * 100:.1f}%"
        excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：總借款比去年同季多，最近一季利息費用 {new[1] / 1e6:,.0f} {unit}，"
                   f"去年同季 {new[2] / 1e6:,.0f} {unit}；假設接下來一年都照最近一季付利息，比近四季多付 {new[3] / 1e6:,.0f} {unit}，"
                   f"扣稅後淨利約少 {number}。這是已經借的錢，利率不必再升；用這筆錢買來的業務若多賺，沒有算進去。")
        return [source_row("interest-cost", INTEREST_SOURCE, url, end.isoformat(), excerpt, number, share,
                           period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]
    share = round(debt[-1] * .01 * kept / sum(net), 3)
    if not INTEREST_MIN_SHARE <= share <= INTEREST_MAX_SHARE:
        return []
    number = f"{share * 100:.1f}%"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：總借款 {debt[-1] / 1e6:,.0f} {unit}，近四季淨利 {sum(net) / 1e6:,.0f} {unit}；"
               f"假設全部借款的平均利率上升 1 個百分點，一年多付的利息扣稅後會讓淨利約少 {number}"
               "。這是假設；固定利率的借款要到期重借才會變貴，所以實際會分幾年發生。")
    return [source_row("interest-cost", INTEREST_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


def interest_and_history_receipts(public, today, *, financials=None):
    """The debt row and the bad-years row; a bad-years row at its cap says nothing once the debt has its own size.

    A landlord's yearly profit swings with property sales, so its bad years reach any cap."""
    if sold_business(public, today, financials):
        return []  # sold_business_receipts sizes the year; the other sums would count the sale as yearly profit
    interest = interest_receipts(public, today, financials=financials)
    history = earnings_history_receipts(public, today, financials=financials)
    return interest + [row for row in history if not (interest and row["cap"] >= HISTORY_CAP)]


MARGIN_SOURCE = "official-quarterly-margin"
MARGIN_DROP = 0.02  # points of gross margin below the four quarters before it, and
MARGIN_RELATIVE = 0.10  # at least a tenth of that average
MARGIN_MIN_SHARE = 0.03
# Banks, insurers and landlords report no gross profit; a bigger pre-tax fall is mostly a one-off charge.
PRETAX_MARGIN_MAX_SHARE = 0.35
# Backtest on the project's own quarterly statements (2010-2026, about 8,000 Taiwan and 3,000 US drops like this):
# the next quarter was still below the old average 72-80% of the time, and one year on, net income had fallen
# further than this size in about 40% of the cases where the size was between 20% and 50%.
DEMAND_SOURCE = "official-quarterly-demand"
# The worst fifth of yearly revenue changes over all stocks: the size used unless the company's own bad years are worse.
DEMAND_MARKET = {"TW": 0.13, "US": 0.05}
# A Taiwan company whose own worse years barely shrank: the worst fifth of its next years (2010-2026, about 25,000
# quarters) fell about 8% (own fall under 3%) or 11% (3 to 8%), not the market's 13%.
DEMAND_STEADY_TW = ((0.03, 0.08), (0.08, 0.11))
# When the newest quarter is already below a year earlier, the worst fifth of next years (2010-2026, about 37,000
# Taiwan and 48,000 US quarters) depends on that fall far more than on the company's own past.
DEMAND_FALLING = {"TW": ((0.3, 0.3), (0.2, 0.2), (0.1, 0.15), (0.05, 0.11)), "US": ((0.3, 0.3), (0.2, 0.2), (0.1, 0.14), (0.05, 0.09))}
DEMAND_FALLING_LEVERAGE = 4  # costs that visibly shrink with revenue (Comcast's programming) make a larger sum mean nothing
DEMAND_MAX = 0.3
DEMAND_LICENSOR_MARGIN = 0.25
DEMAND_LEVERAGE_MAX = 25
# Backtest (2010-2026): when yearly revenue really fell 3-30%, the median fall in net income was 1.1-1.3 times
# (revenue fall x gross profit / pre-tax income), in both markets and at every size.
PRODUCT_SOURCE = "official-product-sales"
PRODUCT_LINE_MAX = .65
PRODUCT_COMMON_WORDS = {"products", "product", "services", "service", "revenue", "revenues", "sales", "other", "fees", "with"}
PRODUCT_CAP = 0.9
PRODUCT_MIN_SHARE = 0.03
PRODUCT_ROWS = 3
# Only a threat to the product itself justifies counting more than half of its sales as gone.
PRODUCT_THREAT = re.compile(r"停賣|停售|下架|下市|撤回|撤銷|召回|回收|禁售|禁止|禁令|停用|副作用|不良反應|安全|專利|學名藥|獨家權|"
                            r"取代|停產|終止|recall|withdraw|side effect|safety|patent|generic", re.I)


PRODUCT_WHOLE = re.compile(r"(?:完全|全部|全面|整個)(?:停賣|停售|消失)")  # the size the prompt asks for, not a threat
PRODUCT_SOLD = re.compile(r"(?:出售|售出|賣掉|賣給|剝離|切割)[^。；]{0,30}(?:業務|事業|部門|子公司|產品線)|"
                          r"(?:業務|事業|部門|子公司|產品線)[^。；]{0,12}(?:出售|售出|賣掉|賣給|剝離)|divest", re.I)


def with_tax(pretax, net, tax):
    """Pre-tax income, from net income plus the tax provision where a company does not tag it (Costco's 10-Q)."""
    return [p if p is not None else None if None in (n, t) else n + t for p, n, t in zip(pretax, net, tax, strict=True)]


def newest_quarters(baseline, end):
    """The statements' last quarter is the baseline's own, or newer than a baseline that is still last year's report.

    A size is a share of net income, so a share of the last four quarters also holds for last year's earnings."""
    if not isinstance(end, str) or not isinstance(baseline.get("end"), str):
        return False
    if baseline.get("basis") == "ttm":
        return end == baseline["end"]
    return baseline.get("basis") == "annual" and 0 < (date.fromisoformat(end) - date.fromisoformat(baseline["end"])).days < 366


def quarter_columns(public, names, financials=None):
    """(quarter ends, one list per name) of the last five quarters when they fit the report's baseline, else None."""
    baseline = public.get("baseline") or {}
    try:
        data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json")
                          .read_text(encoding="utf-8")))
        ends, values = data["quarterly"]["end"], data["quarterly"]["values"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(ends, list) or len(ends) < 5 or not isinstance(values, dict) or not newest_quarters(baseline, ends[-1]):
        return None
    days = [iso_day(v) if isinstance(v, str) else None for v in ends[-5:]]
    # Costco and other 52-week retailers close quarters of 12, 12, 12 and 16 weeks; four of them are still one year.
    if (None in days or not all(80 <= (b - a).days <= 120 for a, b in zip(days, days[1:], strict=False))
            or not 350 <= (days[-1] - days[0]).days <= 380):
        return None

    def column(name):
        raw = values.get(name)
        raw = raw[-5:] if isinstance(raw, list) and len(raw) == len(ends) else [None] * 5
        return [v if type(v) in (int, float) and math.isfinite(v) else None for v in raw]

    columns = {name: column(name) for name in names}
    if None in columns.get("grossProfit", ()) and None not in (parts := column("revenue") + column("costOfRevenue")):
        columns["grossProfit"] = [r - c for r, c in zip(parts[:5], parts[5:], strict=True)]
    if "pretaxIncome" in columns:
        columns["pretaxIncome"] = with_tax(columns["pretaxIncome"], column("netIncome"), column("taxProvision"))
    return days, list(columns.values())


def margin_receipts(public, today, *, financials=None):
    return _margin_size(public, today, financials)[0]


def _margin_size(public, today, financials):
    """One computed row when the latest margin fell well below its own recent level: a year at that margin.

    Gross margin, or for a US company that reports no gross profit its pre-tax margin."""
    url = trend_url(public)
    found = quarter_columns(public, ("revenue", "grossProfit", "netIncome", "pretaxIncome"), financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return [], False
    days, (revenue, gross, net, pretax) = found
    whole = gross == [None] * 5 and public.get("market") == "US"
    if whole:
        gross = pretax
    if None in revenue + gross + net or min(revenue) <= 0:
        return [], False
    margins = [g / r for g, r in zip(gross, revenue, strict=True)]
    before, latest = sum(margins[:4]) / 4, margins[4]
    profit = sum(net[1:])
    # Services report almost no cost of revenue; their "gross margin" means nothing.
    if (max(margins) >= .9 or before <= 0 or latest >= before
            or latest >= margins[0] or profit <= 0):
        return [], False
    before_tax = sum(pretax[1:]) if None not in pretax[1:] else 0
    kept = min(1.0, max(.6, profit / before_tax)) if before_tax > 0 else .8
    raw = (sum(gross[1:]) - latest * sum(revenue[1:])) * kept / profit
    share = round(min(HISTORY_CAP, raw), 3)
    large = before - latest >= max(MARGIN_DROP, MARGIN_RELATIVE * before)
    if not large and (whole or not .05 <= raw <= .35):
        return [], False
    if share < MARGIN_MIN_SHARE or whole and raw > PRETAX_MARGIN_MAX_SHARE:
        return [], False
    number, end = f"{share * 100:.1f}%", days[-1]
    name = "稅前利益率" if whole else "毛利率"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：最近一季{name} {latest * 100:.1f}%，前四季平均 {before * 100:.1f}%，"
               f"去年同季 {margins[0] * 100:.1f}%；假設接下來一年{name}都停在最近一季、營收不變，淨利約少 {number}"
               + ("（以五成為上限）" if raw > HISTORY_CAP else "")
               + (f"。回測中，{name}這樣下滑後，約{'七成' if whole else '四分之三'}下一季仍低於原本水準；一年後約有四成實際比這個算法更差。"
                  if large else ("。回測中，下一季約七成仍低於原本水準，一年後約一半的淨利實際跌得更多。"
                                 if gross[-1] < gross[0] else
                                 ("。回測中，下一季約七成仍低於原本水準；毛利金額"
                                  + ("仍在增加" if gross[-1] > gross[0] else "沒有年減")
                                  + "，這種公司一年後約三分之一的淨利實際跌得更多。"))))
    return [source_row("margin-now", MARGIN_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")], large


def recent_months(months, end):
    """Average change of the last three official monthly revenues against a year earlier, when newer than the quarter."""
    newest = sorted(months or {})[-3:]
    changes = [float(str(months[month]).rstrip("%")) / 100 for month in newest]
    return sum(changes) / 3 if len(changes) == 3 and newest[-1] > end.isoformat()[:7] else None


def demand_receipts(public, today, *, financials=None, months=None, divested=False):
    """One computed row: a year of lower revenue at today's gross margin, with expenses that stay.

    `months` are Taiwan's official monthly changes; `divested` says the newest fall comes from a business sold or spun off."""
    url = trend_url(public)
    found = quarter_columns(public, ("revenue", "grossProfit", "netIncome", "pretaxIncome"), financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    revenue, gross, net, pretax = (column[1:] for column in found[1])
    if None in revenue + gross + net + pretax or min(revenue) <= 0 or min(sum(gross), sum(net), sum(pretax)) <= 0:
        return []
    # Services report almost no cost of revenue; most of their costs would shrink too. Software and licensing keep
    # their engineers: with this pre-tax margin, net income fell 1.3 times (US) and 2.6 times (Taiwan) this sum.
    leverage = sum(gross) / sum(pretax)
    if (sum(gross) >= .9 * sum(revenue) and sum(pretax) < DEMAND_LICENSOR_MARGIN * sum(revenue)
            or not 1 <= leverage <= DEMAND_LEVERAGE_MAX):
        return []
    data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json").read_text(encoding="utf-8")))
    ends, sales = data["quarterly"]["end"], data["quarterly"]["values"]["revenue"]
    days = [iso_day(v) if isinstance(v, str) else None for v in ends]
    yearly = trailing_sums(days, [v if type(v) in (int, float) and math.isfinite(v) else None for v in sales])
    changes = [(yearly[j] / yearly[j - 4] - 1, j) for j in range(max(4, len(days) - HISTORY_QUARTERS), len(days))
               if yearly[j] is not None and yearly[j - 4] is not None and yearly[j - 4] > 0
               and 350 < (days[j] - days[j - 4]).days < 380]
    own = -low_fifth([change for change, _ in changes]) if len(changes) >= HISTORY_MIN else 0
    taiwan = public.get("market") == "TW"
    market = DEMAND_MARKET["TW" if taiwan else "US"]
    steady = taiwan and len(changes) >= HISTORY_MIN and next((size for limit, size in DEMAND_STEADY_TW if own < limit), None)
    market = steady or market
    year_ago, newest = found[1][0][0], revenue[-1]
    now = 1 - newest / year_ago if year_ago and year_ago > 0 else 0
    since = recent_months(months, found[0][-1])
    now = now if since is None else -since
    falling = 0 if divested or leverage > DEMAND_FALLING_LEVERAGE else next(
        (size for limit, size in DEMAND_FALLING["TW" if taiwan else "US"] if now >= limit), 0)
    falling = falling if falling > max(own, market) else 0
    fall = round(min(DEMAND_MAX, max(own, market, falling)), 3)
    discount = 1
    if leverage >= 12:
        discount = .45 if taiwan else .65
    elif leverage >= 8:
        discount = .6 if taiwan else .7
    elif taiwan and leverage >= 4:
        discount = .75
    raw = fall * leverage * discount
    share = round(min(HISTORY_CAP, raw), 3)
    number, end = f"{share * 100:.1f}%", found[0][-1]
    last = max((j for change, j in changes if -change >= max(own, market)), default=None)
    once = "" if last is None else f"，最近一次是截至 {quarter_label(days[last])}的一年，少 {(1 - yearly[last] / yearly[last - 4]) * 100:.1f}%"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季毛利是稅前淨利的 {leverage:.1f} 倍，費用省不下來時，"
               f"營收每少 1%，淨利約少 {leverage:.1f}%；假設年營收少 {fall * 100:.1f}%"
               + (f"（{'最近一季營收已比去年同季' if since is None else '最近三個月營收平均已比去年同期'}少 {now * 100:.1f}%，這是過去同樣正在下滑的公司下一年較差的減幅）" if falling
                  else f"（公司自己較差年度的減幅{once}）" if own >= market else "（公司營收很少衰退，用同類公司較差年度的減幅）" if steady else "（全市場較差年度的減幅）")
               + "、毛利率不變，"
               + (f"利潤很薄的公司，費用也會跟著少，所以按過去實際跌幅打折，乘以 {discount:g} 後，" if discount < 1 else "")
               + f"淨利約少 {number}" + ("（以五成為上限）" if raw > HISTORY_CAP else "") + "。"
               + ("" if discount < 1 else "回測中，營收真的這樣下滑時，淨利實際跌幅的中位數約是這個算法的 1.1 到 1.3 倍。")
               + ("這是假設。" if falling else "這是假設，不代表營收已經下滑。"))
    row = source_row("demand-drop", DEMAND_SOURCE, url, end.isoformat(), excerpt, number, share,
                     period=f"{end.year}Q{(end.month - 1) // 3 + 1}")
    # "now" is a decline, so a negative value describes growth. Use the same quarterly/monthly choice
    # as the downside calculation; the exact 20% boundary can round down in binary arithmetic.
    growth = -now * 100
    if growth >= 20 or math.isclose(growth, 20, rel_tol=0, abs_tol=1e-10):
        row["currentRevenueGrowthPct"] = round(growth, 1)
        demand, margin = (15, 28) if taiwan else (7, 26)
        row["excerpt"] += (f"公司營收目前年增 {growth:.1f}%（"
                           + ("最近一季" if since is None else "最近三個月月營收平均")
                           + f"）；回測中，這樣的公司一年內營收真的這樣下滑的約 {demand}%，"
                             f"毛利率壞年份重演的約 {margin}%。")
    return [row]


MARGIN_YEAR_SOURCE = "official-quarterly-margin-year"
PRETAX_YEAR_SOURCE = "official-quarterly-pretax-year"
OTHER_INCOME_SOURCE = "official-quarterly-other-income"
OTHER_INCOME_MIN = 0.15
# Backtest (2010-2026, about 29,800 Taiwan and 17,100 US quarters): the margin fell at least this much within a year
# about 22% of the time in both markets, and the median fall in net income was then 1.5 times this size or more.
# Other income of at least 15% of pre-tax income was gone a year later in 17% (Taiwan) and 32% (US) of the cases.


def quarter_history(public, names, financials=None):
    """(all quarter ends, trailing four-quarter sums per name) of the project's own statements."""
    data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json").read_text(encoding="utf-8")))
    ends, values = data["quarterly"]["end"], data["quarterly"]["values"]
    days = [iso_day(v) if isinstance(v, str) else None for v in ends]

    def column(name):
        raw = values.get(name)
        raw = raw if isinstance(raw, list) and len(raw) == len(ends) else [None] * len(ends)
        return [v if type(v) in (int, float) and math.isfinite(v) else None for v in raw]

    columns = {name: column(name) for name in names}
    if "grossProfit" in columns:
        # Match the financial page: a previously rejected gross is not a licence to
        # recreate it from a different-period cost and a newly corrected revenue.
        marks = (data["quarterly"].get("grossReview") or []) if data.get("market") == "US" else []
        def filed_basis_conflict(i):
            return i < len(marks) and (marks[i] or {}).get("reason") == "filed-period-or-basis-conflict"
        columns["grossProfit"] = [
            g if g is not None else r - c if None not in (r, c) and not filed_basis_conflict(i) else None
            for i, (g, r, c) in enumerate(zip(columns["grossProfit"], column("revenue"), column("costOfRevenue"), strict=True))]
    if "pretaxIncome" in columns:
        columns["pretaxIncome"] = with_tax(columns["pretaxIncome"], column("netIncome"), column("taxProvision"))
    return days, [trailing_sums(days, columns[name]) for name in names]


def quarter_label(day):
    return f"{day.year} 年第 {(day.month - 1) // 3 + 1} 季"


def lender_year_receipts(public, today, *, financials=None):
    """One computed row for a bank or insurer: its own bad year for pre-tax profit on its assets happens again.

    Backtest (2010-2026): it happened within a year 32% of the time in the US (317 companies) and 19% in Taiwan (24),
    and net income then fell a median 1.7 and 1.8 times this size."""
    url = trend_url(public)
    found = quarter_columns(public, ("netIncome", "equity", "totalAssets", "costOfRevenue", "grossProfit"), financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    _, equity, held, cost, profit = found[1]
    if (None in (equity[-1], held[-1]) or equity[-1] <= 0 or held[-1] <= LENDER_LEVERAGE * equity[-1]
            or cost[-1] is not None or profit[-1] is not None):
        return []
    days, (assets, net, pretax) = quarter_history(public, ("totalAssets", "netIncome", "pretaxIncome"), financials)
    if None in (assets[-1], net[-1], pretax[-1]) or min(assets[-1], net[-1], pretax[-1]) <= 0:
        return []
    returns = [4 * p / a if p is not None and a else None for p, a in zip(pretax, assets, strict=True)]
    changes = [(returns[j] / returns[j - 4] - 1, j) for j in range(max(4, len(days) - HISTORY_QUARTERS), len(days))
               if returns[j] is not None and (returns[j - 4] or 0) > 0 and 350 < (days[j] - days[j - 4]).days < 380]
    if len(changes) < HISTORY_MIN:
        return []
    drop = -low_fifth([change for change, _ in changes])
    if not MARGIN_MIN_SHARE <= drop <= HISTORY_CAP:
        return []
    share, end = round(drop, 3), days[-1]
    number, last = f"{share * 100:.1f}%", max(j for change, j in changes if change <= -drop)
    market = "三成" if public.get("market") == "US" else "兩成"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季每 100 元資產賺稅前淨利 {returns[-1] * 100:.2f} 元；"
               f"過去 {len(changes)} 次「和前一年相比」中，最差的五分之一少 {number} 以上，"
               f"最近一次是截至 {quarter_label(days[last])}，由 {returns[last - 4] * 100:.2f} 元降到 {returns[last] * 100:.2f} 元；"
               f"假設再發生一次、資產不變，淨利約少 {number}。呆帳或理賠增加、利差縮小、投資虧損都會讓這個數字變差，季報沒有細分是哪一項。"
               f"回測中，銀行和保險公司一年內真的少這麼多的約有{market}；發生時，淨利實際跌幅的中位數約是這個算法的 1.7 倍。"
               "這是假設，不代表已經變差。")
    return [source_row("margin-year", MARGIN_YEAR_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


def margin_year_receipts(public, today, *, financials=None):
    """A bad year for gross margin, or pretax margin for US services without meaningful gross profit."""
    url = trend_url(public)
    found = quarter_columns(public, ("grossProfit", "costOfRevenue", "totalAssets", "equity"), financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    days, (revenue, gross, net, pretax) = quarter_history(
        public, ("revenue", "grossProfit", "netIncome", "pretaxIncome"), financials)
    if None in (revenue[-1], net[-1], pretax[-1]) or min(revenue[-1], net[-1], pretax[-1]) <= 0:
        return []
    profit, cost, assets, equity = found[1]
    service = gross[-1] is None or gross[-1] >= .9 * revenue[-1]
    if service:
        # Do not turn a single gap in an otherwise reported gross margin into a new business model.
        if (public.get("market") != "US" or equity[-1] is None
                or equity[-1] > 0 and (assets[-1] is None or assets[-1] > LENDER_LEVERAGE * equity[-1])
                or gross[-1] is None and any(v is not None for v in profit[-4:] + cost[-4:])):
            return []
    elif gross[-1] <= 0:
        return []
    income = pretax if service else gross
    label = "稅前利益率" if service else "毛利率"
    margins = [p / r if p is not None and r is not None and r > 0 else None for p, r in zip(income, revenue, strict=True)]
    changes = [(margins[j] - margins[j - 4], j) for j in range(max(4, len(days) - HISTORY_QUARTERS), len(days))
               if margins[j] is not None and margins[j - 4] is not None and 350 < (days[j] - days[j - 4]).days < 380]
    if len(changes) < HISTORY_MIN or (not service and max(m for m in margins[-20:] if m is not None) >= .9):
        return []
    drop = -low_fifth([change for change, _ in changes])
    kept = min(1.0, max(.6, net[-1] / pretax[-1]))
    raw = drop * revenue[-1] / pretax[-1] if service else drop * revenue[-1] * kept / net[-1]
    minimum = .05 if service else MARGIN_MIN_SHARE
    # The company-specific median never rescues an out-of-range calculation.
    if drop <= 0 or drop >= margins[-1] or not minimum <= raw <= HISTORY_CAP:
        return []
    bad, pandemic = [], 0
    for change, j in changes:
        if change > -drop or net[j] is None or not (net[j - 4] or 0) > 0:
            continue
        observed_change = net[j] / net[j - 4] - 1
        if not service and public.get("market") == "US" and date(2020, 4, 15) <= days[j] <= date(2021, 4, 14):
            # Keep the extreme pandemic observations, but estimate the loss at the company's usual
            # bad-year margin drop. This is only calibrated for US gross margins, not pre-tax or TW.
            observed_change *= drop / -change
            pandemic += 1
        bad.append(observed_change)
    if bad and statistics.median(bad) >= 0:
        return []
    observed = -statistics.median(bad) if len(bad) >= 3 else 0
    share = round(min(HISTORY_CAP, max(raw, observed)), 3)
    number, end = f"{share * 100:.1f}%", days[-1]
    last = max(j for change, j in changes if change <= -drop)
    if observed > raw:
        estimate = (f"公司過去這樣的 {len(bad)} 個時點，淨利的中位數實際年減 {observed * 100:.1f}%；"
                    f"假設再發生一次，淨利約少 {number}" + ("（以五成為上限）" if observed > HISTORY_CAP else "") + "。")
        if pandemic:
            estimate += (f"其中 {pandemic} 個時點在 2020 年疫情期間，"
                         "超出平常壞年份的毛利率降幅已照比例縮小。")
    else:
        estimate = f"假設再發生一次、營收不變，按{label}降幅換算，淨利約少 {number}。"
        if not service:
            estimate += "回測中，毛利率一年內真的少這麼多的約有兩成；發生時，淨利實際跌幅的中位數是這個算法的 1.5 倍以上。"
    if service:
        estimate += "回測中，稅前利益率一年內真的少這麼多的約有三成；發生時，淨利實際跌幅的中位數約為 43%。"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季{label} {margins[-1] * 100:.1f}%；"
               f"過去 {len(changes)} 次「近四季{label}和前一年相比」中，最差的五分之一少 {drop * 100:.1f} 個百分點以上，"
               f"最近一次是截至 {quarter_label(days[last])}，由 {margins[last - 4] * 100:.1f}% 降到 {margins[last] * 100:.1f}%；"
               f"{estimate}這是假設，不代表{label}已經下滑。")
    kind, source = ("pretax-year", PRETAX_YEAR_SOURCE) if service else ("margin-year", MARGIN_YEAR_SOURCE)
    return [source_row(kind, source, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


def unusual_receipts(public, end, url, outside, quarters, financials=None):
    """One computed row for a company without gross profit whose newest year holds income far above its usual level."""
    data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json").read_text(encoding="utf-8")))
    ends, values = data["quarterly"]["end"], data["quarterly"]["values"]
    days = [iso_day(v) if isinstance(v, str) else None for v in ends]
    net, pretax, operating = (
        [v if type(v) in (int, float) and math.isfinite(v) else None for v in values.get(name) or [None] * len(ends)]
        for name in ("netIncome", "pretaxIncome", "operatingIncome"))
    if {len(net), len(pretax), len(operating)} != {len(ends)}:
        return []
    raw = unusual_gain(days, net, pretax, operating)
    if raw < OTHER_INCOME_MIN:
        return []
    share = round(min(HISTORY_CAP, raw), 3)
    number, most = f"{share * 100:.1f}%", max(range(4), key=outside.__getitem__)
    unit = "百萬美元" if public["baseline"].get("currency") == "USD" else "百萬元"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季業外淨收益 {sum(outside) / 1e6:,.0f} {unit}，遠高於公司過去五年的平常水準，"
               f"最多的一季是截至 {quarters[most]} 那季的 {outside[most] / 1e6:,.0f} {unit}（季報沒有細分來源）；"
               f"假設業外收益回到平常水準、本業不變，淨利約少 {number}" + ("（以五成為上限）" if raw > HISTORY_CAP else "") + "。")
    return [source_row("other-income", OTHER_INCOME_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


def other_income_receipts(public, today, *, financials=None):
    """One computed row for a company whose profit leans on income from outside its business: that income is gone."""
    url = trend_url(public)
    found = quarter_columns(public, ("revenue", "grossProfit", "netIncome", "pretaxIncome", "operatingIncome"), financials)
    if url is None or found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    revenue, gross, net, pretax, operating = (column[1:] for column in found[1])
    if None in net + pretax + operating or min(sum(net), sum(pretax), sum(operating)) <= 0:
        return []
    other = sum(pretax) - sum(operating)
    if None in revenue + gross:
        # A bank or insurer has no gross profit, and its investment income is its business: only an unusual gain counts.
        return unusual_receipts(public, found[0][-1], url, [p - o for p, o in zip(pretax, operating, strict=True)],
                                found[0][1:], financials)
    raw = other / sum(pretax)
    if raw < OTHER_INCOME_MIN:
        return []
    share = round(min(HISTORY_CAP, raw), 3)
    number, end = f"{share * 100:.1f}%", found[0][-1]
    unit = "百萬美元" if public["baseline"].get("currency") == "USD" else "百萬元"
    seen = "三成" if public.get("market") == "US" else "近兩成"
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季稅前淨利 {sum(pretax) / 1e6:,.0f} {unit}，其中業外淨收益 "
               f"{other / 1e6:,.0f} {unit}（利息、匯兌、投資等本業以外的收入，季報沒有細分），占 {raw * 100:.1f}%；"
               f"假設業外收益全部沒有了、本業不變，淨利約少 {number}" + ("（以五成為上限）" if raw > HISTORY_CAP else "")
               + f"。回測中，業外占比這麼高的公司，約{seen}一年後業外收益就沒有了。這是假設，不代表已經發生。")
    return [source_row("other-income", OTHER_INCOME_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


OPERATING_MIN_SHARE = 0.03


def operating_receipts(public, today, *, financials=None):
    """One computed row when a large charge outside the business hides the last four quarters: the business alone.

    A company whose last four quarters are a loss keeps last year's earnings as its baseline (Fiserv after a goodwill
    write-down), so no other size fits: how much less the business itself earned than in that year does."""
    url, baseline = trend_url(public), public.get("baseline") or {}
    if url is None or baseline.get("basis") != "annual":
        return []
    found = quarter_columns(public, ("netIncome", "operatingIncome", "pretaxIncome"), financials)
    if found is None or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    net, operating, pretax = (column[1:] for column in found[1])
    if None in net + operating + pretax or sum(net) > 0 or min(operating) <= 0:
        return []
    days, (yearly,) = quarter_history(public, ("operatingIncome",), financials)
    then = next((value for day, value in zip(days, yearly, strict=True) if day and day.isoformat() == baseline.get("end")), None)
    if not then or then <= 0:
        return []
    raw, end = 1 - sum(operating) / then, found[0][-1]
    share = round(min(HISTORY_CAP, raw), 3)
    if share < OPERATING_MIN_SHARE:
        return []
    number = f"{share * 100:.1f}%"
    unit = "百萬美元" if baseline.get("currency") == "USD" else "百萬元"
    outside, i = min((p - o, i) for i, (p, o) in enumerate(zip(pretax, operating, strict=True)))
    excerpt = (f"依公司截至 {end} 的季報計算（程式計算）：近四季營業利益 {sum(operating) / 1e6:,.0f} {unit}，比基準的 {baseline['end']} 年度 "
               f"{then / 1e6:,.0f} {unit}少 {raw * 100:.1f}%；近四季淨利是虧損，因為截至 {found[0][i + 1]} 那季業外損失 {-outside / 1e6:,.0f} {unit}"
               f"（季報沒有細分，未算進幅度）；假設本業維持近四季的水準、其他不變，淨利約少 {number}"
               + ("（以五成為上限）" if raw > HISTORY_CAP else "") + "。")
    return [source_row("margin-now", MARGIN_SOURCE, url, end.isoformat(), excerpt, number, share,
                       period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]


ONE_OFF = re.compile(r"\b(?:one[- ]time|non[- ]?recurring|discrete tax|tax benefit|refunds?|gain on (?:the )?(?:sale|disposal))\b", re.I)
BENEFIT = re.compile(r"\b(?:benefits?|gains?|refunds?|increased (?:net income|earnings))\b", re.I)
PER_SHARE = re.compile(r"(?<![-(])\$\s*(\d+(?:\.\d{1,4})?)\s+per (?:diluted |common )*share\b", re.I)
EXCLUDE_ITEM = re.compile(
    r"\b(?:charges?|impairments?|loss(?:es)?|expenses?|costs?|decreased|reduced|negative|expects?|expected|forecast|"
    r"prior|previous|last year|year[- ]ago|year[- ]to[- ]date|ytd|full[- ]year|fiscal year|year ended|annual|"
    r"(?:six|nine|twelve|6|9|12) months|(?:24|36|52|53) weeks)\b", re.I)



# A gain already recognized in the issuer's own litigation note is different from a
# settlement payment or a contingent recovery. Require the reported quarter as well as
# the recognition itself; filing date alone cannot identify the quarter of a legal event.
LITIGATION_CONTEXT = re.compile(r"\b(?:settle(?:ment|ments|d)?|litigation|lawsuits?|legal proceedings?|court award)\b", re.I)
GAIN_DOLLARS = r"\$\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d{1,4})?)\s*(?P<scale>million|billion)\b"
ISSUER_SUBJECT = r"\b(?:the company|we)\s+(?:(?:has|have|had)\s+)?"
RECOGNIZED_GAIN = re.compile(
    ISSUER_SUBJECT + r"(?:recognized|recorded)\s+(?:a\s+)?(?:(?:net|one[- ]time|non[- ]?recurring|pre[- ]tax)\s+)?"
    r"(?:(?:litigation|lawsuit|settlement)(?: settlement)?\s+)?gain"
    r"(?:\s+(?:on|from|related to)\s+(?:the\s+)?(?:litigation|legal|lawsuit|settlement)[\w -]{0,35}?)?"
    r"\s+of\s+(?:approximately\s+)?" + GAIN_DOLLARS, re.I)
RECOGNIZED_AMOUNT_GAIN = re.compile(
    ISSUER_SUBJECT + r"(?:recognized|recorded)\s+(?:a\s+)?(?:approximately\s+)?" + GAIN_DOLLARS
    + r"\s+(?:(?:of|in)\s+)?(?:(?:net|one[- ]time|non[- ]?recurring|pre[- ]tax)\s+)?"
    r"(?:(?:litigation|lawsuit|settlement)(?: settlement)?\s+)?gains?\b", re.I)
RECEIVED_GAIN = re.compile(
    ISSUER_SUBJECT + r"received\s+(?:approximately\s+)?" + GAIN_DOLLARS
    + r"[^.!?;]{0,240}?\b(?:which\s+)?(?:was|were|has been|have been)\s+(?:recorded|recognized)"
    r"\s+as\s+(?:a\s+)?(?:net\s+)?gain\s+(?:on|from|related to)\s+(?:the\s+)?(?:litigation|settlement|lawsuit)\b",
    re.I)
QUARTER_END_GAIN = re.compile(
    r"\b(?:quarter(?:ly period)?|(?:three|3)(?:\s+and\s+(?:six|nine|6|9))?\s+months?"
    r"|(?:twelve|thirteen|fourteen|sixteen|seventeen|12|13|14|16|17)"
    r"(?:\s+and\s+(?:twenty[- ](?:four|six|eight)|thirty[- ](?:six|nine)|24|26|28|36|39))?\s+weeks?)"
    r"\s+(?:periods?\s+)?end(?:ed|ing)\s+(?P<end>"
    r"20\d{2}-\d{2}-\d{2}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2},?\s+20\d{2})\b", re.I)
# "Net of legal expenses" describes the gain already recognized; "reduction of ... expenses"
# describes its accounting treatment. Neither is itself a loss or a settlement paid out.
GAIN_NET_LEGAL = re.compile(
    r"\bnet of\s+(?:(?:approximately\s+)?\$\s*[\d,.]+\s+(?:million|billion)\s+(?:of\s+)?)?"
    r"(?:associated\s+|related\s+)?legal (?:fees|expenses|costs)\b", re.I)
GAIN_EXPENSE_REDUCTION = re.compile(
    r"\b(?:reduction (?:of|in|to)|offset to|offset against)\s+(?:the\s+)?"
    r"(?:(?:selling,? general,? and administrative|general and administrative|SG&A|operating)\s+)?(?:expenses|costs)\b",
    re.I)
GAIN_OTHER_INCOME = re.compile(r"\bother income\s*\(expenses?\)", re.I)
GAIN_DISQUALIFY = re.compile(
    r"\b(?:expects?|expected|may|might|could|would|will|forecast\w*|anticipat\w*|possible|potential|proposed|"
    r"not|no|charges?|loss(?:es)?|expenses?|accru\w*|paid|payable|paid-in capital|"
    r"prior(?:[- ]year)?|previous(?:[- ]year)?|last year|year[- ]ago|compared (?:with|to)|"
    r"same (?:quarter|period) (?:last year|a year ago)|alleg(?:es|ed|ations?)|"
    r"after[- ]tax|net of (?:income )?tax(?:es)?|discontinued operations|other comprehensive income|"
    r"stockholders['’] equity|shareholders['’] equity)\b",
    re.I)
# Filing paragraphs can mention two separate matters; don't attach a gain expressly
# attributed to asset disposal, investment revaluation, taxes or debt extinguishment
# to a settlement mentioned elsewhere in the paragraph.
GAIN_OTHER_REASON = re.compile(
    r"\b(?:on|from|related to|due to)\s+(?:a |an |the |our )?"
    r"(?:sale|disposal|divestiture|deconsolidation|fair value|revaluation|"
    r"tax benefits?|tax refunds?|tariff refunds?|(?:early\s+)?extinguishment of (?:the |our )?debt)\b", re.I)
GAIN_OTHER_EXPENSE = re.compile(r"\band\s+(?:an?\s+)?(?:estimated\s+)?(?:credit\s+loss|impairment|settlement|legal)\s+(?:expense|charge|loss)", re.I)
SETTLEMENT_PAYER = re.compile(
    r"\b(?:the company|we)\s+(?:(?:has|have|had|will)\s+)?"
    r"(?:paid|(?:agreed|is required|are required) to pay|made\s+[^.!?;]{0,45}?payments?)"
    r"[^.!?;]{0,100}\b(?:settle\w*|plaintiffs?|claimants?|defendants?)\b"
    r"|\b(?:settlement (?:amount|payment|proceeds)|payments?)\b[^.!?;]{0,70}\b(?:paid|payable)\s+by\s+(?:the company|us)\b",
    re.I)
OTHER_ONE_OFF_REASON = re.compile(
    r"\b(?:discrete tax|tax benefit|tax refund|tariff refunds?|gain on (?:the )?(?:sale|disposal)|"
    r"insurance recover(?:y|ies)|insurance proceeds)\b", re.I)


def explicit_gain_period(value):
    iso = iso_day(value)
    if iso:
        return iso
    # Dates in the tagged note are written "October 31, 2026" (also allow the abbreviated month).
    try:
        month, day, year = value.replace(",", "").replace(".", "").split()
        return datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y").date()
    except ValueError:
        return None


def gain_quarter_aliases(public, ends, financials):
    """Exact stored quarter ends, including the same row's verified SEC end if present."""
    mapping = {d: d for d in ends}
    try:
        data = comparable_statement(json.loads((Path(financials or ROOT / "financials") / f"{public['symbol']}.json")
                          .read_text(encoding="utf-8")))
        quarter = data["quarterly"]
        dates, actual = quarter["end"], quarter.get("secEnd")
    except (OSError, ValueError, KeyError, TypeError):
        return mapping
    if not isinstance(actual, list) or len(actual) != len(dates):
        return mapping
    for value, sec in zip(dates, actual, strict=True):
        end, sec_end = iso_day(value), iso_day(sec)
        if end in mapping and sec_end and abs((sec_end - end).days) <= 7 and sec_end not in mapping:
            mapping[sec_end] = end
    return mapping


def gain_accounting(line):
    if re.search(r"reduction (?:of|in|to)\s+(?:selling,?\s+general,? and administrative|SG&A)\s+expenses", line, re.I):
        return "列為銷售、一般及行政費用減少"
    if GAIN_EXPENSE_REDUCTION.search(line):
        return "列為費用減少"
    if re.search(r"\bother income\b", line, re.I):
        return "列入其他收益"
    if match := re.search(r"\b(?:recorded as|included in|presented as|reflected in)\s+(?:a\s+)?"
                          r"(?:net\s+)?gain\s+on\s+(litigation|settlement|lawsuit)\b", line, re.I):
        return "列入和解收益" if match[1].lower() == "settlement" else "列入訴訟收益"
    if re.search(r"\bstatements? of (?:operations|income|earnings)\b", line, re.I):
        return "列入損益表"
    return "訴訟附註已認列收益（未說明損益表科目）"


def settlement_gains(public, today, legal, found, financials):
    """Recognized pre-tax gains tied to an explicit quarter; never use an excerpt or infer filing periods."""
    if not isinstance(legal, dict) or legal.get("form") not in ("10-Q", "10-K") or not sec_filing_url(legal.get("url")):
        return []
    body, filed = legal.get("body"), iso_day(legal.get("date"))
    if not isinstance(body, str) or not filed or not 0 <= (today - filed).days <= 200:
        return []
    ends, (net, pretax) = found
    if None in net[1:] + pretax[1:] or sum(net[1:]) <= 0 or sum(pretax[1:]) <= 0:
        return []
    tax_factor = min(1, max(.6, sum(net[1:]) / sum(pretax[1:])))
    mapping = gain_quarter_aliases(public, ends[1:], financials)
    events = {}
    for paragraph in body.splitlines():
        paragraph = " ".join(paragraph.split())
        if not LITIGATION_CONTEXT.search(paragraph):
            continue
        # Paragraphs in the cached note usually describe one case. Explicit outgoing settlement
        # payments disqualify the case rather than turning a release of a loss accrual into profit.
        if SETTLEMENT_PAYER.search(paragraph):
            continue
        for line in re.split(r"(?<=[.!?])\s+(?=[A-Z])", paragraph):
            gain = RECOGNIZED_GAIN.search(line) or RECOGNIZED_AMOUNT_GAIN.search(line) or RECEIVED_GAIN.search(line)
            if not gain:
                continue
            periods = {explicit_gain_period(match["end"]) for match in QUARTER_END_GAIN.finditer(line)}
            if len(periods) != 1 or (period := next(iter(periods))) not in mapping or period > filed:
                continue
            # "May" in the quarter's exact date is a month, not a speculative modal.
            check = QUARTER_END_GAIN.sub("", line)
            check = re.sub(r"\bMay\s+\d{1,2},?\s+20\d{2}\b", "", check, flags=re.I)
            check = GAIN_OTHER_INCOME.sub("other income", GAIN_EXPENSE_REDUCTION.sub("", GAIN_NET_LEGAL.sub("", check)))
            if GAIN_DISQUALIFY.search(check) or GAIN_OTHER_EXPENSE.search(check) or GAIN_OTHER_REASON.search(check):
                continue
            amount = float(gain["amount"].replace(",", "")) * (1e9 if gain["scale"].lower() == "billion" else 1e6)
            if not 0 < amount < 2**53:
                continue
            end = mapping[period]
            # Multiple mentions in one note and concurrent quarter/YTD amounts are the same item.
            events[end, amount] = (end, period, amount, amount * tax_factor / sum(net[1:]),
                                   gain_accounting(line), "訴訟和解" if re.search(r"\bsettlement\b", paragraph, re.I) else "訴訟")
    return list(events.values())


def settlement_gain_receipt(legal, events):
    # A single loss scenario, not an addition of several recurring or non-recurring risks.
    # Repeated amounts or cases in the note cannot accumulate a larger downside.
    eligible = [event for event in events if event[3] >= .05]
    if not eligible:
        return []
    _, period, amount, raw, treatment, reason = max(eligible, key=lambda item: (item[3], item[1]))
    share = round(min(HISTORY_CAP, raw), 3)
    number = f"{share * 100:.1f}%"
    excerpt = (f"依公司季報訴訟附註（程式計算）：近四季淨利含截至 {period} 的一季已認列一次性{reason}收益 "
               f"{amount / 1e6:g} 百萬美元（稅前），{treatment}，不一定會再發生。"
               f"依近四季淨利和稅前利益的比率（限制六成到十成）換算稅後，假設這筆收益消失，淨利約少 {number}"
               + ("（以五成為上限）" if raw > HISTORY_CAP else "") + "。")
    return [dict(source_row("one-off", "official-quarterly-one-off", legal["url"], legal["date"],
                            excerpt, number, share, period=period.isoformat()), settlementGain=True)]


def one_off_receipts(public, today, releases, *, legal=None, financials=None):
    """Match cached 8-K benefits and explicitly dated 10-Q/10-K settlement gains to the same TTM base."""
    base = public.get("baseline") or {}
    eps = base.get("eps")
    if ((not releases and not legal) or public.get("market") != "US"
            or base.get("basis") != "ttm" or base.get("currency") != "USD"):
        return []
    found = quarter_columns(public, ("netIncome", "pretaxIncome"), financials)
    if not found or not 0 <= (today - found[0][-1]).days <= TREND_MAX_AGE_DAYS:
        return []
    ends = found[0][1:]
    events = settlement_gains(public, today, legal, found, financials)
    settlement = settlement_gain_receipt(legal, events)
    # Only the legacy per-share items need EPS; the legal gain uses reported total net
    # and pre-tax income. Missing/unusable EPS must not invalidate a proven dollar gain.
    if type(eps) not in (int, float) or not math.isfinite(eps) or eps <= 0:
        return settlement
    settlement_ends = {event[0] for event in events}
    items = {}
    for row in releases or ():
        filed = iso_day(row["date"])
        if row.get("form", "8-K") != "8-K" or not filed or filed > today:
            continue
        end = next((d for d in ends if 0 <= (filed - d).days <= 75), None)
        if not end:
            continue
        for line in re.split(r"(?<=[.!?])\s+|\n+", row.get("body") or ""):
            if OTHER_PERIOD.search(line) or EXCLUDE_ITEM.search(line):
                continue
            if any(int(y) < end.year for y in re.findall(r"\b20\d\d\b", line)):
                continue
            # Ignore total EPS preceding the item, and ambiguous comparisons.
            detail = re.split(r"\binclud(?:ed|es|ing)\b", line, flags=re.I)[-1]
            for item in re.split(r";|\band (?=(?:a |an )?(?:one[- ]time|non[- ]?recurring|discrete tax|tax benefit|gain on))", detail, flags=re.I):
                if not ONE_OFF.search(item) or not BENEFIT.search(item):
                    continue
                # The same quarter's settlement can also be described as a per-share benefit.
                # Keep its explicitly dated legal receipt, and count only independently named
                # non-litigation items from that quarter. In particular, don't sum a bare
                # "one-time gain" with a settlement that might be the same gain.
                if end in settlement_ends and (LITIGATION_CONTEXT.search(item) or not OTHER_ONE_OFF_REASON.search(item)):
                    continue
                amounts = list(PER_SHARE.finditer(item))
                if len(amounts) != 1:
                    continue
                match = amounts[0]
                # An EPS total followed by a mention of a gain is not the gain per share.
                if not BENEFIT.search(item[:match.start()]) and not re.match(
                        r"\s+(?:for |from |of |in |related to )?(?:a |an )?(?:tariff |tax |one[- ]time |non[- ]?recurring )*(?:benefit|gain|refund)", item[match.end():], re.I):
                    continue
                if float(match[1]) > 0:
                    items[end, float(match[1])] = row["url"]
    total = round(sum(amount for _, amount in items), 4)
    if not .01 <= total / eps <= HISTORY_CAP:
        return settlement
    share = round(total / eps, 3)
    number = f"{share * 100:.1f}%"
    parts = "、".join(f"截至 {day} 的季度每股 {amount:g} 美元" for day, amount in sorted(items))
    excerpt = (f"依財報新聞稿計算（程式計算）：{parts}，合計每股 {total:g} 美元，近四季每股盈餘 {eps:g} 美元。"
               f"假設這些利益消失，淨利約少 {number}。這是已經入帳、不一定會再發生的利益；只包含公司在新聞稿寫明每股金額的項目。")
    return [*settlement, source_row("one-off", "official-quarterly-one-off", items[max(items)], ends[-1].isoformat(),
                                   excerpt, number, share, period=ends[-1].isoformat())]


def own_size_receipts(public, today, *, financials=None, months=None, divested=False, losses=None):
    """The computed sizes of one company's own risks, the most specific first."""
    if sold := sold_business_receipts(public, today, financials=financials):
        return sold
    margin = operating_receipts(public, today, financials=financials)
    large = bool(margin)
    if not margin:
        margin, large = _margin_size(public, today, financials)
    from scripts.conservative_pe_sec_losses import receipts as loss_receipts

    lost = loss_receipts(public, losses or {}, today, financials=financials)
    return [*margin, *lost, *([] if large or lost else margin_year_receipts(public, today, financials=financials)
                              or lender_year_receipts(public, today, financials=financials)),
            *demand_receipts(public, today, financials=financials, months=months, divested=divested), *other_income_receipts(public, today, financials=financials)]


def product_receipts(public, sales, texts, *, financials=None):
    """Up to three products of the latest 10-K, each sized as if it were not sold at all.

    A product's share of sales times the last four quarters' gross profit, over pre-tax income: the share of net
    income that goes with it, before any cost the company could save. The products most news items talk about come
    first. A line above PRODUCT_LINE_MAX of sales is most of the company, not one product (Zoetis's pet medicines)."""
    found = quarter_columns(public, ("grossProfit", "pretaxIncome", "netIncome", "revenue"), financials)
    if not sales or found is None or public["baseline"].get("currency") != "USD":
        return []
    gross, pretax, net, revenue = (column[1:] for column in found[1])
    if None in gross + pretax + net + revenue or min(sum(pretax), sum(net), sum(gross)) <= 0 or sum(gross) > sum(revenue):
        return []
    texts = [text.casefold() for text in texts]
    rows = []
    for label, amount in sales["products"].items():
        words = {word for word in re.findall(r"[a-z]{4,}", label.casefold())} - PRODUCT_COMMON_WORDS
        part = amount / sales["revenue"]
        if part > PRODUCT_LINE_MAX:
            continue
        raw = part * sum(gross) / sum(pretax)
        share = round(min(PRODUCT_CAP, raw), 3)
        if share < PRODUCT_MIN_SHARE:
            continue
        number, end = f"{share * 100:.1f}%", sales["periodEnd"]
        excerpt = (f"依公司 {end[:4]} 年度 10-K 與近四季季報計算（程式計算）：{label} 全年營收 {amount / 1e6:,.0f} 百萬美元，"
                   f"占公司營收 {part * 100:.1f}%；假設這一項完全停賣、其他不變，少掉的毛利會讓淨利約少 {number}"
                   + ("（以九成為上限）" if raw > PRODUCT_CAP else "") + "，未計入可省下的費用；只少賣一部分就按比例縮小。")
        talked = re.compile(rf"\b(?:{'|'.join(sorted(word.rstrip('s') for word in words))})s?\b") if words else None
        rows.append((sum(bool(talked.search(text)) for text in texts) if talked else 0, amount,
                     source_row("product-loss", PRODUCT_SOURCE, sales["url"], sales["date"], excerpt, number, share,
                                period=f"{end[:4]}FY")))
    rows.sort(key=lambda row: (-row[0], -row[1]))
    return [row for _, _, row in rows[:PRODUCT_ROWS]]


def product_sold(row, narrative):
    """The product's share of sales when the company is selling that business: its costs leave with it."""
    part = re.search(r"占公司營收 (\d+(?:\.\d+)?)%", row["excerpt"])
    if part is None or not PRODUCT_SOLD.search(narrative) or PRODUCT_THREAT.search(PRODUCT_WHOLE.sub("", narrative)):
        return None
    return round(min(row["cap"], float(part[1]) / 100), 3)


def product_ratio(ratio, citations, narrative):
    """The whole product counts only when the answer names a threat to the product itself; otherwise at most half."""
    row = next((row for row in citations if row["kind"] == "product-loss"), None)
    if row is None or ratio is None:
        return ratio
    if (sold := product_sold(row, narrative)) is not None:
        return min(ratio, sold)
    if PRODUCT_THREAT.search(PRODUCT_WHOLE.sub("", narrative)):
        return ratio
    return min(ratio, round(row["cap"] / 2, 3))


def partial_product_note(ratio, citations, evidence, concern=""):
    """One sentence with the counted share, when the text only shows the size of losing the whole product."""
    row = next((row for row in citations if row["kind"] == "product-loss"), None)
    if row is None or ratio is None or ratio >= row["cap"] - .0005:
        return ""
    # 占營收 9.8% is a share of sales, not the loss.
    if any(abs(float(value) - ratio * 100) < .06 and not re.search(r"占[^。；，、]{0,8}$", evidence[:at])
           for value, at in ((m[1], m.start()) for m in re.finditer(r"(\d+(?:\.\d+)?)\s*[%％]", evidence))):
        return ""
    if product_sold(row, concern + evidence) == ratio:
        return f"出售後這項業務的費用也會一起離開，所以只假設它的獲利率和全公司一樣，年度淨利約少 {ratio * 100:.1f}%。"
    return f"這裡只假設流失其中約 {ratio / row['cap'] * 100:.0f}%，年度淨利約少 {ratio * 100:.1f}%。"


def taiwan_receipts(public, current, *, report=ROOT):
    """Only existing official snapshots. Dates are cache observations, not filing dates."""
    code, _, venue = public.get("symbol", "").partition(".")
    if (public.get("market") != "TW" or not code.isdigit() or venue not in ("TW", "TWO")
            or not isinstance(current, datetime) or current.utcoffset() is None):
        return []
    today = current.astimezone(TAIPEI).date()
    utc_today = current.astimezone(timezone.utc).date()
    month = read_json(report / "tw-monthly-revenue.json")
    results = []
    latest = month.get("asOf")
    try:
        stamp = datetime.fromisoformat(month["generatedAt"])
        if stamp.utcoffset() is None or stamp > current:
            raise ValueError("monthly snapshot has no proven prior timestamp")
        observed = stamp.astimezone(TAIPEI).date()
        first = date.fromisoformat(latest + "-01")
        end = first.replace(day=monthrange(first.year, first.month)[1])
        row = next(r for r in month["items"][public["symbol"]]["rows"]
                   if r.get("month") == latest and r.get("reported") is True)
        if (month.get("unit") == "TWD" and end <= observed <= today
                and (today - end).days <= 90 and (today - observed).days <= 45):
            this, last = row["revenue"], row["priorYearRevenue"]
            if cap := operating_drop(this, last):
                url = ("https://openapi.twse.com.tw/v1/opendata/t187ap05_L" if venue == "TW" else
                       "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O")
                results.append(source_row("revenue-proxy", "official-monthly", url, observed.isoformat(),
                                          f"當月營收 {this:,.0f} TWD；去年同月 {last:,.0f} TWD",
                                          f"{this:,.0f}", cap, period=latest))
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError):
        pass
    quarters = read_json(report / "fundamentals/tw.json")
    try:
        if quarters.get("units") != "rev, ni: NT$ thousand; eps: NT$; year-to-date":
            return results
        seasons = quarters["seasons"]
        entries = quarters["data"][code]
        market = "sii" if venue == "TW" else "otc"
        for current in reversed(seasons):
            if not re.fullmatch(r"[0-9]{4}Q[1-4]", current):
                continue
            year, qtr = int(current[:4]), int(current[-1])
            same = f"{year - 1}Q{qtr}"
            if same not in seasons:
                continue
            document = quarters["fetch"][current][market]
            previous = quarters["fetch"][same][market]
            # The quarter producer persists only its UTC day, not a timestamp.
            # Preserve that source clock rather than guessing a Taipei day.
            observed = iso_day(document.get("at"))
            old_observed = iso_day(previous.get("at"))
            period = date(year, 3 * qtr, monthrange(year, 3 * qtr)[1])
            if (document.get("src") != "mops" or previous.get("src") != "mops" or not observed or not old_observed
                    or not period <= observed <= utc_today
                    or not date(year - 1, 3 * qtr, monthrange(year - 1, 3 * qtr)[1]) <= old_observed <= utc_today
                    or (today - period).days > 230):
                continue
            this = entries[seasons.index(current)][quarters["fields"].index("rev")]
            last = entries[seasons.index(same)][quarters["fields"].index("rev")]
            if cap := operating_drop(this, last):
                results.append(source_row("revenue-proxy", "official-quarterly",
                                          "https://mops.twse.com.tw/mops/web/t163sb04", observed.isoformat(),
                                          f"本年前 {qtr} 季累計營收 {this:,.0f} 千元；去年同期 {last:,.0f} 千元",
                                          f"{this:,.0f}", cap, period=current))
            break  # Do not fall back to an older decline when the latest comparison advances.
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        pass
    return results


def issuer_before_metric(text, public):
    """Bind a metric to the exact issuer immediately before it, not to a nearby mention."""
    exact = (public.get("companyName") or "").strip()
    if not exact:
        return False
    if not exact.isascii():
        suffix = r"(?:股份有限公司|有限公司)"
        name = re.sub(suffix + "$", "", exact)
        return len(name) >= 2 and re.search(re.escape(name) + suffix + r"?\s*(?:的|公告|公布|表示)?\s*$", text) is not None
    suffix = r"(?:[, ]+(?:inc|corp|corporation|plc|limited|ltd)\.?)?"
    name = re.sub(r"(?i)[ ,.]+(?:inc|corp|corporation|plc|limited|ltd)\.?$", "", exact)
    return len(name) >= 3 and re.search(r"(?<!\w)" + re.escape(name) + suffix
                                       + r"(?:['’]s)?\s*(?:(?:reported|said)\s+(?:that\s+)?)?$",
                                       text, re.I) is not None

def passage_period(text, reference, maximum_age):
    # A new article can summarize years-old business statistics. Require a
    # dated period in the same issuer-specific measurement, not the web date.
    matches = list(PASSAGE_DATE.finditer(text))
    if len(matches) != 1:
        return None
    match, = matches
    try:
        year, month = map(int, match.groups()[:2])
        day = int(match[3]) if match[3] is not None else monthrange(year, month)[1]
        end = date(year, month, day)
    except ValueError:
        return None
    return match[0] if 0 <= (reference - end).days <= maximum_age else None


def prose_receipts(public, retrieved, today, *, days=30):
    """Take exact short passages from a dated direct document, never headline metadata."""
    results = []
    for item in list(retrieved or ())[:6]:
        if not isinstance(item, dict):
            continue
        body, url, source = (item.get(k) for k in ("body", "url", "kind"))
        host = public_url(url)
        day = iso_day(item.get("date"))
        if not day or not host or source not in ("article", "official-filing") or not isinstance(body, str):
            continue
        if (source == "official-filing" and host not in OFFICIAL_HOSTS
                or source == "article" and host in {"news.google.com", "www.google.com"}
                or not 0 <= (today - day).days <= (540 if source == "official-filing" else days)):
            continue
        title = item.get("title")
        text = "".join(ch for ch in body[:3000] if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf"))
        if (not isinstance(title, str) or not 0 < len(title) <= 300
                or len(" ".join(text.split())) < 30
                or " ".join(text.split()).casefold() == " ".join(title.split()).casefold()):
            continue
        for line in re.split(r"(?<=[。！？!?])|(?<=\.)\s+(?=[A-Z0-9])|[\r\n]+", text):
            excerpt = " ".join(line.split())
            # The attested paragraph must identify the issuer itself; a story
            # mentioning the issuer elsewhere cannot lend a competitor's ratio.
            for parser in (EXPOSURE, EXPOSURE_ZH, DECLINE):
                match = parser.search(excerpt)
                if not match or not issuer_before_metric(excerpt[:match.start()], public):
                    continue
                measurement = excerpt[:match.end() + 42]
                recent = source == "article"
                period = passage_period(measurement, day, 45 if recent else 540)
                if period is None:
                    continue
                number = match["number"]
                share = float(number[:-1]) / 100
                if not 0 < share <= 1:
                    continue
                kind = "revenue-proxy" if parser is DECLINE else (
                    "customer" if match["subject"].casefold() in ("customer", "major customer", "客戶", "主要客戶")
                    else "product")
                cap = min(share, CUSTOMER_CAP) if kind == "customer" else min(share, REVENUE_CAP) if kind == "revenue-proxy" else share
                # Keep a narrowly scoped literal, not the full article. Do not
                # clip out the number/units or scope identified by the regex.
                short = measurement
                if len(short) <= 160 and len(short.split()) <= 25:
                    results.append(source_row(kind, source, url, day.isoformat(), short, number, cap,
                                              period=period, corroborates=recent and kind == "revenue-proxy"))
    return results


AMOUNT = r"\$(?P<amount>[0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,3})?)\s+(?P<scale>million|billion)\b"
CHARGE = re.compile(r"\b(?:unfavorable|negative|adverse)\s+(?:net\s+)?(?:pre-tax\s+|after-tax\s+)?impact\s+of\s+"
                    + AMOUNT + r"(?P<reason>[^;]{0,200})", re.I)
LEGAL = re.compile(r"settlement|litigation|lawsuit|legal|liability claims|verdict|judgment", re.I)
QUARTER_INCOME = re.compile(r"\bnet income attributable to [^$;]{1,60}?\bwas\s+" + AMOUNT
                            + r".{0,120}?\bduring the (?P<quarter>first|second|third|fourth) quarter of (?P<year>20[0-9]{2})\b",
                            re.I)
QUARTERS = {"first": 1, "second": 2, "third": 3, "fourth": 4}


def millions(match):
    return float(match["amount"].replace(",", "")) * (1000 if match["scale"].lower() == "billion" else 1)


def clip_words(text, limit):
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,")


def earnings_charge_receipts(public, retrieved, today):
    """A legal or claims charge as a share of the same quarter's net income, from the issuer's own SEC release."""
    results = []
    name = public.get("symbol") or "Issuer"
    for item in list(retrieved or ())[:6]:
        if not isinstance(item, dict) or item.get("kind") != "official-filing" or public_url(item.get("url")) != "www.sec.gov":
            continue
        day, body = iso_day(item.get("date")), item.get("body")
        if not day or not isinstance(body, str) or not 0 <= (today - day).days <= 540:
            continue
        text = " ".join(body.split())
        income = QUARTER_INCOME.search(text)
        if not income or millions(income) <= 0:
            continue
        period = f"{income['year']}Q{QUARTERS[income['quarter'].lower()]}"
        seen = set()
        for charge in CHARGE.finditer(text):
            # Only the words after the amount say what the charge is; an earlier item may be legal.
            reason = re.split(r"(?<![0-9])\.(?:\s|$)|\(i+v?\)", charge["reason"], maxsplit=1)[0].strip(" ,")
            if not LEGAL.search(reason) or charge["amount"] in seen:
                continue
            seen.add(charge["amount"])
            share = round(millions(charge) / millions(income) * 100, 1)
            if not 0 < share < 100:
                continue
            number = f"{share:g}%"
            excerpt = (f"{name} {period} SEC earnings release: unfavorable pre-tax impact of {charge['amount']} "
                       f"{charge['scale']} USD {clip_words(reason, 160)}; net income attributable to {name} that quarter was "
                       f"{income['amount']} {income['scale']} USD; the charge equals {number} of that quarter's net income.")
            results.append(source_row("earnings-charge", "official-filing", item["url"], day.isoformat(), excerpt,
                                      number, min(share / 100, REVENUE_CAP), period=period))
            if len(seen) == 2:
                break
    return results


def without_small_revenue_dips(facts):
    """A revenue dip smaller than the company's own bad years is no size for a bad year: profit moves more than sales.

    The dip itself stays visible as company.monthlyRevenue and company.reportedTrend."""
    size = max((row["cap"] for row in facts if row["kind"] == "earnings-history"), default=0)
    return [row for row in facts if not (row["kind"] == "revenue-proxy" and row["source"] in OFFICIAL_CORROBORATION
                                         and row["cap"] < size)]


def prompt_facts(news, segments):
    facts = []
    if segments and public_url(segments.get("url")) in OFFICIAL_HOSTS and iso_day(segments.get("date")):
        for excerpt, share in segments.get("facts", {}).items():
            amount = MONEY.search(excerpt)
            if amount and type(share) in (float, int) and 0 < share <= 1:
                facts.append(source_row("segment", "official-filing", segments["url"], segments["date"],
                                        excerpt, amount[1], share, period=segments.get("periodEnd")))
    # Give product/customer evidence space even when many SEC segments exist.
    supplied = list(getattr(news, "quantitative", ()))
    # A product's own loss says more than a segment's share of profit, so it goes ahead of all but one segment.
    first = 1 if any(row["kind"] == "product-loss" for row in supplied) else 3
    combined = [*facts[:first], *supplied, *facts[first:]]
    seen, distinct = set(), []
    for row in combined:
        identity = (row["kind"], row["url"], row["date"], row["excerpt"])
        if identity not in seen:
            seen.add(identity)
            distinct.append(row)
    kept = distinct[:MAX_FACTS]
    # Product and segment receipts can fill every slot, but reported settlement gains are mandatory context.
    if not any(row.get("settlementGain") for row in kept):
        extra = next((row for row in distinct[MAX_FACTS:] if row.get("settlementGain")), None)
        if extra:
            kept[-1] = extra
    return [dict(row, id=f"Q{i}") for i, row in enumerate(kept, 1)]


def with_unit(row, number):
    """22.2 or "22.2" for a row that says 22.2%: the row's own literal. Any other value stays as given."""
    literal = row["number"]
    plain = str(number).strip() if type(number) in (int, float, str) else ""
    return literal if literal.endswith("%") and re.fullmatch(r"\d+(?:\.\d+)?", plain) \
        and float(plain) == float(literal[:-1]) else number


def cited_facts(references, facts, evidence, ratio, segment_excerpt):
    """A call-local Q id binds the model to its exact trusted prompt row."""
    if not isinstance(references, list) or len(references) > MAX_FACTS:
        return [], False
    rows_by_id = {row["id"]: row for row in facts}
    if len(rows_by_id) != len(facts):
        return [], False
    seen = set()
    selected = {}
    all_valid = True
    problems = []
    for ref in references:
        # An echoed field beside id and number (a period, the excerpt) is ignored; only the two are read.
        if not (isinstance(ref, dict) and {"id", "number"} <= ref.keys() and isinstance(ref["id"], str)):
            all_valid = False
            problems.append("shape")
            continue
        key = ref["id"]
        row = rows_by_id.get(key)
        problem = ("repeat" if key in seen else "unknown-id" if row is None
                   else "source" if not public_url(row["url"]) or not iso_day(row["date"])
                   else "number-not-in-excerpt" if not contextual_number(row["excerpt"], row["number"])
                   else "number-not-in-evidence" if not cited_number(row, with_unit(row, ref["number"]), evidence)
                   else "segment" if row["kind"] == "segment" and row["excerpt"] != segment_excerpt else None)
        seen.add(key)
        if problem:
            all_valid = False
            problems.append(problem)
            continue
        selected[key] = row
    if problems:
        print("quantitative_citation_problems=" + ",".join(dict.fromkeys(problems)), flush=True)
    rows = list(selected.values())
    valid = bool(rows) and all_valid and type(ratio) in (int, float) and 0 <= ratio <= 1 and math.isfinite(ratio)
    return rows, valid and ratio <= min(row["cap"] for row in rows)


EXPOSURE_KINDS = frozenset({"segment", "product", "geography", "customer"})


def corroborated(citations, segment=None):
    """Only a separately sourced, cited downside measurement corroborates.

    RSS titles, annual risk text, and non-adverse revenue mix do not.
    """
    filing = segment["url"].split("#", 1)[0] if segment else None
    return any(
        row["url"].split("#", 1)[0] != filing and row["kind"] == "revenue-proxy"
        and (row["url"] in OFFICIAL_CORROBORATION.get(row["source"], ()) or row["source"] == "article" and row["corroborates"])
        for row in citations
    )


def exposure_share(row):
    """The disclosed exposure share behind a row's cap (before any kind cap)."""
    number = row.get("number")
    if row["kind"] != "segment" and isinstance(number, str) and re.fullmatch(PERCENT, number):
        return float(number[:-1]) / 100
    return row["cap"]


def supported_cap(segment, citations):
    """Ceiling for a cited ratio: every cited cap, and half of every exposure without corroboration.

    The filing-only rule (FILING_ONLY_MAX_SHARE) covers segment, product,
    geography and customer shares alike: an annual or issuer-reported mix says
    how large an exposure is, not that any of it is being lost.
    """
    full = corroborated(citations, segment)
    caps = [row["cap"] if full or row["kind"] not in EXPOSURE_KINDS
            else min(row["cap"], exposure_share(row) * FILING_ONLY_MAX_SHARE) for row in citations]
    if segment is not None:
        caps.append(segment["maxRatio"] * (1 if full else FILING_ONLY_MAX_SHARE))
    return min(caps) if caps else 0.0


def supported_segment_cap(segment, citations):
    return segment["maxRatio"] * (1 if corroborated(citations, segment) else FILING_ONLY_MAX_SHARE)
