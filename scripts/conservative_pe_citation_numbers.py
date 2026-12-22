"""Exact, narrowly scoped comparison of model citations against trusted receipts."""
from decimal import Decimal, localcontext
import re

NUM = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
SOURCE_NUMBER = re.compile(rf"^({NUM})([%％])?$")
TOKENS = re.compile(rf"(?<![0-9.,%％/＋+\-−])({NUM})(?![0-9,/:＋+\-−]|\.[0-9])")
MARKER = re.compile(r"\[[Qq][0-9]+\]|［[Qq][0-9]+］")
CLAUSE = re.compile(r"[。；;！？!?\r\n]+|(?<![0-9])\.(?=\s|$)")
FULL_PERIOD = re.compile(r"(?<![0-9])((?:19|20)[0-9]{2})(?:[./-](0?[1-9]|1[0-2])(?:[./-](0?[1-9]|[12][0-9]|3[01]))?|年(?:\s*(0?[1-9]|1[0-2])月(?:\s*(0?[1-9]|[12][0-9]|3[01])日?)?)?|Q([1-4]))(?![0-9])", re.I)
QUARTER = re.compile(r"(?<![0-9])((?:19|20)[0-9]{2})\s*(?:年\s*)?(?:Q\s*([1-4])|(?:第\s*)?([一二三四1-4])\s*季)(?![0-9])|(?<![A-Za-z0-9])Q([1-4])\s+((?:19|20)[0-9]{2})(?![0-9])", re.I)
QUARTER_ZH = str.maketrans("一二三四", "1234")
YEAR = re.compile(r"(?<![A-Za-z0-9])FY\s*((?:19|20)[0-9]{2})(?![0-9])", re.I)
MONEY = ("TWD", "USD", "EUR", "JPY", "GBP", "CAD", "CHF", "CNY", "HKD")
TWD_SCALES = {"元": 0, "千元": 3, "萬元": 4, "百萬元": 6, "億元": 8, "十億元": 9,
              "新臺幣元": 0, "新台幣元": 0, "新臺幣千元": 3, "新台幣千元": 3}
USD_SCALES = {"美元": 0, "千美元": 3, "萬美元": 4, "百萬美元": 6, "億美元": 8}
CODES = "|".join(MONEY)
SUFFIX = re.compile(
    rf"^\s*([%％]|百分點|個百分點|比例|比率|ratio\b|倍|(?:thousand|million|billion)\s+(?:{CODES})\b|"
    rf"(?:{CODES})\b|{('|'.join(sorted((*TWD_SCALES, *USD_SCALES), key=len, reverse=True)))}|億|萬|千|百萬)",
    re.I,
)
PREFIX = re.compile(rf"(?:(NT\$|US\$|新臺幣|新台幣|(?:{CODES})\b)|(ratio|比率|比例))\s*[:：]?\s*$", re.I)
WORD_SCALES = {"thousand": 3, "million": 6, "billion": 9}
# A bare Chinese scale (2,630億) is an amount only after an explicit currency
# prefix such as NT$, 新台幣 or USD; alone it could count shares or units.
BARE_SCALES = {"千": 3, "萬": 4, "百萬": 6, "億": 8}
# Full-width digits, Latin letters and ％ ［ ］ ＋ － ． ＄ fold to ASCII so
# ２,６３０億元 [Ｑ１] reads like 2,630億元 [Q1]. Clause punctuation (，；：！？)
# is left alone. Keep in sync with atlas/src/fundamentals/quantCitationNumber.ts.
FULL_WIDTH = {code: code - 0xFEE0 for code in (*range(0xFF10, 0xFF1A), *range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B),
                                                0xFF05, 0xFF3B, 0xFF3D, 0xFF0B, 0xFF0D, 0xFF0E, 0xFF04)}


def fold(text):
    return text.translate(FULL_WIDTH) if isinstance(text, str) else text


def decimal(text):
    digits = text.replace(",", "")
    return Decimal(digits) if len(digits.replace(".", "")) <= 24 else None


def measure_at(match, text, *, allow_twd):
    number = decimal(match[1])
    preceding = text[:match.start(1)]
    following = text[match.end(1):]
    if number is None or re.search(r"[-−]\s*$", preceding):
        return None
    prefix, suffix = PREFIX.search(preceding), SUFFIX.match(following)
    source_currency = prefix[1] if prefix and prefix[1] else None
    source_currency = {"NT$": "TWD", "US$": "USD", "新臺幣": "TWD", "新台幣": "TWD"}.get(
        source_currency.upper(), source_currency.upper()) if source_currency else None
    unit = suffix[1] if suffix else ""
    if unit in ("%","％"):
        return ("ratio", "", number / 100) if not source_currency else None
    if unit in BARE_SCALES:
        # 2,630億股 or 2,630億營收: another word follows, so the scale is not
        # provably a currency amount even after NT$.
        if not source_currency or re.match(r"[A-Za-z\u3400-\u9fff]", following[suffix.end():]):
            return None
        with localcontext() as ctx:
            ctx.prec = 40
            return ("money", source_currency, number.scaleb(BARE_SCALES[unit]))
    if unit in ("百分點", "個百分點", "倍"):
        return None
    if unit.lower() in ("ratio", "比例", "比率") or prefix and prefix[2]:
        return ("ratio", "", number) if not source_currency and (not unit or unit.lower() in ("比例", "比率", "ratio")) else None
    if unit in TWD_SCALES:
        if not allow_twd and not unit.startswith(("新臺幣", "新台幣")) and source_currency != "TWD":
            return None
        currency, scale = "TWD", TWD_SCALES[unit]
    elif unit in USD_SCALES:
        currency, scale = "USD", USD_SCALES[unit]
    elif unit.upper() in MONEY:
        currency, scale = unit.upper(), 0
    elif unit:
        word, currency = unit.lower().split()
        currency, scale = currency.upper(), WORD_SCALES[word]
    elif source_currency:
        currency, scale = source_currency, 0
    else:
        # A unit directly adjacent to digits is not optional, even if unsupported.
        return ("scalar", "", number) if not re.match(r"[A-Za-z$]", following) else None
    if source_currency and source_currency != currency:
        return None
    with localcontext() as ctx:
        ctx.prec = 40
        return ("money", currency, number.scaleb(scale))


def expected_measure(row):
    number = fold(row.get("number", ""))
    if not isinstance(number, str) or not (literal := SOURCE_NUMBER.fullmatch(number)) or decimal(literal[1]) is None:
        return None
    if literal[2]:
        return ("ratio", "", decimal(literal[1]) / 100)
    excerpt = fold(row.get("excerpt", ""))
    if not isinstance(excerpt, str):
        return None
    matches = [measure_at(m, excerpt, allow_twd=row.get("source") == "official-quarterly")
               for m in TOKENS.finditer(excerpt) if m[1] == literal[1]]
    distinct = set(matches)
    return distinct.pop() if len(distinct) == 1 else None


def normalized_reference(row, ref, target):
    if not isinstance(ref, str) or not 0 < len(ref) <= 80:
        return False
    ref = fold(ref)
    plain = SOURCE_NUMBER.fullmatch(ref.strip())
    original = SOURCE_NUMBER.fullmatch(fold(row["number"]))
    # In the structured number slot a plain amount can copy the receipt's
    # original displayed scale. Every converted scale must provide its unit.
    if plain and not plain[2] and target[0] != "ratio":
        return decimal(plain[1]) == decimal(original[1])
    matches = list(TOKENS.finditer(ref))
    if len(matches) != 1:
        return False
    match, = matches
    prefix, suffix = ref[:match.start()].strip(), ref[match.end():].strip()
    if ((prefix and not PREFIX.fullmatch(prefix))
            or (suffix and not SUFFIX.fullmatch(suffix))):
        return False
    return measure_at(match, ref, allow_twd=target[1] == "TWD") == target


def correct_period(row, clause):
    allowed = [r for r in (row.get("period"), row.get("date")) if isinstance(r, str)]
    for match in QUARTER.finditer(clause):
        year, q, zh, preceding, later_year = match.groups()
        if f"{year or later_year}Q{q or (zh.translate(QUARTER_ZH) if zh else preceding)}" not in allowed:
            return False
    for match in FULL_PERIOD.finditer(QUARTER.sub("", clause)):
        year, month, day, zh_month, zh_day, quarter = match.groups()
        month, day = month or zh_month, day or zh_day
        if quarter:
            key = f"{year}Q{quarter}"
        elif month:
            key = f"{year}-{int(month):02d}" + (f"-{int(day):02d}" if day else "")
        else:
            key = year
        if not any(p == key or len(key) in (4, 7) and p.startswith(key + "-")
                   or len(key) == 4 and p.startswith(key + "Q") for p in allowed):
            return False
    return all(any(p.startswith(m[1]) for p in allowed) for m in YEAR.finditer(clause))


def cited_number(row, ref, text):
    target = expected_measure(row)
    if target is None or not normalized_reference(row, ref, target):
        return False
    for clause in CLAUSE.split(fold(text)):
        # The same id may repeat in one clause ("53% [Q2] … half of 53% [Q2]"); another id may not.
        if set(MARKER.findall(clause)) != {f"[{row['id']}]"} or not correct_period(row, clause):
            continue
        measurement = YEAR.sub("", FULL_PERIOD.sub("", QUARTER.sub("", MARKER.sub("", clause))))
        if any(measure_at(m, measurement, allow_twd=target[1] == "TWD") == target
               for m in TOKENS.finditer(measurement)):
            return True
    return False
