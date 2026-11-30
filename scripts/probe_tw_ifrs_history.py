"""Read-only acceptance probe for Taiwan's 2013–2014 IFRS history."""

import argparse
from collections import Counter
import gzip
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas" / "scripts"))

import backfill_financials_tw_mops as mops
import build_financials_tw_finmind as fm
import build_fundamentals_tw as tw
from finmind_client import Http, fetch_rows, request_interval

SAMPLE = {"2330": "sii", "2317": "sii", "2881": "sii", "5483": "otc", "1301": "sii"}
WINDOWS = {"2013–2014": ("2013-01-01", "2014-12-31"), "2015–2016": ("2015-01-01", "2016-12-31")}


def emit(**record):
    print(json.dumps(record, ensure_ascii=False))


def save(name, document):
    output = Path(os.environ["RUNNER_TEMP"], name)
    output.write_bytes(gzip.compress(json.dumps(document, ensure_ascii=False).encode()))


class WindowHttp(Http):
    def __init__(self, end):
        super().__init__()
        self.end = end

    def get(self, url, headers):
        return super().get(f"{url}&end_date={self.end}", headers)


def finmind():
    token = os.environ["FINMIND_TOKEN"].strip()
    if not token:
        raise SystemExit("FINMIND_TOKEN is unavailable")
    counter = {"requests": 0, "limit": 40}
    sample = {}
    for label, (start, end) in WINDOWS.items():
        sample[label], totals, misses = {}, Counter(), Counter()
        http = WindowHttp(end)
        for code in SAMPLE:
            sample[label][code] = {}
            for name, dataset in fm.DATASETS.items():
                if counter["requests"]:
                    time.sleep(request_interval(token))
                rows = fetch_rows(http, dataset, code, start, token, time.sleep, print, counter)
                dates = [row["date"] for row in rows if isinstance(row.get("date"), str)]
                window = [row for row in rows if start <= str(row.get("date") or "") <= end]
                sample[label][code][name] = window
                parsed = fm.parse_dataset(name, window, code)
                total, unmatched = sum(parsed["types"].values()), sum(parsed["unmatched"].values())
                totals[name] += total
                misses[name] += unmatched
                emit(window=label, code=code, statement=name, received=len(rows),
                     dates=[min(dates), max(dates)] if dates else [], in_window=len(window),
                     types=total, unmatched=unmatched,
                     unmatched_pct=round(100 * unmatched / total, 2) if total else None,
                     common_unmatched=[[kind, origin, count]
                                       for (kind, origin), count in parsed["unmatched"].most_common(5)])
            parsed = fm.parse_stock(code, sample[label][code])
            annual, _, _ = fm.derive(parsed, {"pl": "quarter", "cf": "ytd"})
            emit(window=label, code=code, annual={year: {field: values.get(field)
                 for field in ("revenue", "netIncome", "epsBasic")} for year, values in annual.items()})
        total, unmatched = sum(totals.values()), sum(misses.values())
        emit(window=label, total=total, unmatched=unmatched, totals=totals, misses=misses,
             unmatched_pct=round(100 * unmatched / total, 2) if total else None,
             stop=label == "2013–2014" and unmatched * 100 > 5 * total)
    save("finmind-ifrs-probe.json.gz", sample)


def mops_q4():
    report = Path(__file__).resolve().parents[1] / "docs" / "report"
    store = tw.load_store(json.loads((report / "fundamentals" / "tw.json").read_text()))
    http = tw.Http()
    received = {}

    def parse(text, minimum):
        rich = mops.parse_income_page(text, minimum)
        totals = rich["format_rows"].values()
        rows = sum(row["rows"] for row in totals)
        failure_pct = 100 * rich["unparsed"] / rows if rows else 0
        result = {"companies": rich["companies"], "formats": rich["format_rows"],
                  "failure_pct": round(failure_pct, 3), "stop": failure_pct > 5}
        try:
            result["core"] = tw.parse_mops(text, minimum)["entries"]
        except tw.MopsFormatError as error:
            result.update(stop=True, core_error=str(error), core={})
        return result

    for market in ("sii", "otc"):
        for season in ("2013Q4", "2014Q4"):
            if received:
                time.sleep(tw.MOPS_DELAY + tw.MOPS_JITTER)
            key = f"{season}:{market}"
            try:
                page = tw.fetch_mops(http, season, market, store, parse=parse)
            except (tw.MopsBlocked, tw.MopsTransportError, tw.MopsFormatError) as error:
                received[key] = {"error": type(error).__name__, "detail": str(error)}
                emit(page=key, **received[key])
                break
            core = page.pop("core")
            received[key] = {**page, "sample": {code: core.get(code) for code in SAMPLE if SAMPLE[code] == market}}
            emit(page=key, **received[key])
            if page["stop"]:
                break
    save("mops-ifrs-probe.json.gz", received)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("finmind", "mops"))
    if parser.parse_args().source == "finmind":
        finmind()
    else:
        mops_q4()
