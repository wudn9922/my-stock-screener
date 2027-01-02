"""SEC-reported interim statements. Only the isolated halfYear section is written.

Durations are inclusive. No use of vendor estimates, ADR ratios, or aggregate EPS.
Per-share facts retain the filing's unit/basis, not the valuation series' ADS basis.
"""

import json
import re
import zlib
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

import build_financials as fin
import foreign_statements as foreign
import sec_ifrs as sec
from foreign_period_review import select_rows
from foreign_presentation_periods import receipt as currency_change_receipt

ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
HALF = range(165, 201)
YEAR = range(350, 381)
FLOW = {
    "revenue",
    "netIncome",
    "operatingIncome",
    "operatingCashFlow",
    "epsDiluted",
    "epsBasic",
}


def index(payload, basis, currency, today, filed_since=""):
    # {duration: {field: {concept: [(filed, accession, amount)]}}}; a precise field-level
    # source is retained even if the balance sheet or comparative was filed separately.
    book = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for name, tags in basis.concepts.items():
        unit = sec._unit(name, currency)
        for tag, role in tags:
            if role != "primary":  # no parent vs total substitution
                continue
            entry = payload["facts"].get(basis.taxonomy, {}).get(tag, {})
            for point in entry.get("units", {}).get(unit, ()):
                if not isinstance(point, dict) or any(
                    point.get(k) is not None
                    for k in ("segment", "dimensions", "scenario")
                ):
                    continue
                fact = sec._fact(point)
                if (
                    not fact
                    or not ACC.fullmatch(fact.accn)
                    or not (pub := fin.parse_day(fact.filed))
                    or fact.filed < filed_since
                    or not fact.end <= pub <= today
                ):
                    continue
                annual = fact.form in basis.annual_forms
                if not annual and fact.form not in basis.interim_forms:
                    continue
                length = (fact.end - fact.start).days + 1 if fact.start else 0
                if not (
                    length in HALF
                    or (annual and length in YEAR)
                    or (not length and name in sec.INSTANT_FIELDS)
                ):
                    continue
                if (name in sec.INSTANT_FIELDS) != (not length):
                    continue
                book[(fact.start, fact.end)][name][tag].append(
                    (fact.filed, fact.accn, fact.value)
                )
    return book


def resolve(tags, preferred=()):
    """Ambiguous concepts, editions or duplicate contexts are not numbers to join."""
    if not tags:
        return None
    choices = []
    for tag, rows in tags.items():
        use = [r for r in rows if r[1] in preferred] if preferred else rows
        if not use or len({r[2] for r in use}) != 1:
            return None
        filed, accn, raw = max(use)
        choices.append((tag, raw, accn, filed))
    if len({c[1] for c in choices}) != 1:
        return None
    return choices[0]


def cell(tags, end, name, preferred=()):
    c = resolve(tags, preferred)
    if not c:
        return None
    tag, raw, accn, filed = c
    value = abs(raw) if name in sec.OUTFLOW_FIELDS else raw
    return value, {
        "method": "filed",
        "concept": tag,
        "accn": accn,
        "filed": filed,
        "end": end.isoformat(),
        "raw": raw,
    }


def subtract(ytags, htags, first, middle, end, name):
    # An unchanged-looking comparative in a different accession is not proof
    # of an unchanged reporting edition. Require the annual report to print
    # the actual H1 operand (same accession, taxonomy, currency and fiscal start).
    y = resolve(ytags)
    if not y:
        return None
    tag, annual, ya, yf = y
    half = resolve(htags, (ya,))
    if not half or tag != half[0]:
        return None
    _, h1, ha, hf = half
    raw = Decimal(str(annual)) - Decimal(str(h1))
    if name in sec.OUTFLOW_FIELDS:
        # Signed refund/reclassification or mixed presentation may not be
        # turned into spending by taking the absolute value of the difference.
        if annual * h1 < 0 or abs(annual) < abs(h1):
            return None
        raw = abs(raw)
    val = int(raw) if raw == raw.to_integral() else float(raw)
    return val, {
        "method": "annual-minus-H1",
        "concept": tag,
        "annual": {
            "accn": ya,
            "filed": yf,
            "start": first.isoformat(),
            "end": end.isoformat(),
            "raw": annual,
        },
        "h1": {
            "accn": ha,
            "filed": hf,
            "start": first.isoformat(),
            "end": middle.isoformat(),
            "raw": h1,
        },
    }


def conflicting_quarter_dates(doc):
    """A positive sequence of quarterly operating earnings can veto an H1 tag.
    An unverified vendor quarter must NEVER establish a reporting cadence."""
    q = doc.get("quarterly") or {}
    dates = [
        fin.parse_day(e)
        for i, e in enumerate(q.get("end", ()))
        if any(
            v[i] is not None
            for k, v in q.get("values", {}).items()
            if k in ("netIncome", "operatingIncome")
        )
    ]
    adjacent = set()
    for a, b in zip(dates, dates[1:], strict=False):
        if a and b and 75 <= (b - a).days <= 112:
            adjacent.update((a, b))
    return adjacent


def local_inputs(doc):
    # A newly arrived local 6-K quarter is new evidence even when the SEC ZIP
    # member is unchanged. Hash only fields which affect cadence or transfers;
    # never generatedAt or the halfYear produced by this pass.
    q = doc["quarterly"]
    fields = {
        k: v
        for k, v in q.items()
        if k in ("end", "fy", "releaseQuarter", "secIncomeFiling", "values")
    }
    return zlib.crc32(
        json.dumps(
            [doc["annual"].get("fy"), fields], sort_keys=True, separators=(",", ":")
        ).encode()
    )


def has_newer_fiscal_year(doc, year):
    return any(
        type(y) is int and y > int(year)
        for y in (doc.get("annual") or {}).get("fy", ())
    )


def projected(doc, cik, facts, today, *, printed_h2_only=False):
    if (
        not fin.foreign_filer(doc)
        or not cik
        or not foreign.same_payload(facts, str(cik).zfill(10))
    ):
        return [], "issuer-or-packet-unconfirmed"
    if not isinstance(facts.get("facts"), dict):
        return [], "missing-companyfacts-taxonomy"
    b = foreign.basis_of(doc)
    currency = doc.get("currency")
    if currency_change_receipt(cik, currency, "USD"):
        return [], "awaiting-filed-presentation-currency-migration"
    if not b and facts.get("facts"):
        # A vendor-only label is not evidence of the reporting standard or unit.
        presentation = foreign.presentation(facts)
        if presentation and presentation[1] == currency:
            b = presentation[0]
    if (
        not b
        or not isinstance(currency, str)
        or not sec.CURRENCY_UNIT.fullmatch(currency)
    ):
        return [], "standard-or-currency-unconfirmed"
    # A known currency migration can have older convenience translations.
    # Only use filings since the documented change, as the previous DEO lane did.
    since = max(
        (
            r.get("effective", "")
            for r in doc.get("currencyHistory", [])
            if isinstance(r, dict) and r.get("to") == currency and r.get("effective")
        ),
        default="",
    )
    book = index(facts, b, currency, today, since)
    years = {
        key
        for key, row in book.items()
        if key[0]
        and (key[1] - key[0]).days + 1 in YEAR
        and any(resolve(row.get(k)) for k in sec.EXISTENCE_FIELDS)
    }
    # Two SEC submissions reportDates give a fiscal boundary even when no
    # Companyfacts XBRL facts exist. They are anchors only, not annual amounts.
    filed_ends = sorted(
        fin.parse_day(end)
        for end, accn in (facts.get("_annualFilingEnds") or {}).items()
        if fin.parse_day(end) and ACC.fullmatch(accn) and fin.parse_day(end) <= today
    )
    years.update(
        (a + timedelta(days=1), z)
        for a, z in zip(filed_ends, filed_ends[1:], strict=False)
        if (z - a).days in YEAR
    )
    halves = {
        key
        for key, row in book.items()
        if key[0]
        and (key[1] - key[0]).days + 1 in HALF
        and any(resolve(row.get(k)) for k in FLOW)
    }
    quarters = set()
    # Foreign issuers can report quarterly under a different standard/currency.
    # Seeing an eligible half in this unit alone does not prove they are half-year-only.
    timely_halves = set()
    for other in foreign.BASES.values():
        tags = facts["facts"].get(other.taxonomy, {})
        for name in FLOW:
            for tag, _ in other.concepts[name]:
                for unit, points in tags.get(tag, {}).get("units", {}).items():
                    for point in points:
                        if not isinstance(point, dict) or any(
                            point.get(k) is not None
                            for k in ("segment", "dimensions", "scenario")
                        ):
                            continue
                        f = sec._fact(point)
                        if (
                            not f
                            or not f.start
                            or not ACC.fullmatch(f.accn)
                            or not (pub := fin.parse_day(f.filed))
                            or not f.end <= pub <= today
                        ):
                            continue
                        length = (f.end - f.start).days + 1
                        # A sales-only trading update does not make a half-year
                        # reporter quarterly. Single-quarter profit or EPS does.
                        if (
                            name
                            in {
                                "netIncome",
                                "epsBasic",
                                "epsDiluted",
                                "operatingIncome",
                            }
                            and f.form in other.interim_forms | other.annual_forms
                            and 80 <= length <= 120
                        ):
                            quarters.add(f.end)
                        # Avoid a historical half in an annual footnote or late
                        # offering annex (TSM), which is not an interim results filing.
                        if (
                            other == b
                            and unit == sec._unit(name, currency)
                            and f.form in other.interim_forms
                            and name
                            in {
                                "netIncome",
                                "epsBasic",
                                "epsDiluted",
                                "operatingIncome",
                            }
                            and length in HALF
                            and (pub - f.end).days <= 90
                        ):
                            timely_halves.add((f.start, f.end))
    # Some quarterly reporters only tag their annual accounts. A previously
    # authenticated single-quarter release is also a veto, but an empty stored
    # quarter or a Yahoo balance sheet says nothing about reporting cadence.
    q = doc.get("quarterly") or {}
    for i, e in enumerate(q.get("end", [])):
        if any(
            isinstance(v, list) and i < len(v) and v[i]
            for k, v in q.items()
            if k in ("releaseQuarter", "secIncomeFiling")
        ):
            quarters.add(fin.parse_day(e))
    quarters.discard(None)
    uncertain = conflicting_quarter_dates(doc) - quarters
    rows = {}
    ambiguous = set()

    # Anchor H1 to the actual fiscal year start, or the day after a filed year
    # end (latest interim, annual not published yet). Do not invent an annual end.
    def collect(start, end, kind, fy, cells, fy_start, fy_end):
        if any(
            (
                fy_start <= day <= fy_end
                if fy_end
                else fy_start <= day < fy_start + timedelta(days=350)
            )
            for day in quarters | uncertain
        ):
            return
        if quarters or uncertain:
            # For an otherwise quarterly issuer, an H1 YTD in a 6-K alone does
            # not establish a historic change to twice-yearly reporting. Require
            # two explicitly filed halves of THAT FY (the second cannot be a subtraction).
            if not fy_end or not any(
                a == fy_start
                and (z + timedelta(days=1), fy_end) in halves
                and any(
                    resolve(book[z + timedelta(days=1), fy_end].get(field))
                    for field in (
                        "operatingIncome",
                        "netIncome",
                        "epsDiluted",
                        "epsBasic",
                    )
                )
                for a, z in timely_halves
            ):
                return
        if not any(
            k in ("revenue", "netIncome", "operatingIncome") for k in cells
        ) and not (kind == "H2" and cells.keys() & sec.INSTANT_FIELDS):
            return
        values = {k: v for k, (v, proof) in cells.items()}
        detail = {k: p for k, (v, p) in cells.items()}
        proof = next(iter(detail.values()))
        anchor = proof.get("annual", proof)
        row = fin.period(
            end.isoformat(),
            values,
            "sec",
            {
                "secEnd": end.isoformat(),
                "secPeriodReceipt": {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "accn": anchor["accn"],
                    "filed": anchor["filed"],
                    "standard": "IFRS" if b is sec.IFRS_BASIS else "US GAAP",
                    "currency": currency,
                    "half": kind,
                    "epsBasis": "as-filed per share",
                    "fields": detail,
                    "concepts": {k: [p["concept"]] for k, p in detail.items()},
                },
            },
        )
        row["fy"] = fy
        row["extra"]["half"] = int(kind[1])
        k = row["end"]
        if k in rows and rows[k] != row:
            ambiguous.add(k)
        rows[k] = row

    def direct(start, end):
        base = book.get((start, end), {})
        cells = {k: c for k, tags in base.items() if (c := cell(tags, end, k))}
        accns = {
            a
            for k, (_, p) in cells.items()
            for _, a, n in base[k][p["concept"]]
            if n == p["raw"]
        }
        for k, tags in book.get((None, end), {}).items():
            if accns and (c := cell(tags, end, k, accns)):
                cells[k] = c
        return cells

    for first, middle in sorted(halves & timely_halves):
        yy = [end for st, end in years if st == first and (end - middle).days in HALF]
        if len(yy) > 1:
            continue
        # Competing H1 ends from the same fiscal start are not necessarily the same reporting scope.
        if len([h for h in halves if h[0] == first]) != 1:
            continue
        if yy:
            end = yy[0]
            fy = end.year
        elif any(
            first - y == timedelta(days=1)
            for y in {*(e for _, e in years), *filed_ends}
        ) and not any(s == first for s, y in years):
            end = None
            fy = first.year if first.month == 1 else first.year + 1
        else:
            continue
        entries = direct(first, middle)
        collect(first, middle, "H1", fy, entries, first, end)
        if not end:
            continue
        h2start = middle + timedelta(days=1)
        second = direct(h2start, end)
        annual = book[first, end]
        if printed_h2_only and not (set(second) & FLOW):
            continue
        for k, tags in (() if printed_h2_only else annual.items()):
            if (
                k in book.get((h2start, end), {})
                or k in sec.PER_SHARE_FIELDS
                or k not in entries
            ):
                continue
            c = subtract(tags, book[first, middle].get(k), first, middle, end, k)
            if c and c[1]["h1"]["raw"] == entries[k][1]["raw"]:
                second[k] = c
        accns = {
            p["annual"]["accn"] for _, p in second.values() if p["method"] != "filed"
        }
        # A verified H1 plus the audited year-end establishes its second period
        # end even when the annual filing did not reprint H1. Publish only the
        # same filing's instant balances, never its full-year income as H2.
        accns.update(
            c[2] for k in sec.EXISTENCE_FIELDS if (c := resolve(annual.get(k)))
        )
        for k, tags in book.get((None, end), {}).items():
            if k not in second and accns and (c := cell(tags, end, k, accns)):
                second[k] = c
        collect(h2start, end, "H2", fy, second, first, end)
    # A filing may print H2 on its own. Anchor to the actual annual end
    # and do not fabricate H1 in order to receive a directly printed H2.
    for first, end in sorted(halves & timely_halves):
        if (
            end.isoformat() not in rows
            and len([s for s, y in years if y == end and (first - s).days in HALF]) == 1
        ):
            collect(
                first,
                end,
                "H2",
                end.year,
                direct(first, end),
                next(s for s, y in years if y == end and (first - s).days in HALF),
                end,
            )
    result = [r for k, r in sorted(rows.items()) if k not in ambiguous]
    # Evidence is keyed by fiscal year, not by calendar year or the latest
    # observed interval. An annual 20-F alone does NOT prove annual-only cadence.
    cadence = {str(r["fy"]): "half-year" for r in result}
    for first, end in years:
        if any(first <= day <= end for day in quarters):
            cadence[str(end.year)] = "quarterly"
    return result, cadence or (
        "stored-quarterly-profits-conflict"
        if uncertain
        else "annual-only-cadence-unconfirmed"
    )


def apply(doc, cik, facts, now, *, printed_h2_only=False):
    """Fill an isolated section. Missing or weaker packets cannot erase proved cells."""
    rows, evidence = projected(doc, cik, facts, now.date(), printed_h2_only=printed_h2_only)
    # #1297's GBP→USD migration may have filed H1 comparatives (e.g. DEO
    # FY2023) which are older than the interim publisher timing window. The
    # original attachment and restated FY contain exact, dated period receipts.
    legacy_labels = {}
    if (
        doc.get("semiannual")
        and not doc.get("halfYear")
        and foreign.same_payload(facts, str(cik).zfill(10))
    ):
        known_notice = any(
            currency_change_receipt(cik, c.get("from"), doc.get("currency"))
            for c in doc.get("currencyHistory", [])
            if isinstance(c, dict)
        )
        annual_proofs = doc["annual"].get("secPeriodReceipt", ())
        if known_notice:
            for i, receipt in enumerate(doc["semiannual"].get("secPeriodReceipt", ())):
                if (
                    not isinstance(receipt, dict)
                    or receipt.get("currency") != doc.get("currency")
                    or not ACC.fullmatch(receipt.get("accn", ""))
                ):
                    continue
                start, end = (
                    fin.parse_day(receipt.get("start")),
                    fin.parse_day(receipt.get("end")),
                )
                if (
                    not start
                    or not end
                    or (end - start).days + 1 not in HALF
                    or doc["semiannual"]["end"][i] != receipt["end"]
                ):
                    continue
                for j, a in enumerate(annual_proofs):
                    if (
                        isinstance(a, dict)
                        and a.get("start") == receipt["start"]
                        and a.get("standard") == receipt.get("standard")
                        and a.get("currency") == receipt["currency"]
                        and (fin.parse_day(a["end"]) - end).days in HALF
                        and ACC.fullmatch(a.get("accn", ""))
                    ):
                        legacy_labels[receipt["end"]] = (str(doc["annual"]["fy"][j]), 1)
    if not isinstance(evidence, dict):
        if not legacy_labels:
            return None, evidence
        evidence = {}
    for fy, _ in legacy_labels.values():
        evidence.setdefault(fy, "half-year")
    cadence = {**(doc.get("reportingCadenceByYear") or {}), **evidence}
    old = doc.get("halfYear") or doc.get("semiannual") or {}
    # Refuse to merge two independent representations or discard an unanchored
    # legacy block. Legacy records stay readable unchanged until their dates
    # can be matched to an actual filed fiscal year.
    if (
        doc.get("halfYear")
        and doc.get("semiannual")
        and doc["halfYear"] != doc["semiannual"]
    ):
        return None, "conflicting-half-sections"
    previous, ext = fin.read_section(deepcopy(old))
    restores = []
    by_end = {r["end"]: r for r in rows}
    for prior in previous:
        end = prior["end"]
        prior["fy"] = old["fy"][old["end"].index(end)]
        fresh = by_end.get(end)
        if end in legacy_labels:
            prior["extra"].setdefault("half", legacy_labels[end][1])
        if cadence.get(str(prior["fy"])) == "quarterly":
            # Conflicting new filing: undo the old balance-row relocation.
            # Do not guess if a normal quarter has since occupied that date.
            backup = prior["extra"].get("balanceSource")
            if backup:
                if end in doc["quarterly"]["end"] or not backup.get("transferred"):
                    return None, "conflicting-quarter-balance-source"
                original = deepcopy(backup)
                original["values"] = {
                    k: [prior["values"][k]] for k in original.pop("transferred")
                }
                restores.append(original)
            continue
        if not fresh:
            if prior["extra"].get("half") not in (1, 2):
                return None, "legacy-half-unconfirmed"
            by_end[end] = prior
            continue
        # Keep an entire existing period when the newer packet contradicts a
        # stored value or loses evidence. Never splice unsupported receipts.
        prior["extra"].setdefault("half", fresh["extra"]["half"])
        if fresh["values"] == prior["values"] or any(
            fresh["values"].get(k) != v for k, v in prior["values"].items()
        ):
            by_end[end] = prior
        elif "semiannual" in doc and prior["extra"].get("secPeriodReceipt"):
            # Additional, matching cells may have individual filing receipts.
            # Never lose the exact #1297 filing receipt while enriching a legacy row.
            fresh["extra"]["legacyPeriodReceipt"] = prior["extra"]["secPeriodReceipt"]
        elif prior["extra"].get("legacyPeriodReceipt"):
            fresh["extra"]["legacyPeriodReceipt"] = prior["extra"][
                "legacyPeriodReceipt"
            ]
        # New matching bulk cells may enrich an original published 6-K table.
        # Keep its per-cell published row and independent comparative evidence.
        if fresh is by_end.get(end) and prior["extra"].get("filedInterim"):
            fresh["extra"]["filedInterim"] = prior["extra"]["filedInterim"]
        if prior["extra"].get("balanceSource") and fresh is by_end.get(end):
            fresh["extra"]["balanceSource"] = prior["extra"]["balanceSource"]
    # If an old H1 was retained, do not publish a derived H2 against a
    # contradictory operand (or a number no longer justified in that H1).
    for row in by_end.values():
        receipt = row["extra"].get("secPeriodReceipt") or {}
        fields = receipt.get("fields", {})
        for name, proof in list(fields.items()):
            if proof["method"] != "annual-minus-H1":
                continue
            h = proof["h1"]
            actual = by_end.get(h["end"], {}).get("values", {}).get(name)
            expected = abs(h["raw"]) if name in sec.OUTFLOW_FIELDS else h["raw"]
            if actual != expected:
                del row["values"][name]
                del fields[name]
                receipt["concepts"].pop(name, None)
    by_end = {k: v for k, v in by_end.items() if v["values"]}
    section = fin.write_section([by_end[k] for k in sorted(by_end)], ext, False)
    out = dict(doc)
    if restores:
        raw, meta = fin.read_section(doc["quarterly"])
        labels = {
            e: (fy, fq)
            for e, fy, fq in zip(
                doc["quarterly"]["end"],
                doc["quarterly"]["fy"],
                doc["quarterly"]["fq"],
                strict=True,
            )
        }
        for block in restores:
            stored, _ = fin.read_section(block)
            raw.extend(stored)
            labels[block["end"][0]] = (block["fy"][0], block["fq"][0])
        for r in raw:
            r["fy"], r["fq"] = labels[r["end"]]
        out["quarterly"] = fin.write_section(
            sorted(raw, key=lambda r: r["end"]), meta, True
        )
    if section["end"]:
        out["halfYear"] = section
        out.pop("semiannual", None)
    elif old:
        out.pop("halfYear", None)
        out.pop("semiannual", None)
    out["reportingCadenceByYear"] = dict(sorted(cadence.items()))
    latest = max(cadence)
    # With new, conflicting interim results, an old H1 does not prove TODAY's
    # cadence. Keep the proved historical years; leave the current label unset.
    end = max((r["end"] for r in rows if str(r["fy"]) == latest), default="")
    if has_newer_fiscal_year(doc, latest) or (
        cadence[latest] == "half-year"
        and end
        and any(d > fin.parse_day(end) for d in conflicting_quarter_dates(doc))
    ):
        out.pop("reportingCadence", None)
    else:
        out["reportingCadence"] = cadence[latest]
    migrate_balance_rows(out)
    if out == doc:
        return None, "unchanged"
    return {
        **out,
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
    }, "filed-cadence"


def migrate_balance_rows(doc):
    """Remove only a balance-only stub whose cells are ALL proved at the same end.
    Preserve the original row including its source and any unknown metadata.
    """
    h, q = doc.get("halfYear"), doc.get("quarterly")
    if not h or not q:
        return
    balances = sec.INSTANT_FIELDS | {"totalDebt"}
    ends = {end: i for i, end in enumerate(h["end"])}
    annual = doc.get("annual") or {}
    closes = dict(zip(annual.get("end", ()), annual.get("fy", ()), strict=True))
    keep = []
    # Lazy copy: neither input file nor its stored proof is mutated.
    rows, extras = fin.read_section(deepcopy(h))
    by_end = {r["end"]: r for r in rows}
    for r in rows:
        r["fy"] = h["fy"][ends[r["end"]]]
    for i, end in enumerate(q["end"]):
        r = by_end.get(end)
        fy = r["fy"] if r else closes.get(end)
        vals = {k: v[i] for k, v in q["values"].items() if v[i] is not None}
        if (
            not vals
            or not vals.keys() <= balances
            or not fy
            or doc["reportingCadenceByYear"].get(str(fy)) != "half-year"
            or r
            and any(r["values"].get(k, v) != v for k, v in vals.items())
        ):
            keep.append(i)
            continue
        old_meta = select_rows(q, [i])
        old_meta["transferred"] = sorted(old_meta.pop("values").keys() & vals.keys())
        if not r:
            r = fin.period(
                end, {}, (q.get("src") or ["yahoo"] * len(q["end"]))[i], {"half": 2}
            )
            r["fy"] = fy
            by_end[end] = r
        for k, v in vals.items():
            r["values"].setdefault(k, v)
        r["extra"].setdefault("balanceSource", old_meta)
    if len(keep) != len(q["end"]):
        doc["halfYear"] = fin.write_section(
            [by_end[k] for k in sorted(by_end)], extras, False
        )
        doc["quarterly"] = select_rows(q, keep)


def preserve(doc, prior):
    if (
        not prior
        or doc.get("currency") != prior.get("currency")
        or not prior.get("reportingCadenceByYear")
    ):
        return
    for k in ("halfYear", "reportingCadence", "reportingCadenceByYear"):
        if k in prior:
            if (
                k == "halfYear"
                and "reportingCadenceByYear" in doc
                and doc["reportingCadenceByYear"] != prior.get("reportingCadenceByYear")
            ):
                continue
            if (
                k == "reportingCadence"
                and "reportingCadenceByYear" in doc
                and k not in doc
            ):
                continue  # deliberate unknown current cadence; retain the historical map
            doc.setdefault(k, prior[k])
    if doc.get("halfYear"):
        doc.pop("semiannual", None)
    migrate_balance_rows(doc)
