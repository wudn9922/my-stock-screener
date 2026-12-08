"""Report evidence for #588 without executing the archive writer or publisher."""
import argparse
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from us_dividend_diagnostic_detail import describe
from build_universe_full import AdjustmentHold, Network, Run, dividend, kline, sessions

alpaca_bars = kline.alpaca_bars


SYMBOLS = ("GPC", "KMB", "EXC", "D", "BAC", "NTRS", "PEP", "WY", "KIM", "KHC", "MOS")
BUDGET_SECONDS = 360


class YahooUnavailable(Exception):
    pass


class PublicYahoo(Network):
    """Use the normal chart coordinates, with no auth workaround or retry loop."""

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        import requests

        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0"
        self.crumb = None
        self.last_failure = None
        self.clock = clock
        self.sleep = sleep
        self.last = None
        self.denied = None

    def get_json(self, url, params=None, headers=None, timeout=30):
        self.last_failure = None
        if self.denied:
            raise YahooUnavailable(f"yahoo-source-stopped:{self.denied}")
        if self.last is not None:
            self.sleep(max(0, 10 - (self.clock() - self.last)))
        self.last = self.clock()
        import requests

        try:
            result = self.session.get(url, params=params, headers=headers, timeout=min(timeout, 20),
                                      allow_redirects=False)
        except requests.RequestException:
            self.last_failure = "yahoo-transport-error"
            raise YahooUnavailable(self.last_failure) from None
        if result.status_code != 200:
            reason = f"http-{result.status_code}"
            if result.status_code in (401, 403, 429):
                self.denied = reason  # No next request on a denied source, irrespective of Retry-After.
            self.last_failure = f"yahoo:{reason}"
            raise YahooUnavailable(self.last_failure)
        try:
            payload = result.json()
        except ValueError:
            self.last_failure = "yahoo-invalid-json"
            raise YahooUnavailable(self.last_failure) from None
        if not isinstance(payload, dict):
            self.last_failure = "yahoo-invalid-json"
            raise YahooUnavailable(self.last_failure)
        return payload


class BoundedAlpaca:
    """Same authenticated SIP GET as the existing read-only comparison job."""

    def __init__(self):
        self.result = None
        self.denied = None
        self.last = None
        self.remaining = 33  # Cap separately from the per-symbol and total time budgets.

    def request(self, params):
        import requests

        if self.denied:
            self.result = f"alpaca-source-stopped:{self.denied}"
            return None
        if not alpaca_bars.enabled():
            self.result = "alpaca-credentials-unavailable"
            return None
        if (params.get("feed") != "sip" or params.get("adjustment") != "split"
                or params.get("timeframe") != "1Day" or params.get("symbols") not in SYMBOLS):
            self.result = "alpaca-unexpected-query"
            return None
        try:
            start, end = (datetime.fromisoformat(params[key]) for key in ("start", "end"))
            free_eligible = start <= end <= datetime.now(UTC) - timedelta(minutes=15)
        except (KeyError, TypeError, ValueError):
            free_eligible = False
        if not free_eligible:
            self.result = "alpaca-request-outside-free-history"
            return None
        if not self.remaining:
            self.result = "alpaca-request-budget-exhausted"
            return None
        self.remaining -= 1
        if self.last is not None:
            time.sleep(max(0, 1 - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        headers = {
            "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY_ID"],
            "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET_KEY"],
        }
        try:
            response = requests.get(alpaca_bars.URL, params=params, headers=headers, timeout=20,
                                    allow_redirects=False)
            if response.status_code != 200:
                self.result = f"alpaca:http-{response.status_code}"
                if response.status_code in (401, 403, 429):
                    self.denied = f"http-{response.status_code}"
                return None
            data = response.json()
        except requests.RequestException:
            self.result = "alpaca-transport-error"
            return None
        except ValueError:
            self.result = "alpaca-invalid-json"
            return None
        if not isinstance(data, dict):
            self.result = "alpaca-invalid-json"
            return None
        self.result = None
        return data


def diagnose(run, symbol, alpaca, details=None):
    import kline_archive as archive

    if not sessions.archive_reference(run.args.archive_dir, "us", symbol, run.now):
        return "indeterminate", "archive-index-or-hash-check-failed", 0
    archived = archive.symbol_rows(run.args.archive_dir, symbol)
    if not archived:
        return "indeterminate", "empty-archive", 0
    if run.time_left() < 40:
        return "indeterminate", "dry-run-budget-exhausted", 0

    seen = {}
    alpaca.result = None
    real_events = dividend.events_for_tail
    real_append = dividend.verified_append
    real_same_basis = dividend.same_basis
    real_corroborates = dividend.corroborates

    real_proved_split = dividend.proved_split

    def watch_split(retained, fresh, splits):
        # These are the final normalized rows, even if adjustment_source had to
        # refetch a complete frame; do not couple evidence to the first download.
        seen["rows"] = (retained, fresh)
        return real_proved_split(retained, fresh, splits)

    def watch_events(*args, **kwargs):
        packet, _, first, last = args
        seen["packet"] = (packet, first, last)
        events = real_events(*args, **kwargs)
        seen["events"] = "valid" if len(events) == 1 and events[0] and events[0].currency == "USD" else (
            "missing" if not events else "ambiguous-or-invalid")
        return events

    def watch_append(symbol, retained, source, event, independent, expected):
        seen["independent"] = independent
        tip = retained[-1][0]
        tail = [row[0] for row in source if row[0] > tip]
        if list(expected) != tail:
            seen["gate"] = "completed-session-tail-mismatch"
        elif alpaca.result:
            seen["gate"] = alpaca.result
        elif not alpaca_bars.enabled():
            seen["gate"] = "alpaca-credentials-unavailable"
        elif {tip, *tail} - independent.keys():
            seen["gate"] = "alpaca-witness-missing"
        result = real_append(symbol, retained, source, event, independent, expected)
        seen["appended"] = result
        return result

    def watch_corroborates(*args, **kwargs):
        ok = real_corroborates(*args, **kwargs)
        if not ok:
            seen.setdefault("gate", "corroborates")
        return ok

    def watch_basis(before, after, factor):
        ok = real_same_basis(before, after, factor)
        # The implementation also calls this with factor=1 to establish that a
        # price moved. A False for that comparison is not evidence of a failure.
        if not ok and factor != 1:
            seen.setdefault("gate", "same-basis")
        return ok

    oldest = datetime.fromisoformat(archived[0][0]).replace(tzinfo=UTC)
    try:
        frame = run.fetch_chart(symbol, (oldest - timedelta(days=1), run.now))
        if frame.empty:
            return "indeterminate", "empty-yahoo-frame", 0
        with (patch.object(dividend, "proved_split", side_effect=watch_split),
              patch.object(dividend, "events_for_tail", side_effect=watch_events),
              patch.object(dividend, "verified_append", side_effect=watch_append),
              patch.object(dividend, "corroborates", side_effect=watch_corroborates),
              patch.object(dividend, "same_basis", side_effect=watch_basis)):
            result, correction = run.adjustment_source(symbol, frame)
    except YahooUnavailable as exc:
        return "indeterminate", str(exc), 0  # This exception contains only our fixed reason codes.
    except AdjustmentHold as exc:
        if getattr(run.net, "denied", None):
            return "indeterminate", f"yahoo-source-stopped:{run.net.denied}", 0
        if exc.reason == "history-unavailable" and getattr(run.net, "last_failure", None):
            return "indeterminate", run.net.last_failure, 0
        gate = seen.get("gate")
        if gate is None and seen.get("events") not in (None, "valid"):
            gate = "events-" + seen["events"]
        if gate in ("alpaca-credentials-unavailable", "alpaca-transport-error", "alpaca-invalid-json",
                    "alpaca-request-budget-exhausted", "alpaca-request-outside-free-history") or (
            gate and gate.startswith(("alpaca:http-", "alpaca-source-stopped:"))
        ):
            return "indeterminate", gate, 0
        affected = exc.reason
        return "hold", affected + (f":{gate}" if gate else ""), 0

    finally:
        if details is not None and "packet" in seen and "rows" in seen:
            try:
                details.update(describe(*seen["packet"], *seen["rows"], seen.get("independent", {})))
            except (ArithmeticError, KeyError, ValueError, TypeError, AttributeError, IndexError):
                details["detailUnavailable"] = "invalid-diagnostic-input"

    if correction is not None:
        return "indeterminate", "correction-returned-not-append", 0
    if not seen.get("appended"):
        return "indeterminate", "no-new-verified-cash-append", 0
    observed = {row[0]: row for row in archive.frame_rows(result)}
    rows = [row for row in archived if row[0] not in run.closed_dates("US")]
    if not all(observed.get(row[0]) == row for row in rows):
        return "hold", "returned-history-rewrite-rejected-by-dry-run", 0
    return "verified-append", "same-basis-and-independent-sip-verified", len(seen["appended"])


def report(archive_dir, scratch, yahoo, alpaca, *, now=None, symbols=SYMBOLS, details=None):
    args = SimpleNamespace(archive_dir=Path(archive_dir), cache_dir=scratch, budget=BUDGET_SECONDS,
                           markets=("US",), offline=False)
    with (patch.object(kline, "LOG_PATH", Path(scratch) / "kline-corrections.json"),
          patch.object(alpaca_bars, "_request", side_effect=alpaca.request)):
        run = Run(args, net=yahoo, now=now, log=lambda _: None)
        for i, symbol in enumerate(symbols):
            if i in (4, 8) and not getattr(yahoo, "denied", None) and run.time_left() >= 70:
                run.sleep(30)
            try:
                info = details.setdefault(symbol, {}) if details is not None else None
                yield (symbol, *diagnose(run, symbol, alpaca, info))
            except Exception as exc:  # noqa: BLE001 - one broken source row must not stop the cohort
                # No raw HTTP payload, credential, or exception message in public workflow logs.
                yield symbol, "indeterminate", "unexpected:" + type(exc).__name__, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, required=True)
    args = parser.parse_args()
    print("| Symbol | Result | Reason | New bars |", flush=True)
    print("| --- | --- | --- | ---: |", flush=True)
    with TemporaryDirectory(prefix="kline-dividend-dry-run-") as scratch:
        details = {}
        for row in report(args.archive_dir, scratch, PublicYahoo(), BoundedAlpaca(), details=details):
            print("| " + " | ".join(map(str, row)) + " |", flush=True)
        print("\nDiagnostic evidence (public chart fields only; hypothetical factors are not proof):\n\n```jsonl")
        for symbol in SYMBOLS:
            print(json.dumps({"symbol": symbol, **(details.get(symbol) or {"detailUnavailable": "event-gate-not-reached"})},
                             ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        print("```")


if __name__ == "__main__":
    main()
