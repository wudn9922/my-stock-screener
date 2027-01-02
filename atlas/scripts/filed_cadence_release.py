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
        if checked and now.date() - date.fromisoformat(checked) < timedelta(days=30):
            continue
        # Alternate priority for proven issuers/initial discovery so new releases and
        # the untouched tail both make progress under the same one-issuer slice.
        proven_before = bool(state.get(key, {}).get("provenInterim"))
        prefer_known = now.date().toordinal() % 2 == 0
        candidates.append(
            (
                proven_before != prefer_known,
                checked,
                -caps.get(key, 0),
                key,
                proven_before,
            )
        )
    for _, _, _, key, proven_before in sorted(candidates):
        ok, doc = fin.load_document(out / (key + ".json"), key)
        if ok != "ok" or not fin.foreign_filer(doc) or not doc["annual"]["end"]:
            continue
        if not due_interim(doc, now.date(), proven_before):
            continue
        cik = tickers[key]
        since = (now.date() - timedelta(days=2 * 366)).isoformat()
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
        reader = lane.Reader(sec, cik, raw)
        ends = set()
        for end in doc["annual"]["end"][-3:]:
            d = date.fromisoformat(end)
            for probe in (
                lane.announced.quarter_end(d, 6),
                lane.announced.quarter_end(d, -6),
            ):
                if since <= probe.isoformat() <= now.date().isoformat():
                    ends.add(probe)
        # Include quarter windows to detect true quarterly reporters (not H1/YTD).
        for ae in coverage.get("annual", {}):
            for months in (3, 9, -3, -9):
                probe = lane.announced.quarter_end(date.fromisoformat(ae), months)
                if since <= probe.isoformat() <= now.date().isoformat():
                    ends.add(probe)
        partial = False
        rank = int(state.get(key, {}).get("rank", 0))
        try:
            for number in dict.fromkeys([0, rank]):
                reader.round(
                    number,
                    sorted(ends, reverse=True),
                    collect_halves=True,
                    statement_doc=changed,
                )
        except lane.releases.OutOfBudget:
            # Use only already verified pairs, not absence of an unread exhibit.
            partial = True
        if reader.half_packets:
            bulk = archive.company_facts(cik) if archive else None
            result, why = halves.apply(
                changed,
                cik,
                combined(
                    changed, cik, bulk, reader.half_packets, coverage.get("annual")
                ),
                now,
                printed_h2_only=True,
            )
            changed = result or changed
        else:
            why = "no-unambiguous-tagged-6-K"
        projected, table_reasons = interim.project(
            changed,
            reader.statement_cells,
            coverage.get("annual", {}),
            now.date().isoformat(),
        )
        if projected:
            changed = projected
            why = "verified-statutory-interim"
        if changed != doc:
            lane.store(out, meta, key, changed, now.date())
        state[key] = {
            "checkedOn": now.date().isoformat(),
            "reason": "originals-not-fully-read-budget"
            if partial and not projected
            else why,
            "provenInterim": bool(projected) or proven_before,
            "rank": 0 if projected else (rank % 3) + 1,
            "tableReasons": table_reasons,
        }
        save()
        return
