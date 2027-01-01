"""Exact foreign-issuer EPS in the price's trading unit. Pure; never contacts SEC or estimates EPS."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
from fractions import Fraction
from math import isfinite

import foreign_eps_receipts as evidence
from foreign_annual_eps_gaps import gap_fill, receipt_still_on_basis

KIND = "foreign-filed-eps"
NAMES = ("epsBasic", "epsDiluted")
ANNUAL_FORMS = {"20-F", "40-F", "20-F/A", "40-F/A"}
TAGS = {"ifrs-full": ("BasicEarningsLossPerShare", "DilutedEarningsLossPerShare",
                      "ProfitLossAttributableToOwnersOfParent"),
        "us-gaap": ("EarningsPerShareBasic", "EarningsPerShareDiluted", "NetIncomeLoss")}
BANKS = {"SMFG", "MUFG", "MFG"}
RULE = "filed-foreign-eps-v1"


def url(cik, acc, exhibit):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{exhibit}"


def original(cik, acc):
    return url(cik, acc, acc + "-index.htm")


def number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def item(series, name, i):
    column = (series.get("values") or {}).get(name) or ()
    return column[i] if i < len(column) else None


def stamp_source(section, i, name):
    count = len(section["end"])
    overrides = ((section.get("fieldSrc") or [None] * count)[i] or {})
    if overrides.get(name, (section.get("src") or ["yahoo"] * count)[i]) != "sec":
        tags = section.setdefault("fieldSrc", [None] * count)
        tags[i] = {**(tags[i] or {}), name: "sec"}


def reject_unproven_writes(document, previous):
    """Where the terms of the listed unit changed over the years (periodScoped), no single factor turns a new SEC
    per-share amount into the quoted unit: it needs a per-field receipt, and until then the stored cell stays.
    Yahoo's EPS is already per quoted unit, and every other issuer keeps using its one settled factor.
    """
    if (not (previous.get("adrRatio") or {}).get("periodScoped") or previous.get("currency") != document.get("currency")
            or (previous.get("split") or {}).get("events", []) != (document.get("split") or {}).get("events", [])):
        return  # Yesterday's basis must not be reapplied over a new corporate action.
    for kind in ("annual", "quarterly"):
        old, new = previous.get(kind) or {}, document.get(kind) or {}
        indices = {e: i for i, e in enumerate(old.get("end") or [])}
        for i, end in enumerate(new.get("end") or []):
            sources = (new.get("fieldSrc") or [None] * len(new["end"]))[i] or {}
            stamps = (new.get("filedEps") or [None] * len(new["end"]))[i] or {}
            for field in NAMES:
                fresh = item(new, field, i)
                prior = item(old, field, indices[end]) if end in indices else None
                if (fresh is None or fresh == prior or sources.get(field, (new.get("src") or ["yahoo"])[i]) != "sec"
                        or (stamps.get(field) or {}).get("value") == fresh):
                    continue
                new["values"][field][i] = prior
                holds = new.setdefault("epsHeld", [None] * len(new["end"]))
                holds[i] = {**(holds[i] or {}), field: "listed-share-basis-unconfirmed"}


def protect(document, previous=None):
    """Only the superseded old value/blank, in the *same* currency, income and share basis.
    A genuinely new filing or corporate action is not silently stamped with an old receipt.
    """
    previous = previous or {}
    if not document.get("foreignReporter") or previous.get("currency", document.get("currency")) != document.get("currency"):
        return
    reject_unproven_writes(document, previous)
    records = {}
    for d in (previous, document):
        for r in (d.get("quality") or {}).get("revisions", ()):
            if r.get("kind") == KIND and r.get("currency") == document["currency"]:
                records[r["period"], r["end"], r["field"]] = r
    # Repair the parent numerator first, then test the per-share receipt on that income.
    for kind, end, field in sorted(records, key=lambda k: (k[0], k[1], k[2] != "netIncome", k[2])):
        r = records[kind, end, field]
        if not receipt_still_on_basis(document, r.get("filedEps") or {}):
            continue
        section = document.get(kind) or {}
        if field not in (*NAMES, "netIncome") or end not in (section.get("end") or ()):
            continue
        i = section["end"].index(end)
        if field in NAMES and item(section, "netIncome", i) != r["storedIncome"]:
            continue
        later = (document.get("split") or {}).get("events") or []
        if any(day > r["seen"] for day, _ in later):
            continue
        value = item(section, field, i)
        if value is None or value == r["old"]:
            section["values"].setdefault(field, [None] * len(section["end"]))[i] = r["new"]
            stamp_source(section, i, field)
        if field in NAMES and item(section, field, i) == r["new"] and r.get("filedEps"):
            tags = section.setdefault("filedEps", [None] * len(section["end"]))
            tags[i] = {**(tags[i] or {}), field: r["filedEps"]}
        revs = document.setdefault("quality", {}).setdefault("revisions", [])
        if r not in revs:
            revs.append(r)
    if records and document.get("symbol") in BANKS:
        bank_interims(document, evidence.CONTRACTS[document["symbol"]].cik)


def filed_facts(document, facts, cik, covers, reasons, today):
    """Require same SEC accession for class/period/currency/earnings/parent. A cover is not
    evidence that EPS was filed per ordinary share when a depositary or multi-class filer
    may be presenting per ADS/class; those need an explicitly identified printed unit.
    Skip all conflicts, unsupported split adjustments and ambiguous original/comparative data.
    """
    if not isinstance(facts, dict) or str(facts.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        reasons["no-local-companyfacts"] += 1
        return []
    result = []
    currency = document["currency"]
    for acc, cover in covers.items():
        if (cover.get("symbol") != document["symbol"] or cover.get("cik") != str(int(cik))
                or cover.get("accession") != acc or cover.get("underlying") not in {"direct", "ordinary"}
                or not number(cover.get("factor")) or cover["factor"] <= 0):
            continue
        if any(c.get("symbol") == cover["symbol"] and c.get("filed", "") > cover["filed"]
               and (c.get("underlying"), c.get("factor")) != (cover["underlying"], cover["factor"])
               for c in covers.values()):
            reasons["later-deposit-agreement-needs-reconciliation"] += 1
            continue
        # A historical R1 is not today's deposit agreement. Require a continuous
        # series of yearly, same-unit filed covers through the current reporting cycle.
        # Missing intermediate years or the latest original => preserve old values.
        try:
            dates = sorted({date.fromisoformat(c["filed"]) for c in covers.values()
                            if c.get("symbol") == cover["symbol"] and c.get("cik") == cover["cik"]
                            and c.get("filed", "") >= cover["filed"]})
            if (not dates or (date.fromisoformat(today) - dates[-1]).days > 400
                    or any((b-a).days > 460 for a, b in zip(dates, dates[1:], strict=False))):
                reasons["deposit-agreement-history-not-continuous"] += 1
                continue
        except (KeyError, ValueError, TypeError):
            reasons["deposit-agreement-history-not-continuous"] += 1
            continue
        for standard, (basic, diluted, income) in TAGS.items():
            block = (facts.get("facts") or {}).get(standard, {})
            groups = defaultdict(lambda: defaultdict(set))
            for k, unit in [(basic, currency + "/shares"), (diluted, currency + "/shares"), (income, currency),
                            ("NetIncomeLossAvailableToCommonStockholdersBasic", currency)]:
                for f in (block.get(k, {}).get("units") or {}).get(unit, ()):
                    if (f.get("accn") != acc or f.get("form") not in ANNUAL_FORMS or not number(f.get("val"))
                            or f.get("filed") != cover["filed"]):
                        continue
                    try:
                        days = (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
                    except (TypeError, ValueError, KeyError):
                        continue
                    kind = "quarterly" if 75 <= days <= 105 else "annual" if 350 <= days <= 380 else None
                    if kind is None:
                        continue  # Never treat YTD or six-month columns as single quarters.
                    groups[(kind, f["start"], f["end"])][k].add(f["val"])
            for (kind, start, end), cols in groups.items():
                if (end > cover["end"] or len(cols[income]) != 1 or any(len(v) > 1 for v in cols.values())
                        or any(e[0] > end for e in (document.get("split") or {}).get("events", ()))):
                    reasons["period-conflict-or-share-basis-unconfirmed"] += 1
                    continue
                for n, tag in enumerate((basic, diluted)):
                    if not cols[tag]:
                        continue
                    unit = (cover.get("printedUnits") or {}).get(f"{standard}:{tag.lower()}|{start}|{end}")
                    direct = cover["underlying"] == "direct" and cover["factor"] == 1
                    if unit not in {"ads", "ordinary"} and not direct:
                        reasons["printed-unit-not-established"] += 1
                        continue
                    factor = 1 if direct or unit == "ads" else cover["factor"]
                    amount = next(iter(cols[tag]))
                    result.append((standard, evidence.Column(acc, "R1.htm", end, next(iter(cols[income])),
                                  amount if n == 0 else None, amount if n == 1 else None, factor, kind,
                                  common=next(iter(cols["NetIncomeLossAvailableToCommonStockholdersBasic"]), None))))
    return result


# Match exact *reported* results, not a country/ticker heuristic. Other interim
# columns remain unknown, rather than being relabelled JP GAAP by assumption.
JUNE = {
    "SMFG": (376898, 501372, "0001193125-26-479073", "d840461d6k.htm"),
    "MUFG": (546068, 809427, "0001193125-26-336512", "d134420d6k.htm"),
    "MFG": (290521, 422909, "0001193125-26-324795", "d109978d6k.htm"),
}


def bank_interims(document, cik):
    """Keep the reported numbers visible, but do not feed unverified/cross-GAAP values
    into TTM, growth or price/earnings. Those consumers already honour yearBasis.
    """
    key = document["symbol"]
    if key not in JUNE:
        return
    q = document.get("quarterly") or {}
    ends = q.get("end") or []
    if not ends:
        return
    a, b, acc, exhibit = JUNE[key]
    for i, end in enumerate(ends):
        if not any(item(q, name, i) is not None for name in (*NAMES, "netIncome")):
            continue
        # A subsequent original can release only *our* cross-standard hold. Never
        # discard another writer's yearBasis reasons or borrow a prior year's EPS.
        stamped = ((q.get("filedEps") or [None]*len(ends))[i] or {}).get("epsDiluted") or {}
        earnings = item(q, "netIncome", i)
        if (stamped.get("standard") == evidence.CONTRACTS[key].standard and stamped.get("accn")
                and stamped.get("url") and stamped.get("currency") == document["currency"]
                and number(earnings) and number(stamped.get("income"))
                and abs(earnings - stamped["income"]) <= stamped.get("incomeRounding", 0)
                and number(stamped.get("value")) and stamped["value"] == item(q, "epsDiluted", i)):
            if q.get("yearBasis"):
                kept = {n: reason for n, reason in (q["yearBasis"][i] or {}).items()
                        if reason not in {"日本會計準則季報，不與 20-F 年度混算", "尚未核實季報與 20-F 的會計準則是否相同"}}
                q["yearBasis"][i] = kept or None
            q.setdefault("financialBasis", [None]*len(ends))[i] = {"standard": stamped["standard"], "source": stamped["url"]}
            continue
        matched = end in {"2025-06-30", "2026-06-30"} and item(q, "netIncome", i) == (
            a if end == "2025-06-30" else b) * 10**6
        basis = ("日本會計準則季報，不與 20-F 年度混算" if matched else "尚未核實季報與 20-F 的會計準則是否相同")
        marks = q.setdefault("yearBasis", [None] * len(ends))
        mark = dict(marks[i] or {})
        for name in ("netIncome", "epsDiluted"):
            mark.setdefault(name, basis)
        marks[i] = mark
        tags = q.setdefault("financialBasis", [None] * len(ends))
        tags[i] = {"standard": "jp-gaap", "source": url(cik, acc, exhibit)} if matched else {"standard": "unconfirmed"}


def review_originals(document, facts, cik, covers, today):
    """(new document or None, reasons). No hold guesses a ratio or alters a financial cell."""
    reasons = Counter()
    if document.get("market") != "US" or document.get("foreignReporter") is not True:
        return None, reasons
    key = document["symbol"]
    contract = evidence.CONTRACTS.get(key)
    if contract and (str(contract.cik) != str(cik).lstrip("0") or contract.currency != document["currency"]):
        return None, Counter({"issuer-or-currency-mismatch": 1})
    covers = {a: c for a, c in (covers or {}).items() if c.get("filed", "") <= today}
    # Receipts were audited at this end-of-year snapshot. Do not leak later restatements into historical replays.
    printed = [(contract.standard, col) for col in evidence.COLUMNS.get(key, ()) if today >= "2026-12-31"]
    # Updated filings must keep working after the finite list of reviewed receipts.
    # For the complex historical cases, never reinterpret an old dated printed column.
    manual_ends = {(c.end, c.kind) for _, c in printed}
    if covers:
        printed.extend((std, col) for std, col in filed_facts(document, facts, cik, covers, reasons, today)
                       if (col.end, col.kind) not in manual_ends)
    elif facts is None:
        reasons["no-local-companyfacts"] += 1
    if not printed:
        reasons["no-confirmed-filed-instrument-and-eps"] += 1
        return None, reasons
    copied = deepcopy(document)
    done = []
    for standard, col in printed:
        series = copied.get(col.kind) or {}
        if col.end not in (series.get("end") or ()):
            continue
        i = series["end"].index(col.end)
        is_reviewed = col in evidence.COLUMNS.get(key, ())
        old_income = item(series, "netIncome", i)
        source = url(cik, col.accession, col.exhibit) if is_reviewed else original(cik, col.accession)
        # The conflicting Japanese GAAP net income is independently identified in a 6-K.
        jp_net = key == "SMFG" and col.end == "2026-03-31" and old_income == 1582973000000
        if old_income is None or (abs(old_income - col.income) > col.rounding and not jp_net):
            reasons["income-or-accounting-standard-mismatch"] += 1
            continue
        # Neither this date nor these conversion factors authorize applying an unreviewed later split.
        if any(day > (today if not is_reviewed else "2026-12-31") for day, _ in (document.get("split") or {}).get("events", ())):
            reasons["later-share-action-unconfirmed"] += 1
            continue
        values = dict(zip(NAMES, (col.basic, col.diluted), strict=True))
        if jp_net:
            values = {"netIncome": col.income, **values}
        for field, raw in values.items():
            if raw is None:
                if key == "TV" and col.kind == "quarterly" and field == "epsDiluted":
                    marks = series.setdefault("yearBasis", [None] * len(series["end"]))
                    marks[i] = {**(marks[i] or {}), "epsDiluted": "該季公告只揭露基本每股盈餘，稀釋口徑未確認"}
                reasons["no-printed-" + field] += 1
                continue
            old = item(series, field, i)
            new = raw if field == "netIncome" else round(raw * col.factor, 4)
            # For an XBRL sign reversal, common numerator is required. A reviewed original may
            # explicitly identify the per-common class and income (GFL preferred allocation).
            if field in NAMES and not is_reviewed and ((old and old * new < 0) or new * col.income < 0):
                if col.common is None or new * col.common <= 0:
                    reasons["common-numerator-not-established"] += 1
                    continue
            if field in NAMES:
                # Do not silently choose between different restatements of the same period.
                index = 0 if field == "epsBasic" else 1
                candidates = {round((c.basic, c.diluted)[index] * c.factor, 4)
                              for tax, c in printed if c.kind == col.kind and c.end == col.end
                              and (c.basic, c.diluted)[index] is not None and tax == standard and c.income == col.income}
                if len(candidates) != 1:
                    reasons["conflicting-filed-columns"] += 1
                    continue
                # Even if a pre-existing vendor number already matches, the filed EPS and
                # its exact parent-income anchor are now identified. Preserve their provenance.
                stamp_source(series, i, field)
                if old_income == col.income:
                    stamp_source(series, i, "netIncome")
                tags = series.setdefault("filedEps", [None] * len(series["end"]))
                fr = Fraction(str(col.factor))
                tags[i] = {**(tags[i] or {}), field: {"accn": col.accession, "url": source, "standard": standard,
                           "currency": copied["currency"], "amount": raw, "multiplier": [fr.numerator, fr.denominator],
                           "basisThrough": "2026-12-31" if is_reviewed else covers[col.accession]["filed"],
                           "income": col.income, "incomeRounding": col.rounding, "value": new}}
            if old == new:
                continue
            series["values"].setdefault(field, [None] * len(series["end"]))[i] = new
            stamp_source(series, i, field)
            receipt = {"kind": KIND, "period": col.kind, "end": col.end, "field": field, "old": old,
                       "new": new, "seen": today, "accn": col.accession, "url": source, "taxonomy": standard,
                       "currency": document["currency"], "storedIncome": item(series, "netIncome", i),
                       "reported": raw, "effectiveMultiplier": col.factor, "cik": str(cik)}
            if field in NAMES:
                receipt["filedEps"] = dict(tags[i][field])
            if jp_net:
                receipt["priorBasisUrl"] = url(cik, "0001193125-26-281738", "d116094d6k.htm")
            if col.common is not None:
                receipt["commonIncome"] = col.common
            done.append(receipt)
    if done or (contract and any((r.get("kind"), r.get("cik")) == (KIND, str(cik))
                                 for r in (document.get("quality") or {}).get("revisions", ()))):
        bank_interims(copied, cik)
    if not done:
        if contract and any((x or {}).get("epsDiluted") for x in (copied.get("annual") or {}).get("filedEps") or []):
            previous = copied.get("adrRatio") or {}
            if previous.get("epsFactor") == contract.current and not previous.get("proof"):
                # Same numeric ratio as before. Identify a direct common share correctly
                # without replacing any old BABA split treatment or re-scaling a value.
                copied["adrRatio"] = {**previous, "underlying": contract.underlying,
                                      "proof": url(cik, contract.accession, contract.exhibit)}
        return (None if copied == document else copied), reasons
    quality = copied.setdefault("quality", {})
    quality.setdefault("revisions", []).extend(done)
    if contract:
        old = copied.get("adrRatio")
        source = url(cik, contract.accession, contract.exhibit)
        if not isinstance(old, dict) or old.get("proof") != source:
            ratio = {"epsFactor": contract.current, "basis": "filed-period" if key not in {"CNI", "GFL", "TIGO", "ASML", "TSM"} else "ADR",
                     "periodScoped": key not in {"CNI", "GFL", "TIGO", "ASML", "TSM"}, "proof": source,
                     "underlying": contract.underlying, "derivedAt": today}
            if contract.action:
                acc, exhibit = contract.action.split("/")
                ratio["actionProof"] = url(cik, acc, exhibit)
            copied["adrRatio"] = ratio
            # Old ratio is retained with the dated receipt; a rate change is not a global rescale.
            done[0]["oldAdrRatio"] = old
            done[0]["newAdrRatio"] = ratio
    else:
        verified = [c for c in covers.values() if any(r["accn"] == c["accession"] for r in done)]
        if verified:
            chosen = max(verified, key=lambda c: (c["filed"], c["accession"]))
            # Only publish a document-level trading unit from the latest unambiguous
            # audited cover. Historical conversions remain bound to their accession.
            if len({(c["underlying"], c["factor"]) for c in covers.values() if c["filed"] >= chosen["filed"]}) == 1:
                old = copied.get("adrRatio")
                ratio = {"basis": "filed-period", "periodScoped": True, "epsFactor": chosen["factor"],
                         "proof": url(cik, chosen["accession"], "R1.htm"), "underlying": chosen["underlying"],
                         "derivedAt": today}
                copied["adrRatio"] = ratio
                done[0]["oldAdrRatio"], done[0]["newAdrRatio"] = old, ratio
    return copied, reasons

def review(document, facts, cik, covers, today, *, annual_holds=None):
    """Reconcile the original receipts first, then fill *only* independently proven annual gaps."""
    updated, reasons = review_originals(document, facts, cik, covers, today)
    if document.get("market") != "US" or document.get("foreignReporter") is not True:
        return updated, reasons
    filled, held = gap_fill(updated or document, facts, cik, covers, today, TAGS)
    if annual_holds is not None:
        annual_holds.update(held)
    reasons.update(held.values())
    return filled or updated, reasons
