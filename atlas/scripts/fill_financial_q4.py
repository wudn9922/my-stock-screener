"""Explicit one-period 8-K fill for Financial Statement History. No bulk or scheduled authorisation."""
import argparse
import os
import re
from datetime import date

import backfill_q4_eps_8k as bq
import build_financials as fin


def parse_target(value):
    # Inputs are data, never URLs or paths. SEC resolves the CIK from its own ticker map.
    fields = value.split()
    if len(fields) != 4:
        raise ValueError("Expected: SYMBOL stored-end exhibit-end accession")
    key, stored, actual, accession = fields
    if not re.fullmatch(r"[A-Z][A-Z0-9-]{0,14}", key) or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        raise ValueError("Invalid US symbol or SEC accession")
    if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in (stored, actual)):
        raise ValueError("Dates must use YYYY-MM-DD")
    if abs((date.fromisoformat(stored) - date.fromisoformat(actual)).days) > fin.SAME_PERIOD_DAYS:
        raise ValueError("Exhibit end falls outside the existing financial-period alignment window")
    return key, stored, actual, accession


def fill_one(target, sec, directory):
    key, end, actual, accession = target
    path = os.path.join(directory, key + ".json")
    status, doc = fin.load_document(path, key)
    if (status != "ok" or doc.get("market") != "US" or doc.get("symbol") != key
            or doc.get("currency") != "USD" or doc.get("foreignReporter")):
        raise ValueError("Expected an existing US domestic USD financials document")
    periods = [p for p in bq.q4_periods(doc) if p["end"] == end]
    if len(periods) != 1:
        raise ValueError("Missing or ambiguous Q4 net-income row")
    period = periods[0]
    if (doc["quarterly"].get("src") or ["yahoo"] * len(doc["quarterly"]["end"]))[period["index"]] != "yahoo":
        raise ValueError("Targeted fill is limited to Yahoo quarters; official series retain their own provenance")
    if period["eps"] is not None:
        return "already populated; unchanged"
    # The historical parser gate found split-basis disagreements. An explicit
    # one-period fill does not authorise converting a release to a different share basis.
    events = (doc.get("split") or {}).get("events")
    if not isinstance(events, list) or any(
        not isinstance(event, list) or len(event) != 2 or fin.parse_day(event[0]) is None
        or not fin.finite_number(event[1]) or event[1] <= 0 or event[0] > actual for event in events
    ):
        raise ValueError("Missing or incompatible split basis")
    receipts = doc.get("q4EpsSources", {})
    if not isinstance(receipts, dict) or end in receipts:
        raise ValueError("Conflicting existing Q4 receipt")
    cik = bq.seed.parse_ticker_map(sec.get_json(bq.TICKERS_URL) or {}).get(key)
    if cik is None:
        raise ValueError("No matching SEC issuer")
    rows = []
    bq.process_ticker(sec, key, cik, doc, "fill", rows, only_end=end, only_accession=accession)
    result = rows[0]["result"] if len(rows) == 1 else None
    if (not result or not result.get("confirmedEx991") or result["accession"] != accession
            or result.get("reportedEnd") != actual or result["verified"]["status"] == "conflict"):
        reason = rows[0].get("reason") if rows else None
        raise ValueError(reason or "No agreeing EX-99.1 for the exact requested accession and fiscal end")
    # A reviewed request is scoped to diluted EPS ONLY, not other null cells.
    bq.apply_fill(doc, {end: dict(result, epsBasic=None, dilutedShares=None)})
    i = period["index"]
    quality = doc["quarterly"]["epsQuality"][i]
    # A scoped manual request is never an A-grade promotion, even for older filings.
    quality.update(epsDiluted="C", epsDilutedSource="SEC 8-K EX-99.1", epsDilutedEnd=actual)
    doc["q4EpsSources"][end].update(reportedEnd=actual, scope="epsDiluted", grade="C")
    fin.read_sections(doc)
    bq.seed.write_atomic(path, doc)
    return f"filled; grade {quality['epsDiluted']}, reported end {actual}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()
    target = parse_target(args.target)
    client = bq.Sec(bq.seed.resolve_user_agent(os.environ), budget=32)
    print(f"{target[0]} {target[1]}: {fill_one(target, client, bq.FIN_DIR)}")


if __name__ == "__main__":
    main()
