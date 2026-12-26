"""Real daily Yahoo OHLC for world charts; durable CSV history, overwritten view snapshots.

Futures are Yahoo's provider-stitched front contracts, not spot/back-adjusted continuous
contracts. Never synthesize OHLC from statistical single-price observations.
"""

from datetime import date, datetime, timedelta, timezone
import csv
import hashlib
import io
import math
import os
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
from research_io import ROOT, Http, SourceError, meta, read, retain, stamp, write
from research_freshness import (
    ASSET_LAG, cny_market_session, cny_stagnation_note, weekday_session,
    world_next_due, world_next_session, world_pending_close_note,
)
from research_cny import cny_stagnation, ecb_cny_reference, fetch_ecb_xml
import kline_integrity as kline

ASSETS = {
    "wti": ("WTI 原油", "CL=F", "CMD-WTI", "USD/桶"),
    "brent": ("Brent 原油", "BZ=F", "CMD-BRENT", "USD/桶"),
    "gas": ("天然氣", "NG=F", "CMD-GAS", "USD/MMBtu"),
    "gold": ("黃金", "GC=F", "CMD-GOLD", "USD/金衡盎司"),
    "silver": ("白銀", "SI=F", "CMD-SILVER", "USD/金衡盎司"),
    "copper": ("銅", "HG=F", "CMD-COPPER", "USD/磅"),
    "usdtwd": ("USD/TWD", "TWD=X", "FX-USDTWD", "TWD/USD"),
    "usdjpy": ("USD/JPY", "JPY=X", "FX-USDJPY", "JPY/USD"),
    "eurusd": ("EUR/USD", "EURUSD=X", "FX-EURUSD", "USD/EUR"),
    "usdcny": ("USD/CNY", "CNY=X", "FX-USDCNY", "CNY/USD"),
    "usdkrw": ("USD/KRW", "KRW=X", "FX-USDKRW", "KRW/USD"),
}
# Only aliases with identical quote direction, never inverse pairs.
_FX_ALIASES = {"TWD=X": "USDTWD=X", "KRW=X": "USDKRW=X",
               "JPY=X": "USDJPY=X", "CNY=X": "USDCNY=X"}
# EUR/USD 2026-12-11: close 1.0761945 vs low 1.0764842 (2.69 bp).
_FX_ENVELOPE_LIMIT = 0.0003

FIELDS = ["Date", "Open", "High", "Low", "Close", "Volume"]
PRICE_PRECISION = {"wti": 2, "brent": 2, "gas": 3, "gold": 2, "silver": 3, "copper": 4}


# Mismatch reasons reach both Actions logs and the public status manifest. Only
# print locally known ticker labels, never arbitrary strings from a response.
# Include both directions of our FX pairs for diagnostics, NOT for matching.
_PUBLIC_TICKERS = {asset[1] for asset in ASSETS.values()}
for _name, _, _identity, _ in ASSETS.values():
    if _identity.startswith("FX-"):
        _base, _quote = _name.split("/")
        _PUBLIC_TICKERS.update((_base + _quote + "=X", _quote + _base + "=X"))


def _ticker_label(value):
    if value is None or value == "":
        return "<missing>"
    if isinstance(value, str) and value.isascii() and value.upper() in _PUBLIC_TICKERS:
        return value.upper()
    return "<unrecognized>"


def parse_ohlc(payload, symbol, now=None, refetch=None, log_path=None):
    try:
        item = payload["chart"]["result"][0]
        info = item["meta"]
        reported = info.get("symbol")
        if not isinstance(reported, str) or reported.upper() not in (symbol.upper(), _FX_ALIASES.get(symbol.upper())):
            raise SourceError(
                f"World candle source symbol mismatch: expected={_ticker_label(symbol)}, "
                f"received={_ticker_label(reported)}"
            )
        if info.get("dataGranularity") != "1d":
            raise SourceError("Source is not daily OHLC")
        zone = ZoneInfo(info["exchangeTimezoneName"])
        clock = now or datetime.now(timezone.utc)
        today = clock.astimezone(zone).date()
        identity = next((a[2] for a in ASSETS.values() if a[1] == symbol), symbol)
        excluded_dates = kline.quarantined_dates(identity, log_path)
        period = info.get("currentTradingPeriod", {}).get("regular", {})
        source_url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="")
        completed = [i for i, ts in enumerate(item["timestamp"])
                     if datetime.fromtimestamp(ts, zone).date() < today
                     and not (period.get("start", float("inf")) <= ts and clock.timestamp() < period.get("end", 0))]
        if identity == "FX-USDCNY":
            completed = [i for i in completed
                         if cny_market_session(datetime.fromtimestamp(item["timestamp"][i], zone).date())]
        data = item["indicators"]["quote"][0]
        rows, excluded, repairs, gaps = {}, 0, {}, {}
        for i in completed:
            day = datetime.fromtimestamp(item["timestamp"][i], zone).date()
            if day.isoformat() in excluded_dates:
                gaps[day.isoformat()] = "quarantined"
                continue
            values = [data[k][i] for k in ("open", "high", "low", "close")]
            volume = data["volume"][i] if "volume" in data else None
            o, h, l, c = values
            # A source row with a missing close is not a bar. Classify it
            # separately only if the remaining fields are usable. A missing
            # column, all-null row, broken bounds, or bad volume is not pending.
            if (c is None
                    and all(type(v) in (int, float) and math.isfinite(v) for v in (o, h, l))
                    and 0 < l <= o <= h
                    and (volume is None or (type(volume) in (int, float) and math.isfinite(volume) and volume >= 0))):
                gaps.setdefault(day.isoformat(), "missing-source-close")
                continue
            if any(
                v is None or not isinstance(v, (int, float)) or not math.isfinite(v)
                for v in values
            ):
                gaps[day.isoformat()] = "unusable-source-ohlc"
                continue
            o, h, l, c = map(float, values)
            # Completed FX only. Preserve the actual O/C and raw bounds for audit.
            if (identity.startswith("FX-") and info.get("instrumentType") == "CURRENCY"
                    and 0 < l <= h and min(o, c) > 0
                    and (max(o, c) > h or min(o, c) < l)
                    and max(max(o, c) / h - 1, l / min(o, c) - 1) <= _FX_ENVELOPE_LIMIT):
                repairs[day.isoformat()] = {"originalHigh": h, "originalLow": l}
                h, l = max(h, o, c), min(l, o, c)
            if kline.violation(dict(zip(FIELDS[1:5], (o, h, l, c), strict=False))):
                if completed and i == completed[-1] and refetch is not None:
                    # A single raw source retry, before rejecting an invalid candle.
                    retried, metadata = parse_ohlc(refetch(), symbol, now=clock, log_path=log_path)
                    repaired = next((r for r in retried if r[0] == day.isoformat()), None)
                    if repaired is not None:
                        kline.log_event(identity, day.isoformat(), 'corrected',
                            old=dict(zip(FIELDS[1:5], (o,h,l,c), strict=False)), new=dict(zip(FIELDS[1:], repaired[1:], strict=False)),
                            source_url=source_url, fetched_at=stamp(), reason='world-invalid-source-bar-refetched', log_path=log_path)
                    return retried, metadata
                excluded += 1
                gaps[day.isoformat()] = "invalid-ohlc"
                kline.log_event(identity, day.isoformat(), "rejected",
                                old=dict(zip(FIELDS[1:5], (o, h, l, c), strict=False)),
                                source_url=source_url, fetched_at=clock.isoformat(),
                                reason="invalid-world-OHLC", log_path=log_path)
                continue
            if volume is not None and (not math.isfinite(volume) or volume < 0):
                raise SourceError("Invalid source volume")
            if volume is not None:
                volume = int(volume) if float(volume).is_integer() else float(volume)
            rows[day.isoformat()] = [day.isoformat(), o, h, l, c, volume]
        if not rows:
            raise SourceError("No completed daily OHLC observations")
        latest_completed = max(datetime.fromtimestamp(item["timestamp"][i], zone).date() for i in completed)
        return [rows[d] for d in sorted(rows)], dict(
            info, excludedInvalidOHLC=excluded, repaired=repairs, sourceGaps=gaps,
            latestCompletedDate=latest_completed.isoformat()
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SourceError("World OHLC response schema changed") from exc


def read_csv(path):
    if not path.exists():
        return []
    with path.open() as f:
        return [
            [
                r["Date"],
                *[float(r[k]) for k in FIELDS[1:5]],
                (
                    (
                        int(float(r["Volume"]))
                        if float(r["Volume"]).is_integer()
                        else float(r["Volume"])
                    )
                    if r["Volume"]
                    else None
                ),
            ]
            for r in csv.DictReader(f)
        ]


def save_csv(path, rows, now=None, zone="America/New_York", source_url=None, *, append_only=False):
    if path.exists() and not {r[0] for r in read_csv(path)} <= {r[0] for r in rows}:
        raise ValueError("Refusing to delete retained K-line dates")
    archived = read_csv(path)
    old = {r[0]: r for r in archived}
    if append_only and rows[:len(archived)] != archived:
        raise ValueError("Refusing to rewrite retained USD/CNY rows")
    accepted = []
    for row in rows:
        # Keep the prior validator in charge of incoming rows with optional volume.
        values = dict(zip(FIELDS[1:], row[1:], strict=False))
        if not kline.session_complete(row[0], path.stem, now=now, zone=zone) and row != old.get(row[0]):
            kline.log_event(path.stem, row[0], 'deferred', old=values,
                            reason='unfinished-world-session', fetched_at=stamp())
            if row[0] in old:
                accepted.append(old[row[0]])
            continue
        # Existing evidence remains intact; new invalid values never enter storage.
        if kline.violation(values) and row != old.get(row[0]):
            raise ValueError("Refusing invalid world OHLC write")
        if row[0] in old and row != old[row[0]]:
            kline.log_event(path.stem, row[0], "corrected",
                            old=dict(zip(FIELDS[1:], old[row[0]][1:], strict=False)), new=values,
                            source_url=source_url or "https://query1.finance.yahoo.com/v8/finance/chart/" + next((a[1] for a in ASSETS.values() if a[2] == path.stem), path.stem),
                            fetched_at=stamp(), reason="world-source-refresh")
        accepted.append(row)
    rows = accepted
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    if append_only and path.exists():
        # Also preserve formatting and precision of the on-disk prefix.
        if not rows[len(archived):]:
            return
        prefix = path.read_bytes()
        writer.writerows(rows[len(archived):])
        body = prefix + (b"" if prefix.endswith(b"\n") else b"\n") + buffer.getvalue().encode()
    else:
        writer.writerow(FIELDS)
        writer.writerows(rows)
        body = buffer.getvalue().encode()
    if path.exists() and path.read_bytes() == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    try:
        temp.write_bytes(body)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def taiwan_fx_reference(info, clock, completed_day):
    """A dated indicative quote is not a completed USD/TWD candle."""
    price, traded_at = info.get("regularMarketPrice"), info.get("regularMarketTime")
    if (type(price) not in (int, float) or not math.isfinite(price) or price <= 0
            or type(traded_at) is not int or not 0 < traded_at <= clock.timestamp()):
        return None
    tz = ZoneInfo("Asia/Taipei")
    stamp = datetime.fromtimestamp(traded_at, tz)
    observed = stamp.date()
    if observed != clock.astimezone(tz).date() or observed.weekday() > 4 or observed.isoformat() <= completed_day:
        return None
    return {"price": price, "asOf": observed.isoformat(), "observedAt": stamp.isoformat()}


def market_candle_snapshot(out, key, identity, path, clock, zone, stagnant=()):
    # Build from durable records; a held or unverified observation is not a K-line.
    excluded = kline.quarantined_dates(identity) | set(stagnant)
    usable = [r for r in read_csv(path) if r[0] not in excluded
              and not kline.violation(dict(zip(FIELDS[1:], r[1:], strict=False)))
              and (key != "usdcny" or cny_market_session(date.fromisoformat(r[0])))
              and kline.session_complete(r[0], identity, now=clock, zone=zone)]
    if not usable:
        raise SourceError("No usable, completed world candles")
    relative = f"candles/{key}.json"
    write(out.parent / relative, dict(version=1, symbol=identity, interval="1D", fields=FIELDS, bars=usable))
    return usable, dict(
        asOf=usable[-1][0], latest=usable[-1][4], candlePath=relative,
        candleSha256=hashlib.sha256((out.parent / relative).read_bytes()).hexdigest(),
        csvSha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        coverageFrom=usable[0][0], observations=len(usable),
    )


def build_world_candles(out, data_dir=None, http=None, now=None, *, reference_fetch=None):
    clock = now or datetime.now(timezone.utc)
    out = Path(out)
    data_dir = Path(data_dir or ROOT / "data" / "world")
    previous = read(out, {})
    # Injecting a Yahoo transport for an offline replay never opens a new network path.
    if reference_fetch is None and http is None:
        reference_fetch = fetch_ecb_xml
    assets, http = {}, http or Http(delay=0.8)
    blocked = None
    for key, (name, ticker, identity, unit) in ASSETS.items():
        path = data_dir / (identity + ".csv")
        old = previous.get("series", {}).get(key)
        cny = key == "usdcny"
        is_session = cny_market_session if cny else weekday_session
        stagnant, stagnant_tail, fetch_failed = [], None, False
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}?range={'1mo' if path.exists() else '5y'}&interval=1d"
        try:
            if blocked is not None:
                raise blocked
            # The original KRW history predates the audited 3 bp FX repair.
            # Recheck that exact span once, including dates outside a rolling 5y window.
            rows = {r[0]: r for r in read_csv(path)}
            backfill = key == "usdkrw" and bool(rows) and "historyGaps" not in (old or {})
            if backfill:
                first = min(rows)
                start = datetime.fromisoformat(first).replace(tzinfo=timezone.utc) - timedelta(days=1)
                url = (url.split("?")[0] + f"?period1={int(start.timestamp())}"
                       f"&period2={int(clock.timestamp())}&interval=1d")
            with kline.batched_journal():
                fresh, info = parse_ohlc(http.json(url), ticker, now=clock, refetch=lambda url=url: http.json(url))
            kind = "forex" if identity.startswith("FX-") else "futures"
            if info.get("instrumentType") != (
                "CURRENCY" if kind == "forex" else "FUTURE"
            ):
                raise SourceError("Unexpected instrument type")
            expected_currency = unit.split("/")[0]
            if info.get("currency") != expected_currency:
                raise SourceError("Source currency disagrees with quote direction")
            # An adjusted range must not replace a previously accepted raw bar.
            repairs = dict((old or {}).get("repaired", {}))
            if cny:
                stagnant, stagnant_tail = cny_stagnation(rows.values(), fresh, old or {})
            archive_through = max(rows, default="")
            held = set(stagnant)
            for row in fresh:
                day = row[0]
                if cny and (day <= archive_through or day in held):
                    continue  # Never rewrite an archived USD/CNY row or append a stalled print.
                if backfill and (day < first or day in rows):
                    continue  # Fill gaps only; leave all verified dates intact.
                if day in info["repaired"]:
                    if day in rows:
                        continue
                    repairs[day] = info["repaired"][day]
                else:
                    repairs.pop(day, None)
                rows[day] = row
            rows = [rows[d] for d in sorted(rows)]
            zone = info["exchangeTimezoneName"]
            if rows:
                save_csv(path, rows, now=clock, zone=zone, append_only=cny)
            usable, snapshot = market_candle_snapshot(out, key, identity, path, clock, zone, stagnant)
            asof = snapshot["asOf"]
            local_today = clock.astimezone(ZoneInfo(info["exchangeTimezoneName"])).date()
            reason, pending_close = None, None
            latest_source_date = info["latestCompletedDate"]
            if stagnant and stagnant[-1] > asof:
                reason = cny_stagnation_note(stagnant[-1])
            elif fresh[-1][0] < latest_source_date:
                trailing_gaps = {day: gap for day, gap in info["sourceGaps"].items() if day > asof}
                # A successful source response does not become a failed fetch at the
                # deadline. Do not extend that exception across an intervening gap.
                if (asof == fresh[-1][0] and latest_source_date <= world_next_session(date.fromisoformat(asof), is_session).isoformat()
                        and trailing_gaps == {latest_source_date: "missing-source-close"}):
                    pending_close = {"date": latest_source_date, "dueAt": world_next_due(asof, is_session=is_session).isoformat(),
                                     "lateAt": world_next_due(asof, ASSET_LAG + 1, is_session).isoformat()}
                else:
                    reason = f'{latest_source_date} 的來源日線未通過驗證，顯示最後有效報價。'
            elif fresh[-1][0] < asof:
                reason = "來源回傳較早的日線，保留已驗證的報價。"
            elif not cny and (local_today - date.fromisoformat(asof)).days > 10:
                reason = "最近有效日線已超過十天。"
            assets[key] = dict(
                meta(
                    "Yahoo Finance daily OHLC",
                    "https://finance.yahoo.com/quote/" + quote(ticker, safe=""),
                    asof,
                    status="stale" if reason else "ok",
                    reason=world_pending_close_note(latest_source_date) if pending_close else reason,
                    fetched=stamp(),
                ),
                name=name,
                pricePrecision=PRICE_PRECISION.get(key, 4),
                symbol=identity,
                providerSymbol=ticker,
                frequency="daily",
                unit=unit,
                instrumentType=kind,
                contract=info.get("shortName"),
                timezone=info["exchangeTimezoneName"],
                quoteDirection=(
                    f"每 1 {name[:3]} 兌 {name[4:]}" if kind == "forex" else None
                ),
                baseCurrency=name[:3] if kind == "forex" else None,
                quoteCurrency=name[4:] if kind == "forex" else None,
                priceBasis=(
                    "Source OHLC, unadjusted; provider front-contract stitching and roll dates not independently specified"
                    if kind == "futures"
                    else "Source daily OTC FX OHLC, indicative and delayed; no central exchange volume"
                ),
                excludedInvalidOHLC=info["excludedInvalidOHLC"],
                **({"repaired": {r[0]: repairs[r[0]] for r in usable if r[0] in repairs}} if repairs else {}),
            )
            assets[key].update(snapshot)
            if pending_close is not None:
                assets[key]["pendingClose"] = pending_close
            if key == "usdtwd":
                reference = taiwan_fx_reference(info, clock, asof)
                if reference:
                    assets[key]["referenceQuote"] = reference
            if key == "usdkrw" and (not backfill or fresh[0][0] <= first):
                # Only report Yahoo timestamps, never infer OTC sessions from a peer.
                gaps = {**(old or {}).get("historyGaps", {}), **info["sourceGaps"]}
                accepted = {row[0] for row in usable}
                assets[key]["historyGaps"] = {
                    d: gaps[d] for d in sorted(gaps) if d >= usable[0][0] and d not in accepted
                }
        except SourceError as exc:
            fetch_failed = True
            if exc.status in (403, 429):
                blocked = exc
            print(key, str(exc), flush=True)
            # Preserve previously validated candle snapshots and their real dates.
            last_good = old if old and old.get("asOf") and old.get("latest") is not None else None
            assets[key] = retain(last_good, "Yahoo Finance daily OHLC", url, exc)
            # A fresh failure supersedes the prior successful retrieval.
            assets[key].pop("pendingClose", None)
            if cny:
                # Apply the same archival quality gate even if Yahoo is down on
                # the first post-change collection. Do not write the CSV here.
                archived = read_csv(path)
                old_dates, old_tail = cny_stagnation(archived, [], old or {})
                if not stagnant or (old_dates and old_dates[-1] > stagnant[-1]):
                    stagnant, stagnant_tail = old_dates, old_tail
                zone = (old or {}).get("timezone") or "Europe/London"
                try:
                    _, snapshot = market_candle_snapshot(out, key, identity, path, clock, zone, stagnant)
                    assets[key].update(snapshot, status="stale", symbol=identity, name=name,
                                       providerSymbol=ticker, unit=unit, timezone=zone, instrumentType="forex",
                                       quoteDirection="每 1 USD 兌 CNY", baseCurrency="USD", quoteCurrency="CNY")
                except SourceError:
                    # A cached last print may itself be the stalled date.
                    if stagnant:
                        assets[key] = retain(None, "Yahoo Finance daily OHLC", url, exc)
        if cny:
            assets[key].pop("stalledThrough", None)
            assets[key]["stagnantDates"] = stagnant
            if assets[key].get("asOf"):
                assets[key]["marketLateAt"] = world_next_due(
                    assets[key]["asOf"], ASSET_LAG + 1, cny_market_session
                ).isoformat()
            if stagnant:
                assets[key]["stagnantTail"] = stagnant_tail
                if stagnant[-1] > (assets[key].get("asOf") or ""):
                    assets[key]["stalledThrough"] = stagnant[-1]
            if reference_fetch is not None:
                assets[key]["cnyReference"] = ecb_cny_reference((old or {}).get("cnyReference"), clock, reference_fetch)
        if (identity.startswith("FX-") and assets[key]["status"] != "ok"
                and (not cny or fetch_failed or not assets[key].get("stalledThrough"))):
            today = clock.astimezone(timezone.utc).date()
            previous_failure = (old or {}).get("lastFailureDate")
            assets[key]["lastFailureDate"] = today.isoformat()
            if previous_failure == (today - timedelta(days=1)).isoformat():
                print(f"::warning::{key}: consecutive daily FX failures; no fresh verified candle")
    from research_crypto import build_btc_usdt
    assets["btcusdt"] = build_btc_usdt(out, data_dir, http, previous.get("series", {}).get("btcusdt"), now=clock)
    write(
        out,
        dict(
            version=1,
            methodVersion="research-candles-v1",
            generatedAt=stamp(),
            series=assets,
            limitations="Futures OHLC are provider front-contract histories, not EIA spot or monthly benchmarks; provider roll schedule/adjustment is unspecified. FX are indicative daily OHLC, not Fed H10 statistics, bank retail rates or live quotes. BTC/USDT is Binance spot, quoted in USDT with BTC volume, using 24/7 UTC sessions. Only completed source sessions are included.",
        ),
    )
