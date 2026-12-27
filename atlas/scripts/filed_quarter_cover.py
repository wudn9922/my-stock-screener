"""Proof-only cover facts missing from older original XBRL taxonomies.

The caller must fetch the primary document of the SAME authenticated SEC accession.
Only an explicit registrant shell checkbox or named exchange in the cover's §12(b)
registered-securities table is evidence. Text elsewhere in the filing is not proof.
"""

import re
from html.parser import HTMLParser

from filed_quarter_sources import LIMIT

EMPTY, CHECKED = "☐", "☒"
# Wingdings font and its private-use Unicode mappings for ballot-box glyphs.
# Do not interpret ordinary letters/checkbox lookalikes as font-specific marks.
_WINGDINGS = {
    "o": EMPTY, "¨": EMPTY, "□": EMPTY, "\uf06f": EMPTY, "\uf0a8": EMPTY,
    "x": CHECKED, "ü": CHECKED, "ý": CHECKED, "þ": CHECKED,
    "\uf078": CHECKED, "\uf0fb": CHECKED, "\uf0fc": CHECKED, "\uf0fd": CHECKED, "\uf0fe": CHECKED,
}
_SKIP = {"script", "style", "head", "ix:hidden", "noscript"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _CoverDone(Exception):
    """The complete bounded cover text has been read."""


class _Cover(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.bits = []
        self.count = 0

    def handle_starttag(self, tag, attrs):
        if self.count >= 30_000:
            raise _CoverDone
        attr = dict(attrs)
        # A visible ballot mark may be encoded in an old Wingdings span/font.
        face = attr.get("face", "") or ""
        style = attr.get("style", "") or ""
        font = self.stack[-1][1] if self.stack else False
        hidden = self.stack[-1][2] if self.stack else False
        declared = re.search(r"font-family\s*:\s*([^;]+)", style, re.I)
        if face or declared:
            font = re.search(r"\bwingdings\b(?!\s*2|\s*3)", face or declared.group(1), re.I) is not None
        hidden = hidden or tag in _SKIP or bool(re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", style, re.I))
        if tag not in _VOID:
            self.stack.append((tag, font, hidden))
        elif tag == "br" and not hidden:
            self.bits.append(" ")

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.count >= 30_000:
            raise _CoverDone
        if self.stack and self.stack[-1][2]:
            return
        data = " ".join(data.split())
        if not data:
            return
        if self.stack and self.stack[-1][1] and len(data) == 1:
            data = _WINGDINGS.get(data, "?")
        # Preserve a boundary between adjacent inline HTML elements: the cover may
        # place labels and ballot marks in separate <font> nodes or table cells.
        self.bits.append(data)
        self.count += len(data)


_SHELL = re.compile(
    r"\bindicate\s+by\s+(?:a\s+)?check\s*mark\s+whether\s+(?:the\s+)?registrant\s+is\s+a\s+shell\s+company\b",
    re.I,
)
# Accept explicit check/uncheck marks; not an absent mark or an arbitrary letter.
_MARK = r"(?:\[\s*(?:[xX✓✔☒☑])?\s*\]|\(\s*(?:[xX✓✔☒☑])?\s*\)|_[ _xX]+_|[☐□◻☒☑✓✔]|\b[xX]\b|_{2,})"
_AFTER = re.compile(rf"\byes\s*(?P<yes>{_MARK})\s*[,;.]?\s*\bno\s*(?P<no>{_MARK})", re.I)
_BEFORE = re.compile(rf"(?P<yes>{_MARK})\s*\byes\s*[,;.]?\s*(?P<no>{_MARK})\s*\bno\b", re.I)


def _mark_status(value):
    value = value.replace(" ", "")
    if any(c in value for c in "xX✓✔☒☑"):
        return True
    if value in ("[]", "()", "☐", "□", "◻") or set(value) == {"_"}:
        return False
    return None


def _shell_status(text):
    found = set()
    for match in _SHELL.finditer(text):
        nearby = text[match.end() : match.end() + 300]
        # A historical shell cover must identify Rule 12b-2. Do not accept a
        # coincidental yes/no sentence in a later section of the filing.
        rule = re.search(r"\brule\s+12b\s*[-–]\s*2\b", nearby, re.I)
        if not rule:
            continue
        nearby = nearby[rule.end() :]
        for pattern in (_AFTER, _BEFORE):
            pair = pattern.search(nearby)
            if not pair or pair.start() > 100:
                continue
            yes, no = (_mark_status(pair.group(k)) for k in ("yes", "no"))
            if yes is not None and no is not None and yes != no:
                found.add("true" if yes else "false")
    return next(iter(found)) if len(found) == 1 else None


_SECTION_12B = re.compile(r"\bsecurities\s+registered\s+pursuant\s+to\s+section\s+12\s*\(\s*b\s*\)", re.I)
_SECTION_END = re.compile(
    r"\bsecurities\s+registered\s+pursuant\s+to\s+section\s+12\s*\(\s*g\s*\)|\bindicate\s+by\s+(?:a\s+)?check",
    re.I,
)
_COMMON_STOCK = re.compile(r"\b(?:common|ordinary)\s+(?:stock|shares?)\b", re.I)
_EXCHANGES = (
    ("NASDAQ", re.compile(r"\bNASDAQ\b", re.I)),
    ("NYSE", re.compile(r"\b(?:NEW\s+YORK\s+STOCK\s+EXCHANGE|NYSE)\b", re.I)),
    ("AMEX", re.compile(r"\b(?:AMERICAN\s+STOCK\s+EXCHANGE|AMEX)\b", re.I)),
    ("CBOE", re.compile(r"\bCBOE\b", re.I)),
)


def _cover_exchange(text):
    match = _SECTION_12B.search(text)
    if not match:
        return None
    section = text[match.end() : match.end() + 1_000]
    # Require the real table's end boundary. A later narrative that mentions both
    # common stock and Nasdaq must not count as listing proof.
    end = _SECTION_END.search(section)
    if not end:
        return None
    section = section[: end.start()]
    # Do not attribute an exchange for registered notes or preferred shares to
    # a company's common stock. When multiple security classes are ambiguous,
    # another original source must establish public security identity.
    if not _COMMON_STOCK.search(section) or re.search(r"\b(?:preferred|notes|debentures|warrants|rights)\b", section, re.I):
        return None
    names = {name for name, pattern in _EXCHANGES if pattern.search(section)}
    return next(iter(names)) if len(names) == 1 else None


def cover_facts(blob):
    """Parse explicit cover facts from a trusted same-accession primary .htm(l)/.txt document."""
    if not blob or len(blob) > LIMIT:
        return {}
    parser = _Cover()
    try:
        # SEC covers precede the body. Bound parsing even if a primary document
        # contains enormous style tables, images or malformed nested HTML.
        parser.feed(blob[:1_000_000].decode("utf-8", errors="replace"))
        parser.close()
    except _CoverDone:
        pass
    except (ValueError, UnicodeError):
        return {}
    text = " ".join(parser.bits)[:20_000]
    # A real SEC registration cover precedes the report's table of contents. If a
    # purported primary file lacks this cover signature, don't read random body text.
    if not re.search(r"\b(?:SECURITIES\s+AND\s+EXCHANGE\s+COMMISSION|U\.\s*S\.\s+SECURITIES)\b", text[:5_000], re.I):
        return {}
    if not re.search(r"\bFORM\s+10\s*[-–]\s*[KQ]\b", text[:5_000], re.I):
        return {}
    out = {}
    if shell := _shell_status(text):
        out["EntityShellCompany"] = shell
    if exchange := _cover_exchange(text):
        out["SecurityExchangeName"] = exchange
    return out
