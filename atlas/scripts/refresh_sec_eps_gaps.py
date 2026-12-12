"""Supplement the normal refresh, never replace it. Frames suggest fiscal ends, not EPS."""
from calendar import monthrange
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import time

import build_financials as fin
from build_valuation_us import read_json, write_atomic
import sec_client
import sec_merge
import sec_parse

# Separate from both Yahoo's time budget and the manually reviewed 8-K writer.
MAX_FACTS = 32
BUDGET_SECONDS = 90
CHECKED = "secGapCheckedAt"
EPS = ("epsBasic", "epsDiluted")
FIELDS = ("revenue", "netIncome", "dilutedShares", *EPS)


def holes(document):
    """SEC periods with neither EPS field; Q4 retains its separate manual gate."""
    for kind, limit in (("quarterly", 20), ("annual", 10)):
        series = document.get(kind)
        if not series:
            continue
        count = len(series["end"])
        for i in range(count - 1, max(-1, count - limit - 1), -1):
            if kind == "quarterly" and series["fq"][i] not in (1, 2, 3):
                continue
            if (series.get("src", ["yahoo"] * count)[i] == "sec"
                    and series["values"].get("dilutedShares", [None] * count)[i]
                    and all(series["values"].get(key, [None] * count)[i] is None for key in EPS)
                    and all(series["values"].get(key, [None] * count)[i] is not None for key in FIELDS[:2])):
                yield kind, i


def near_month_end(end):
    day = fin.parse_day(end)
    return monthrange(day.year, day.month)[1] - day.day <= fin.SAME_PERIOD_DAYS


def candidates(frames, index, out, turnover, today):
    """Rotate independent checks; prefer new quarters but reserve 1 in 4 for historical gaps."""
    if not isinstance(frames, dict) or frames.get("version") != 1 or not fin.parse_day(frames.get("asOf")):
        return []
    if not 0 <= (today - fin.parse_day(frames["asOf"])).days <= 7:
        return []
    latest, older = [], []
    for raw in frames.get("rows") or []:
        if not isinstance(raw, list) or len(raw) != len(frames.get("fields") or []):
            continue
        row = dict(zip(frames["fields"], raw, strict=True))
        key, cik, end = row.get("symbol"), row.get("cik"), row.get("qEnd")
        if not isinstance(key, str):
            continue
        item = index["items"].get(key)
        if (key not in turnover or key in fin.FOREIGN_MANUAL or fin.financials_key(key) != key
                or not item or item.get("market") != "US" or item.get("currency") != "USD"
                or not isinstance(cik, int) or isinstance(cik, bool) or cik <= 0 or row.get("f")
                or not fin.parse_day(end) or not 0 <= (today - fin.parse_day(end)).days <= 150):
            continue
        checked = fin.parse_day(item.get(CHECKED))
        state, doc = fin.load_document(out / (key + ".json"), key)
        if state != "ok" or not eligible(doc, key):
            continue
        quarter = doc.get("quarterly") or {}
        if (not quarter.get("end") or not quarter.get("fq")
                or len(quarter["fq"]) != len(quarter["end"])
                or not isinstance(quarter.get("fy", [None])[-1], int)):
            continue
        # One contiguous 10-Q only. An SEC end published since the last
        # historical scan should not have to wait out the historical interval.
        new = (quarter.get("src") and quarter["src"][-1] == "sec"
               and all((quarter["values"].get(k) or [None])[-1] is not None
                       for k in ("epsDiluted", "dilutedShares", "revenue", "netIncome"))
               and near_month_end(end)
               and quarter["fq"][-1] in (1, 2, 4)
               and 80 <= fin.days_between(quarter["end"][-1], end) <= 100)
        if checked and (today - checked).days < (7 if new else 90):
            continue
        if new or any(holes(doc)):
            (latest if new else older).append((checked or datetime.min.date(), -int(end[:7].replace("-", "")),
                                               -turnover[key], key, sec_client.cik10(cik), end))
    return [row[3:] for row in fin.interleave(sorted(latest), sorted(older), 0.25)]


def eligible(doc, key):
    return (doc.get("symbol") == key and doc.get("market") == "US" and doc.get("currency") == "USD"
            and isinstance(doc.get("quality"), dict) and not fin.foreign_filer(doc)
            and not doc.get("adrRatio") and not doc.get("currencyHistory")
            and "split-check-pending" not in (doc.get("quality", {}).get("issues") or []))


def evidence(facts, parsed, kind, row, fy, fq, today):
    """Require one original filing, one duration, and directly reported whole-company EPS."""
    end = row["end"]
    annual = kind == "annual"
    form, fp = ("10-K", "FY") if annual else ("10-Q", f"Q{fq}")
    concepts = parsed.period_concepts[kind, end]
    matches = None
    for name in FIELDS:
        tags = concepts.get(name, [])
        value = row["values"].get(name)
        if (len(tags) != 1 or tags[0] in sec_parse.CONTINUING_CONCEPTS or value is None
                or (name in EPS and abs(value) >= 1000) or (name == "dilutedShares" and value <= 0)):
            return None
        unit = sec_parse.FIELD_UNITS[name]
        records = facts["facts"]["us-gaap"][tags[0]]["units"][unit]
        found = set()
        for r in records:
            if (r.get("end") != end or r.get("form") != form or r.get("fp") != fp or r.get("fy") != fy
                    or not fin.parse_day(r.get("start")) or not fin.parse_day(r.get("filed"))
                    or not end <= r["filed"] <= today or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn") or "")):
                continue
            days = fin.days_between(r["start"], end) + 1
            if not (350 <= days <= 380 if annual else 80 <= days <= 100):
                continue
            if r.get("val") != value:  # conflicting original facts are not a basis for automatic edits
                return None
            found.add((r["accn"], r["filed"], r["start"]))
        matches = found if matches is None else matches & found
    if len(matches) != 1:
        return None
    accession, filed, start = matches.pop()
    return dict(cik=parsed.cik, accession=accession, filed=filed, start=start, end=end, form=form)


def repair(doc, key, cik, end, facts, now):
    """Preserve stored rows/overlays verbatim except proven empty SEC EPS cells."""
    if not eligible(doc, key) or not facts:
        return None
    stored = fin.read_sections(doc)
    parsed = sec_parse.extract_periods(facts, sec_merge.reference_from_document(doc))
    if parsed.skip or parsed.cik != cik or "foreign-filer" in parsed.issues:
        return None
    current = {kind: {p["end"]: p for p in getattr(parsed, kind)} for kind in ("annual", "quarterly")}
    result = deepcopy(doc)
    today = now.date().isoformat()
    last_split = max((day for day, _ in stored["events"]), default="")
    changed = set()
    for kind, i in holes(doc):
        series = result[kind]
        prior = stored[kind][i]
        extra = prior["extra"]
        actual = extra.get("secEnd") or prior["end"]
        row = current[kind].get(actual)
        if (not row or actual < last_split or prior["end"] != series["end"][i] or extra.get("epsQuality")
                or extra.get("secKeepAsReported") or extra.get("secRestatementIssues")
                or any((extra.get("fieldSrc") or {}).get(k, "sec") != "sec" for k in FIELDS)
                or not prior["values"].get("dilutedShares")
                or any(prior["values"][name] != row["values"].get(name)
                       for name in FIELDS[:3] if name in prior["values"])):
            continue
        receipt = evidence(facts, parsed, kind, row, series["fy"][i],
                           series["fq"][i] if kind == "quarterly" else None, today)
        if not receipt:
            continue
        for name in EPS:
            series["values"].setdefault(name, [None] * len(series["end"]))[i] = row["values"][name]
        series.setdefault("epsFiling", [None] * len(series["end"]))[i] = receipt
        changed.add((kind, actual))

    q = result["quarterly"]
    previous = stored["quarterly"][-1]
    anchor = previous["extra"].get("secEnd") or previous["end"]
    prior = current["quarterly"].get(anchor)
    new = current["quarterly"].get(end)
    # Allow a single missing quarter, not a restatement of earlier periods.
    # A later Yahoo month-end label must also fall inside the normal merge window.
    if (new and prior and max(current["quarterly"]) == end and anchor >= last_split
            and previous["src"] == "sec" and q["fq"][-1] in (1, 2, 4)
            and 80 <= fin.days_between(anchor, end) <= 100
            and near_month_end(end)
            and all(previous["values"].get(k) is not None and previous["values"][k] == prior["values"].get(k)
                    for k in ("revenue", "netIncome", "epsDiluted", "dilutedShares"))
            and not fin.share_jump([[previous, new]])):
        fy, fq = q["fy"][-1] + int(q["fq"][-1] == 4), q["fq"][-1] % 4 + 1
        receipt = evidence(facts, parsed, "quarterly", new, fy, fq, today)
        if receipt and fin.days_between(anchor, receipt["start"]) == 1:
            n = len(q["end"])
            values = q["values"]
            for name in set(values) | set(new["values"]):
                values.setdefault(name, [None] * n).append(new["values"].get(name))
            columns = {**new["extra"], "end": end, "fy": fy, "fq": fq, "src": "sec", "epsFiling": receipt}
            for name in columns:
                q.setdefault(name, [None] * n)
            for name, column in q.items():
                if isinstance(column, list) and len(column) == n:
                    column.append(columns.get(name))
            grade = result["quality"]
            grade["quarters"] = n + 1
            added = sorted(parsed.period_issues["quarterly", end])
            if new["values"].get("equity", 1) <= 0:
                added.append("negative-equity")
            grade["issues"] = list(dict.fromkeys(grade["issues"] + added))
            changed.add(("quarterly", end))
    if not changed:
        return None
    concepts = result.setdefault("secConcepts", {})
    for identity in sorted(changed):
        for field, tags in parsed.period_concepts[identity].items():
            if field in EPS or identity == ("quarterly", end):
                concepts[field] = sorted(set(concepts.get(field, [])) | set(tags))
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    fin.read_sections(result)
    return result


def run(report, out, now, client, clock=time.monotonic):
    start = clock()
    state, index = sec_merge.read_index(out)
    if state != "ok":
        return 0, 0
    turnover = {fin.financials_key(key): volume or 0 for key, volume in
                fin.universe_rows(read_json(report / "universe.json"), "US")}
    queue = candidates(read_json(report / "fundamentals/us-sec.json"), index, out, turnover, now.date())
    if not queue or clock() - start >= BUDGET_SECONDS:
        return 0, 0
    checked = written = 0
    try:
        tickers = client.ticker_map()
        for key, cik, end in queue:
            if checked >= MAX_FACTS or clock() - start >= BUDGET_SECONDS:
                break
            if tickers.get(key) != cik:
                continue
            path = out / (key + ".json")
            facts = client.company_facts(cik)
            checked += 1
            item = index["items"][key]
            try:
                updated = repair(read_json(path), key, cik, end, facts, now)
            except (AttributeError, KeyError, ValueError, TypeError, IndexError, OverflowError):
                print(f"::warning::{key}: no usable SEC evidence; retaining normal refresh")
                updated = None
            if updated:
                write_atomic(str(path), updated)
                item["latestQuarter"] = updated["quarterly"]["end"][-1]
                written += 1
            item[CHECKED] = now.date().isoformat()
    except (sec_client.FetchError, sec_client.TooManyFailures, sec_client.SecForbidden):
        print("SEC gap check stopped; preserving normal financial history")
    if checked:
        write_atomic(str(out / "index.json"), index)
    return checked, written


if __name__ == "__main__":
    if os.environ.get("SEC_USER_AGENT", "").strip():
        client = sec_client.SecClient(sec_client.resolve_user_agent(os.environ), backoff=(), stop_on_forbidden=True)
        report = Path(os.environ.get("ATLAS_REPORT_DIR", "../docs/report"))
        out = Path(os.environ.get("ATLAS_FINANCIALS_DIR", report / "financials"))
        print("SEC gap check (checked, written):", run(report, out, datetime.now(timezone.utc), client))
    else:
        print("SEC gap check inactive: SEC_USER_AGENT not configured")
