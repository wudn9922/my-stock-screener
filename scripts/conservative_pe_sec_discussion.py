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
BANK_SICS = {"6021", "6022", "6035", "6036"}
BANK_LIMIT = 700
BANK_SENTENCES = 4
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

# A cause often follows a standalone amount in the same paragraph: keep the
# antecedent, not a detached "The increase was primarily driven by ...".
ANAPHORIC = re.compile(r"^(?:the|this|that|these|those|such) (?:net )?(?:increases?|decreases?|declines?|reductions?|drops?|"
                       r"rises?|falls?|changes?|growth|improvements?|deteriorations?)\b", re.I)
NAMED_CHANGE = re.compile(r"^\s+in\s+(?!(?:the |this |that |our |a )?(?:(?:current |prior |previous |recent |same |"
                          r"first |second |third |fourth |fiscal )?(?:period|quarter|year|month)|comparison)\b)[A-Za-z]", re.I)
HEADING_ITEM = re.compile(r"^(?:[\w’'/-]+ ){0,7}(?:income|earnings|profit|margin|expense[s]?|revenue[s]?|sales|assets|"
                          r"liabilities|loans|deposits|allowance|losses|capital|credit quality|liquidity)(?:\b[^.?!;]{0,30})$", re.I)
SENTENCES = re.compile(r"(?<!\bU\.S\.)(?<!\bU\.K\.)(?<!\bInc\.)(?<!\bCo\.)(?<!\bMr\.)(?<!\bMs\.)(?<=[.;!?])\s+(?=[A-Z•(])")

# Actual issuer-specific lending and funding figures, not simply risk wording or
# the dates in a generic definition of a past-due loan.
BANK_FIGURE = re.compile(r"\$\s*\d[\d,.]*|\b\d[\d,.]*\s*(?:%|percent\b|thousand\b|million\b|billion\b|bps\b|basis points?\b)", re.I)
BANK_GROUPS = {
    "property": re.compile(r"\b(?:commercial real estate|CRE|commercial mortgages?|construction(?: and land development)?(?: loans?)?)\b", re.I),
    "past-due": re.compile(r"\b(?:non[- ]?accrual|non[- ]?accruing|non[- ]?performing (?:loans?|assets?|leases?)|past[- ]due|delinquen\w*)\b", re.I),
    "classified": re.compile(r"\b(?:classified|criticized|special[- ]mention)(?: [\w&/-]+){0,4} (?:loans?|leases?|credits?|assets?|balances?)\b|"
                             r"\b(?:loans?|leases?|credits?|assets?) (?:were |are )?(?:classified|criticized|rated special[- ]mention)\b", re.I),
    "charge-offs": re.compile(r"\bcharg(?:e[- ]?offs?|ed[- ]off|ing[- ]off)\b", re.I),
    "uninsured": re.compile(r"\b(?:uninsured|not insured|not covered)\b[^.;]{0,70}\bdeposits?\b|"
                             r"\bdeposits?\b[^.;]{0,70}\b(?:uninsured|not insured|not covered)\b", re.I),
}
BANK_COMPARE = re.compile(r"\b(?:compared (?:to|with)|increased|decreased|declined|rose|fell|from|respectively)\b", re.I)
CONCENTRATION = re.compile(r"\b(?:accounted for|represent(?:ed|s)|comprised|concentration|percentage|percent|of total)\b", re.I)
INSURANCE_LIMIT = re.compile(r"^\$\s*250,?000\.?$|^250\s*thousand$", re.I)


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


def needs_subject(sentence):
    start = ANAPHORIC.match(sentence)
    return bool(start and not NAMED_CHANGE.match(sentence[start.end():]))


def small_heading(line):
    """SEC headings may be styled spans rather than HTML heading elements."""
    words = line.rstrip(":").split()
    return (0 < len(line) <= 100 and 1 <= len(words) <= 10
            and not re.search(r"[\d.!?;$%]", line)
            and not re.fullmatch(r"(?:table of )?contents|forward[- ]looking statements?", line.rstrip(":"), re.I)
            and (HEADING_ITEM.fullmatch(line.rstrip(":")) or all(
                w[0].isupper() or w.lower() in {"of", "and", "the", "in", "to", "for", "on", "or"}
                for w in words)))


def reasons(lines):
    """Preserve the affected item; only borrow a sentence from the same paragraph."""
    chosen, heading = [], ""
    for line in lines:
        if small_heading(line):
            heading = line
            continue
        previous = ""
        for sentence in SENTENCES.split(line):
            sentence = " ".join(sentence.split())
            if (50 <= len(sentence) <= 500 and WEAK.search(sentence)
                    and CAUSE.search(sentence) and weight(sentence) > 0):
                item = sentence
                if needs_subject(sentence):
                    if previous and not needs_subject(previous):
                        item = previous + " " + sentence
                    elif heading:
                        item = heading.rstrip(":") + ": " + sentence
                    else:
                        item = ""
                if item and len(item) <= 500:
                    chosen.append(item)
            previous = sentence
    return list(dict.fromkeys(chosen))


def is_bank(sic):
    return isinstance(sic, str) and sic in BANK_SICS


def bank_groups(sentence):
    groups = {key for key, pattern in BANK_GROUPS.items() if pattern.search(sentence)}
    if "property" in groups and not re.search(r"\b(?:loans?|lending|portfolio|credits?|exposures?)\b", sentence, re.I):
        groups.remove("property")
    if ("uninsured" in groups and re.search(r"\b(?:FDIC|insurance limit|insured up to|per depositor)\b", sentence, re.I)
            and all(INSURANCE_LIMIT.fullmatch(figure.strip()) for figure in BANK_FIGURE.findall(sentence))):
        # A regulatory deposit insurance limit says nothing about this bank's funding mix.
        groups.remove("uninsured")
    return groups


def bank_sentences(lines):
    """Four self-contained numeric lending/funding sentences, prioritising distinct risk categories."""
    candidates = []
    seen = set()
    for line in lines:
        for sentence in SENTENCES.split(line):
            sentence = " ".join(sentence.split())
            if (sentence in seen or not 35 <= len(sentence) <= 500 or needs_subject(sentence)
                    or re.match(r"^(?:In the prior year|Last year)\b", sentence, re.I)
                    or not BANK_FIGURE.search(sentence) or not sentence.endswith((".", ";"))
                    or sum(ch.isalpha() for ch in sentence) < len(sentence) * .45):
                continue
            groups = bank_groups(sentence)
            if not groups:
                continue
            seen.add(sentence)
            # Prefer a measurable comparison (rather than a general policy with a number).
            weight = (2 * bool(BANK_COMPARE.search(sentence)) + bool(re.search(r"\d\s*%", sentence))
                      + bool(len(BANK_FIGURE.findall(sentence)) > 1)
                      + 2 * bool("property" in groups and CONCENTRATION.search(sentence)))
            candidates.append((sentence, groups, weight))
    chosen, covered, size = [], set(), 0
    for _ in range(BANK_SENTENCES):
        fits = [i for i, (sentence, _, _) in enumerate(candidates) if i not in chosen
                and size + len(sentence) + bool(chosen) <= BANK_LIMIT]
        if not fits:
            break
        i = max(fits, key=lambda i: (len(candidates[i][1] - covered), candidates[i][2], -i))
        sentence, groups, _ = candidates[i]
        size += len(sentence) + bool(chosen)
        chosen.append(i)
        covered.update(groups)
    return "\n".join(candidates[i][0] for i in sorted(chosen))


def valid_bank_text(text):
    return (isinstance(text, str) and len(text) <= BANK_LIMIT and len(text.splitlines()) <= BANK_SENTENCES
            and all(35 <= len(line) <= 500 and BANK_FIGURE.search(line) and bank_groups(line)
                    for line in text.splitlines()))


def discussion_parts(document, sic=None):
    """Read MD&A once, keeping general reasons and (for banks only) separate numeric evidence."""
    from scripts.conservative_pe_sec_legal import _lines
    try:
        lines = section(_lines(html.fromstring(document)))
    except (etree.ParserError, ValueError, RecursionError):
        return "", ""
    bank = bank_sentences(lines) if is_bank(sic) else ""
    return heaviest(reasons(lines), BODY_LIMIT), bank


def discussion_text(document):
    """Sentences of Management's Discussion on what got worse and why; empty when the section cannot be read."""
    return discussion_parts(document)[0]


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


def discussion_excerpt(body, limit=EXCERPT_LIMIT, *, bank=""):
    """Reserve room in the existing excerpt budget for complete, non-duplicated bank evidence."""
    bank = bank if valid_bank_text(bank) else ""
    reserved, used = [], 0
    for line in bank.splitlines():
        cost = len(line) + bool(reserved)
        if used + cost <= limit:
            reserved.append(line)
            used += cost
    remaining = max(0, limit - used - bool(reserved))
    ordinary = heaviest([line for line in body.splitlines() if line
                         and not any(item in line for item in reserved)], remaining)
    return "\n".join(filter(None, (ordinary, *reserved)))
