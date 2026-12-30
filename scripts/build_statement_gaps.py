"""
docs/report/statement-gaps.json: why a US or foreign statement has a blank, for the financials page. Offline; reads the
two ledgers of financials/index.json (usSecGaps, foreignCoverage) and the foreign files that have gaps.

  {"version": 1, "asOf": newest ledger day, "texts": {code: Chinese reason}, "companies": {KEY: {"freq"?: code, "gaps"?:
   {code: [target]}}}}
  Fields are those of the statements, with one "eps" for a period that has neither EPS.
  target: "q:<end>[,<end>~<end>...]:<field>[,<field>...]" blank cells ("a:" annual; ~: every period from one to the
  other), "q:*:<field>" blank in the last 12 quarters / 10 years, "q:<end>/<end>" a period missing between two stored ones.
Only answered gaps are listed: a blank that no source was asked about yet has no reason and stays a plain blank.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys

import financials_audit as audit  # first: it adds atlas/scripts to the path
import build_financials as fin
from build_valuation_us import read_json, write_atomic
import foreign_statements as foreign
import sec_history_heal as history_heal
import recent_quarter_revenue as recent

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = "statement-gaps.json"
WAITING, SETTLED, HELD = "not-filed-yet", "source-has-none", "held"
SEMIANNUAL_PART = "semiannual-part"

# The audit's wording, except where that speaks to the site's owner instead of a reader
UNCONFIRMED = "SEC 的數字還不能確認"
TEXTS = {
    **{code: audit.US_GAPS[code] for code in fin.SEC_GAPS_NONE},
    **{code: text for text, code in recent.REASON_CODES.items()},
    **dict.fromkeys(fin.SEC_GAPS_HELD, UNCONFIRMED),
    WAITING: "等 SEC 更新",
    "filing-list-pending": "排隊核對申報清單與原件",
    "short-history": "剛上市，等 SEC 更新",
    "conflict": "公司可能重編過數字，還不能確認",
    "scope-changed": "公司換過申報項目，還不能確認",
    "share-basis": "股數基準不同，還不能確認",
    SETTLED: audit.FOREIGN_NONE,
    HELD: UNCONFIRMED,
    **dict.fromkeys(("currency-unconfirmed", "currency-ready", "currency-short-history"), "公司疑似換了財報幣別，還不能確認"),
    **dict.fromkeys(("quarters-exceed-year", "quarter-annual-mismatch"), "各季加總和全年對不起來，還不能確認"),
    # What SEC holds, not what the company does: VIPS and GMAB publish quarters in releases without data SEC can read.
    "semiannual": "SEC 只有這家公司的半年報數字，沒有單季",
    SEMIANNUAL_PART: "SEC 只有這家公司的半年報數字，單季不完整",
    "annual": "SEC 只有這家公司的年報數字，沒有單季",
}


def one_eps(codes):
    """{target: code} with "eps" for the periods without any EPS: the page shows the basic one when diluted is blank."""
    result = {target: code for target, code in codes.items() if not target.endswith((":epsBasic", ":epsDiluted"))}
    for short in "qa":
        blank = [{target.split(":")[1]: code for target, code in codes.items()
                  if target.startswith(f"{short}:") and target.endswith(name)} for name in (":epsDiluted", ":epsBasic")]
        for end in {*blank[0], *blank[1]}:
            found = [ends.get(end) or ends.get("*") for ends in blank]
            if all(found):
                result[f"{short}:{end}:eps"] = found[0] if end in blank[0] else found[1]
    return result


def listed(targets, document, recent=False):
    """Single targets, a whole column ("*") as the periods the gap search looked at."""
    found = []
    for target in history_heal.unpacked(targets, document):
        short, end, name = (*target.split(":"), None)[:3]
        kind = "quarterly" if short == "q" else "annual"
        ends = ((document or {}).get(kind) or {}).get("end") if end == "*" else None
        count = history_heal.AUDITED[kind][1] if recent else history_heal.WINDOW[kind]
        found += [f"{short}:{day}:{name}" for day in ends[-count:]] if ends else [target]
    return found


def foreign_gaps(document, entry, today):
    """{code: targets} of a foreign file. Its ledger only counts gaps, so they are found again in the file."""
    asked = entry.get("secAt")
    if not fin.parse_day(asked) or entry.get("state") not in ("none", "pending", "person"):
        return {}
    found = {}
    for target in listed(history_heal.gaps(document, recent=True), document, recent=True):
        if target.startswith("d:") or target.startswith("q:") and entry.get("freq") != "quarterly":
            continue
        end = target.split(":")[1].split("/")[-1]
        if end != "*" and end >= asked:
            continue
        young = end != "*" and "/" not in target and (today - fin.parse_day(end)).days <= foreign.FRESH_DAYS
        reason = entry.get("reason")
        code = ((reason if reason in TEXTS else HELD) if entry["state"] == "person"
                else WAITING if young and entry["state"] == "pending"
                else "no-company-facts" if reason == "no-facts" else SETTLED)
        found.setdefault(code, []).append(target)
    return found


def company(gaps, document, freq=None):
    codes = one_eps({target: code for code, targets in gaps.items() if code in TEXTS for target in listed(targets, document)})
    lists = {code: targets for code in sorted({*codes.values()})
             if (targets := history_heal.packed(sorted(target for target, given in codes.items() if given == code
                                                       and not target.startswith("d:")), document))}
    return {**({"freq": freq} if freq else {}), **({"gaps": lists} if lists else {})}


def build(report, today):
    """The lookup, or None when the ledgers cannot be read (the published file then stays)."""
    index = read_json(str(report / "financials/index.json"))
    if not isinstance(index, dict):
        return None
    us, abroad = index.get(fin.SEC_GAPS_KEY), index.get(fin.FOREIGN_COVERAGE_KEY)
    known = us.get("items") if isinstance(us, dict) else None
    files = abroad.get("files") if isinstance(abroad, dict) else None
    if not isinstance(known, dict) and not isinstance(files, dict):
        return None
    companies, days = {}, []
    ledger = index.get("recentRevenueGaps") or {}
    for key in sorted(set(known or {}) | set(ledger)):
        entry = (known or {}).get(key, {"gaps": {}})
        if isinstance(entry, dict) and isinstance(entry.get("gaps"), dict) and key not in (files or {}):
            state, doc = fin.load_document(str(report / "financials" / f"{key}.json"), key) if (
                entry["gaps"] or key in ledger) else ("", None)
            doc = doc if state == "ok" else None
            groups = dict(history_heal.verified_gap_groups(entry, doc))
            if doc:
                q = doc.get("quarterly") or {}
                for i in recent.targets(doc):
                    end = q["end"][i]
                    code = (ledger.get(key) or {}).get(end)
                    if code in recent.REASON_CODES.values():
                        groups.setdefault(code, []).append(f"q:{end}:revenue")
            companies[key] = company(groups, doc)
            days.append(entry.get("on"))
    for key, entry in (files or {}).items():
        if not isinstance(entry, dict):
            continue
        freq = entry.get("freq") if entry.get("freq") in ("semiannual", "annual") else None
        document = None
        if freq == "semiannual" or entry.get("gaps") or entry.get("state") == "person":
            state, document = fin.load_document(str(report / "financials" / f"{key}.json"), key)
            document = document if state == "ok" else None
        if freq == "semiannual" and document and any(
                map(foreign.has_profit, fin.read_sections(document)["quarterly"])):
            freq = SEMIANNUAL_PART
        companies[key] = company(foreign_gaps(document, entry, today) if document else {}, document, freq)
    companies = {key: value for key, value in sorted(companies.items()) if value}
    used = {code for value in companies.values() for code in (value.get("freq"), *value.get("gaps", ()))}
    days = [day for day in (*days, (abroad or {}).get("checkedOn")) if fin.parse_day(day)]
    return {"version": 1, "asOf": max(days, default=today.isoformat()),
            "texts": {code: text for code, text in TEXTS.items() if code in used}, "companies": companies}


def main():
    report = ROOT / "docs/report"
    try:
        result = build(report, datetime.now(timezone.utc).date())
    except Exception as error:  # noqa: BLE001 - an explanation must never cost the statements their publication
        print(f"::warning::Statement gap reasons not updated ({type(error).__name__}: {error})")
        return 0
    if result is None:
        print("Statement gap reasons: no ledger, previous file kept")
        return 0
    if result != read_json(str(report / OUTPUT)):
        write_atomic(str(report / OUTPUT), result)
    print(f"Statement gap reasons: {len(result['companies'])} companies, {(report / OUTPUT).stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
