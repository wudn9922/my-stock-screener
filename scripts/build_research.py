"""Independent research builders. python scripts/build_research.py institutional|volume|alerts

Backfill is bounded by --days/--budget and resumes using validated cached report dates.
Only expected source errors are retained; programmer errors fail the job.
"""

from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import time
from urllib.parse import parse_qs, urlsplit
from research_io import (
    ROOT,
    Http,
    SourceError,
    market_paths,
    meta,
    price_rows,
    read,
    retain,
    stamp,
    universe,
    write,
)
from research_metrics import (
    cost_estimate,
    institutional_summary,
    volume_stats,
    enrich_turnover_snapshot,
)
from research_sources import parse_alerts, parse_flows, parse_market_turnover
from research_store import MarketStore
from tpex_retry import tpex_read, transient

FLOW_URLS = {
    "TW": "https://www.twse.com.tw/rwd/zh/fund/T86?date={ymd}&selectType=ALLBUT0999&response=json",
    "TWO": "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&date={slash}&id=&response=csv",
}
TURNOVER_URLS = {
    "TW": "https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date={ymd}&type=ALLBUT0999",
    "TWO": "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date={slash}&id=&response=json",
}
ALERT_URLS = {
    "TW:notice": "https://openapi.twse.com.tw/v1/announcement/notice",
    "TW:disposal": "https://openapi.twse.com.tw/v1/announcement/punish",
    "TWO:notice": "https://www.tpex.org.tw/openapi/v1/tpex_trading_warning_information",
    "TWO:disposal": "https://www.tpex.org.tw/openapi/v1/tpex_disposal_information",
}


def institutional(args):
    http, start = Http(delay=1), time.monotonic()
    members, prices = universe(), market_paths(args.cache)
    wanted = members["TW"]
    index = read(args.out / "institutions.json", {})
    sources = dict(index.get("sources", {}))
    flows = MarketStore(args.out, "institutions")
    quotes = MarketStore(args.out, "turnover")
    for market, template in FLOW_URLS.items():
        old = sources.get(market)
        dates = set((old or {}).get("dates", []))
        error = None
        refreshed = False
        # newest first guarantees current data before cold history consumes the budget
        for offset in range(args.days):
            if time.monotonic() - start > args.budget:
                break
            day = args.as_of - timedelta(days=offset)
            turnover_day = day.isoformat()
            if day.weekday() > 4 or (
                day.isoformat() in dates
                and offset > 1
                and turnover_day in quotes.records[market]
            ):
                continue
            cache = args.cache / "institutions" / market / (day.isoformat() + ".json")
            try:
                raw = None if offset <= 1 else read(cache)
                if raw is None:
                    url = template.format(
                        ymd=day.strftime("%Y%m%d"), slash=day.strftime("%Y/%m/%d")
                    )
                    raw = parse_flows(http.get(url), market, day.isoformat())
                    if raw:
                        write(cache, raw)
                        refreshed = True
                if not raw:
                    continue  # closed/unpublished; no synthetic zero day or cached empty response
                covered = {s: r for s, r in raw.items() if s in wanted}
                target = {s for s in wanted if s.endswith("." + market)}
                if len(covered) < len(target) * 0.5:
                    raise SourceError(
                        f"{market}: coverage below 50%, refusing partial date"
                    )
                dates.add(day.isoformat())
                # Market-wide official daily cash input, independent of institutional fill prices.
                if offset <= 1 or turnover_day not in quotes.records[market]:
                    quote_url = TURNOVER_URLS[market].format(
                        ymd=day.strftime("%Y%m%d"), slash=day.strftime("%Y/%m/%d")
                    )
                    previous_quote = quotes.get(turnover_day, market=market)
                    try:
                        quote_rows = parse_market_turnover(
                            http.get(quote_url), market, day.isoformat()
                        )
                        quote_rows = {
                            s: q for s, q in quote_rows.items() if s in wanted
                        }
                        if len(quote_rows) < len(target) * 0.5:
                            raise SourceError("Official turnover coverage below 50%")
                        quotes.put(
                            turnover_day,
                            dict(
                                meta(
                                    "TWSE/TPEx official daily turnover",
                                    quote_url,
                                    day.isoformat(),
                                    fetched=stamp(),
                                ),
                                currency="TWD",
                                volumeUnit="shares",
                                rows=quote_rows,
                            ),
                            market=market,
                        )
                    except SourceError as exc:
                        print("Turnover retained / proxy fallback:", exc, flush=True)
                        if previous_quote:
                            quotes.put(
                                turnover_day,
                                retain(
                                    previous_quote,
                                    "TWSE/TPEx official daily turnover",
                                    quote_url,
                                    exc,
                                ),
                                market=market,
                            )
                        if getattr(exc, "status", None) in (403, 429):
                            break

            except SourceError as exc:
                error = str(exc)
                print(error, flush=True)
                break
        if dates:
            sources[market] = dict(
                meta(
                    "TWSE T86" if market == "TW" else "TPEx dailyTrade",
                    template,
                    max(dates),
                    (
                        "stale"
                        if error
                        else "ok" if refreshed else (old or {}).get("status", "ok")
                    ),
                    error
                    or ((old or {}).get("missingReason") if not refreshed else None),
                    stamp() if refreshed else (old or {}).get("fetchedAt"),
                ),
                dates=sorted(dates)[-120:],
            )
        else:
            sources[market] = retain(
                old,
                market,
                template,
                error or "No published observations yet / budget paused",
            )
    cached_dates = {
        m: {
            d: read(args.cache / "institutions" / m / (d + ".json"), {})
            for d in source.get("dates", [])
        }
        for m, source in sources.items()
    }
    # Public raw inputs survive cache eviction, bounded to 120 sessions per market.
    for market, records in quotes.records.items():
        quotes.records[market] = {d: records[d] for d in sorted(records)[-120:]}
    turnover = quotes.records
    for symbol in sorted(wanted):
        market = symbol.split(".")[-1]
        source = sources[market]
        rows = []
        for day in source.get("dates", []):
            raw = cached_dates[market][day]
            if symbol in raw:
                row = dict(raw[symbol])
                quote = turnover[market].get(day, {}).get("rows", {}).get(symbol)
                if quote:
                    row["market"] = quote
                rows.append(row)
        prior = flows.get(symbol, {})
        # Rehydrate from published shards when Actions cache was evicted.
        merged = {r["date"]: r for r in prior.get("rows", [])}
        merged.update({r["date"]: {**merged.get(r["date"], {}), **r} for r in rows})
        rows = [merged[d] for d in sorted(merged)][-120:]
        if not rows:
            continue
        p = price_rows(prices[symbol]) if symbol in prices else []
        # Exclude intraday CSV rows. Cached prices are source-split-adjusted, dividend-unadjusted.
        p = [r for r in p if r["date"] <= args.as_of.isoformat()]
        pmap = {r["date"]: r for r in p}
        # Official same-day closes can complete E's price inputs when a report/cache lags.
        latest_canonical = max(p, key=lambda x: x["date"]) if p else None
        for day, pack in turnover[market].items():
            quote = pack.get("rows", {}).get(symbol)
            if quote and day not in pmap:
                action = (
                    "unverified-price-basis"
                    if latest_canonical
                    and day > latest_canonical["date"]
                    and latest_canonical.get("close")
                    and abs(quote["close"] / latest_canonical["close"] - 1) > 0.105
                    else None
                )
                extra = dict(
                    date=day,
                    close=quote["close"],
                    volume=quote["volume"],
                    amount=quote["amount"],
                    action=action,
                )
                p.append(extra)
                pmap[day] = extra
        # A suspected split/adjustment break must not mix native price scales in E.
        ordered = sorted(p, key=lambda x: x["date"])
        breaks = [
            b["date"]
            # Only compare consecutive prices; the final price has no successor.
            for a, b in zip(ordered, ordered[1:], strict=False)
            if a.get("close")
            and b.get("close")
            and abs(b["close"] / a["close"] - 1) > 0.4
        ]
        if breaks:
            for row in p:
                if row["date"] <= max(breaks):
                    row["action"] = row.get("action") or "unverified-price-basis-break"

        for r in rows:
            quote = turnover[market].get(r["date"], {}).get("rows", {}).get(symbol)
            if quote:
                r["market"] = quote
            price = pmap.get(r["date"])
            r["close"] = price.get("close") if price else None
            volume = r.get("market", {}).get("volume") or ((price or {}).get("volume"))
            r["netVolumePct"] = (
                r["foreign"]["net"] / volume * 100 if volume and volume > 0 else None
            )
        flows.put(
            symbol,
            dict(
                meta(
                    source["source"],
                    source["sourceUrl"],
                    rows[-1]["date"],
                    source["status"],
                    source.get("missingReason"),
                    source.get("fetchedAt"),
                ),
                symbol=symbol,
                market=market,
                currency="TWD",
                unit="shares",
                rows=rows,
                summary=institutional_summary(rows, source.get("dates")),
                costs={
                    role: {
                        str(w): cost_estimate(rows, p, w, role, source.get("dates"))
                        for w in (5, 20, 60)
                    }
                    for role in ("foreign", "trust", "dealer")
                },
                marketPriceSource=(
                    {
                        k: v
                        for k, v in max(
                            turnover[market].values(), key=lambda x: x["asOf"]
                        ).items()
                        if k != "rows"
                    }
                    if turnover[market]
                    else None
                ),
                priceBasis="source-split-adjusted; dividends unadjusted; corporate-action share consistency not independently verified",
            ),
        )
    counts = {
        m: dict(
            universe=sum(s.endswith("." + m) for s in wanted),
            covered=sum(
                flows.get(s) is not None for s in wanted if s.endswith("." + m)
            ),
        )
        for m in FLOW_URLS
    }
    write(
        args.out / "institutions.json",
        dict(
            version=1,
            generatedAt=stamp(),
            sources=sources,
            storage=flows.save(),
            turnoverStorage=quotes.save(),
            universe=len(wanted),
            covered=counts,
            receipts=http.receipts[-10:],
            historyNote="Up to 120 published sessions; incremental, partial windows expose observations.",
        ),
    )


def volume(args):
    members, paths, counts, latest = universe(), market_paths(args.cache), {}, {}
    store = MarketStore(args.out, "volume")
    packs = MarketStore(args.out, "turnover").records
    turnover = {
        m: {d: pack.get("rows", {}) for d, pack in rows.items()}
        for m, rows in packs.items()
    }
    cash_metadata = {
        m: [{k: v for k, v in pack.items() if k != "rows"} for pack in rows.values()]
        for m, rows in packs.items()
    }

    def cash_source(symbol, asof):
        candidates = [
            m for m in cash_metadata.get(symbol.split(".")[-1], []) if m["asOf"] <= asof
        ]
        return max(candidates, key=lambda m: m["asOf"]) if candidates else None

    for market, symbols in members.items():
        count = 0
        refresh_market = getattr(args, "market", "all") in ("all", market)
        for symbol in sorted(symbols):
            previous = store.get(symbol)
            if not refresh_market:
                continue
            if symbol not in paths:
                if previous:
                    if market == "TW":
                        quotes = {
                            d: rows[symbol]
                            for d, rows in turnover[symbol.split(".")[-1]].items()
                            if symbol in rows
                        }
                        previous = enrich_turnover_snapshot(previous, quotes)
                        previous["marketAmountSource"] = cash_source(
                            symbol, previous["asOf"]
                        )
                    stale = (args.as_of - date.fromisoformat(previous["asOf"])).days > 5
                    previous["status"] = "stale" if stale else "ok"
                    store.put(symbol, previous)
                continue
            rows = price_rows(paths[symbol])
            # Existing CSV caches are completed-session history. Do not include today's row before close.
            now = datetime.now(
                ZoneInfo("Asia/Taipei" if market == "TW" else "America/New_York")
            )
            closed = now.hour >= (15 if market == "TW" else 17)
            rows = [
                r
                for r in rows
                if r["date"] < now.date().isoformat()
                or (closed and r["date"] == now.date().isoformat())
            ]
            if market == "TW":
                exchange = symbol.split(".")[-1]
                for row in rows:
                    quote = turnover[exchange].get(row["date"], {}).get(symbol)
                    if quote:
                        row["amount"] = quote["amount"]
                        row["officialVolume"] = quote["volume"]
            stats = volume_stats(rows)
            if not stats:
                continue
            asof = stats.pop("asOf")
            stale = (args.as_of - date.fromisoformat(asof)).days > 5
            store.put(
                symbol,
                dict(
                    meta(
                        "既有已收盤日 K",
                        "https://github.com/wudn9922/my-stock-screener",
                        asof,
                        "stale" if stale else "ok",
                        "資料較舊，沿用最近可用的已收盤日 K" if stale else None,
                        None,
                    ),
                    symbol=symbol,
                    market=market,
                    currency="TWD" if market == "TW" else "USD",
                    priceBasis="source-split-adjusted; dividend-unadjusted; volume adjustment not independently verified",
                    marketAmountSource=(
                        cash_source(symbol, asof) if market == "TW" else None
                    ),
                    **stats,
                ),
            )
            count += 1
            latest[market] = max(latest.get(market, ""), asof)
        existing = [store.get(s) for s in symbols if store.get(s) is not None]
        count = len(existing)
        latest[market] = max((r["asOf"] for r in existing), default=None)
        report_members = symbols & {p.stem for p in (ROOT / "data").glob("*.csv")}
        counts[market] = dict(
            universe=len(symbols),
            covered=count,
            coveragePct=count / len(symbols) * 100 if symbols else None,
            dailyReport=dict(
                universe=len(report_members),
                covered=sum(store.get(s) is not None for s in report_members),
            ),
            asOf=latest.get(market),
            scope="existing full-market cache + daily-report CSV union",
        )
    write(
        args.out / "volume.json",
        dict(
            version=1,
            methodVersion="research-v1",
            generatedAt=stamp(),
            markets=counts,
            storage=store.save(),
        ),
    )


def retained_tpex_history(kind, old, rows, previous_events, as_of):
    """Allow one short, bridged gap in the official history feed, not an empty feed."""
    if not old or old.get("status") not in ("ok", "stale") or not rows:
        return None
    try:
        url = urlsplit(old["historyUrl"])
        if (url.scheme, url.netloc, url.path) != (
            "https", "www.tpex.org.tw", f"/www/zh-tw/bulletin/{'attention' if kind == 'notice' else 'disposal'}",
        ):
            return None
        query = parse_qs(url.query)
        start = date.fromisoformat(query["startDate"][0].replace("/", "-"))
        through = date.fromisoformat(query["endDate"][0].replace("/", "-"))
        row_days = [date.fromisoformat(r["date"]) for r in rows]
        latest = max(row_days)
        periods = ([(date.fromisoformat(r["start"]), date.fromisoformat(r["end"])) for r in rows]
                   if kind == "disposal" else [])
    except (KeyError, ValueError, TypeError):
        return None
    if (old.get("historyFrom") != start.isoformat() or start >= through
            or not 0 <= (as_of - through).days <= 2
            or not 0 <= (as_of - latest).days <= 1
            or any(start_date > end_date for start_date, end_date in periods)):
        return None
    if not any(start <= day <= through and r["id"] in previous_events
               for r, day in zip(rows, row_days, strict=True)):
        return None
    return {"through": through.isoformat(), "latestAsOf": latest.isoformat(),
            "checkedOn": as_of.isoformat()}


def alert_history(http, market, kind, url):
    raw = tpex_read(http.json, url, wait=time.sleep, delays=(2,)) if market == "TWO" else http.json(url)
    rows = parse_alerts(raw, market, kind, url, stamp())
    if (market, kind) == ("TWO", "notice") and not rows:
        # The daily OpenAPI response alone cannot prove 95 days of history.
        raise SourceError("TPEx attention history returned no dated announcements")
    return rows


def alerts(args):
    http = Http(delay=1)
    tpex = Http(delay=1, timeout=50)
    # Both source families contribute to the original public audit trail.
    tpex.receipts = http.receipts
    previous = read(args.out / "alerts.json", {})
    events = {r["id"]: r for r in previous.get("events", [])}
    previous_event_ids = set(events)
    sources = dict(previous.get("sources", {}))
    for key, url in ALERT_URLS.items():
        market, kind = key.split(":")
        old = sources.get(key)
        retained_history = None
        try:
            latest_error = None
            try:
                raw = tpex_read(tpex.json, url, wait=time.sleep, delays=(2,)) if market == "TWO" else http.json(url)
                rows = parse_alerts(raw, market, kind, url, stamp())
            except SourceError as exc:
                # The separate official history endpoint remains usable during OpenAPI maintenance.
                latest_error, rows = str(exc), []
            # Placeholder/empty latest feeds cannot establish the effective report day.
            recent = max((r["date"] for r in rows), default=None)
            sources[key] = dict(
                meta("TWSE/TPEx official announcement", url, recent, fetched=stamp()),
                historyFrom=(old or {}).get("historyFrom", recent),
            )
            for r in rows:
                events[r["id"]] = r
            begin = args.as_of - timedelta(days=max(args.days, 95))
            if market == "TWO":
                history_url = f'https://www.tpex.org.tw/www/zh-tw/bulletin/{"attention" if kind == "notice" else "disposal"}?startDate={begin:%Y/%m/%d}&endDate={args.as_of:%Y/%m/%d}&response=json'
            else:
                history_url = f'https://www.twse.com.tw/announcement/{"notice" if kind == "notice" else "punish"}?startDate={begin:%Y%m%d}&endDate={args.as_of:%Y%m%d}&response=json'
            try:
                history_rows = alert_history(tpex if market == "TWO" else http, market, kind, history_url)
            except SourceError as exc:
                if market == "TWO" and latest_error is None:
                    retained_history = retained_tpex_history(kind, old, rows, previous_event_ids, args.as_of)
                if key != "TWO:notice" or not retained_history or not transient(exc):
                    raise
                # The retained dated official window overlaps the fresh dated
                # OpenAPI rows. On a transport outage fetch only the missing
                # dates, not a second 95-day query. A schema error never retries.
                short_start = date.fromisoformat(retained_history["through"])
                short_url = history_url.replace(f"startDate={begin:%Y/%m/%d}", f"startDate={short_start:%Y/%m/%d}")
                if short_start >= args.as_of:
                    raise
                history_rows = alert_history(tpex, market, kind, short_url)
                if not all(short_start.isoformat() <= row["date"] <= args.as_of.isoformat() for row in history_rows):
                    raise SourceError("TPEx shortened history exceeded the requested range") from exc
                # Only guarantee the narrower coverage for the next fallback
                # proof; the existing prior events are not discarded.
                begin, history_url = short_start, short_url
                print("TPEx notice history recovered using a bounded overlap window")
            latest_ids = {r["id"] for r in rows}
            for r in history_rows:
                # Re-ingest official history corrections; this run's latest feed retains priority.
                if r["id"] not in latest_ids:
                    events[r["id"]] = r
            sources[key]["historyFrom"] = begin.isoformat()
            sources[key]["historyUrl"] = history_url
            if latest_error:
                sources[key].update(
                    sourceUrl=history_url,
                    fetchedAt=stamp(),
                    primarySourceStatus="unavailable",
                    fallbackReason=latest_error,
                    missingReason="即日開放資料暫時不可用；已使用官方歷史查詢，實際資料日如上。",
                )
            sources[key]["asOf"] = max(
                (r["date"] for r in rows + history_rows), default=None
            )
            if sources[key]["asOf"] is None:
                raise SourceError(
                    "No dated announcements; effective report date unknown"
                )
        except SourceError as exc:
            sources[key] = retain(old, "TWSE/TPEx official announcement", url, exc)
            sources[key].pop("latestWithRetainedHistory", None)
            if retained_history:
                sources[key]["latestWithRetainedHistory"] = retained_history
                print(f"::warning::TPEx {kind} history unavailable; current official feed "
                      "overlaps retained history through " + retained_history["through"])
    # Keep historical notices; snapshot size bounded to 400 calendar days. Dispositions are
    # retained even beyond scheduled end: suspensions can extend them, never infer "released".
    cutoff = (args.as_of - timedelta(days=400)).isoformat()
    values = sorted(
        (r for r in events.values() if r["date"] >= cutoff or r["kind"] == "disposal"),
        key=lambda r: (r["date"], r["id"]),
        reverse=True,
    )
    write(
        args.out / "alerts.json",
        dict(
            version=1,
            methodVersion="research-v1",
            generatedAt=stamp(),
            asOf=max((r["date"] for r in values), default=None),
            queriedThrough=args.as_of.isoformat(),
            sources=sources,
            events=values,
            receipts=http.receipts,
            disclaimer="Published disposition intervals may extend on suspension/closure. Past scheduled end is not confirmation of release.",
        ),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("module", choices=["institutional", "volume", "alerts"])
    p.add_argument("--out", type=Path, default=ROOT / "docs/report/research")
    p.add_argument("--cache", type=Path, default=ROOT / ".cache/universe-full")
    p.add_argument("--market", choices=["all", "TW", "US"], default="all")
    p.add_argument("--days", type=int, default=95)
    p.add_argument("--budget", type=int, default=600)
    p.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(ZoneInfo("Asia/Taipei")).date()
    )
    args = p.parse_args()
    globals()[args.module](args)


if __name__ == "__main__":
    main()
