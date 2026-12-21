"""Lawsuits and contingencies from a US company's own latest 10-Q or 10-K.

Headlines rarely say how large a lawsuit is or what the company has reserved for it; the company's
own "Commitments and Contingencies" (or "Legal Proceedings") note does. `legal_filing` picks the
newest 10-Q/10-K from an EDGAR submissions document, `legal_text` keeps the litigation paragraphs of
that note (the inline-XBRL text block first, the "Legal Proceedings" item as a fallback), and
`legal_excerpt` gives the analysis the paragraphs with verdicts and appeals first, then amounts and
settlements, and insurance boilerplate last.
No network here: conservative_pe_sec_releases does the bounded EDGAR reads and keeps the result.
"""

from __future__ import annotations

import datetime as dt
import re

from lxml import etree, html

KEEP_DAYS = 200
BODY_LIMIT = 40_000  # the whole note: the case list (verdicts, appeals) comes after the insurance paragraphs
EXCERPT_LIMIT = 1_800
PARAGRAPH_LIMIT = 600
FORMS = ("10-Q", "10-K")
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
DOCUMENT = re.compile(r"[A-Za-z0-9_.-]+\.html?")
# The note's inline-XBRL text blocks, most specific first.
CONCEPTS = ("us-gaap:legalmattersandcontingenciestextblock", "us-gaap:losscontingencydisclosures",
            "us-gaap:commitmentsandcontingenciesdisclosuretextblock",
            "us-gaap:commitmentscontingenciesandguaranteestextblock")
LEGAL = re.compile(
    r"\b(?:lawsuits?|litigation|litigat\w+|class action|qui tam|complaints?|plaintiffs?|defendants?|"
    r"jury|verdicts?|judgments?|court|appeal\w*|settle\w*|arbitration|subpoenas?|civil investigative demand|"
    r"investigations?|Department of Justice|DOJ|Attorney General|Federal Trade Commission|FTC|"
    r"Securities and Exchange Commission|antitrust|penalt\w+|fines?|alleg\w+)\b", re.I)
WEIGHT = re.compile(r"\$\s?[\d.,]+|\b\d[\d.,]* (?:million|billion)\b|\bsettle\w*|\bverdicts?\b|\bjudgments?\b|"
                    r"\baccru\w+|\breserves?\b|\bunfavorable\b|\bpunitive\b", re.I)
# Rulings against the company outweigh everything; insurance structure and generic risk wording are boilerplate.
RULING = re.compile(r"\b(?:verdicts?|jury|punitive|judgments? (?:was|were) entered|awarded|appeal\w*|"
                    r"found (?:the company|us|[A-Z][\w.]* )?liable)\b", re.I)
BOILERPLATE = re.compile(r"\b(?:self-insured|per occurrence|commercial insurance|insurance (?:coverage|policies)|"
                         r"ordinary course of business|highly regulated|actuarial)\b", re.I)


def weight(paragraph):
    return (len(WEIGHT.findall(paragraph)) + 3 * len(RULING.findall(paragraph))
            - 3 * len(BOILERPLATE.findall(paragraph)))
HEADING = re.compile(r"^(?:part\s+ii\W*)?(?:item\s*(?:1|3)\.?\s*[-–—:.]?\s*)?legal proceedings\.?$", re.I)
NEXT_ITEM = re.compile(r"^(?:part\s+[iv]+\b|item\s*\d+[a-c]?\b)", re.I)
BLOCKS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"}


def iso_day(value):
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def legal_filing(submissions, cik, today):
    """The newest 10-Q or 10-K (originals only) filed within KEEP_DAYS, with its primary document URL."""
    if not isinstance(submissions, dict) or str(submissions.get("cik", "")).lstrip("0") != str(int(cik)):
        return None
    recent = (submissions.get("filings") or {}).get("recent") or {}
    columns = [recent.get(key) for key in ("form", "accessionNumber", "filingDate", "primaryDocument")]
    if not all(isinstance(column, list) for column in columns):
        return None
    best = None
    for form, accession, day, document in zip(*columns, strict=False):
        filed = iso_day(day)
        if (form in FORMS and isinstance(accession, str) and ACCESSION.fullmatch(accession)
                and isinstance(document, str) and DOCUMENT.fullmatch(document)
                and filed and 0 <= (today - filed).days <= KEEP_DAYS and (best is None or filed > best[0])):
            best = (filed, form, accession, document)
    if best is None:
        return None
    filed, form, accession, document = best
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"
    return dict(form=form, accession=accession, date=filed.isoformat(), url=url)


def _lines(element):
    parts = []

    def visit(node):
        if not isinstance(node.tag, str):
            if node.tail:
                parts.append(node.tail)
            return
        tag = node.tag.lower()
        if tag in {"script", "style", "ix:header", "ix:hidden"}:
            if node.tail:
                parts.append(node.tail)
            return
        if tag in BLOCKS:
            parts.append("\n")
        if node.text:
            parts.append(node.text)
        for child in node:
            visit(child)
        if tag in BLOCKS:
            parts.append("\n")
        if node.tail:
            parts.append(node.tail)

    tail, element.tail = element.tail, None
    visit(element)
    element.tail = tail
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in "".join(parts).split("\n"))
    return [line for line in lines if line]


def _text_blocks(tree):
    """Each tagged contingencies note, with its ix:continuation parts in order."""
    continuations = {node.get("id"): node for node in tree.iter("ix:continuation") if node.get("id")}
    found = {}
    for node in tree.iter("ix:nonnumeric"):
        name = (node.get("name") or "").lower()
        if name not in CONCEPTS:
            continue
        lines, seen, part = [], set(), node
        while part is not None and id(part) not in seen and len(seen) < 50:
            seen.add(id(part))
            lines.extend(_lines(part))
            part = continuations.get(part.get("continuedat"))
        if len(" ".join(lines)) > len(" ".join(found.get(name, []))):
            found[name] = lines
    return [found[name] for name in CONCEPTS if name in found]


def _proceedings_item(tree):
    """Fallback for untagged filings: the lines under a "Legal Proceedings" heading, to the next item."""
    lines = _lines(tree)
    for start, line in enumerate(lines):
        if HEADING.match(line):
            body = []
            for following in lines[start + 1:]:
                if NEXT_ITEM.match(following) or HEADING.match(following):
                    break
                body.append(following)
            if any(LEGAL.search(text) for text in body):
                return body
    return []


def legal_text(document):
    """Litigation paragraphs of the contingencies note, in filing order; empty when there are none."""
    try:
        tree = html.fromstring(document)
    except (etree.ParserError, ValueError):
        return ""
    for lines in [*_text_blocks(tree), _proceedings_item(tree)]:
        kept, size = [], 0
        for line in lines:
            letters = sum(ch.isalpha() for ch in line)
            if len(line) < 60 or letters < len(line) * .55 or not LEGAL.search(line):
                continue  # headings, table cells and paragraphs about leases or purchase commitments
            if size + len(line) + 1 > BODY_LIMIT:
                break
            kept.append(line)
            size += len(line) + 1
        if kept:
            return "\n".join(kept)
    return ""


def legal_excerpt(body, limit=EXCERPT_LIMIT):
    """Paragraphs with amounts, settlements and rulings first, each shortened, shown in filing order."""
    paragraphs = [line for line in body.split("\n") if line]
    ranked = sorted(range(len(paragraphs)), key=lambda i: (-weight(paragraphs[i]), i))
    chosen, size = set(), 0
    for i in ranked:
        text = paragraphs[i] if len(paragraphs[i]) <= PARAGRAPH_LIMIT else paragraphs[i][:PARAGRAPH_LIMIT].rstrip() + "…"
        if size + len(text) + 1 > limit:
            if chosen:
                continue
            text = text[:limit - 1].rstrip() + "…"
        chosen.add(i)
        size += len(text) + 1
    return "\n".join(paragraphs[i] if len(paragraphs[i]) <= PARAGRAPH_LIMIT
                     else paragraphs[i][:PARAGRAPH_LIMIT].rstrip() + "…" for i in sorted(chosen))[:limit]
