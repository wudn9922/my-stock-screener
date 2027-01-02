"""Current SEC listing directory, independent of the frozen backfill cohort and its issuer receipts."""
import json
from pathlib import Path

from build_valuation_us import write_atomic
import sec_client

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


def bank_reason(symbol, name):
    evidence = BANK_REPORT_NAMES.get(symbol)
    return evidence[1] if evidence and str(name or "").strip().casefold() == evidence[0] else None


def same_run_map(path):
    """Only use the path created by this job's SEC client; do not fetch or fall back to a stale file."""
    if not path:
        return {}
    try:
        raw = json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, (dict, list)):
        return {}
    rows = list(raw.values()) if isinstance(raw, dict) else raw
    records = {}
    ambiguous = set()
    for row in rows:
        if not isinstance(row, dict) or "ticker" not in row or "cik_str" not in row:
            return {}
        for key, cik in sec_client.parse_ticker_map([row]).items():
            if key in records and records[key] != cik:
                ambiguous.add(key)
            records[key] = cik
    # Fail closed for a truncated directory; never use a conflicting ticker to bind an issuer.
    return {k: v for k, v in records.items() if k not in ambiguous} if len(records) >= 5000 else {}


def update_progress(report, path, now):
    current = same_run_map(path)
    if not current:
        return False
    target = report / "fundamentals/us-market-progress.json"
    try:
        progress = json.loads(target.read_bytes())
    except (OSError, ValueError):
        return False
    old = progress.get("tickerMap") if isinstance(progress, dict) else None
    if not isinstance(old, dict) or not old or len(current) < len(old) * .9 or old == current:
        return False
    # The old population/queue and the CIK on each historical receipt must not be rewritten.
    progress.update(tickerMap=current, tickerMapSymbolCount=len(current),
                    tickerMapRetrievedAt=now.isoformat().replace("+00:00", "Z"),
                    tickerMapSource=sec_client.TICKERS_URL)
    progress.pop("tickerMapCache", None)  # belonged to the frozen directory, not this observation
    write_atomic(str(target), progress)
    return True
