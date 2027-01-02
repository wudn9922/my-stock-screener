"""Reuse a 6-K already requested by the release reader. No HTTP of its own."""

from copy import deepcopy

import build_financials as fin
import filed_interim_evidence as interim
import foreign_half_years as halves
import foreign_statements as foreign
import sec_ifrs
from filed_eps_xbrl import Inline


class Interim(Inline):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.context is not None and tag == "xbrli:instant":
            self.text_tag = (tag, dict(attrs), [])
        if self.context is not None and tag in ("xbrli:segment", "xbrli:scenario"):
            self.context["typed"] = True


def packet(body, cik, accn, filed):
    """Read only dated, unit-tagged, consolidated figures of the actual issuer."""
    out = {}
    if (
        not halves.ACC.fullmatch(accn)
        or not fin.parse_day(filed)
        or "ix:nonfraction" not in body.lower()
    ):
        return out
    parser = Interim(allow_plain=True)
    parser.feed(body)
    parser.close()
    tags = {
        f"{b.taxonomy}:{tag}": b
        for b in foreign.BASES.values()
        for tag in b.concept_names
    }
    for _, ref, name, uid, v in parser.rows:
        b = tags.get(name)
        c = parser.contexts.get(ref, {})
        u = parser.units.get(uid, {})
        if (
            not b
            or c.get("members")
            or c.get("typed")
            or c.get("identifier", "").zfill(10) != str(cik).zfill(10)
        ):
            continue
        unit = u.get("measure", [])
        if not unit and u.get("unitdenominator") == ["xbrli:shares"]:
            unit = [s + "/shares" for s in u.get("unitnumerator", [])]
        if len(unit) != 1 or not unit[0].startswith("iso4217:"):
            continue
        start = c.get("startdate")
        end = c.get("enddate") if start else c.get("instant")
        if (
            not end
            or not fin.parse_day(end)
            or end > filed
            or start
            and not fin.parse_day(start)
        ):
            continue
        point = {"end": end, "accn": accn, "filed": filed, "form": "6-K", "val": v}
        if start:
            point["start"] = start
        out.setdefault(b.taxonomy, {}).setdefault(name.split(":")[1], {"units": {}})[
            "units"
        ].setdefault(unit[0].split(":")[1], []).append(point)
    return out


def combined(doc, cik, source, items, annual_ends=None):
    """Use the same proof gate as ZIP; even the local FY anchor must have a SEC receipt."""
    facts = (
        deepcopy(source)
        if source and foreign.same_payload(source, str(cik).zfill(10))
        else {"cik": int(cik), "facts": {}}
    )
    if annual_ends:
        facts["_annualFilingEnds"] = annual_ends
    groups = facts["facts"]
    b = foreign.basis_of(doc)
    if b:
        section = doc["annual"]
        for i, p in enumerate(section.get("secPeriodReceipt", [])):
            if (
                not isinstance(p, dict)
                or p.get("currency") != doc["currency"]
                or p.get("end") != section["end"][i]
            ):
                continue
            # Stored receipts without positively identified form cannot supply a new annual fact.
            if p.get("form") not in b.annual_forms or p.get("standard") != (
                "IFRS" if b is sec_ifrs.IFRS_BASIS else "US GAAP"
            ):
                continue
            for k in sec_ifrs.EXISTENCE_FIELDS:
                tags = p.get("concepts", {}).get(k, [])
                vals = section["values"].get(k)
                if len(tags) != 1 or not vals or vals[i] is None:
                    continue
                f = {
                    "start": p["start"],
                    "end": p["end"],
                    "form": p["form"],
                    "filed": p["filed"],
                    "accn": p["accn"],
                    "val": vals[i],
                }
                groups.setdefault(b.taxonomy, {}).setdefault(tags[0], {"units": {}})[
                    "units"
                ].setdefault(doc["currency"], []).append(f)
    for supplement in items:
        for tax, tags in supplement.items():
            for tag, entry in tags.items():
                units = groups.setdefault(tax, {}).setdefault(tag, {"units": {}})[
                    "units"
                ]
                for unit, pts in entry["units"].items():
                    units.setdefault(unit, []).extend(pts)
    return facts


def annual_only(doc, ledger, annual_forms, forms, now):
    """Positive annual filings + complete EDGAR filing list with NO interim filing.
    A 6-K of unknown contents means unresolved, never proof of annual-only reporting.
    """
    known = dict(doc.get("reportingCadenceByYear") or {})
    for i, end in enumerate(doc["annual"]["end"]):
        year = str(doc["annual"]["fy"][i])
        if not i or year in known or end not in annual_forms or not ledger:
            continue
        start, until = ledger
        earlier = doc["annual"]["end"][i - 1]
        if (
            not 350 <= fin.days_between(earlier, end) <= 380
            or start > earlier
            or until < end
            or any(earlier < day <= end for day in forms)
        ):
            continue
        known[year] = "annual"
    if not known or known == doc.get("reportingCadenceByYear"):
        return doc
    result = {
        **doc,
        "reportingCadence": known[max(known)],
        "reportingCadenceByYear": dict(sorted(known.items())),
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
    }
    if halves.has_newer_fiscal_year(doc, max(known)):
        result.pop("reportingCadence", None)
    return result


def due_interim(doc, today, returning):
    """Before the first verified filing, focus on a real earnings gap. Afterwards look
    again when the next period can have ended. A balance-only row is not later earnings."""
    from datetime import timedelta

    for name, cadence_days in (("quarterly", 75), ("halfYear", 165)):
        secn = doc.get(name) or {}
        cutoff = (
            today - timedelta(days=cadence_days if returning else 225)
        ).isoformat()
        if any(
            end >= cutoff
            and any(
                i < len(col) and col[i] is not None
                for fld, col in secn.get("values", {}).items()
                if fld in ("netIncome", "operatingIncome")
            )
            for i, end in enumerate(secn.get("end", ()))
        ):
            return False
    return True


def issuer_candidates(raw, annual, today, state):
    """Discover documents in the filing windows, not just the largest filing.

    Rank complete filing days together. After a statutory table is found, visit
    the same reporting window in the previous year first. FY ends come only from
    filed annual reports; e.g. a June-year issuer's half-year ends in December.
    Quarter windows are still checked for genuine quarterly earnings.
    """
    from collections import defaultdict
    from datetime import date, timedelta

    import fill_foreign_release_quarters as lane

    first = today - timedelta(days=3 * 366 + 120)
    windows = set()
    for end in annual:
        d = fin.parse_day(end)
        if d is None:
            continue
        for offset in (-9, -6, -3, 3, 6, 9):
            probe = lane.announced.quarter_end(d, offset)
            if first <= probe <= today:
                windows.add((probe, abs(offset) == 6))
    days = defaultdict(list)
    for day, acc, size in raw:
        d = fin.parse_day(day)
        if (
            d
            and d <= today
            and halves.ACC.fullmatch(acc)
            and any(
                lane.FILED_DAYS[0] <= (d - end).days <= lane.FILED_DAYS[1]
                for end, _ in windows
            )
        ):
            days[d].append((day, acc, size))
    discovered = {
        date.fromisoformat(c["filed"])
        for c in state.get("cells", [])
        if c["field"] in interim.INCOME
    }

    def priority(d):
        gap = min((abs((p - d).days - 365) for p in discovered), default=999)
        is_half = any(
            half and lane.FILED_DAYS[0] <= (d - end).days <= lane.FILED_DAYS[1]
            for end, half in windows
        )
        return (
            gap > 9,
            gap if gap <= 9 else 0,
            not is_half,
            -max(x[2] for x in days[d]),
            -d.toordinal(),
        )

    for day in sorted(days, key=priority):
        # Siblings on the same filing date are all candidates, not just a winner.
        yield from sorted(days[day], key=lambda row: (-row[2], row[1]))


def preserves_values(before, after):
    """The 6-K append lane never relocates, clears or overwrites a saved number."""
    for name in ("annual", "quarterly", "semiannual", "halfYear"):
        old, new = before.get(name) or {}, after.get(name) or {}
        where = {end: i for i, end in enumerate(new.get("end", []))}
        for i, end in enumerate(old.get("end", [])):
            for field, column in old.get("values", {}).items():
                if column[i] is not None and (
                    end not in where
                    or field not in new.get("values", {})
                    or new["values"][field][where[end]] != column[i]
                ):
                    return False
    return True


def review_issuer(
    sec, cik, raw, doc, annual, asof, previous, *, archive=None, issuer_names=()
):
    """Production and offline entry point. Not a second HTTP budget.

    Retain only compact evidence and cursor (no HTML). A timeout during a
    document never marks it read. An unread filing or 404 is not proof of absence.
    """
    import re
    from datetime import timedelta

    import fill_foreign_release_quarters as lane

    since = (asof - timedelta(days=3 * 366 + 120)).isoformat()
    identity = [
        3,  # New basis policy; older discovery cursors lack companion evidence.
        str(int(cik)),
        doc.get("currency"),
        (foreign.basis_of(doc).taxonomy if foreign.basis_of(doc) else None),
    ]
    previous = previous if previous.get("identity") == identity else {}
    state = {
        "identity": identity,
        "done": {k: v for k, v in previous.get("done", {}).items() if v >= since},
        "cells": [c for c in previous.get("cells", []) if c["filed"] >= since],
        "unread": dict(previous.get("unread", {})),
    }
    pending = dict(previous.get("pending", {}))
    basis_pending = deepcopy(previous.get("basisPending", {}))
    # 404s re-enter discovery on a later sweep; don't retry the same unavailable
    # attachment every time we resume the next day.
    if (
        previous.get("complete")
        and previous.get("checkedOn", "") < (asof - timedelta(days=29)).isoformat()
    ):
        for acc in state["unread"]:
            state["done"].pop(acc, None)
        state["unread"].clear()
    for acc in list(state["unread"]):
        if acc not in state["done"] and acc not in pending:
            del state["unread"][acc]
    partial = False
    try:
        for filed, acc, _ in issuer_candidates(raw, annual, asof, state):
            if acc in state["done"]:
                continue
            prefix = f"/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
            if acc not in pending:
                page = sec.get_text("https://www.sec.gov" + prefix + acc + "-index.htm")
                if not page:
                    state["unread"][acc] = "directory-unavailable"
                pending[acc] = list(
                    dict.fromkeys(
                        path
                        for path, _ in lane.filing_documents(
                            page, interim_statement=True
                        )
                        if re.fullmatch(
                            re.escape(prefix) + r"[\w.-]+\.html?", path, re.IGNORECASE
                        )
                    )
                )
            while pending[acc]:
                path = pending[acc][0]
                body = sec.get_text("https://www.sec.gov" + path)
                if body:
                    name = path.rsplit("/", 1)[1]
                    # Parse the document's exact preparation basis once. This
                    # is the same qualification as interim.packet, before any
                    # unqualified companion candidates may be considered.
                    expected = interim.expected_standard(doc)
                    basis = interim.standard(body, distinguish_conflict=True)
                    cells = (
                        [
                            dict(c, standard=expected)
                            for c in interim.literal_cells(
                                body, acc, name, filed, doc, issuer_names=issuer_names
                            )
                        ]
                        if expected and basis == expected
                        else []
                    )
                    # An adjacent exhibit cannot supply an unqualified standard
                    # to the whole 6-K. Retain only small per-accession candidates
                    # and explicit declarations, until that accession is read.
                    candidates = basis_pending.setdefault(
                        acc, {"cells": [], "proofs": [], "conflict": []}
                    )
                    candidates["cells"] = [
                        c for c in candidates["cells"] if c["file"] != name
                    ]
                    candidates["proofs"] = [
                        p for p in candidates["proofs"] if p["file"] != name
                    ]
                    candidates["conflict"] = [
                        f for f in candidates.get("conflict", []) if f != name
                    ]
                    if basis is not None and basis != expected:
                        candidates["conflict"].append(name)
                    if (
                        basis is None
                        and expected
                        and re.search(
                            r"\b(?:half[- ]year|(?:six|6)[- ]months?|first half)\b",
                            lane.announced.cell_text(body),
                            re.IGNORECASE,
                        )
                    ):
                        candidates["cells"].extend(
                            interim.literal_cells(
                                body, acc, name, filed, doc, issuer_names=issuer_names
                            )
                        )
                    candidates["proofs"].extend(
                        interim.companion_basis(body, acc, name, filed)
                    )
                    if p := packet(body, cik, acc, filed):
                        # A bare inline USD/shares amount does not identify
                        # ordinary versus ADS; XBRL is only corroboration of
                        # the same period/field, never a shortcut to publication.
                        cells.extend(
                            interim.tagged_cells(body, cik, acc, name, filed, doc, p)
                        )
                    # Retry of one unavailable sibling can revisit already read
                    # exhibits. Replace their cache entries, never grow duplicates.
                    state["cells"] = [
                        c
                        for c in state["cells"]
                        if (c["accession"], c["file"]) != (acc, name)
                    ]
                    state["cells"].extend(cells)
                else:
                    state["unread"][acc] = "one-or-more-originals-unavailable"
                pending[acc].pop(0)
            candidates = basis_pending.pop(acc, {"cells": [], "proofs": []})
            if not candidates.get("conflict") and acc not in state["unread"]:
                state["cells"].extend(
                    interim.resolve_companion(
                        acc,
                        candidates["cells"],
                        candidates["proofs"],
                        state["cells"],
                        interim.expected_standard(doc),
                    )
                )
            del pending[acc]
            state["done"][acc] = filed
    except lane.releases.OutOfBudget:
        partial = True
    state["pending"] = pending
    state["basisPending"] = basis_pending
    state["complete"] = not partial
    state["checkedOn"] = asof.isoformat()
    # Don't project a partially read same-day sibling or miss contrary evidence
    # from subsequent attachments simply because the current request budget ends.
    projected, reasons = (
        (None, {"pending-filing-discovery": 1})
        if partial
        else interim.project(doc, state["cells"], annual, asof.isoformat())
    )
    state["tableReasons"] = reasons
    state["reason"] = (
        "originals-not-fully-read-budget"
        if partial
        else "verified-statutory-interim"
        if projected
        else "no-additional-proved-statutory-cell"
    )
    state["provenInterim"] = bool(projected) or bool(previous.get("provenInterim"))
    if projected is not None and not preserves_values(doc, projected):
        raise ValueError("statutory interim append would change a prior value")
    return projected, state


def review_spare(sec, report, out, ledger, save, now, *, archive=None):
    """One issuer from the remaining time/request budget of the existing 6-K job.
    No separate timer, client, network Companyfacts lookup or workflow.
    """
    import json
    from datetime import date, timedelta

    import fill_foreign_release_quarters as lane

    if sec.left() < lane.COMPANY_SECONDS or sec.budget - sec.requests < 3:
        return
    meta = json.loads((out / "index.json").read_text())
    tickers = (
        json.loads((report / "fundamentals/us-market-progress.json").read_text())
        if (report / "fundamentals/us-market-progress.json").exists()
        else {}
    )
    tickers = tickers.get("tickerMap") or {}
    state = ledger.setdefault("filedHalfYears", {})
    caps = lane.market_caps(report)
    candidates = []
    for key, info in (
        meta.get(fin.FOREIGN_COVERAGE_KEY, {}).get("files") or {}
    ).items():
        if info.get("state") == "person" or not tickers.get(key):
            continue
        checked = state.get(key, {}).get("checkedOn", "")
        if checked and now.date() - date.fromisoformat(checked) < timedelta(
            days=1 if state[key].get("complete") is False else 30
        ):
            continue
        # Alternate priority for proven issuers/initial discovery so new releases and
        # the untouched tail both make progress under the same one-issuer slice.
        proven_before = bool(state.get(key, {}).get("provenInterim"))
        prefer_known = now.date().toordinal() % 2 == 0
        # Reserve alternate existing visits for unfinished evidence. Merely
        # sorting by last checked would put hundreds of untouched issuers ahead
        # of every incomplete current/prior pair.
        resume_turn = now.date().toordinal() % 2 == 1
        candidates.append(
            (
                resume_turn != (state.get(key, {}).get("complete") is False),
                proven_before != prefer_known,
                checked,
                -caps.get(key, 0),
                key,
                proven_before,
            )
        )
    for _, _, _, _, key, proven_before in sorted(candidates):
        ok, doc = fin.load_document(out / (key + ".json"), key)
        if ok != "ok" or not fin.foreign_filer(doc) or not doc["annual"]["end"]:
            continue
        if state.get(key, {}).get("complete") is not False and not due_interim(
            doc, now.date(), proven_before
        ):
            continue
        cik = tickers[key]
        since = (now.date() - timedelta(days=3 * 366 + 120)).isoformat()
        coverage = {}
        raw = lane.announcements(sec, cik, since, coverage=coverage)
        if not coverage.get("bounds"):
            # An incomplete list is NOT proof of absence. Rotate instead of blocking the cohort.
            state[key] = {
                **state.get(key, {}),
                "checkedOn": now.date().isoformat(),
                "reason": "submissions-identity-or-coverage-unverified",
            }
            save()
            return
        changed = annual_only(
            doc,
            coverage.get("bounds"),
            coverage.get("annual", {}),
            coverage.get("interims", ()),
            now,
        )
        result, status = review_issuer(
            sec,
            cik,
            raw,
            changed,
            coverage.get("annual", {}),
            now.date(),
            state.get(key, {}),
            archive=archive,
            issuer_names=coverage.get("issuerNames", ()),
        )
        changed = result or changed
        if changed != doc:
            lane.store(out, meta, key, changed, now.date())
        state[key] = status
        save()
        return
