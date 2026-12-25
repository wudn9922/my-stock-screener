"""
Builds the theme rotation files (等權題材報酬、相對基準、寬度、動能排名):

  python scripts/build_themes.py               # US  -> docs/report/themes.json (benchmark SPY)
  python scripts/build_themes.py --market tw   # TW  -> docs/report/themes-tw.json (benchmark ^TWII)
  Env: THEMES_MARKET (us|tw, default us; --market wins),
       THEMES_OUT_PATH (output path of the market being built, default per market)

Runs in GitHub Actions after the daily report (Yahoo Finance via yfinance, 1 year of daily bars for
every constituent, the reference ETFs and the benchmark). build_payload() is a pure function over
already downloaded prices so it can be tested offline. Failure keeps the previous file (exit 1).
The US definitions live in themes_us.py; the TW ones in themes_tw.py, which is only imported when
--market tw is chosen. Yahoo symbols are used as written (`2330.TW`, `6488.TWO`, `^TWII`).

Prices are plain `{symbol: [(YYYY-MM-DD, close), ...]}` lists in ascending date order.
"""
import argparse
import importlib
import json
import os
import statistics
import sys
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jsonio  # noqa: E402
from market_sessions import latest_completed_session  # noqa: E402
from themes_us import BENCHMARK, PARENTS, THEMES  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "docs", "report", "themes.json")
MARKETS = ("us", "tw")
OUT_FILES = {"us": "themes.json", "tw": "themes-tw.json"}
SETTLE_MINUTES = 15  # existing vendor delay after the actual regular close

PERIOD_BARS = {"d1": 1, "w1": 5, "m1": 21, "m3": 63, "m6": 126}
PERIOD_KEYS = ["d1", "w1", "m1", "m3", "m6", "ytd"]
SERIES_POINTS = 126
HIGH_WINDOW = 252
MA_WINDOW = 50
# A constituent whose last bar is this many days older than the benchmark's last bar is treated as stale.
STALE_DAYS = 3
# Internal gaps may carry a close for at most three benchmark sessions. This never relaxes the
# existing three-calendar-day freshness gate at the latest date (weekends still count there).
# Carried closes are for alignment only: returns require observed endpoints.
MAX_CARRY_SESSIONS = 3
# Theme needs at least this many valid constituents to be ranked.
MIN_VALID = 3
# Average turnover (close x volume) per constituent: the latest 20 sessions, at least 15 of them present.
TURNOVER_WINDOW = 20
TURNOVER_MIN_DAYS = 15
# Below this share of tickers with data the old file is kept. The same 0.6 applies to Taiwan: trading
# halts and the odd failed Yahoo symbol are common there, but a run under 60% is more likely a bad
# download than a real market, and keeping yesterday's file is the safer outcome.
MIN_COVERAGE = 0.6
BATCH_SIZE = 40
# Retain the existing 3-month emphasis. Within one market rs3m is an affine transform of m3,
# not an independent ranking signal: the m3 coefficient is .30 + .25 / (1 + benchmark_m3/100).
MOMENTUM_WEIGHTS = {"w1": 0.2, "m1": 0.25, "m3": 0.3, "rs3m": 0.25}


# Display name of the Taiwan benchmark when themes_tw.py does not give one.
TW_BENCHMARK_NAMES = {"^TWII": "加權指數"}


class InsufficientData(Exception):
    pass


class ConfigError(Exception):
    pass


def default_config():
    return {"parents": PARENTS, "themes": THEMES, "benchmark": BENCHMARK}


def load_config(market="us"):
    """Theme definitions for a market. `tw` is imported lazily so the US job never needs themes_tw."""
    if market == "us":
        return default_config()
    if market != "tw":
        raise ConfigError(f"unknown market {market!r} (expected one of {', '.join(MARKETS)})")
    try:
        module = importlib.import_module("themes_tw")
    except ModuleNotFoundError as exc:
        if exc.name != "themes_tw":
            raise
        raise ConfigError("scripts/themes_tw.py not found: the Taiwan theme definitions are required for --market tw") from exc
    try:
        benchmark, parents, themes = module.BENCHMARK, module.PARENTS, module.THEMES
    except AttributeError as exc:
        raise ConfigError(f"themes_tw.py must define PARENTS, THEMES and BENCHMARK ({exc})") from exc
    name = getattr(module, "BENCHMARK_NAME", None)
    # BENCHMARK is a plain symbol like the US file; a (symbol, name) pair or {"symbol", "name"} also works.
    if isinstance(benchmark, dict):
        benchmark, name = benchmark.get("symbol"), name or benchmark.get("name")
    elif isinstance(benchmark, (tuple, list)):
        benchmark, name = benchmark[0], name or (benchmark[1] if len(benchmark) > 1 else None)
    if not isinstance(benchmark, str) or not benchmark:
        raise ConfigError("themes_tw.py BENCHMARK must be a Yahoo symbol such as '^TWII'")
    return {
        "parents": parents,
        "themes": themes,
        "benchmark": benchmark,
        "market": "tw",
        "benchmark_name": name or TW_BENCHMARK_NAMES.get(benchmark),
    }


def round2(value):
    if value is None:
        return None
    return round(float(value), 2) + 0.0


def parse_date(text):
    return date.fromisoformat(text)


def align_with_observations(bars, calendar, last_date):
    """Bounded closes and a real-bar mask on the benchmark calendar; never backfill or look ahead."""
    by_date = {day: close for day, close in bars if day <= last_date}
    out, observed = [], []
    current = None
    gap = 0
    for day in calendar:
        if day in by_date:
            current = by_date[day]
            gap = 0
        else:
            gap += 1
        out.append(current if gap <= MAX_CARRY_SESSIONS else None)
        observed.append(day in by_date)
    return out, observed


def align(bars, calendar, last_date):
    """Closes aligned with at most MAX_CARRY_SESSIONS forward fills, and None before listing."""
    return align_with_observations(bars, calendar, last_date)[0]


def period_return(values, bars_back, observed=None):
    if len(values) <= bars_back:
        return None
    if observed is not None and not (observed[-1 - bars_back] and observed[-1]):
        return None
    start, end = values[-1 - bars_back], values[-1]
    if start is None or end is None or start <= 0:
        return None
    return (end / start - 1) * 100


def ytd_return(values, calendar, observed=None):
    year_start = f"{calendar[-1][:4]}-01-01"
    base = None
    for index in range(len(calendar) - 1, -1, -1):
        if calendar[index] < year_start:
            if observed is not None and not observed[index]:
                return None
            base = values[index]
            break
    end = values[-1]
    if base is None or end is None or base <= 0 or (observed is not None and not observed[-1]):
        return None
    return (end / base - 1) * 100


def all_returns(values, calendar, observed=None):
    result = {key: period_return(values, bars, observed) for key, bars in PERIOD_BARS.items()}
    result["ytd"] = ytd_return(values, calendar, observed)
    return result


def relative_strength(theme_return, bench_return):
    if theme_return is None or bench_return is None:
        return None
    return ((1 + theme_return / 100) / (1 + bench_return / 100) - 1) * 100


def mean(values):
    return sum(values) / len(values) if values else None


def constituent_metrics(values, calendar, bench_returns, observed=None):
    returns = all_returns(values, calendar, observed)
    window = values[-MA_WINDOW:]
    above = None
    if (len(window) == MA_WINDOW and all(v is not None for v in window)
            and (observed is None or all(observed[-MA_WINDOW:]))):
        above = values[-1] > sum(window) / MA_WINDOW
    history = [v for index, v in enumerate(values) if index >= len(values) - HIGH_WINDOW
               and v is not None and (observed is None or observed[index])]
    from_high = None
    if len(history) >= 60 and values[-1] is not None and (observed is None or observed[-1]):
        from_high = min(0.0, (values[-1] / max(history) - 1) * 100)
    return {
        "close": values[-1],
        "returns": returns,
        "rs3m": relative_strength(returns["m3"], bench_returns["m3"]),
        "aboveMa50": above,
        "fromHi52": from_high,
    }


def equal_weight_daily_returns(members, point_count, observed_members=None):
    """(Daily return, contributor count), with None when no genuine consecutive closes exist."""
    out = []
    for offset in range(-point_count + 1, 0):
        daily = []
        for index, values in enumerate(members):
            if observed_members is not None and not (observed_members[index][offset - 1] and observed_members[index][offset]):
                continue
            before, after = values[offset - 1], values[offset]
            if before is not None and after is not None and before > 0:
                daily.append(after / before - 1)
        out.append((mean(daily), len(daily)))
    return out


def equal_weight_series(members, point_count, observed_members=None):
    """Daily equal-weight index over genuine consecutive closes only.

    A missing day and its recovery day both omit that member: a multi-session move must not be
    assigned to the recovery day. With no eligible members the index holds its prior level; this
    is an unavailable return, not evidence that the market was flat. Plain unfilled input may
    omit observed_members; aligned/filled input must supply the masks.
    """
    series = [100.0]
    for daily, _ in equal_weight_daily_returns(members, point_count, observed_members):
        series.append(series[-1] * (1 + (daily if daily is not None else 0.0)))
    return series


def series_data_quality(members, observed_members, dates):
    """Optional gap diagnostics; pre-listing history is not counted as a carried or expired quote."""
    carried, expired = 0, 0
    # Only matching members and masks contribute to this diagnostic.
    for values, observed in zip(members, observed_members, strict=False):
        started = False
        first_index = len(values) - len(dates)
        for index, real in enumerate(observed):
            started = started or real
            if index >= first_index and started and not real:
                if values[index] is None:
                    expired += 1
                else:
                    carried += 1
    contributors = [count for _, count in equal_weight_daily_returns(members, len(dates), observed_members)]
    if not (carried or expired) and all(contributors):
        return {}
    return {"dataQuality": {
        "maxCarrySessions": MAX_CARRY_SESSIONS,
        "carriedObservations": carried,
        "expiredObservations": expired,
        # One count per interval; item zero ends at payload.dates[1].
        "seriesReturnContributors": contributors,
        "seriesUnavailableDates": [day for day, count in zip(dates[1:], contributors, strict=False) if count == 0],
    }}


def momentum_score(returns, rs_m3):
    parts = {"w1": returns["w1"], "m1": returns["m1"], "m3": returns["m3"], "rs3m": rs_m3}
    if any(value is None for value in parts.values()):
        return None
    return sum(MOMENTUM_WEIGHTS[key] * parts[key] for key in MOMENTUM_WEIGHTS)


def rounded_returns(returns):
    return {key: round2(returns.get(key)) for key in PERIOD_KEYS}


def turnover_field(turnover, symbol, last_date):
    """{"turnover20": int} when the symbol's average turnover is known, else nothing (old files stay valid)."""
    average = turnover_average((turnover or {}).get(symbol) or [], last_date)
    return {"turnover20": int(round(average))} if average else {}


def build_payload(prices, config, today, turnover=None, *, recent_sessions=()):
    """Theme rotation payload from downloaded prices. Raises InsufficientData instead of guessing.

    `turnover` ({symbol: [(date, close x volume)]}) adds each constituent's 20-session average turnover."""
    bench_symbol = config.get("benchmark", BENCHMARK)
    bench_bars = prices.get(bench_symbol) or []
    if len(bench_bars) < PERIOD_BARS["m6"] + 1:
        raise InsufficientData(f"{bench_symbol} history too short ({len(bench_bars)} bars)")
    constituent_symbols = sorted({t[0] for theme in config["themes"] for t in theme["tickers"]})
    # The benchmark sets the calendar, but a trailing day needs most constituents to have a bar: Yahoo
    # sometimes serves an index one session ahead of its stocks (^TWII had 10-12, every stock stopped at 10-08),
    # and forward-filling the stocks over that day would show a 0% one-day move for all of them.
    present = [symbol for symbol in constituent_symbols if prices.get(symbol)]
    coverage_by_day = {}
    for symbol in present:
        for day, _ in prices[symbol]:
            coverage_by_day[day] = coverage_by_day.get(day, 0) + 1
    # Preserve interior benchmark sessions: deleting an outage would compress its multi-day move
    # into a false one-day recovery return. Only trim unsupported sessions at the end.
    calendar = [day for day, _ in bench_bars]
    # A missing interior SPY observation is a missing trading session, not a longer one-day move.
    if recent_sessions:
        calendar = sorted(set(calendar) | {d for d in recent_sessions if calendar[0] <= d <= calendar[-1]})
    bench_days = {day for day, _ in bench_bars}
    while calendar and (calendar[-1] not in bench_days or
                        (present and coverage_by_day.get(calendar[-1], 0) * 2 < len(present))):
        day = calendar.pop()
        observed = coverage_by_day.get(day, 0)
        print(f"{bench_symbol} pruned {day}: {observed}/{len(present)} observed constituents "
              f"({observed/len(present):.1%}, below 50%)", flush=True)
    if len(calendar) < PERIOD_BARS["m6"] + 1:
        raise InsufficientData(f"{bench_symbol} calendar with constituent data too short ({len(calendar)} days)")
    last_date = calendar[-1]
    last_day = parse_date(last_date)

    bench_values, bench_observed = align_with_observations(bench_bars, calendar, last_date)
    bench_returns = all_returns(bench_values, calendar, bench_observed)
    dates = calendar[-SERIES_POINTS:]

    def usable(symbol):
        bars = [(day, close) for day, close in (prices.get(symbol) or []) if day <= last_date]
        if not bars:
            return None, None, "missing"
        if (last_day - parse_date(bars[-1][0])).days > STALE_DAYS:
            return None, None, "stale"
        values, observed = align_with_observations(bars, calendar, last_date)
        if values[-1] is None:
            return None, None, "stale"
        return values, observed, None

    cache, observations = {}, {}
    skipped = {"missing": [], "stale": []}
    for symbol in constituent_symbols:
        values, observed, reason = usable(symbol)
        cache[symbol] = values
        observations[symbol] = observed
        if values is None:
            skipped[reason].append(symbol)

    # Coverage counts only constituents that are usable (present and fresh), so a run where most
    # tickers came back stale cannot overwrite a good file either.
    usable_count = len(constituent_symbols) - len(skipped["missing"]) - len(skipped["stale"])
    coverage = usable_count / len(constituent_symbols) if constituent_symbols else 0.0
    if coverage < MIN_COVERAGE:
        last_days = {}
        for symbol in constituent_symbols:
            bars = prices.get(symbol) or []
            if bars:
                last_days[bars[-1][0]] = last_days.get(bars[-1][0], 0) + 1
        common = ", ".join(f"{day} x{count}" for day, count in sorted(last_days.items(), reverse=True)[:5])
        raise InsufficientData(
            f"only {usable_count}/{len(constituent_symbols)} constituents have fresh data ({coverage:.0%}); "
            f"{bench_symbol} last bar {last_date} ({len(bench_bars)} bars), "
            f"missing {len(skipped['missing'])}, stale {len(skipped['stale'])}, "
            f"constituents' last bars: {common or 'none'}"
        )

    themes = []
    for theme in config["themes"]:
        members = []
        for symbol, name, note in theme["tickers"]:
            values = cache.get(symbol)
            if values is None:
                continue
            metrics = constituent_metrics(values, calendar, bench_returns, observations[symbol])
            members.append((symbol, name, note, values, metrics))
        per_period = {key: [m[4]["returns"][key] for m in members if m[4]["returns"][key] is not None] for key in PERIOD_KEYS}
        mean_returns = {key: mean(per_period[key]) for key in PERIOD_KEYS}
        median_returns = {key: (statistics.median(per_period[key]) if per_period[key] else None) for key in PERIOD_KEYS}
        rs = {
            "m1": relative_strength(mean_returns["m1"], bench_returns["m1"]),
            "m3": relative_strength(mean_returns["m3"], bench_returns["m3"]),
        }
        flags = [m[4]["aboveMa50"] for m in members if m[4]["aboveMa50"] is not None]
        breadth = (sum(1 for f in flags if f) / len(flags) * 100) if flags else None
        valid_count = len(members)
        momentum = momentum_score(mean_returns, rs["m3"]) if valid_count >= MIN_VALID else None
        etf = None
        if theme.get("etf"):
            etf_values, etf_observed, _ = usable(theme["etf"])
            if etf_values is not None:
                etf = {"symbol": theme["etf"], "returns": rounded_returns(all_returns(etf_values, calendar, etf_observed))}
        series = equal_weight_series([m[3] for m in members], SERIES_POINTS,
                                     [observations[m[0]] for m in members]) if members else None
        ordered = sorted(
            members,
            key=lambda m: (m[4]["returns"]["m1"] is None, -(m[4]["returns"]["m1"] or 0.0)),
        )
        themes.append(
            {
                "key": theme["key"],
                "name": theme["name"],
                "parent": theme["parent"],
                "description": theme["description"],
                "etf": etf,
                "count": len(theme["tickers"]),
                "validCount": valid_count,
                "returns": rounded_returns(mean_returns),
                "median": rounded_returns(median_returns),
                "rs": {"m1": round2(rs["m1"]), "m3": round2(rs["m3"])},
                "breadth50": round2(breadth),
                "momentum": round2(momentum),
                "rank": None,
                "series": [round2(v) for v in series] if series else [],
                **series_data_quality([m[3] for m in members], [observations[m[0]] for m in members], dates),
                "constituents": [
                    {
                        "symbol": symbol,
                        "name": name,
                        "note": note,
                        "close": round(metrics["close"], 2),
                        "returns": rounded_returns(metrics["returns"]),
                        "rs3m": round2(metrics["rs3m"]),
                        "aboveMa50": metrics["aboveMa50"],
                        "fromHi52": round2(metrics["fromHi52"]),
                        **({"priceAsOf": next(day for day, _ in reversed(prices[symbol]) if day <= last_date)}
                           if not observations[symbol][-1] else {}),
                        **turnover_field(turnover, symbol, last_date),
                    }
                    for symbol, name, note, _values, metrics in ordered
                ],
            }
        )

    ranked = sorted((t for t in themes if t["momentum"] is not None), key=lambda t: -t["momentum"])
    for position, theme in enumerate(ranked, start=1):
        theme["rank"] = position
    unranked = [t for t in themes if t["rank"] is None]
    themes = ranked + unranked

    bench_series = equal_weight_series([bench_values], SERIES_POINTS)
    generated = today.astimezone(timezone.utc) if today.tzinfo else today.replace(tzinfo=timezone.utc)
    payload = {
        "version": 1,
        "generatedAt": generated.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asOf": last_date,
        "dates": dates,
        "benchmark": {
            "symbol": bench_symbol,
            "returns": rounded_returns(bench_returns),
            "series": [round2(v) for v in bench_series],
        },
        "parents": [dict(parent) for parent in config["parents"]],
        "themes": themes,
        "skipped": {key: sorted(value) for key, value in skipped.items()},
        "coverage": round(coverage, 3),
    }
    # Only non-US configs carry these keys, so the US file stays byte-for-byte what it always was.
    if config.get("market"):
        payload["market"] = config["market"]
    if config.get("benchmark_name"):
        payload["benchmark"]["name"] = config["benchmark_name"]
    return payload


# --------------------------------------------------------------------------- download


def _field_series(downloaded, symbol, single, field):
    """One column ("Close" / "Volume") of a yfinance frame for one symbol, any column layout; None when absent."""
    if downloaded is None or getattr(downloaded, "empty", True):
        return None
    columns = downloaded.columns
    try:
        if getattr(columns, "nlevels", 1) > 1:
            if symbol in set(columns.get_level_values(0)):
                return downloaded[symbol][field]
            if symbol in set(columns.get_level_values(1)):
                return downloaded[field][symbol]
            return None
        if single:
            return downloaded[field]
    except KeyError:
        return None
    return None


def extract_bars(downloaded, symbol, single):
    """[(YYYY-MM-DD, close)] for one symbol from a yfinance frame (any column layout)."""
    series = _field_series(downloaded, symbol, single, "Close")
    if series is None:
        return []
    bars = []
    for index, value in series.dropna().items():
        close = float(value)
        if close > 0 and close == close:
            bars.append((index.strftime("%Y-%m-%d"), close))
    bars.sort()
    return bars


def extract_turnover(downloaded, symbol, single):
    """[(YYYY-MM-DD, close x volume)] for one symbol; days without a positive close and volume are dropped."""
    closes = _field_series(downloaded, symbol, single, "Close")
    volumes = _field_series(downloaded, symbol, single, "Volume")
    if closes is None or volumes is None:
        return []
    rows = []
    for index, close in closes.items():
        volume = volumes.get(index)
        if close is None or volume is None:
            continue
        close, volume = float(close), float(volume)
        if close == close and volume == volume and close > 0 and volume > 0:
            rows.append((index.strftime("%Y-%m-%d"), close * volume))
    rows.sort()
    return rows


def turnover_average(rows, last_date):
    """Mean daily turnover over the latest TURNOVER_WINDOW sessions up to last_date; None with too few sessions."""
    window = [value for day, value in rows if day <= last_date][-TURNOVER_WINDOW:]
    return sum(window) / len(window) if len(window) >= TURNOVER_MIN_DAYS else None


def download_prices(symbols, downloader=None, sleep=time.sleep, turnover=None, *, reference_symbols=(), now=None):
    """Downloads 1y of daily closes in batches; one retry round for symbols that came back empty.

    When `turnover` is a dict it is filled with {symbol: [(date, close x volume)]} from the same download."""
    if downloader is None:
        import yfinance as yf

        def downloader(batch):
            return yf.download(
                batch,
                period="1y",
                interval="1d",
                progress=False,
                threads=False,
                auto_adjust=False,
                actions=False,
                group_by="ticker",
                timeout=30,
            )

    prices = {}
    now = now or datetime.now(timezone.utc)
    refs = set(reference_symbols)

    def run(pending):
        for start in range(0, len(pending), BATCH_SIZE):
            batch = pending[start : start + BATCH_SIZE]
            downloaded = None
            for attempt in range(1, 4):
                try:
                    downloaded = downloader(batch)
                    break
                except Exception as exc:  # noqa: BLE001 - network errors vary by library version
                    print(f"batch {start // BATCH_SIZE + 1} attempt {attempt} failed: {type(exc).__name__}: {exc}")
                    sleep(5 * attempt)
            for symbol in batch:
                single = len(batch) == 1
                observed = downloaded
                if symbol in refs:
                    from scripts.index_daily import _extract
                    from scripts.recent_daily_sessions import repair
                    observed, _ = repair(symbol, _extract(downloaded, symbol, single), now,
                                         exchange="XNYS", settle_minutes=SETTLE_MINUTES)
                    single = True
                bars = extract_bars(observed, symbol, single=single)
                if bars:
                    prices[symbol] = bars
                    if turnover is not None:
                        turnover[symbol] = extract_turnover(observed, symbol, single=single)

    run(list(symbols))
    missing = [s for s in symbols if s not in prices and s not in refs]
    if missing:
        print(f"retrying {len(missing)} symbols without data: {' '.join(missing)}")
        run(missing)
    return prices


def theme_session(now, market):
    if market == "us":
        return latest_completed_session(market, now, settle_minutes=SETTLE_MINUTES)
    # Keep the Taiwan publisher's existing 13:45 local policy; this change
    # concerns US regular sessions, holidays and early closes.
    local = now.astimezone(ZoneInfo("Asia/Taipei"))
    return (local.date() - timedelta(days=1) if local.weekday() < 5 and local.time() < clock_time(13, 45)
            else local.date()).isoformat()


def drop_open_session(prices, now, market="us"):
    """Exclude every bar beyond the last completed regular trading session."""
    anchor = theme_session(now, market)
    return {symbol: [(day, value) for day, value in bars if day <= anchor]
            for symbol, bars in prices.items()}


def write_atomic(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return jsonio.write_json_atomic(path, value, compact=True, newline=True, allow_nan=True,
                                   create_dirs=False, mode=0o666)


def all_symbols(config):
    symbols = {config.get("benchmark", BENCHMARK)}
    for theme in config["themes"]:
        symbols.update(t[0] for t in theme["tickers"])
        if theme.get("etf"):
            symbols.add(theme["etf"])
    return sorted(symbols)


def unlisted_constituents(config, market, report_dir):
    """Constituents absent from the published full-market list: delisted, renamed, or the ticker was reused."""
    try:
        with open(os.path.join(report_dir, "universe.json"), encoding="utf-8") as handle:
            entry = json.load(handle)["markets"][market.upper()]
        listed = {row[0] for row in entry["rows"]} if entry.get("scope") == "full" else set()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return []
    if not listed:
        return []  # no full-market list to compare with
    return [(theme["key"], symbol, name) for theme in config["themes"]
            for symbol, name, _note in theme["tickers"] if symbol not in listed]


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Build the theme rotation file for one market.")
    parser.add_argument("--market", choices=MARKETS, help="us (default) or tw; env THEMES_MARKET is the fallback")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args([] if argv is None else argv)
    market = args.market or (os.environ.get("THEMES_MARKET") or "us").strip().lower()
    try:
        config = load_config(market)
    except ConfigError as exc:
        print(f"{OUT_FILES.get(market, 'themes file')} not updated: {exc}")
        return 1
    out_name = OUT_FILES[market]
    out_path = os.environ.get("THEMES_OUT_PATH") or os.path.join(os.path.dirname(DEFAULT_OUT), out_name)
    symbols = all_symbols(config)
    for key, symbol, name in unlisted_constituents(config, market, os.path.dirname(out_path)):
        print(f"::warning::{out_name} {key}: {symbol} ({name}) is not in the full-market list; "
              "check for a delisting or a new ticker")
    print(f"[{market}] downloading {len(symbols)} symbols")
    turnover = {}
    now = datetime.now(timezone.utc)
    recent = []
    if market == "us":
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)  # Direct execution: python scripts/build_themes.py
        from scripts.recent_daily_sessions import completed_sessions
        recent = completed_sessions("XNYS", now, settle_minutes=SETTLE_MINUTES).strftime("%Y-%m-%d").tolist()
        refs = {config.get("benchmark", BENCHMARK)} | {t["etf"] for t in config["themes"] if t.get("etf")}
        prices = download_prices(symbols, turnover=turnover, reference_symbols=refs, now=now)
    else:
        prices = download_prices(symbols, turnover=turnover)
    anchor = theme_session(now, market)
    bench = config.get("benchmark", BENCHMARK)
    before = (prices.get(bench) or [(None, None)])[-1][0]
    prices = drop_open_session(prices, now, market)
    after = (prices.get(bench) or [(None, None)])[-1][0]
    print(f"[{market}] completed={anchor}; {bench} benchmark {before} -> {after}", flush=True)
    try:
        payload = build_payload(prices, config, now, turnover, recent_sessions=recent)
    except InsufficientData as exc:
        print(f"{out_name} not updated: {exc}")
        # a few raw series, to tell a data-source problem from a logic problem
        sample = [config.get("benchmark", BENCHMARK)] + [t[0] for t in config["themes"][0]["tickers"][:3]]
        for symbol in sample:
            print(f"  {symbol}: {len(prices.get(symbol) or [])} bars, last 4: {(prices.get(symbol) or [])[-4:]}")
        return 1
    skipped = payload["skipped"]
    if skipped["missing"] or skipped["stale"]:
        print(f"skipped missing={' '.join(skipped['missing'])} stale={' '.join(skipped['stale'])}")
    size = write_atomic(out_path, payload)
    print(f"wrote {out_path} ({size} bytes, asOf {payload['asOf']}, {len(payload['themes'])} themes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
