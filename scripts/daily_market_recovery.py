"""Repair only the market held by a verified daily publication; never send LINE here."""
from datetime import date
import json
from pathlib import Path

from scripts.scheduled_workflow_guard import parse_timestamp, retained_in_slot
from scripts.report_line_delivery import intended_day, stage_daily
from scripts.output_guard import require
from screener_config import DATA_DIR, REPORT_DIR, REPORT_LIFF_URL


def build_tw(today, configs, index_configs, metadata, expected):
    import report_metrics
    from custom_groups import process_group_for_data_dict
    from group_config import get_sorted_custom_group_keys
    from index_charts import append_index_market_report, build_index_map, process_index_charts
    from index_history import INDEX_HISTORY_CACHE
    from market_scan import _market_scan_report, collect_market_frames, report_rs_rank_of, scan_candidate_dates
    from report_json import build_report_payload
    from screener_common import get_tw_stock_name
    from screener_config import TW_MIN_VOLUME
    from ticker_lists import get_tw_tickers
    from tpex_otc import update_tpex_otc_index_history

    updates = {}
    tickers = get_tw_tickers(day=today, market_updates=updates)
    frames = {s: bars.loc[:expected] for s, bars in collect_market_frames(tickers).items()}
    evidence = scan_candidate_dates(tickers, frames, latent_rules=True, as_of=expected)
    try:
        update_tpex_otc_index_history()
    except Exception as exc:
        # Same optional official OTC-index refresh as the normal daily run.
        print(f"⚠️ TPEx 櫃買指數更新失敗：{type(exc).__name__}")
    symbols = ["^TWII", "^TWOII"]
    indices = {k: v for k, v in build_index_map(index_configs).items() if k in symbols}
    process_index_charts(list(indices.values()))
    captured = {}
    lines = append_index_market_report([], "【 🇹🇼 台灣市場 】", symbols, indices, captured_lines=captured)

    bench = {"symbol": "^TWII", "close": report_metrics.load_benchmark(
        "^TWII", cache_df=(INDEX_HISTORY_CACHE.get("^TWII") or {}).get("df"))}
    universe = {"TW": report_metrics.build_universe(tickers, "TW", DATA_DIR, bench, name_fn=get_tw_stock_name)}
    report_metrics.adopt_full_rs_distribution(universe, report_metrics.read_universe_json(REPORT_DIR))
    lookup = report_metrics.make_lookup(universe, DATA_DIR, {"TW": bench})
    data = {"tw_all": _market_scan_report(tickers, frames, TW_MIN_VOLUME, latent_rules=True,
                                         rs_rank_of=report_rs_rank_of(lookup), as_of=expected)}
    groups = ["tw_g1", "tw_g2", *get_sorted_custom_group_keys(metadata, market="tw")]
    unmatched = {}
    for group in groups:
        process_group_for_data_dict(data, configs, metadata, group, unmatched_by_group=unmatched)
    report = build_report_payload(today, data, metadata, ["tw_all", *groups], indices, {"tw": symbols},
                                  captured, {"tw": "\n".join(lines).rstrip()}, {}, extra_index_configs=[],
                                  metrics_lookup=lookup, unmatched_by_group=unmatched,
                                  scan_candidates={"TW": evidence, "US": (0, {})})
    if updates:
        report["marketUpdates"] = updates
    return report


def repair_document(prior, patch, market, expected):
    # Preserve every other market, including its accepted (possibly empty) groups.
    # Do not revert to a partial raw outbox or publish another week's sessions.
    require(patch["scanCoverage"][market]["asOf"] == expected
            and expected > prior["scanCoverage"][market]["asOf"], "daily market repair",
            f"{market} did not advance to its expected session {expected}")
    result = {**prior, "generatedAt": patch["generatedAt"], "reportDate": patch["reportDate"],
              "scanCoverage": {**prior["scanCoverage"], market: patch["scanCoverage"][market]}}
    for field, col in (("markets", "key"), ("worldIndices", "market"), ("groups", "market")):
        rows = prior[field]
        position = next((i for i, r in enumerate(rows) if r[col].upper() == market), len(rows))
        kept = [r for r in rows if r[col].upper() != market]
        kept[position:position] = [r for r in patch[field] if r[col].upper() == market]
        result[field] = kept
    if market == "US":
        # These are weekly ranks, not the daily scan: never replace a complete
        # accepted set with a partial, mixed-week or future ranking.
        from sector_weekly import SECTOR_CONFIGS
        sectors = patch.get("sectors", [])
        days = {s.get("asOf") for s in sectors}
        if (len(sectors) == len(SECTOR_CONFIGS) and {s.get("symbol") for s in sectors} == {c["ticker"] for c in SECTOR_CONFIGS}
                and len(days) == 1 and all(isinstance(d, str) and d <= expected for d in days)
                and all((r.get("asOf") or "") <= min(days) for r in prior.get("sectors", []))):
            result["sectors"] = sectors
    updates = dict(prior["marketUpdates"])
    obsolete = updates.pop(market)["reason"]
    updates.update(patch.get("marketUpdates", {}))
    result.pop("marketUpdates", None)
    if updates:
        result["marketUpdates"] = updates
    warnings = [w for w in prior.get("warnings", ()) if w != obsolete]
    warnings.extend(patch.get("warnings", ()))
    result.pop("warnings", None)
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings))
    return result


def delivery_parts(today, doc):
    """Original mixed daily text, composed only from the two accepted market slices."""
    from index_charts import build_index_line_short, INDEX_LINE_LEGEND
    from report_line_messages import stock_count_message
    from sector_weekly import build_sector_line_message, build_sector_monday_message

    groups = {g["key"]: g.get("count", len(g["items"])) for g in doc["groups"]}
    stocks = stock_count_message(today, lambda key: groups.get(key, 0))
    full = [f"🌍 {today} 全球大盤多空量化報告", "📊 評分標準: 均線糾纏自適應/0.1%過濾機制", "========================", ""]
    short = [f"🌍 {today} 全球大盤多空", ""]
    markets = {m["key"]: m["indices"] for m in doc["markets"]}
    for keys, title in ((["tw"], "【 🇹🇼 台灣市場 】"), (["us"], "【 🇺🇸 美國市場 】"),
                        (["eu"], "【 🇪🇺 歐洲市場 】"), (["jp", "kr"], "【 🌏 亞洲市場 】")):
        rows = [r for key in keys for r in markets.get(key, [])]
        full.extend([title, *([r.get("lineText", "") for r in rows] or ["⚪ 此市場目前沒有啟用的指數設定"]), ""])
        short.extend([title, *([build_index_line_short(r["symbol"], r.get("name"), r.get("lineText"))
                                for r in rows] or ["⚪ 沒有啟用的指數設定"]), ""])
    parts = [stocks, "\n".join([*short, INDEX_LINE_LEGEND])]
    messages = {"stocks": stocks, "index": "\n".join(full).rstrip(), "sectors": None}
    if date.fromisoformat(today).weekday() == 0:
        summary = [{"ticker": s["symbol"], "name": s["name"], "rank": s["rank"], "return_13w": s["return13w"],
                    "relative_strength_13w": s["relativeStrength13w"], "volume_status": s["status"] or "",
                    "trend_status": s["trend"] or ""} for s in doc.get("sectors", [])
                   if isinstance(s.get("return13w"), (int, float)) and isinstance(s.get("relativeStrength13w"), (int, float))]
        parts.append(build_sector_line_message(today, summary))
        messages["sectors"] = build_sector_monday_message(today, summary, REPORT_LIFF_URL)
    return messages, parts


def recover(market, slot_text, owner, configs, indices, metadata, *, report_dir=REPORT_DIR):
    from report_json import validate_report, write_report_json
    from scripts.recent_daily_sessions import completed_sessions
    from scripts.saturday_report import build_us

    slot = parse_timestamp(slot_text)
    path = Path(report_dir) / "latest.json"
    prior = json.loads(path.read_text(encoding="utf-8"))
    require(market in ("TW", "US") and retained_in_slot(prior, slot) == market,
            "daily market repair", "restored file is no longer this slot's retained market")
    validate_report(prior, None)
    today = intended_day({"ATLAS_LINE_SLOT": slot_text}).isoformat()
    expected = completed_sessions("XTAI" if market == "TW" else "XNYS", slot)[-1].date().isoformat()
    candidate = (build_tw(today, configs, indices, metadata, expected) if market == "TW"
                 else build_us(today, configs, indices, metadata, now=slot, repair=True))
    result = repair_document(prior, candidate, market, expected)
    validate_report(result, prior)  # first all hard gates including both 85% floors
    result["lineMessages"], parts = delivery_parts(today, result)
    write_report_json(result, report_dir, source_user_id=owner)  # atomic, same-session gates again
    stage_daily(today, parts)  # prepare/publish still require the original receipts after git publication
