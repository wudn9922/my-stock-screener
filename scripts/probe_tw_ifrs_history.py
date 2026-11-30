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

import build_financials_tw_finmind as fm
from finmind_client import Http, fetch_rows, request_interval

SAMPLE = ("2330", "2317", "2881", "5483", "1301")
WINDOWS = {"2013–2014": ("2013-01-01", "2014-12-31"), "2015–2016": ("2015-01-01", "2016-12-31")}


def emit(**record):
    print(json.dumps(record, ensure_ascii=False))


class WindowHttp(Http):
    def __init__(self, end):
        super().__init__()
        self.end = end

    def get(self, url, headers):
        return super().get(f"{url}&end_date={self.end}", headers)


def finmind(output):
    token = os.environ.get("FINMIND_TOKEN", "").strip()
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
    if output:
        output.write_bytes(gzip.compress(json.dumps(sample, ensure_ascii=False).encode()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="optional path for compressed raw records")
    finmind(parser.parse_args().output)
