"""A verified presentation currency changes a series, not the exchange rate of stored cells.

No additional requests. A primary-source change notice is necessary because dual-unit
20-Fs often print convenience translations. Within each year all values come from one
consolidated accession. Per-share fields remain in their original currency history.
"""

from collections import defaultdict
from copy import deepcopy

import build_financials as fin
import foreign_period_review as review
import foreign_statements as foreign
import sec_ifrs


# Diageo specifically identifies the presentation currency and comparative
# re-presentation under IAS 21 in its Dec 2023 6-K: not a convenience translation.
NOTICES = {
    ("0000835403", "GBP", "USD"): (
        "0000835403-24-000006",
        "deo-20231231.htm",
        "2023-07-01",
    )
}
CASH = sec_ifrs.IFRS_BASIS.concepts
MONEY_FIELDS = tuple(k for k in CASH if k not in ("epsBasic", "epsDiluted"))


def receipt(cik, before, after):
    return NOTICES.get((str(cik).zfill(10), before, after))


def observations(payload, unit, today, filed_since=""):
    """Rows keyed by filing and exact duration. Ambiguous dimension/unit/values are not accepted."""
    years, halves, instants = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    tags_used = defaultdict(set)
    # Diageo labels ordinary equity holders as the parent on the face of the
    # statement. Accept that alternative tag only when the complete filed profit
    # attribution bridge independently proves no other parent-class claim.
    concepts = {name: CASH[name] for name in MONEY_FIELDS}
    concepts["revenue"] = (("Revenue", "primary"),)  # Sales before excise; do not substitute deo:NetSales.
    concepts.update(
        {
            key: ((tag, "primary"),)
            for key, tag in (
                (
                    "_ordinary",
                    "ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity",
                ),
                ("_profit", "ProfitLoss"),
                ("_minority", "ProfitLossAttributableToNoncontrollingInterests"),
            )
        }
    )
    for name, tags in concepts.items():
        for tag, role in tags:
            if role != "primary":
                continue
            values = payload.get("facts", {}).get("ifrs-full", {}).get(tag, {}).get("units", {}).get(unit, ())
            for p in values:
                if (
                    not isinstance(p, dict)
                    or any(p.get(k) is not None for k in ("dimensions", "segment", "scenario"))
                    or not (f := sec_ifrs._fact(p))
                    or not f.accn
                    or not fin.parse_day(f.filed)
                    or not max(filed_since, f.end.isoformat()) <= f.filed <= today.isoformat()
                ):
                    continue
                days = (f.end - f.start).days + 1 if f.start else 0
                if name in sec_ifrs.INSTANT_FIELDS and not days:
                    table = instants
                elif f.form in sec_ifrs.ANNUAL_FORMS and 350 <= days <= 380:
                    table = years
                elif f.form in sec_ifrs.INTERIM_FORMS and 165 <= days <= 200:
                    table = halves
                else:
                    continue
                key = f.end.isoformat(), f.accn, f.filed, f.start and f.start.isoformat()
                group = table[key]
                tags_used[(*key, name)].add(tag)
                n = abs(f.value) if name in sec_ifrs.OUTFLOW_FIELDS else f.value
                group[name] = n if name not in group or group[name] == n else None

    def coherent(table, annual):
        eligible = defaultdict(list)
        for (end, accn, filed, start), row in table.items():
            bridged = False
            if "netIncome" not in row and all(row.get(k) is not None for k in ("_ordinary", "_profit", "_minority")):
                if row["_ordinary"] == row["_profit"] - row["_minority"]:
                    row = {**row, "netIncome": row["_ordinary"]}
                    bridged = True
            if not all(row.get(k) is not None for k in ("revenue", "netIncome")):
                continue
            # The fiscal basis was verified for this issuer; never interpret six
            # months ended June as a distinct FY or a half-year ended December as Q2.
            if annual and not (start.endswith("07-01") and end.endswith("06-30")):
                continue
            if not annual and not (start.endswith("07-01") and end.endswith("12-31")):
                continue
            group = {
                k: v
                for k, v in (row | instants.get((end, accn, filed, None), {})).items()
                if v is not None and not k.startswith("_")
            }
            used = {}
            for k in group:
                slot = None if k in sec_ifrs.INSTANT_FIELDS else start
                src = "_ordinary" if k == "netIncome" and bridged else k
                used[k] = sorted(tags_used[end, accn, filed, slot, src])
            eligible[end].append((filed, accn, start, group, used, bridged))
        result = []
        for end in sorted(eligible):
            options = sorted(eligible[end], key=lambda r: r[:2], reverse=True)
            filed, accn, start, vals, used, bridged = options[0]
            # A later 20-F carries three income years but only two balance dates.
            # Use the richer single filing only if it reproduces every newer field.
            for of, oa, os, ov, ou, ob in options[1:]:
                if ov.keys() > vals.keys() and all(ov[k] == v for k, v in vals.items()):
                    filed, accn, start, vals, used, bridged = of, oa, os, ov, ou, ob
            result.append(
                fin.period(
                    end,
                    vals,
                    "sec",
                    {
                        "secEnd": end,
                        "secPeriodReceipt": {
                            "start": start,
                            "end": end,
                            "accn": accn,
                            "filed": filed,
                            "currency": unit,
                            "standard": "IFRS",
                            "scope": "consolidated, net income attributable to owners of parent",
                            "concepts": used,
                            **(
                                {
                                    "attributionCheck": "ordinary-holder profit equals filed ProfitLoss less filed minority profit"
                                }
                                if bridged
                                else {}
                            ),
                        },
                    },
                )
            )
        return result

    return coherent(years, True), coherent(halves, False)


def rebuild(doc, cik, facts, target, now):
    """The only accepted currency migration is one authorized and confirmed in an actual change notice."""
    old = doc.get("currency")
    permit = receipt(cik, old, target)
    if not permit or doc.get("symbol") != "DEO" or not fin.foreign_filer(doc):
        return None, "unverified-presentation-notice"
    if not foreign.same_payload(facts, str(cik).zfill(10)) or foreign.basis_of(doc) != sec_ifrs.IFRS_BASIS:
        return None, "issuer-or-standard-unconfirmed"
    basis = foreign.presentation(facts)
    if not basis or basis[:2] != (sec_ifrs.IFRS_BASIS, target):
        return None, "latest-presentation-unconfirmed"
    first = permit[-1]
    annual, halves = observations(facts, target, now.date(), first)
    # Comparative annuals rather than a one-period translated column. No join
    # of fields from separate filings; keep the complete prior series if any guard fails.
    if (
        len(annual) < fin.CURRENCY_MIN_YEARS
        or not all(
            350 <= fin.days_between(a["end"], b["end"]) <= 380 for a, b in zip(annual[-3:], annual[-2:], strict=False)
        )
        or annual[-1]["end"] < max(doc["annual"]["end"], default="")
        or not halves
        or (now.date() - fin.parse_day(annual[-1]["end"])).days > fin.CURRENCY_MAX_ANNUAL_AGE
        or not any(r["end"] <= first for r in annual)
        or not any(k in annual[-1]["values"] for k in ("totalAssets", "operatingCashFlow", "equity"))
    ):
        return None, "incomplete-filed-restated-currency-series"
    # As-of and overlap are separately protected: a fresh annual can have been
    # presented only in the new unit. Never require the vendor's quarterly data.
    if doc["quarterly"]["end"] and max(doc["quarterly"]["end"]) > halves[-1]["end"]:
        return None, "older-than-stored-interim"
    old_sec = fin.read_sections(doc)
    when = now.isoformat().replace("+00:00", "Z")
    accession, filename, since = permit
    proof_url = review.filed_url(cik, accession, filename)
    previous = {
        k: deepcopy(doc[k]) for k in ("annual", "quarterly", "secConcepts", "quality", "semiannual", "halfYear", "reportingCadence", "reportingCadenceByYear") if k in doc
    }
    clean = deepcopy(doc)
    clean["quality"]["issues"] = [
        issue for issue in clean["quality"].get("issues", ()) if issue not in {"currency-changed", "foreign-currency"}
    ]
    out = foreign.assemble(clean, {"extras": {"annual": {}, "quarterly": {}}}, annual, [], doc["symbol"], now)
    out["currency"] = target
    out["source"] = sec_ifrs.SOURCE
    out["secConcepts"] = {
        k: sorted({tag for a in annual for tag in a["extra"]["secPeriodReceipt"]["concepts"].get(k, ())})
        for k in MONEY_FIELDS
        if any(k in a["values"] for a in annual)
    }
    out["quarterly"] = {"end": [], "fy": [], "fq": [], "values": {}}
    for row in halves:
        row["fy"] = int(row["end"][:4]) + 1
    # A new currency starts a new lane; old half-years remain intact in previousSections.
    for key in ("halfYear", "reportingCadence", "reportingCadenceByYear"):
        out.pop(key, None)
    out["semiannual"] = fin.write_section(halves, {}, False)
    prior_rows = [i for i, day in enumerate(doc["annual"]["end"]) if day < annual[0]["end"]]
    earlier = deepcopy(doc.get("earlier") or [])
    if prior_rows:
        earlier.insert(
            0,
            {
                "standard": "ifrs",
                "currency": old,
                "changed": ["currency"],
                "annual": review.select_rows(doc["annual"], prior_rows),
            },
        )
    if earlier:
        out["earlier"] = earlier
    out["currencyHistory"] = [
        *(doc.get("currencyHistory") or []),
        {
            "from": old,
            "to": target,
            "effective": since,
            "confirmedAt": when,
            "accn": accession,
            "url": proof_url,
            "previousGeneratedAt": doc.get("generatedAt"),
            "previousSource": doc.get("source"),
            "revisions": deepcopy(old_sec["revisions"]),
            "previousAdrRatio": deepcopy(doc.get("adrRatio")),
            "previousSections": previous,
        },
    ]
    # Existing revisions were GBP. Do not apply them to USD values at the same date.
    revisions = out["quality"]["revisions"] = []
    for kind, rows in (("annual", annual), ("semiannual", halves)):
        old_section = doc.get(kind) or {"end": [], "values": {}}
        for r in rows:
            end = r["end"]
            i = old_section["end"].index(end) if end in old_section["end"] else None
            accn = r["extra"]["secPeriodReceipt"]["accn"]
            for name, value in r["values"].items():
                vals = old_section["values"].get(name)
                prev = vals[i] if i is not None and vals else None
                revisions.append(
                    {
                        **fin.revision(
                            review.CURRENCY_KIND,
                            kind,
                            end,
                            name,
                            prev,
                            value,
                            now.date().isoformat(),
                        ),
                        "accn": accn,
                        "source": review.filed_url(cik, accn),
                        "currency": target,
                        "oldCurrency": old,
                    }
                )
    return out, None


def update_halves(doc, cik, facts, now):
    """Refresh actual H1 flows in the same separate lane after the migration; no extra HTTP."""
    if (
        doc.get("symbol") != "DEO"
        or doc.get("currency") != "USD"
        or not receipt(cik, "GBP", "USD")
        or not doc.get("currencyHistory")
        or not foreign.same_payload(facts, str(cik).zfill(10))
    ):
        return None
    _, rows = observations(facts, "USD", now.date(), receipt(cik, "GBP", "USD")[-1])
    old = doc.get("semiannual") or {}
    if not rows or not set(old.get("end", ())) <= {r["end"] for r in rows}:
        return None
    for r in rows:
        r["fy"] = int(r["end"][:4]) + 1
    section = fin.write_section(rows, {}, False)
    if section == old:
        return None
    # Never erase a value simply because a newer packet omits its field.
    prior, _ = fin.read_section(old)
    by_end = {r["end"]: r for r in rows}
    if any(not set(r["values"]) <= set(by_end[r["end"]]["values"]) for r in prior):
        return None
    result = deepcopy(doc)
    result["semiannual"] = section
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    seen = {r["end"]: r["values"] for r in prior}
    for r in rows:
        for k, v in r["values"].items():
            was = seen.get(r["end"], {}).get(k)
            if was != v:
                result["quality"].setdefault("revisions", []).append(
                    {
                        **fin.revision(
                            review.CURRENCY_KIND,
                            "semiannual",
                            r["end"],
                            k,
                            was,
                            v,
                            now.date().isoformat(),
                        ),
                        "accn": r["extra"]["secPeriodReceipt"]["accn"],
                        "currency": "USD",
                        "oldCurrency": "USD",
                    }
                )
    return result


def preserve_archived_currency(previous, update):
    """A partial bulk packet must not delete the original GBP rows or per-share basis.
    Preserve each archived date that preceded the active USD series; permit newly
    documented older dates without allowing the older lane to relabel overlap.
    """
    if not update or previous.get("symbol") != "DEO" or not previous.get("currencyHistory"):
        return update
    old = (previous["currencyHistory"][-1] or {}).get("from")
    if not old or previous.get("currency") == old:
        return update
    blocks = deepcopy(update.get("earlier") or [])
    active = min(previous["annual"]["end"], default="")
    for block in previous.get("earlier") or []:
        if block.get("currency") != old:
            continue
        saved, extras = fin.read_section(block["annual"])
        saved = [r for r in saved if r["end"] < active]
        if not saved:
            continue
        candidate = next((b for b in blocks if (b["currency"], b["standard"]) == (old, block["standard"])), None)
        if not candidate:
            blocks.append(deepcopy(block))
        else:
            added, more = fin.read_section(candidate["annual"])
            joined = {r["end"]: r for r in added + saved}
            fiscal = {}
            for section in (candidate["annual"], block["annual"]):
                fiscal.update(zip(section["end"], section.get("fy", []), strict=False))
            for r in joined.values():
                r["fy"] = fiscal.get(r["end"]) or int(r["end"][:4])
            candidate["annual"] = fin.write_section([joined[k] for k in sorted(joined)], more | extras, False)
    blocks.sort(key=lambda b: max(b["annual"]["end"]), reverse=True)
    if blocks == previous.get("earlier"):
        return None
    return {**update, "earlier": blocks}
