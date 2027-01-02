"""All joins use SEC accession, accounting basis, fiscal date and comparable field.
Indexes discover exhibits, never financial facts. Separate pure projection for replay.
"""

import math
import re
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date

import build_financials as fin
import filed_interim_tables as tables
import foreign_half_years as halves
import foreign_release_quarters as dates
import foreign_statements as foreign
import sec_ifrs

INCOME = {"revenue", "operatingIncome", "pretaxIncome", "netIncome"}


IFRS_STANDARD = (
    r"(?:IAS\s*34|international accounting standards?(?:\s*\([\"'“”‘’]?IAS[\"'“”‘’]?\))?\s*34|"
    r"IFRS(?: accounting)? standards?|international financial reporting standards|"
    r"IFRS(?=\s+as issued by (?:the )?(?:international accounting standards? board|IASB)))"
)
US_STANDARD = (
    r"(?:US\s+GAAP|US generally accepted accounting principles|"
    r"generally accepted accounting principles in (?:the )?united states(?: of america)?|"
    r"accounting principles generally accepted in (?:the )?united states(?: of america)?|"
    r"(?:the )?united states(?: of america)?(?:\s*\([\s\"'“”‘’]*US[\s\"'“”‘’]*\))?\s+"
    r"(?:GAAP|generally accepted accounting principles))"
)
OTHER_STANDARD = (
    r"(?:Ind[ -]AS|Indian (?:GAAP|accounting standards?)|Japanese GAAP|"
    r"generally accepted accounting principles in india)"
)


def annual_subject(text, start, subject):
    """An annual preparation declaration must not identify interim basis."""
    # One declaration may expressly cover BOTH current interim and annual
    # financial statements (e.g. CRML), rather than borrowing an annual basis.
    if re.search(
        r"\b(?:semi[- ]annual|interim|half[- ]year|(?:six|6)[- ]months?)\b",
        subject,
        re.IGNORECASE,
    ):
        return False
    prefix = text[max(0, start - 90) : start]
    return bool(
        re.search(
            r"(?<!semi-)(?<!semi )\b(?:annual|full[- ]year) (?:audited |condensed |consolidated |group )*$",
            prefix,
            re.IGNORECASE,
        )
        or re.search(
            r"(?<!semi-)(?<!semi )\bannual report(?:[,;:]|\s+for the year (?:ended|ending) [^.;]{1,40},)\s*(?:the |our |these )?(?:audited |condensed |consolidated |group )*$",
            prefix,
            re.IGNORECASE,
        )
        or re.search(
            r"\bfinancial (?:statements|information) (?:for |as at )?"
            r"(?:the )?(?:annual|full[- ]year|(?:twelve|12)[- ]months?|year (?:ended|ending))\b",
            subject,
            re.IGNORECASE,
        )
    )


def standard(body, *, distinguish_conflict=False):
    """Establish the actual statement preparation basis, not nearby non-GAAP notes."""
    text = re.sub(r"\bU\.S\.(?:A\.)?", "US", dates.cell_text(body), flags=re.IGNORECASE)
    text = re.sub(r"\bU\.K\.", "UK", text, flags=re.IGNORECASE)
    # The IASB may be declared alongside a national adoption of IAS 34.
    # For UK-only adoption also require a positive statement linking this
    # interim's accounting policies to the most recent Form 20-F.
    iasb = re.search(
        IFRS_STANDARD
        + r"[^.;]{0,110}as issued by (?:the )?(?:international accounting standards? board|IASB)",
        text,
        re.IGNORECASE,
    )
    same_annual = re.search(
        r"(?:same accounting policies and methods of computation|"
        r"applying the accounting policies and presentation that were applied)[^.;]{0,300}Form 20-F",
        text,
        re.IGNORECASE,
    )
    declarations = re.finditer(
        r"(\b(?:interim |semi[- ]annual |condensed |consolidated |group |half[- ]year |unaudited )+financial (?:statements|information)|"
        r"\bcondensed set of financial statements|financial (?:statements|report) for the (?:half[- ]year|six months))"
        r"([^.;]{0,130}?)\s+(?:has |have |are |were |is )?(?:been )?"
        r"(?:(?:prepared|presented)(?: on a going concern basis and)? in (?:accordance|conformity|compliance) with|(?:also )?comply with) ([^.;]{1,420})",
        text,
        re.IGNORECASE,
    )
    local = set()
    for declaration in declarations:
        subject, qualifier, clause = declaration.groups()
        if annual_subject(text, declaration.start(), subject + qualifier):
            continue
        # "Statements include financial measures that are not prepared
        # under IFRS" describes those non-statutory measures, not the
        # preparation basis of the statements themselves.
        if re.search(
            r"include[s]? (?:non[- ]IFRS |financial )?measures",
            qualifier,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"\b(?:not|never|hypothetical|reconciliation|non[- ]IFRS)\b",
            qualifier,
            re.IGNORECASE,
        ):
            local.add("other")
            continue
        lead = clause.strip(" (").lower().removeprefix("the ")
        # "differs from Indian GAAP" in a US GAAP note does not mean those
        # actual financial statements were prepared on both standards.
        if re.match(US_STANDARD, lead, re.IGNORECASE):
            local.add("US GAAP")
        elif (
            re.match(OTHER_STANDARD, lead, re.IGNORECASE)
            or re.match(r"[a-z]+ GAAP\b", lead, re.IGNORECASE)
            or re.match(r"non[- ]IFRS\b", lead, re.IGNORECASE)
        ):
            local.add("other")
        elif re.search(IFRS_STANDARD, clause, re.IGNORECASE):
            if (
                not re.search(
                    r"UK[- ]adopted|as adopted (?:in|for use in) the UK",
                    clause,
                    re.IGNORECASE,
                )
                or iasb
                or same_annual
            ):
                local.add("IFRS")
        elif re.search(r"Australian Accounting Standard", clause, re.IGNORECASE):
            local.add("AASB")
        # South Africa filing refers to JSE rules first; accept IAS 34
        # only where the same paragraph actually states the IFRS and
        # IAS 34 requirements applying to the interim financial statements.
        elif (
            "jse listings requirements" in lead
            and iasb
            and re.search(
                r"JSE Listings Requirements[^.]{0,80}\.[^.]{0,240}"
                r"measurement and recognition requirements of International Financial Reporting Standards"
                r"[^.]{0,1200}IAS 34",
                text,
                re.IGNORECASE,
            )
        ):
            local.add("IFRS")
    # E.g. WDS 2025/2026: AASB 134 AND explicit compliance with IAS 34 as
    # issued by the IASB, not merely an annual report referring to IFRS.
    if re.search(
        r"condensed consolidated half[- ]year financial statements also comply with "
        + IFRS_STANDARD
        + r"[^.;]{0,110}as issued by the International Accounting Standards Board",
        text,
        re.IGNORECASE,
    ):
        local.add("IFRS")
        local.discard("AASB")
    if local:
        return (
            next(iter(local))
            if len(local) == 1
            else "conflict"
            if distinguish_conflict
            else None
        )
    found = set()
    # Short, expressly labelled statement headings and basis captions may
    # omit "financial statements" in the sentence itself; don't harvest a
    # generic non-GAAP reconciliation/disclaimer elsewhere in the document.
    for match in re.finditer(
        r"(?:^|(?:Basis of (?:preparation|presentation)\s*)|(?:financial statements[^.;]{0,120}\s+))"
        r"(?:prepared|presented|compiled)\s+(?:in (?:accordance|conformity|compliance) with|under)\s+([^.;]{1,220})",
        text,
        re.IGNORECASE,
    ):
        val = match[1].lower()
        if annual_subject(text, match.start(), match[0].split("prepared")[0]):
            continue
        if re.search(
            r"\b(?:not|never|non[- ]IFRS)\b", match[0].lower().split("prepared", 1)[0]
        ):
            found.add("other")
            continue
        if (
            re.match(IFRS_STANDARD, val, re.IGNORECASE)
            or iasb
            and re.search(
                r"\buk[- ]adopted (?:ias\s*34|international accounting standards?(?: 34)?)\b",
                val,
                re.IGNORECASE,
            )
        ):
            found.add("IFRS")
        elif re.match(US_STANDARD, val, re.IGNORECASE):
            found.add("US GAAP")
        elif re.search(r"gaap|accounting standard|financial reporting standard", val):
            found.add("other")
    # Some issuers use a directly attached basis caption, rather than a
    # preparation note. Require the complete statutory statement title and
    # an immediately following six-month duration; a financial-results
    # highlight or non-GAAP comparison is not a basis declaration.
    caption = re.compile(
        r"\bunaudited (" + US_STANDARD + "|" + IFRS_STANDARD + r") "
        r"financial (?:& operational data|statements?)\s+"
        r"(?:condensed |interim |unaudited )*consolidated statements? of "
        r"(?:income|operations|profit (?:or|and) loss|comprehensive income(?: / \(loss\))?)"
        r"(?:\s*\[as reported\])?\s*(?:unaudited )?"
        r"(?:six|6)[- ]months? ended\b",
        re.IGNORECASE,
    )
    for match in caption.finditer(text):
        leadin = text[max(0, match.start() - 32) : match.start()].lower()
        if re.search(r"\b(?:not|non[- ]|adjusted|underlying)\s*$", leadin):
            continue
        found.add(
            "US GAAP" if re.fullmatch(US_STANDARD, match[1], re.IGNORECASE) else "IFRS"
        )
    return (
        next(iter(found))
        if len(found) == 1
        else "conflict"
        if found and distinguish_conflict
        else None
    )


def expected_standard(doc):
    basis = foreign.basis_of(doc)
    return (
        "IFRS"
        if basis is sec_ifrs.IFRS_BASIS
        else "US GAAP"
        if basis is sec_ifrs.US_GAAP_FOREIGN_BASIS
        else None
    )


def literal_cells(body, accession, file, filed, doc, *, issuer_names=()):
    """Unqualified table candidates. May NOT be passed to project directly."""
    return tables.read(
        body,
        accession,
        file,
        filed,
        doc["currency"],
        issuer_symbol=doc.get("symbol"),
        **({"issuer_names": issuer_names} if issuer_names else {}),
    )


def packet(body, accession, file, filed, doc, *, issuer_names=()):
    expected = expected_standard(doc)
    if not expected or standard(body) != expected:
        return []
    return [
        dict(c, standard=expected)
        for c in literal_cells(
            body, accession, file, filed, doc, issuer_names=issuer_names
        )
    ]


COMPANION = re.compile(
    r"\b(?:accompanying|attached|enclosed) "
    r"(?:interim |condensed |unaudited |half[- ]year |semi[- ]annual )*"
    r"(?:consolidated |group )(?:interim |condensed |unaudited )*financial statements"
    r"\s+(?:for|covering) (?:the )?(?:half[- ]year|(?:six|6)[- ]months?)"
    r"(?: period)? (?:ended|to)\s+("
    + tables.DATE.pattern
    + r")\s*(?:\(unaudited\)\s*)?,?\s*(?:were |are |have |has |had )?(?:been )?"
    r"prepared in (?:accordance|conformity|compliance) with [^.;]{1,280}",
    re.IGNORECASE,
)


def companion_basis(body, accession, filename, filed):
    """Only an expressly linked, dated set of statements is bridge evidence.

    No annual standard, boilerplate cover note or generic IFRS/US GAAP mention
    is eligible. Store the literal preparation declaration, not the HTML.
    """
    text = re.sub(r"\bU\.S\.(?:A\.)?", "US", dates.cell_text(body), flags=re.IGNORECASE)
    declarations = list(COMPANION.finditer(text))
    if not declarations:
        return []
    actual = standard(body, distinguish_conflict=True)
    if actual not in ("IFRS", "US GAAP"):
        return []
    proof = []
    for declaration in declarations:
        statement = declaration.group(0)
        if re.search(
            r"\b(?:not|never|adjusted|non[- ](?:gaap|ifrs)|pro forma|individual)\b",
            statement,
            re.IGNORECASE,
        ):
            continue
        end = tables.dates(declaration.group(1))
        # Require the current release date boundary. No mismatched historical or
        # annual note may set the accounting basis of this document.
        if len(end) != 1:
            continue
        end = end.pop().isoformat()
        if not 0 <= fin.days_between(end, filed) <= 120:
            continue
        local = standard(statement)
        if local != actual:
            continue
        proof.append(
            {
                "accession": accession,
                "file": filename,
                "end": end,
                "standard": local,
                "declaration": statement,
            }
        )
    return proof


def resolve_companion(accession, unqualified, proofs, accepted, expected):
    """Qualify one unambiguous same-accession half-year table.

    A date match alone is insufficient: it needs the explicit accompanying-
    statements declaration and exactly one otherwise unqualified report which
    presents that period. Already qualified statements elsewhere in this filing,
    multiple candidate files, conflicting declarations, or quarterly income
    make the association ambiguous. Independent comparison remains mandatory.
    """
    result = []
    documents = sorted({c["file"] for c in unqualified if c["accession"] == accession})
    for file in documents:
        cells = [
            c for c in unqualified if c["file"] == file and c["accession"] == accession
        ]
        half = [c for c in cells if c["kind"] == "halfYear" and c["field"] in INCOME]
        if not half or any(c["kind"] == "quarterly" for c in cells):
            continue
        end = max(c["end"] for c in half)
        dates_in_report = {c["end"] for c in half}
        if any(
            d != end and not 345 <= fin.days_between(d, end) <= 385
            for d in dates_in_report
        ):
            continue
        matches = [p for p in proofs if p["end"] == end and p["accession"] == accession]
        if (
            not matches
            or any(p["standard"] != expected or p["file"] == file for p in matches)
            or any(
                c["file"] != file
                and c["accession"] == accession
                and c["end"] == end
                and c["kind"] == "halfYear"
                and c["field"] in INCOME
                for c in unqualified
            )
            or any(
                c["accession"] == accession and c["end"] == end and c["field"] in INCOME
                for c in accepted
            )
        ):
            continue
        proof = min(matches, key=lambda p: (p["file"], p["declaration"]))
        result.extend(
            dict(c, standard=expected, standardEvidence=proof)
            for c in cells
            if c["kind"] in ("halfYear", "instant") and c["end"] in dates_in_report
        )
    return result


# This supplement is only for corroboration, never a replacement for an
# income table. Exclude net profit including NCI, sales components,
# continuing-operations tax measures, per-share units without ADS basis,
# and anything with no equally specific statutory taxonomy concept.
TAGGED_CONCEPTS = {
    "ifrs-full": {
        "Revenue": "revenue",
        "ProfitLossAttributableToOwnersOfParent": "netIncome",
        "ProfitLossFromOperatingActivities": "operatingIncome",
    },
    "us-gaap": {
        "Revenues": "revenue",
        "NetIncomeLoss": "netIncome",
        "OperatingIncomeLoss": "operatingIncome",
    },
}


def tagged_cells(body, cik, accession, filename, filed, doc, packet):
    """Convert the SAME document's validated dimensionless inline packet
    into matching-only evidence. The inline reader already checks context
    identifier against CIK, rejects dimensions, and preserves exact units.
    It must never supply unlabelled write candidates or guess per-share basis.
    """
    if (
        not str(cik).isdigit()
        or int(cik) <= 0
        or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
        or not re.fullmatch(r"[\w.-]+\.html?", filename, re.IGNORECASE)
    ):
        return []
    basis = foreign.basis_of(doc)
    expected = (
        "IFRS"
        if basis is sec_ifrs.IFRS_BASIS
        else "US GAAP"
        if basis is sec_ifrs.US_GAAP_FOREIGN_BASIS
        else None
    )
    if not expected or standard(body) != expected:
        return []
    currency = doc.get("currency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return []
    found = defaultdict(list)
    for concept, field in TAGGED_CONCEPTS.get(basis.taxonomy, {}).items():
        for fact in (
            packet.get(basis.taxonomy, {})
            .get(concept, {})
            .get("units", {})
            .get(currency, ())
        ):
            if (
                fact.get("accn") != accession
                or fact.get("filed") != filed
                or fact.get("form") != "6-K"
                or fact.get("segment") is not None
            ):
                continue
            start, end = (
                fin.parse_day(fact.get("start")),
                fin.parse_day(fact.get("end")),
            )
            value = fact.get("val")
            if (
                not start
                or not end
                or not fin.parse_day(filed)
                or end.isoformat() > filed
                or isinstance(value, bool)
                or not isinstance(value, (float, int))
                or not math.isfinite(value)
            ):
                continue
            span = (end - start).days + 1
            kind = (
                "halfYear"
                if 165 <= span <= 200
                else "quarterly"
                if 75 <= span <= 112
                else None
            )
            if not kind:
                continue
            found[(kind, end.isoformat(), field)].append(
                {
                    "kind": kind,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "field": field,
                    "value": value,
                    "standard": expected,
                    "currency": currency,
                    "accession": accession,
                    "file": filename,
                    "filed": filed,
                    "concept": f"{basis.taxonomy}:{concept}",
                    "taggedOnly": True,
                }
            )
    # A date reused by different contexts or conflicting tagged values is
    # not independent support. Return no candidate for that field/day.
    return [
        cells[0]
        for cells in found.values()
        if len({(c["start"], c["value"]) for c in cells}) == 1
    ]


def fiscal_key(end, kind, annual):
    """Find fiscal boundaries from SEC's dated 20-F/40-F, allowing 52/53-week years."""
    d = date.fromisoformat(end)
    matches = set()
    for year in annual:
        anchor = fin.parse_day(year)
        if not anchor or abs((anchor - d).days) > 460:
            continue
        for before in (0, 6) if kind == "halfYear" else (0, 3, 6, 9):
            for cycle in (
                0,
                12,
            ):  # a published fiscal anchor can also establish the next cycle
                expected = dates.quarter_end(anchor, before - cycle)
                if abs((d - expected).days) <= 7:
                    fy = dates.quarter_end(anchor, -cycle).year
                    slot = 2 - before // 6 if kind == "halfYear" else 4 - before // 3
                    matches.add((fy, slot))
    return matches.pop() if len(matches) == 1 else None


def project(doc, cells, annual, asof):
    """Fill only blanks. Balance sheet uses an accepted flow end in the SAME filing.
    Split/ADR handling for quarterly is owned elsewhere; unverified ordinary/ADS EPS
    stays in the row's evidence, not in canonical quarterly valuation EPS.
    """
    reject = Counter()
    if not cells:
        return None, {"no-verified-statutory-table": 1}
    by = defaultdict(list)
    accessions = defaultdict(list)
    observed_quarters = set()
    for c in cells:
        if c["filed"] <= asof and c["currency"] == doc.get("currency"):
            if c["kind"] == "quarterly" and c["field"] in INCOME:
                observed_quarters.add(c["end"])
            if c.get("cadenceOnly") is True:
                reject["quarter-cadence-evidence-only"] += 1
                continue
            ident = (c["kind"], c["end"], c["field"], c["standard"], c.get("epsBasis"))
            by[ident].append(c)
            accessions[c["accession"]].append((ident, c))
    proven = {}

    def original(group, *, printed=False):
        timely = [
            c for c in group if 0 <= fin.days_between(c["end"], c["filed"]) <= 120
        ]
        originals = [
            c
            for c in timely
            if c.get("restated") is not True
            and (not printed or c.get("taggedOnly") is not True)
        ]
        if not originals or len({c["value"] for c in timely}) != 1:
            return None
        own = min(originals, key=lambda c: (c["filed"], c["accession"], c["file"]))
        # More than one value in any filing is ambiguous, even if a
        # comparative column is marked as restated.
        values = defaultdict(set)
        printed_restatements = {
            (c["accession"], c["file"], c["value"])
            for c in group
            if c.get("restated") is True and c.get("taggedOnly") is not True
        }
        for c in group:
            values[c["accession"]].add(c["value"])
            if c["value"] == own["value"]:
                continue
            if not (
                (
                    c.get("restated") is True
                    or c.get("taggedOnly") is True
                    and (c["accession"], c["file"], c["value"]) in printed_restatements
                )
                and 150 <= fin.days_between(c["end"], c["filed"]) <= 550
            ):
                return None
        return own if all(len(v) == 1 for v in values.values()) else None

    def receipt(c):
        return {
            **{
                k: c[k]
                for k in (
                    "accession",
                    "file",
                    "end",
                    "value",
                    "title",
                    "label",
                    "concept",
                    "taggedOnly",
                    "start",
                    "standardEvidence",
                )
                if k in c
            },
            **({"restated": True} if c.get("restated") is True else {}),
        }

    for ident, group in by.items():
        kind, end, name, _, _ = ident
        own = original(group, printed=True)
        if not own and all(c.get("taggedOnly") is True for c in group):
            reject["no-literal-statement-cell"] += 1
            continue
        if not own:
            reject["comparative-differs-or-no-original"] += 1
            continue
        matches = [
            (c, None)
            for c in group
            if c["accession"] != own["accession"]
            and 150 <= fin.days_between(end, c["filed"]) <= 550
        ]
        # A new publication does not yet have NEXT year's comparison. The
        # prior-year column in the SAME document must be independently
        # supported by last year's original (or explicitly identified as
        # restated). An unrelated exhibit is not that corroboration.
        if not matches:
            for oldkey, comp in accessions[own["accession"]]:
                if (
                    (oldkey[0], oldkey[2:]) != (ident[0], ident[2:])
                    or not 345 <= fin.days_between(comp["end"], end) <= 385
                    or comp["file"] != own["file"]
                    or comp.get("taggedOnly") is True
                ):
                    continue
                prior = original(by[oldkey])
                if (
                    prior
                    and prior["accession"] != own["accession"]
                    and (
                        prior["value"] == comp["value"] or comp.get("restated") is True
                    )
                ):
                    matches.append(
                        (prior, comp if prior["value"] != comp["value"] else None)
                    )
        if not matches:
            reject["no-independent-comparison"] += 1
            continue
        comparison, restated_column = min(
            matches,
            key=lambda pair: (
                pair[0]["end"] == end and pair[0]["value"] != own["value"],
                pair[0]["filed"],
                pair[0].get("taggedOnly") is True,
                pair[0]["accession"],
                pair[0]["file"],
            ),
        )
        proven[ident] = {**own, "comparison": receipt(comparison)}
        changed_comparative = (
            restated_column is not None
            or comparison.get("restated") is True
            and comparison["end"] == end
            and comparison["value"] != own["value"]
        )
        if changed_comparative:
            # Preserve the period's literal first-reported amount. Keep
            # the reason and both source documents; do not substitute a
            # newer comparative into a previously filed row.
            proven[ident]["restatedComparative"] = receipt(
                restated_column or comparison
            )
            reject["explicit-restatement-first-reported-retained"] += 1
    out = deepcopy(doc)
    changed = False
    qualified = {}
    stored_quarter_ends = halves.conflicting_quarter_dates(doc)
    for kind in ("quarterly", "halfYear"):
        old = doc.get(kind) or {}
        if kind == "halfYear" and doc.get("semiannual"):
            reject["legacy-section-awaiting-migration"] += 1
            continue
        saved, extras = fin.read_section(deepcopy(old))
        for r in saved:
            i = old["end"].index(r["end"])
            r["fy"] = old["fy"][i]
            if kind == "quarterly":
                r["fq"] = old["fq"][i]
        rowmap = {r["end"]: r for r in saved}
        changed_section = False
        for end in sorted({key[1] for key in proven if key[0] == kind}):
            by_field = defaultdict(list)
            for key, c in proven.items():
                if key[0] == kind and key[1] == end:
                    by_field[c["field"]].append(c)
            f = fiscal_key(end, kind, annual)
            if not f:
                reject["no-unambiguous-filed-fiscal-year"] += 1
                continue
            fy, slot = f
            cadence = (doc.get("reportingCadenceByYear") or {}).get(str(fy))
            if kind == "halfYear" and (
                cadence == "quarterly"
                or any(
                    (period := fiscal_key(d.isoformat(), "quarterly", annual))
                    and period[0] == fy
                    for d in stored_quarter_ends
                )
                or any(
                    (period := fiscal_key(quarter_end, "quarterly", annual))
                    and period[0] == fy
                    for quarter_end in observed_quarters
                )
            ):
                reject["quarter-or-ytd-not-half-only"] += 1
                continue
            if kind == "quarterly" and cadence == "half-year":
                reject["existing-cadence-disagrees"] += 1
                continue
            if not by_field.keys() & (INCOME - {"revenue"}):
                reject["no-consolidated-interim-profit"] += 1
                continue
            income_sources = {
                c["accession"] for key in INCOME for c in by_field.get(key, ())
            }
            for key, c in proven.items():
                if (
                    key[0] == "instant"
                    and key[1] == end
                    and c["accession"] in income_sources
                ):
                    by_field[c["field"]].append(c)
            if kind == "halfYear" and slot == 1 and by_field.get("revenue"):
                a = doc.get("annual") or {}
                annual_amounts = [
                    v
                    for y, v in zip(
                        a.get("fy", ()),
                        a.get("values", {}).get("revenue", ()),
                        strict=False,
                    )
                    if y == fy and v is not None
                ]
                if annual_amounts and min(annual_amounts) < max(
                    c["value"] for c in by_field["revenue"]
                ):
                    reject["negative-implied-second-half-revenue"] += 1
                    continue
            if any(e != end and abs(fin.days_between(e, end)) <= 7 for e in rowmap):
                reject["existing-nearby-end-not-proved-identical"] += 1
                continue
            r = rowmap.get(end) or fin.period(end, {}, "sec")
            if (
                kind == "halfYear"
                and (r.get("extra") or {}).get("half", slot) != slot
                or "fy" in r
                and r["fy"] != fy
            ):
                reject["stored-period-label-conflict"] += 1
                continue
            if any(
                name in r["values"]
                and any(c["value"] != r["values"][name] for c in group)
                for name, group in by_field.items()
                if not name.startswith("eps")
            ):
                reject["stored-statement-conflict"] += 1
                continue
            changed_row = False
            for name, group in by_field.items():
                if len(group) != 1:
                    reject["ambiguous-class-or-unit"] += 1
                    continue
                c = group[0]
                if name in r["values"] or fin.refuted(doc, kind, end, name, c["value"]):
                    continue
                if kind == "quarterly" and name.startswith("eps"):
                    # Per ADS and ordinary values must not enter a split-adjusted TTM series without proof.
                    key = "reportedPerShare"
                    target = r["extra"].setdefault(key, {})
                    if target.get(name) == c:
                        continue
                    if name in target:
                        reject["prior-raw-eps-differs"] += 1
                        continue
                    target[name] = c
                else:
                    r["values"][name] = c["value"]
                    r["extra"].setdefault("filedInterim", {})[name] = c
                    if r["src"] != "sec":
                        r["extra"].setdefault("fieldSrc", {})[name] = "sec"
                changed_row = True
                changed_section = True
            if r["values"] and changed_row:
                r["fy"] = fy
                if kind == "quarterly":
                    r["fq"] = slot
                else:
                    r["extra"]["half"] = slot
                rowmap[end] = r
                qualified[str(fy)] = "quarterly" if kind == "quarterly" else "half-year"
        if changed_section:
            out[kind] = fin.write_section(
                [rowmap[e] for e in sorted(rowmap)], extras, kind == "quarterly"
            )
            changed = True
    if changed:
        out["reportingCadenceByYear"] = dict(
            sorted({**(out.get("reportingCadenceByYear") or {}), **qualified}.items())
        )
        latest = max(out["reportingCadenceByYear"])
        if not halves.has_newer_fiscal_year(out, latest):
            out["reportingCadence"] = out["reportingCadenceByYear"][latest]
    return out if changed else None, dict(reject)
