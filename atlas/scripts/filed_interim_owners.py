"""Issuer identities and parent-attribution rows in statutory foreign 6-Ks.

Use a name from the SEC submissions record for this CIK (never an arbitrary
name appearing on the same page). The only permitted normalization beyond
case and punctuation is a final legal entity suffix; do not remove industry,
country, group names, or words in the middle.
"""

import re
import unicodedata


def issuer_names(record, cik):
    """Use the current filed name; never infer historical aliases from the ticker."""
    if not isinstance(record, dict) or not str(cik).isdecimal():
        return ()
    own = record.get("cik")
    if not str(own).isdecimal() or int(own) != int(cik):
        return ()
    value = record.get("name")
    return (value.strip(),) if isinstance(value, str) and value.strip() else ()


def name_key(text):
    s = unicodedata.normalize("NFKC", text).casefold()
    s = re.sub(r"\bp\s*\.\s*l\s*\.\s*c\s*\.?\s*$", "plc", s)
    words = re.findall(r"[^\W_]+", s)
    if words and words[-1] in {
        "plc",
        "limited",
        "ltd",
        "inc",
        "incorporated",
        "corp",
        "corporation",
    }:
        words.pop()
    return tuple(words)


def owner_label(label, attribution, symbol, names):
    """Explicit attribution or separately scoped label under Attributable to:."""
    v = label.strip().removeprefix("–").removeprefix("—").removeprefix("-").strip()
    if attribution and re.fullmatch(
        r"equity holders of the (?:company|parent|parent company)|"
        r"equity shareholders of the parent|shareholders of the parent(?: company)?|"
        r"shareholders|shareholders['’] equity|owners of the (?:parent|company)",
        v,
        re.I,
    ):
        return True
    # An exact stock symbol selected by the SEC filer map was already an
    # accepted, narrower presentation than a free-text owner/company name.
    if symbol and re.fullmatch(
        r"attributable to " + re.escape(symbol) + r" shareholders", v, re.I
    ):
        return True
    # US-GAAP foreign filers can print a plain parent name immediately
    # after an explicit net income/loss caption rather than "owners of X".
    # These are not combined (net + comprehensive) nor noncontrolling rows.
    direct = re.fullmatch(
        r"net (?:income|loss|profit|earnings|\(loss\) income|income \(loss\)|"
        r"income/\(loss\)|loss/\(income\)) attributable to (.+)",
        v,
        re.I,
    )
    if direct:
        given = name_key(
            re.sub(r"[’']s (?:equity )?shareholders$", "", direct[1], flags=re.I)
        )
        if given and any(name_key(n) == given for n in names if isinstance(n, str)):
            return True
    named = re.fullmatch(
        r"(?:(?:(?:net result|net income|net profit|profit|loss|earnings) )?attributable to )?"
        r"(?:owners|equity holders|shareholders) of (.+?)(?:\s*\(net earnings\))?",
        v,
        re.I,
    )
    if named and (attribution or re.search(r"\battributable to\b", v, re.I)):
        given = name_key(named[1])
        return bool(
            given and any(name_key(n) == given for n in names if isinstance(n, str))
        )
    return False
