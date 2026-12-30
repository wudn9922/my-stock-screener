"""Consolidated monetary facts of foreign issuers only. No HTTP; the normal SEC archive is sufficient.

Never infer a unit from neighbouring periods or treat a loss/negative revenue as intrinsically wrong.
XBRL facts bind an accession, taxonomy, concepts, ISO currency and the exact interval. Reviewed
non-tagged 6-K disclosures can REFUTE a vendor period; they never supply an invented precise amount.
"""
import json
import math
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

import foreign_attribution as attribution
import sec_ifrs

KIND = "foreign-filing-basis"
TRADING = ("revenue", "grossProfit", "costOfRevenue")
OTHER = {"ifrs-full": ("EquityAndLiabilities", "RevenueAndOperatingIncome",
                       "InterestRevenueExpense", "FeeAndCommissionIncomeExpense"),
         "us-gaap": ("LiabilitiesAndStockholdersEquity",)}
FORMS = sec_ifrs.US_GAAP_ANNUAL_FORMS | sec_ifrs.US_GAAP_INTERIM_FORMS


@lru_cache
def untagged():
    """Small reviewed register of source disclosures without machine-readable 3-month XBRL."""
    return json.loads(Path(__file__).with_name("foreign_interim_receipts.json").read_text())


def foreign_doc(doc):
    return doc.get("market") == "US" and (doc.get("foreignReporter") or
                                          "foreign-filer" in (doc.get("quality") or {}).get("issues", ()))


def contradicted(disclosure, fields):
    """Only invalidate amounts the original contradicts; allow for its published rounding of revenue and margin."""
    rev = fields.get("revenue")
    reported, radius = disclosure["reportedRevenue"], disclosure["rounding"] / 2
    if rev is None or abs(rev - reported) <= radius:
        return set()
    result = {"revenue"}
    margin = disclosure.get("grossMarginPct")
    for name in disclosure["contradicts"]:
        held = fields.get(name)
        if name == "revenue" or held is None:
            continue
        if margin is not None:
            frac = (margin if name == "grossProfit" else 100 - margin) / 100
            # Half of a tenth of a percentage point and half a revenue reporting unit.
            lo = (reported - radius) * (frac - .0005)
            hi = (reported + radius) * (frac + .0005)
            if not lo <= held <= hi:
                result.add(name)
        elif name == "grossProfit" and fields.get("costOfRevenue") is not None and compatible(
                held, rev - fields["costOfRevenue"]):
            result.add(name)  # reproduces the proven-wrong vendor total minus its own cost
    return result


def compatible(a, b):
    return math.isclose(a, b, rel_tol=2e-6, abs_tol=1)


class Ledger:
    def __init__(self, payload, basis, currency):
        self.cik, self.basis, self.unit = str(payload.get("cik", "")), basis, currency
        block = (payload.get("facts") or {}).get(basis.taxonomy, {})
        self.names = {key: tuple(n for n, _ in names) for key, names in basis.concepts.items()}
        self.scope_tags = {n for n in block if "DiscontinuedOperation" in n and ("ProfitLoss" in n or "IncomeLoss" in n)}
        concepts = (set(OTHER[basis.taxonomy]) | self.scope_tags | set(attribution.concepts(basis.taxonomy))
                    | set().union(*map(set, self.names.values())))
        # (start, end, accession) -> unique consolidated facts; parallel contradictory facts are NOT evidence.
        self.rows, self.ends, self.filings = {}, defaultdict(set), {}
        self.forms = {}
        self.by_start, self.others = defaultdict(dict), defaultdict(list)
        for name in sorted(concepts):
            units = (block.get(name) or {}).get("units") or {}
            for unit, points in units.items():
                if unit == currency or not sec_ifrs.CURRENCY_UNIT.fullmatch(unit):
                    continue
                for p in points:
                    if (not isinstance(p, dict) or any(p.get(k) is not None for k in ("segment", "dimensions", "scenario"))
                            or not (f := sec_ifrs._fact(p)) or not f.accn or not f.start or f.form not in FORMS):
                        continue
                    self.others[f.start, name].append((f, unit))
            for p in units.get(currency, ()):
                if not isinstance(p, dict) or any(p.get(k) is not None for k in ("segment", "dimensions", "scenario")):
                    continue
                f = sec_ifrs._fact(p)
                if not f or not f.accn or not f.filed or f.form not in FORMS:
                    continue
                key = f.start, f.end, f.accn
                record = self.rows.setdefault(key, {})
                if name in record and record[name] != f.value:
                    record[name] = None
                else:
                    record[name] = f.value
                self.ends[f.end].add(key)
                self.filings[f.accn] = f.filed
                self.forms[f.accn] = f.form if self.forms.get(f.accn, f.form) == f.form else None
                if f.start:
                    self.by_start[f.start][key] = record

    def rows_for(self, end, frequency, instant=False):
        lengths = sec_ifrs.ANNUAL_DAYS if frequency == "annual" else sec_ifrs.QUARTER_DAYS
        return [(key, self.rows[key]) for key in sorted(self.ends.get(end, ()), key=lambda x: (str(x[0]), x[2]))
                if (not key[0] if instant else key[0] and lengths[0] <= (key[1] - key[0]).days <= lengths[1])]

    def receipt(self, keys, why, tag=None):
        accns = sorted({k[2] for k in keys})
        return {"why": why, "source": "SEC EDGAR companyfacts", "accessions": accns, "currency": self.unit,
                "taxonomy": self.basis.taxonomy, **({"concept": tag} if tag else {}),
                "contexts": sorted({f"{k[0] or 'instant'}/{k[1]}" for k in keys})}

    def income_identity(self, r, value):
        return any(compatible(value, r[cost] + r[gross]) for cost in self.names["costOfRevenue"]
                   for gross in self.names["grossProfit"] if r.get(cost) is not None and r.get(gross) is not None)

    def annual(self, end, current, banking):
        """Select specific contradictory cells only. Require original + comparative accession, not votes from rows."""
        durations, instants = self.rows_for(end, "annual"), self.rows_for(end, "annual", True)
        changes, certified_scale, unresolved = {}, {}, {}
        for field, recs in (("revenue", durations), ("totalAssets", instants)):
            old = current.get(field)
            if not old:
                continue
            proofs = defaultdict(set)
            for key, row in recs:
                names = self.names[field]
                for tag in names:
                    v = row.get(tag)
                    if not v or min(abs(v), abs(old)) * 100 > max(abs(v), abs(old)) or v * old <= 0:
                        continue
                    matched = (self.income_identity(row, v) if field == "revenue" else
                               row.get(OTHER[self.basis.taxonomy][0]) == v)
                    if matched:
                        proofs[v, tag].add(key)
            # A dramatic change from *another year* is never grounds for even a null. Record a same-period
            # unit contradiction only when it is present in independent filings of BOTH statement totals.
            for (v, tag), keys in proofs.items():
                oldkeys = [k for k, r in recs if any(r.get(n) == old for n in self.names[field])]
                if not oldkeys or not keys or not any(math.isclose(x, 1000, rel_tol=1e-10)
                                                       for x in (abs(old / v), abs(v / old))):
                    continue
                # The unconfirmed value must NOT have the chronology of the first genuine annual report.
                if min(self.filings[k[2]] for k in keys) < min(self.filings[k[2]] for k in oldkeys):
                    unresolved[field] = (old / v, self.receipt([*keys, *oldkeys], "conflicting-filed-unit", tag))
            choices = [(v, tag, keys) for (v, tag), keys in proofs.items() if len({k[2] for k in keys}) >= 2
                       and len({k[0] for k in keys}) == 1]
            # Also require the stored value to be actually reported on a conflicting concept/vintage.
            if len({v for v, _, _ in choices}) != 1 or not any(
                    old == r.get(n) for _, r in recs for n in self.names[field]):
                continue
            v, tag, keys = choices[0]
            # A later restatement can be large and real. If multiple filings also support old with the identity,
            # do not choose between contradictory bases.
            old_confirmed = {k[2] for k, r in recs if any(r.get(n) == old for n in self.names[field]) and
                             (self.income_identity(r, old) if field == "revenue" else
                              r.get(OTHER[self.basis.taxonomy][0]) == old)}
            unit_pair = any(math.isclose(x, 1000, rel_tol=1e-10) for x in (abs(old / v), abs(v / old)))
            # Do not reverse a corroborated original filing into a later thousand-scaled comparative.
            first = min((self.filings[k[2]] for k, r in recs if any(r.get(n) is not None
                        for n in self.names[field])), default=None)
            original_supports_old = any(self.filings[a] == first for a in old_confirmed)
            if original_supports_old or len(old_confirmed) >= 2 or (old_confirmed and not unit_pair):
                continue
            changes[field] = (v, self.receipt(keys, "repeated-filed-total-and-identity", tag))
            if math.isclose(abs(old / v), 1000, rel_tol=1e-10) or math.isclose(abs(v / old), 1000, rel_tol=1e-10):
                certified_scale[field] = (old / v, {k[2] for k in keys})

        if (not changes and set(unresolved) == {"revenue", "totalAssets"}
                and unresolved["revenue"][0] == unresolved["totalAssets"][0]):
            changes.update({field: (None, value[1]) for field, value in unresolved.items()})
        if "revenue" in certified_scale:
            # Costs and gross profit are the actual same-statement identity that proved a thousand-unit
            # revenue error. Require every individual component to have its own two agreeing filings too.
            factor, accns = certified_scale["revenue"]
            for name in ("costOfRevenue", "grossProfit"):
                old = current.get(name)
                if not old:
                    continue
                for tag in self.names[name]:
                    keys = [k for k, r in durations if k[2] in accns and r.get(tag) is not None
                            and math.isclose(old, r[tag] * factor, rel_tol=1e-10)]
                    if len({k[2] for k in keys}) >= 2 and len({self.rows[k][tag] for k in keys}) == 1:
                        changes[name] = (self.rows[keys[0]][tag], self.receipt(keys, "repeated-filed-unit", tag))
                        break
        # Only extend a verified thousand-unit correction within the same statement year when income AND assets
        # independently prove it. Each additional cell must itself be reported, unscaled, in BOTH accessions.
        if set(certified_scale) == {"revenue", "totalAssets"}:
            factor, accns = certified_scale["revenue"]
            other, balance_accns = certified_scale["totalAssets"]
            if factor == other and len(accns & balance_accns) >= 2:
                for name, old in current.items():
                    if not old or name in changes or name not in self.names or name in sec_ifrs.PER_SHARE_FIELDS:
                        continue
                    recs = instants if name in sec_ifrs.INSTANT_FIELDS else durations
                    for tag in self.names[name]:
                        keys = [k for k, r in recs if k[2] in accns & balance_accns and r.get(tag) is not None
                                and math.isclose(old, r[tag] * factor, rel_tol=1e-10)]
                        if len({k[2] for k in keys}) >= 2 and len({self.rows[k][tag] for k in keys}) == 1:
                            changes[name] = (self.rows[keys[0]][tag], self.receipt(keys, "repeated-filed-unit", tag))
                            break
        # Net interest + net commissions identify a BANK statement. A small fee/contract line alone isn't income.
        old = current.get("revenue")
        if banking and old and self.basis.taxonomy == "ifrs-full":
            alt = "RevenueAndOperatingIncome"
            backed = [(k, r[alt]) for k, r in durations if r.get(alt) and
                      (r.get("InterestRevenueExpense") or 0) > old > 0 and
                      (r.get("FeeAndCommissionIncomeExpense") or 0) > old and r[alt] > old * 100]
            partial = [k for k, r in durations if r.get("RevenueFromContractsWithCustomers") == old
                       and r.get(alt) and r[alt] > old * 100]
            if partial and backed:
                latest, v = max(backed, key=lambda x: (self.filings[x[0][2]], x[0][2]))
                peers = [k for k, w in backed if k[0] == latest[0] and math.isclose(v, w, rel_tol=.01)]
                if len({k[2] for k in peers}) >= 2:
                    changes["revenue"] = (v, self.receipt([*peers, *partial], "bank-total-not-contract-line", alt))
        return changes

    def exact_income_identity(self, row, value):
        return value is not None and any(row.get(c) is not None and row.get(g) is not None
                                         and value == row[c] + row[g]
                                         for c in self.names["costOfRevenue"] for g in self.names["grossProfit"])

    def archived_scale(self, end, current):
        """Retired ticker: no inferred/null replacements. Require the same two annual
        accessions to prove identical 1000x mismatches on BOTH income and balance sheets."""
        amounts = self.annual(end, current, banking=False)
        if any(field not in amounts for field in ("revenue", "totalAssets")):
            return {}
        if not all(amounts[f][0] is not None and current[f] == 1000 * amounts[f][0]
                   and amounts[f][1]["why"] == "repeated-filed-total-and-identity"
                   for f in ("revenue", "totalAssets")):
            return {}
        accessions = set(amounts["revenue"][1]["accessions"]) & set(amounts["totalAssets"][1]["accessions"])
        sales, assets = amounts["revenue"][0], amounts["totalAssets"][0]
        exact = {k[2] for k, row in self.rows_for(end, "annual")
                 if row.get(amounts["revenue"][1]["concept"]) == sales and self.exact_income_identity(row, sales)}
        annual = {k[2] for k, row in self.rows_for(end, "annual", instant=True)
                  if k[2] in accessions & exact and self.forms[k[2]] in self.basis.annual_forms
                  and row.get(amounts["totalAssets"][1]["concept"]) == assets
                  and row.get(OTHER[self.basis.taxonomy][0]) == assets}
        if len(annual) < 2:
            return {}
        return {f: (v, proof) for f, (v, proof) in amounts.items()
                if v is not None and current[f] == 1000 * v
                and len(annual.intersection(proof["accessions"])) >= 2}

    def following_recast(self, section, i, proof):
        """Do not compare a repaired annual total with a subsequently recast segment.
        Require a filed identity for each total and nonzero discontinued earnings in the later filing."""
        ends, values = section["end"], section["values"]["revenue"]
        if i + 1 == len(ends) or not values[i + 1]:
            return None
        end, after = map(date.fromisoformat, ends[i:i + 2])
        if not 340 <= (after - end).days <= 390:
            return None
        tag = proof["concept"]

        def statements(day):
            return {k[2]: row for k, row in self.rows_for(day, "annual")
                    if self.forms[k[2]] in self.basis.annual_forms and row.get(tag)
                    and self.exact_income_identity(row, row[tag])}

        base, following = statements(end), statements(after)
        selected = values[i + 1]
        if any(a in following and row[tag] == values[i] and following[a][tag] == selected
               for a, row in base.items()):
            return None  # already printed together: no need for a boundary
        first = [a for a in proof["accessions"] if a in following and following[a][tag] != selected]
        later = [a for a, row in following.items() if row[tag] == selected and
                 any(row.get(n) for n in self.scope_tags) and
                 any(self.filings[a] > self.filings[b] for b in first)]
        if later:
            return {"end": after.isoformat(), "value": selected, "accession": min(later),
                    "priorAccession": min(first)}
        return None

    def crossed(self, day, field, held):
        """Positive figures can be wrong too. Fingerprint the exact FY/YTD minus differently filed YTD.
        Different accession ALONE is not proof the vendor subtracted: require a materially restated
        earlier cumulative in the full-period filing or its explicit discontinued-operations context.
        """
        conflicts, mismatched_units = [], set()
        for k in self.ends.get(day, ()):
            start, _, a = k
            if not start or not 150 <= (day - start).days <= 380:
                continue
            row = self.rows[k]
            # Exact arithmetic from another currency is evidence to REFUSE the bridge, never to supply a value.
            for tag in self.names[field]:
                if row.get(tag) is None:
                    continue
                for f, unit in self.others.get((start, tag), ()):
                    if (not f.value or not 80 <= (day - f.end).days <= 100 or f.filed > self.filings[a]
                            or not compatible(held, row[tag] - f.value)):
                        continue
                    if any(p[1] == f.end and previous.get(tag) is not None and compatible(previous[tag], f.value)
                           for p, previous in self.by_start[start].items()):
                        continue  # both units show the same number; no evidence a wrong currency was used
                    conflicts.append((k, (start, f.end, f.accn), tag))
                    mismatched_units.add(unit)
            for p, prior in self.by_start[start].items():
                if p[2] == a or not 80 <= (day - p[1]).days <= 100:
                    continue
                if self.filings[p[2]] > self.filings[a]:
                    continue
                comparable = self.rows.get((start, p[1], a), {})
                for tag in self.names[field]:
                    if row.get(tag) is None or prior.get(tag) is None:
                        continue
                    if not compatible(held, row[tag] - prior[tag]):
                        continue
                    if ((comparable.get(tag) is not None and not compatible(comparable[tag], prior[tag])) or
                            any(row.get(n) or prior.get(n) for n in self.scope_tags)):
                        conflicts.append((k, p, tag))
        if conflicts:
            latest = max(self.filings[k[2]] for k, _, _ in conflicts)
            peers = [(k, p, tag) for k, p, tag in conflicts if self.filings[k[2]] == latest]
            keys = [k for k, _, _ in peers] + [p for _, p, _ in peers]
            proof = self.receipt(keys, "cross-currency-subtraction" if mismatched_units else
                                 "cross-vintage-or-perimeter-subtraction", "/".join(sorted({tag for _, _, tag in peers})))
            if mismatched_units:
                proof["incompatibleCurrencies"] = sorted(mismatched_units)
            return {k[2] for k, _, _ in peers}, proof

    def quarter(self, day, field, accessions):
        """Read an explicit quarter first; else subtract only two contiguous durations in ONE consolidated filing.
        Same concept means both use the same operational perimeter (no continuing/all concept substitution).
        If there is a discontinued-operation context, do not infer perimeter from taxonomy alone.
        """
        values = []
        for key, row in self.rows_for(day, "quarterly"):
            if key[2] not in accessions:
                continue
            for tag in self.names[field]:
                if row.get(tag) is not None:
                    values.append((self.filings[key[2]], row[tag], tag, [key]))
        if not values:
            for key in self.ends[day]:
                start, _, accn = key
                row = self.rows[key]
                if (accn not in accessions or not start or not 150 <= (day - start).days <= 380
                        or any(row.get(n) for n in self.scope_tags)):
                    continue
                for prev, earlier in self.by_start[start].items():
                    if prev[0] != start or prev[2] != accn or not 80 <= (day - prev[1]).days <= 100:
                        continue
                    if any(earlier.get(n) for n in self.scope_tags):
                        continue
                    for tag in self.names[field]:
                        if row.get(tag) is not None and earlier.get(tag) is not None:
                            values.append((self.filings[accn], row[tag] - earlier[tag], tag, [key, prev]))
        if values:
            latest = max(x[0] for x in values)
            usable = [x for x in values if x[0] == latest]
            if len({x[1] for x in usable}) == 1:
                _, val, tag, keys = usable[0]
                return val, self.receipt(keys, "reported-quarter" if len(keys) == 1 else "same-filing-ytd", tag)
        return None


def apply(document, payload, basis, cik, seen, *, fresh_seed=False, archived_attribution=False):
    """Mutate ONLY changed cells in the supplied document; return new revision objects. No neighbouring-period edits."""
    if not foreign_doc(document) or not basis or not isinstance(payload, dict) or not cik or not payload.get("cik"):
        return []
    if str(payload["cik"]).zfill(10) != str(cik).zfill(10) or not document.get("currency"):
        return []
    ledger = Ledger(payload, basis, document["currency"])
    if archived_attribution and not attribution.retired_issuer_matches(document, ledger):
        return []
    disclosures = {r["end"]: r for r in untagged() if r["cik"] == int(cik) and r["currency"] == ledger.unit}
    scope_receipts = [r for r in attribution.reviewed_statements() if r["cik"] == int(cik)
                      and r["currency"] == ledger.unit and r["taxonomy"] == basis.taxonomy]
    banking = "financial-sector-format" in document.get("quality", {}).get("issues", ())
    result = []
    for freq in ("annual", "quarterly"):
        section = document.get(freq, {})
        for i, end in enumerate(section.get("end", ())):
            day = date.fromisoformat(end)
            current = {k: v[i] for k, v in section.get("values", {}).items()}
            changes = {}
            if freq == "annual":
                changes = (ledger.archived_scale(day, current) if archived_attribution
                           else ledger.annual(day, current, banking))
            elif freq == "quarterly" and not archived_attribution:
                # An untagged vendor quarter is not presumed derived just because it is large or negative.
                # Require a contradicting direct disclosure, or a documented perimeter break PLUS unsupported
                # negative sales/cost and no comparably filed quarter. Leave legitimate negative financial income alone.
                discon = [k for k, row in ledger.rows_for(day, "annual") if any(row.get(n) for n in ledger.scope_tags)]
                source = (section.get("src") or ["yahoo"] * len(section["end"]))[i]
                components = (section.get("fieldSrc") or [None] * len(section["end"]))[i] or {}
                rev, cost = current.get("revenue"), current.get("costOfRevenue")
                evidence = disclosures.get(end)
                why = None
                contradicted_fields = contradicted(evidence, current) if evidence else set()
                if contradicted_fields:
                    why = {"why": "contradicted-untagged-quarter", "currency": ledger.unit,
                           "source": evidence["url"], "reportedRevenue": evidence["reportedRevenue"],
                           "rounding": evidence["rounding"], "basis": evidence["basis"]}
                elif discon and not banking and rev is not None and (rev < 0 or cost is not None and cost < 0):
                    why = ledger.receipt(discon, "annual-perimeter-changed-no-comparable-quarter")
                if why:
                    accessions = {evidence["accession"]} if contradicted_fields else {k[2] for k in discon}
                    for name in TRADING:
                        if components.get(name, source) == "sec" or current.get(name) is None:
                            continue
                        # For untagged disclosures only remove fields actually contradicted. For example a voyage
                        # operator's positive cost is not necessarily wrong; never derive a gross profit from it.
                        if contradicted_fields and name not in contradicted_fields:
                            continue
                        changes[name] = ledger.quarter(day, name, accessions) or (None, why)
                else:
                    for name, held in current.items():
                        if (held is None or name not in ledger.names or name in sec_ifrs.PER_SHARE_FIELDS
                                or name in sec_ifrs.INSTANT_FIELDS or name in sec_ifrs.OUTFLOW_FIELDS
                                or components.get(name, source) == "sec"):
                            continue
                        bad = ledger.crossed(day, name, held)
                        if bad:
                            changes[name] = ledger.quarter(day, name, bad[0]) or (None, bad[1])
            scope_field = "netIncome" if freq == "annual" else "revenue"
            actual_end = (section.get("secEnd") or [None] * len(section["end"]))[i] or end
            scope = attribution.decision(ledger, date.fromisoformat(actual_end), freq, current.get(scope_field), scope_receipts)
            if scope is not None and (scope_field not in changes or changes[scope_field][0] == scope[0]):
                changes[scope_field] = scope
            else:
                scope = None
            if fresh_seed and scope is None and scope_field not in changes:
                held = current.get(scope_field)
                verify = attribution.unproven_seed_parent if freq == "annual" else attribution.unproven_seed_sales
                pending = verify(ledger, date.fromisoformat(actual_end), held, scope_receipts)
                if pending:
                    section["values"][scope_field][i] = None
                    document.setdefault("quality", {}).setdefault("attributionPending", []).append(
                        {"field": scope_field, "period": freq, "end": end, "asFiled": held, **pending})
            for field, (new, proof) in changes.items():
                old = current.get(field)
                if old is None or new == old:
                    continue
                section["values"][field][i] = new
                row_src = (section.get("src") or ["yahoo"] * len(section["end"]))[i]
                field_src = (section.get("fieldSrc") or [None] * len(section["end"]))[i] or {}
                if new is not None and field_src.get(field, row_src) != "sec":
                    sources = section.setdefault("fieldSrc", [None] * len(section["end"]))
                    sources[i] = {**(sources[i] or {}), field: "sec"}
                if (field == "revenue" and freq == "annual" and archived_attribution
                        and proof["why"] == "repeated-filed-total-and-identity"):
                    boundary = ledger.following_recast(section, i, proof)
                    if boundary:
                        proof = {**proof, "followingRecast": boundary}
                        mark_before_recast(section, i, end, boundary, new)
                this_kind = attribution.KIND if field == scope_field and scope is not None else KIND
                result.append({"kind": this_kind, "period": freq, "end": end, "field": field,
                               "old": old, "new": new, "seen": seen, **proof})
    if result:
        history = document.setdefault("quality", {}).setdefault("revisions", [])
        known = {(r.get("period"), r.get("end"), r.get("field"), r.get("old"), r.get("new"), r.get("currency"))
                 for r in history if r.get("kind") in (KIND, attribution.KIND)}
        history.extend(r for r in result if (r["period"], r["end"], r["field"], r["old"], r["new"],
                                             r["currency"]) not in known)
    return result


def mark_before_recast(series, i, end, boundary, new):
    # Scope groups are the existing YoY gate for BOTH the financial page and screener.
    # Prefix the older side of this one boundary, preserving any existing finer distinctions.
    code = f"pre-recast:{end}"
    ends = series["end"]
    sales = series["values"]["revenue"]
    applicable = (i + 1 < len(ends) and ends[i + 1] == boundary["end"] and
                  sales[i] == new and sales[i + 1] == boundary["value"])
    marks = series.get("yearBasis")
    if not applicable and not marks:
        return
    if not marks:
        marks = series["yearBasis"] = [None] * len(ends)
    for j in range(i + 1):
        mark = dict(marks[j] or {})
        parts = (mark.pop("revenueScope", "") or "").split("|")
        scopes = [p for p in parts if p and p != code]
        if applicable:
            scopes.append(code)
        if scopes:
            mark["revenueScope"] = "|".join(sorted(scopes))
        marks[j] = mark or None


def retain(document, previous=None):
    """An ordinary Yahoo merge may replay the exact refuted number. Don't suppress a genuinely new value/source."""
    if not foreign_doc(document):
        return
    for r in (document.get("quality") or {}).get("revisions", ()):
        if r.get("kind") not in (KIND, attribution.KIND) or r.get("currency") != document.get("currency"):
            continue
        series = document.get(r["period"], {})
        if r["end"] not in series.get("end", ()):
            continue
        i = series["end"].index(r["end"])
        column = series.get("values", {}).get(r["field"])
        if column and column[i] == r["old"]:
            if r.get("kind") == KIND and r.get("new") is None:
                from filed_review_arbitration import independently_filed
                if independently_filed(series, i, r["field"], r["end"], r):
                    continue
            if r.get("kind") == attribution.KIND:
                have = set((document.get("quality") or {}).get("issues", ()))
                taxa = {sec_ifrs.IFRS_BASIS.code: "ifrs-full", sec_ifrs.US_GAAP_FOREIGN_BASIS.code: "us-gaap"}
                if any(code in have and r.get("taxonomy") != tax for code, tax in taxa.items()):
                    continue
                sources = series.setdefault("fieldSrc", [None] * len(series["end"]))
                sources[i] = {**(sources[i] or {}), r["field"]: "sec"}
            column[i] = r["new"]
        if r.get("field") == "revenue" and r.get("followingRecast") and column:
            mark_before_recast(series, i, r["end"], r["followingRecast"], r["new"])
    attribution.retain_pending(document, previous)
