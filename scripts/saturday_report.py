"""Saturday's incremental US screener. Never rebuild Taiwan or send another daily notification."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

from screener_config import DATA_DIR, REPORT_DIR

US_INDICES = ["^GSPC", "^DJI", "^IXIC", "^RUT", "^SOX"]


def merge_us(previous, current):
    """Keep other markets and the last actual LINE messages."""
    report = {**previous, "reportDate": current["reportDate"], "generatedAt": current["generatedAt"]}
    for key in ("markets", "worldIndices", "groups"):
        field = "key" if key == "markets" else "market"
        other = [row for row in previous[key] if row[field].lower() != "us"]
        us = [row for row in current[key] if row[field].lower() == "us"]
        report[key] = other + us
    report["scanCoverage"] = {"TW": previous["scanCoverage"]["TW"], "US": current["scanCoverage"]["US"]}
    # Sector ranks are relative to one another; never mix weeks or publish a
    # partial ranking. W-FRI intentionally drops weeks with a Friday holiday.
    from sector_weekly import SECTOR_CONFIGS
    sectors = current.get("sectors", [])
    day = current["scanCoverage"]["US"].get("asOf")
    if day and date.fromisoformat(day).weekday() == 4:
        if (len(sectors) == len(SECTOR_CONFIGS)
                and {row["symbol"] for row in sectors} == {item["ticker"] for item in SECTOR_CONFIGS}
                and all(row["asOf"] == day for row in sectors)):
            report["sectors"] = sectors
        else:
            print("::warning::US sector weeks incomplete; retained previous sector ranking")
    report.pop("warnings", None)
    if current.get("warnings"):
        report["warnings"] = current["warnings"]
    return report


def build_us(today, configs, index_configs, metadata, *, now=None, repair=False):
    import report_metrics
    from custom_groups import process_group_for_data_dict
    from group_config import get_sorted_custom_group_keys
    from index_charts import append_index_market_report, build_index_map, process_index_charts
    from market_scan import collect_market_frames, latest_completed_us_session, scan_candidate_dates, us_latent_report
    from report_universe import same_session_us_rank_source
    from screener_config import US_LATENT_SCAN_RULE
    from report_json import build_report_payload
    from sector_weekly import process_sector_weekly_charts
    from ticker_lists import get_us_tickers

    tickers = get_us_tickers()
    frames = collect_market_frames(tickers)
    session = latest_completed_us_session(now)
    coverage = scan_candidate_dates(tickers, frames, latent_rules=True, as_of=session)
    data = {}
    data["sectors"], _ = process_sector_weekly_charts()

    indices = {ticker: item for ticker, item in build_index_map(index_configs).items() if ticker in US_INDICES}
    process_index_charts(list(indices.values()))
    captured = {}
    lines = append_index_market_report([], "【 🇺🇸 美國市場 】", US_INDICES, indices, captured_lines=captured)

    # Full-Market Universe already owns the Saturday all-market snapshot.
    # Use its rank distribution like the normal daily report, without replacing it.
    benchmark = {"symbol": "SPY", "close": report_metrics.load_benchmark("SPY")}
    universe = {"US": report_metrics.build_universe(tickers, "US", DATA_DIR, benchmark)}
    published = same_session_us_rank_source(report_metrics.read_universe_json(REPORT_DIR), universe["US"])
    report_metrics.adopt_full_rs_distribution(universe, published)
    lookup = report_metrics.make_lookup(universe, DATA_DIR, {"US": benchmark})
    data["us_all"] = us_latent_report(tickers, frames, lookup, universe["US"], session)
    del frames
    metadata = {**metadata, "us_all": {**metadata.get("us_all", {}), "scanRule": US_LATENT_SCAN_RULE,
                                       "scanRuleAsOf": session}}
    groups = ["us_g1", "us_g2", "us_g3", "us_g4", *get_sorted_custom_group_keys(metadata, market="us")]
    unmatched = {}
    for group in groups:
        process_group_for_data_dict(data, configs, metadata, group, unmatched_by_group=unmatched)
    return build_report_payload(
        today, data, metadata, ["us_all", *groups], indices, {"us": US_INDICES},
        captured, {"us": "\n".join(lines).rstrip()}, {}, extra_index_configs=[],
        metrics_lookup=lookup, unmatched_by_group=unmatched, scan_candidates={"TW": (0, {}), "US": coverage},
        completed_us_session=session if repair else None,
    )


def scan_us(today, owner, configs, index_configs, metadata, *, now=None):
    from report_json import write_report_json

    # Refuse an incomplete first publication: this is a refresh of an existing report.
    previous = json.loads((Path(REPORT_DIR) / "latest.json").read_text(encoding="utf-8"))
    report = build_us(today, configs, index_configs, metadata, now=now)
    write_report_json(merge_us(previous, report), source_user_id=owner)


def verify_dates(directory=REPORT_DIR, now=None):
    import exchange_calendars as xcals

    now = now or datetime.now(timezone.utc)
    calendar = xcals.get_calendar("XNYS", start=now.date() - timedelta(days=14), end=now.date() + timedelta(days=1))
    expected = max(s.date().isoformat() for s in calendar.sessions if calendar.session_close(s) <= now)
    report = json.loads((Path(directory) / "latest.json").read_text(encoding="utf-8"))
    themes = json.loads((Path(directory) / "themes.json").read_text(encoding="utf-8"))
    us = report["scanCoverage"]["US"]["asOf"]
    sector_dates = sorted({row.get("asOf") or "missing" for row in report.get("sectors", [])})
    print(f"US weekly sectors: {len(report.get('sectors', []))} rows; asOf: {', '.join(sector_dates) or 'missing'}")
    print(f"Latest completed XNYS session: {expected}; US report: {us}; US themes: {themes['asOf']}")
    if us != expected or themes["asOf"] != expected:
        raise ValueError("US report or themes does not match the latest completed session")


if __name__ == "__main__":
    verify_dates()
