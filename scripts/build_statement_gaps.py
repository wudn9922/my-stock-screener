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


# Blank documents are distinct from blank fields: do not invent a period or imply the company never filed.
MISSING_FILES = {
    "short-history": "已找到申報，但尚無足夠可核對的同期間財報數字",
    "no-cik": "SEC 名單找不到相符的發行人",
    "issuer-unverified": "SEC 發行人身分或上市代號尚未核實",
    "name-differs": "交易所和 SEC 的發行人名稱尚未核對一致",
    "investment-company": "投資公司另採專用口徑，數字尚未核實",
    "no-periodic-filing": "目前查到的申報清單沒有可採用的定期財報",
    "no-facts": "SEC 無可用結構化數字，不代表未申報",
    "no-us-gaap": "SEC 資料的會計科目或幣別尚未核實",
    "us-gaap-no-usable-facts": "SEC 美式會計數字尚無法確認期間",
    "ifrs-no-usable-facts": "SEC 國際準則數字尚無法確認期間",
    "no-recent-report": "僅找到較早的財報，近期資料尚未核實",
    "blank-check": "申報屬空殼公司，不能當作現行營運公司的歷史",
    "asset-backed": "申報屬資產證券化主體，不能當作現行公司財報",
    "bdc-no-pair": "投資總收入與營運淨資產變動尚未核對",
    "bdc-preserved": "新舊投資公司財報口徑不同，保留舊值",
    "registration-unverified": "註冊申報的公司、期間或財報數字尚未核實",
    "successor-unverified": "合併前後財報無法分開，不採用舊數字",
    "interim-unverified": "已查外國公司臨時申報，尚未核實單季合併財報",
    "fetch-error": "讀取 SEC 資料未完成，留待下次再查",
    "pending": "尚待查核這家公司的原始申報",
    "bank-reports": "銀行曾向 FDIC 申報，SEC 財報尚未核實",
    "bank-occ-reports": "銀行曾向美國貨幣監理署申報，財報未核實",
}
TEXTS.update({"file-" + code: msg for code, msg in MISSING_FILES.items()})


# Evidence of previously published bank reports, not an exclusion list. A new SEC
# file wins; a ticker alone (e.g. a later company that reuses it) is insufficient.
# Issuer filings: Bank OZK https://ir.ozk.com/static-files/658c7447-2668-48cd-94fb-fa8d00e1c485
# TowneBank https://s201.q4cdn.com/520199522/files/doc_financials/2025/q4/TOWN-2025-12-31-10K-FINAL.pdf
# Northeast Bank https://investor.northeastbank.com/static-files/c20982c7-1df0-4aaf-b4ab-34edc68f97f6
# FRBA https://s206.q4cdn.com/450111087/files/doc_downloads/2026/11/FRBA-10Q-Q32026.pdf
# HIFS https://www.hinghamsavings.com/assets/2026/11/Form-10-Q-Q32026.pdf
# RCBC https://investors.rivercitybank.com/static-files/cf1ef54f-5c62-466d-9277-a8dafa63f078
# SSBI https://www.summitstatebank.com/pdf/Form%2010Q%20June%202026%20FINAL.pdf
# ASBH https://ir.asbhawaii.com/financials/securities-filings/ (OCC, *not* FDIC)
BANK_REPORT_NAMES = {
    "NBN": ("northeast bank", "bank-reports"), "TOWN": ("towne bank", "bank-reports"),
    "OZK": ("bank ozk", "bank-reports"), "FRBA": ("first bank", "bank-reports"),
    "HIFS": ("hingham institution for savings", "bank-reports"), "RCBC": ("river city bank", "bank-reports"),
    "SSBI": ("summit state bank", "bank-reports"), "ASBH": ("american savings bank, n.a.", "bank-occ-reports"),
}


def missing_files(report, index):
    coverage = ((index.get(fin.SEC_NEW_FILES_KEY) or {}).get("files") or {})
    universe = read_json(report / "universe.json") or {}
    fields = universe.get("fields") or []
    if "symbol" not in fields:
        return {}
    result = {}
    for row in ((universe.get("markets") or {}).get("US") or {}).get("rows") or []:
        if not isinstance(row, list):
            continue
        entry = dict(zip(fields, row, strict=False))
        key = fin.financials_key(entry.get("symbol"))
        if not key or fin.market_of(key) != "US" or (report / "financials" / f"{key}.json").is_file():
            continue
        reason = (coverage.get(key) or {}).get("outcome")
        if (reason in {"no-cik", "issuer-unverified"} and key in BANK_REPORT_NAMES
                and str(entry.get("name") or "").strip().casefold() == BANK_REPORT_NAMES[key][0]):
            reason = BANK_REPORT_NAMES[key][1]
        result[key] = "file-" + (reason if reason in MISSING_FILES else "pending")
    return result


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
    if not any(isinstance(x, dict) for x in (known, files, (index.get(fin.SEC_NEW_FILES_KEY) or {}).get("files"))):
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
    for key, reason in missing_files(report, index).items():
        companies.setdefault(key, {})["missingFile"] = reason
    used = {code for value in companies.values() for code in (value.get("freq"), value.get("missingFile"), *value.get("gaps", ()))}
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
