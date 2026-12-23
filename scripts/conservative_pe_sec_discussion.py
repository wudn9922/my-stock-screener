"""Why the quarter changed, in the company's own words: Management's Discussion of its latest 10-Q or 10-K.

An earnings release leads with the good news and its tables are lost; the discussion must say what moved
revenue, costs, claims and earnings. `discussion_text` keeps that section's sentences about something that got
worse and why, and `discussion_excerpt` the heaviest of them for the analysis. No network here:
conservative_pe_sec_releases reads the filing once for this and the lawsuits note.
"""

from __future__ import annotations

import re

from lxml import etree, html

BODY_LIMIT = 8_000
EXCERPT_LIMIT = 1_500
# What fell or cost more.
WEAK = re.compile(r"\b(?:decreas\w*|declin\w*|fell|lower|dropp\w*|down|offset by|net loss|unfavorable|softness|weak\w*|headwinds?|"
                  r"(?:higher|increas\w*|elevated)(?: \w+){0,3} (?:costs?|expenses?|claims?|losses|catastrophes?|tariffs?|provisions?))\b", re.I)
WEAK_FIGURE = re.compile(r"\d(?:\.\d+)?\s?(?:%|points|bps|basis points|million|billion)", re.I)
CAUSE = re.compile(r"\b(?:due to|driven by|attributable to|result(?:ed|ing)? (?:of|from)|because of|reflect(?:s|ed|ing)|caused by|"
                   r"related to|impacted by|offset by)\b", re.I)
EARNINGS = re.compile(r"\b(?:net income|net earnings|operating (?:income|profit|margin|earnings)|gross (?:profit|margin)|adjusted EBITDA|"
                      r"segment (?:income|profit|earnings)|revenues?|net sales|premiums?|net interest income|loss(?:es)? ratio|"
                      r"combined ratio|catastrophe|claims?|impairments?|customers?|subscribers?|volumes?|deposits|credit losses)\b", re.I)
# Cash flow, tax and accounting wording says little about what threatens next year's earnings.
ASIDE = re.compile(r"\b(?:(?:operating|investing|financing) activities|working capital|effective (?:income )?tax rate|income taxes?|"
                   r"accounts (?:payable|receivable)|repurchases?|dividends?|fair value|noncontrolling|weighted[- ]average shares|critical accounting|"
                   r"forward-looking|could|may|might)\b", re.I)
# "Net income increased 31%, driven by lower expenses" matches the words above but tells good news.
GOOD = re.compile(r"\b(?:net income|net earnings|income|earnings|EBITDA|revenues?|sales|margins?|premiums?)\b(?:(?!offset|decreas|declin)[^.;]){0,80}?"
                  r"\b(?:increased|improved|grew|remained consistent)\b|"
                  r"\b(?:costs?|expenses?|amortization|claims|losses|catastrophes)\b(?:(?!offset)[^.;,]){0,60}?\b(?:decreas|declin)|"
                  r"\blower (?:[\w-]+ ){0,3}(?:costs?|expenses?|amortization|claims|catastrophes?|loss(?:es)?)\b", re.I)
# Earnings held up by few claims, reserve releases or low credit losses can fall back in an ordinary year.
LUCK = re.compile(r"\b(?:lower|favorable|decreas\w*|releases?)\b[^.;]{0,60}\b(?:catastrophes?|claims?|losses|loss experience|reserves?|"
                  r"prior[- ](?:period|year)[^.;]{0,20} development|provision)\b", re.I)
LONGER = re.compile(r"\b(?:six|nine|twelve) months\b|\byear[- ]to[- ]date\b", re.I)
REVENUE_FELL = re.compile(r"^(?:(?!segment)[^.;]){0,90}\b(?:revenues?|net sales|sales)\b(?:(?!segment)[^.;]){0,60}\b(?:decreas\w*|declin\w*|fell|lower)\b|"
                          r"^(?:(?!segment)[^.;]){0,60}\b(?:decrease|decline) in (?:(?!segment)[\w ]){0,40}\b(?:revenues?|net sales|sales)\b", re.I)
SOLD_BUSINESS = re.compile(r"\b(?:separation|spin[- ]?off|spun[- ]off|divest(?:ed|itures?|ing)|dispositions?|deconsolidation|"
                           r"sale of (?:our |the |its |a )?(?:[\w&'’-]+ ){0,6}?(?:business(?:es)?|operations|segment|division|subsidiar\w+))\b", re.I)
START = re.compile(r"^(?:part\s+i+\W*)?(?:item\s*[27]\s*[.:—–-]*\s*)?management[’'`]?s? discussion and analysis\b", re.I)
END = re.compile(r"^(?:item\s*(?:3|7a)\s*[.:—–-]*\s*)?quantitative and qualitative disclosures? about market risk|"
                 r"^item\s*4\s*[.:—–-]*\s*controls and procedures", re.I)


def section(lines):
    """The longest run from a Management's Discussion heading to the next item: the contents page has the same headings."""
    best, starts = [], [i for i, line in enumerate(lines) if len(line) <= 200 and START.match(line)]
    ends = [i for i, line in enumerate(lines) if len(line) <= 200 and END.match(line)]
    for start in starts:
        stop = next((end for end in ends if end > start), len(lines))
        if stop - start > len(best):
            best = lines[start + 1:stop]
    return best


def weight(sentence):
    return (2 * bool(WEAK_FIGURE.search(sentence)) + 2 * bool(EARNINGS.search(sentence)) + bool(re.search(r"net (?:income|earnings)|operating (?:income|profit|margin)", sentence, re.I))
            - 3 * bool(ASIDE.search(sentence)) - 3 * bool(GOOD.search(sentence) and not LUCK.search(sentence)) - bool(LONGER.search(sentence)))


def heaviest(sentences, limit):
    """The heaviest sentences that fit, in the filing's own order."""
    chosen, size = [], 0
    for i in sorted(range(len(sentences)), key=lambda i: (-weight(sentences[i]), i)):
        if size + len(sentences[i]) + 1 <= limit:
            chosen.append(i)
            size += len(sentences[i]) + 1
    return "\n".join(sentences[i] for i in sorted(chosen))


def discussion_text(document):
    """Sentences of Management's Discussion on what got worse and why; empty when the section cannot be read."""
    from scripts.conservative_pe_sec_legal import _lines
    try:
        lines = _lines(html.fromstring(document))
    except (etree.ParserError, ValueError, RecursionError):
        return ""
    sentences = [" ".join(sentence.split()) for line in section(lines) if len(line) >= 50
                 for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z•(])", line)]
    sentences = [sentence for sentence in dict.fromkeys(sentences) if 50 <= len(sentence) <= 500
                 and WEAK.search(sentence) and CAUSE.search(sentence) and weight(sentence) > 0]
    return heaviest(sentences, BODY_LIMIT)


def sold_business_line(text):
    """The company's own sentence that total revenue fell because a business was sold or spun off, or None.

    Comcast's revenue fell 6.1% after separating Versant and selling Sky Germany; customers had not left."""
    for sentence in re.split(r"\n|(?<=[.;])\s+(?=[A-Z•(])", text or ""):
        reasons = re.split(r"offset by", sentence, maxsplit=1, flags=re.I)[0]
        reasons = re.sub(r"acquisitions and (?:divestitures|dispositions)", "", reasons, flags=re.I)
        fell = REVENUE_FELL.search(reasons)
        if fell and CAUSE.search(reasons, fell.end()) and SOLD_BUSINESS.search(reasons, fell.end()):
            return " ".join(sentence.split())[:400]
    return None


def discussion_excerpt(body, limit=EXCERPT_LIMIT):
    return heaviest([line for line in body.split("\n") if line], limit)
