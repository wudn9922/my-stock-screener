"""Saturday's incremental US screener. Never rebuild Taiwan or send another daily notification."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from screener_config import DATA_DIR, REPORT_DIR

US_INDICES = ["^GSPC", "^DJI", "^IXIC", "^RUT", "^SOX"]


def merge_us(previous, current):
    """Keep other markets, weekly sectors and the last actual LINE messages."""
    report = {**previous, "reportDate": current["reportDate"], "generatedAt": current["generatedAt"]}
    for key in ("markets", "worldIndices", "groups"):
        field = "key" if key == "markets" else "market"
        other = [row for row in previous[key] if row[field].lower() != "us"]
        us = [row for row in current[key] if row[field].lower() == "us"]
        report[key] = other + us
    report["scanCoverage"] = {"TW": previous["scanCoverage"]["TW"], "US": current["scanCoverage"]["US"]}
    report.pop("warnings", None)
    if current.get("warnings"):
        report["warnings"] = current["warnings"]
    return report


def scan_us(today, owner, configs, index_configs, metadata):
    import report_metrics
    from custom_groups import process_group_for_data_dict
    from group_config import get_sorted_custom_group_keys
    from index_charts import append_index_market_report, build_index_map, process_index_charts
    from market_scan import _market_scan_report, collect_market_frames, scan_candidate_dates
    from report_json import build_report_payload, write_report_json
    from ticker_lists import get_us_tickers

    # Refuse an incomplete first publication: this is a refresh of an existing report.
    previous = json.loads((Path(REPORT_DIR) / "latest.json").read_text(encoding="utf-8"))
    tickers = get_us_tickers()
    frames = collect_market_frames(tickers)
    coverage = scan_candidate_dates(tickers, frames)
    data = {"us_all": _market_scan_report(tickers, frames)}
    del frames

    indices = {ticker: item for ticker, item in build_index_map(index_configs).items() if ticker in US_INDICES}
    process_index_charts(list(indices.values()))
    captured = {}
    lines = append_index_market_report([], "【 🇺🇸 美國市場 】", US_INDICES, indices, captured_lines=captured)

    # Full-Market Universe already owns the Saturday all-market snapshot.
    # Use its rank distribution like the normal daily report, without replacing it.
    benchmark = {"symbol": "SPY", "close": report_metrics.load_benchmark("SPY")}
    universe = {"US": report_metrics.build_universe(tickers, "US", DATA_DIR, benchmark)}
    report_metrics.adopt_full_rs_distribution(universe, report_metrics.read_universe_json(REPORT_DIR))
    lookup = report_metrics.make_lookup(universe, DATA_DIR, {"US": benchmark})
    groups = ["us_g1", "us_g2", "us_g3", "us_g4", *get_sorted_custom_group_keys(metadata, market="us")]
    unmatched = {}
    for group in groups:
        process_group_for_data_dict(data, configs, metadata, group, unmatched_by_group=unmatched)
    report = build_report_payload(
        today, data, metadata, ["us_all", *groups], indices, {"us": US_INDICES},
        captured, {"us": "\n".join(lines).rstrip()}, {}, extra_index_configs=[],
        metrics_lookup=lookup, unmatched_by_group=unmatched, scan_candidates={"TW": (0, {}), "US": coverage},
    )
    write_report_json(merge_us(previous, report), source_user_id=owner)


def verify_dates(directory=REPORT_DIR, now=None):
    import exchange_calendars as xcals

    now = now or datetime.now(timezone.utc)
    calendar = xcals.get_calendar("XNYS", start=now.date() - timedelta(days=14), end=now.date() + timedelta(days=1))
    expected = max(s.date().isoformat() for s in calendar.sessions if calendar.session_close(s) <= now)
    report = json.loads((Path(directory) / "latest.json").read_text(encoding="utf-8"))
    themes = json.loads((Path(directory) / "themes.json").read_text(encoding="utf-8"))
    us = report["scanCoverage"]["US"]["asOf"]
    print(f"Latest completed XNYS session: {expected}; US report: {us}; US themes: {themes['asOf']}")
    if us != expected or themes["asOf"] != expected:
        raise ValueError("US report or themes does not match the latest completed session")


if __name__ == "__main__":
    verify_dates()
