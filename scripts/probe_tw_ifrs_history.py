"""Read-only acceptance probe for Taiwan's 2013–2014 IFRS history."""

import argparse
from collections import Counter
from fractions import Fraction
import gzip
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas" / "scripts"))

import build_financials_tw_finmind as fm
import build_fundamentals_tw as tw
import build_fundamentals_tw_finmind as fmo
from finmind_client import Http, fetch_rows, request_interval

SAMPLE = ("2330", "2317", "2881", "5483", "1301")
EXTENDED = ("5347", "8069", "8299", "6121", "6147", "2801", "2882", "2891",
            "1101", "2002", "2303", "2454", "2412", "1303", "1216")
WINDOWS = {"2013–2014": ("2013-01-01", "2014-12-31"), "2015–2016": ("2015-01-01", "2016-12-31")}
FIELDS = {
    "pl": ("revenue", "netIncome", "epsBasic", *fm.PL_LINES),
    "bs": (*fm.BS_LINES, "totalDebt"),
    "cf": (*fm.CF_LINES, fm.INTEREST_FIELD),
}
MODES = {"pl": "quarter", "cf": fm.CF_MODE}


def emit(**record):
    print(json.dumps(record, ensure_ascii=False))


class WindowHttp(Http):
    def __init__(self, end):
        super().__init__()
        self.end = end

    def get(self, url, headers):
        return super().get(f"{url}&end_date={self.end}", headers)


def fetch_sample(sample, codes):
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    if not token:
        raise SystemExit("FINMIND_TOKEN is unavailable")
    counter = {"requests": 0, "limit": 2 * len(codes) * len(fm.DATASETS) + 20}
    for label, (start, end) in WINDOWS.items():
        statements = sample.setdefault(label, {})
        http = WindowHttp(end)
        for code in codes:
            stock = statements.setdefault(code, {})
            for name, dataset in fm.DATASETS.items():
                if name in stock:
                    continue
                if counter["requests"]:
                    time.sleep(request_interval(token))
                rows = fetch_rows(http, dataset, code, start, token, time.sleep, print, counter)
                dates = [row["date"] for row in rows if isinstance(row, dict) and isinstance(row.get("date"), str)]
                stock[name] = [row for row in rows if isinstance(row, dict) and start <= str(row.get("date") or "") <= end]
                emit(window=label, code=code, statement=name, received=len(rows),
                     dates=[min(dates), max(dates)] if dates else [], in_window=len(stock[name]))


def summarize(label, companies):
    denominators, present, labels = Counter(), Counter(), Counter()
    for code, statements in companies.items():
        parsed = fm.parse_stock(code, statements)
        annual, quarterly, _ = fm.derive(parsed, MODES)
        for key, value in fm.interest_periods(parsed["cf"])["quarterly"].items():
            quarterly.setdefault(key, {})[fm.INTEREST_FIELD] = value
        emit(window=label, code=code, annual={year: {field: values.get(field) for field in FIELDS["pl"][:3]}
                                             for year, values in annual.items()})
        for name, fields in FIELDS.items():
            seasons = set()
            for row in statements[name]:
                season = fmo.season_of(row.get("date"))
                if not season or str(row.get("stock_id") or code) != code:
                    continue
                seasons.add(tw.parse_season(season))
                pair = (name, str(row.get("type") or ""), str(row.get("origin_name") or ""))
                if not pair[1].endswith(fm.PERCENT_SUFFIX):
                    labels[pair] += 1
            denominators[name] += len(seasons)
            for field in fields:
                present[field] += sum(quarterly.get(key, {}).get(field) is not None for key in seasons)
    return denominators, present, labels


def gate(sample):
    earlier, later = WINDOWS
    if not sample[earlier] or sample[earlier].keys() != sample[later].keys():
        raise ValueError("both windows must contain the same companies")
    old_totals, old_present, old_labels = summarize(earlier, sample[earlier])
    new_totals, new_present, new_labels = summarize(later, sample[later])
    failures = []
    for name, fields in FIELDS.items():
        totals = (old_totals[name], new_totals[name])
        if not all(totals):
            raise ValueError(f"no company-quarter denominator in {name}")
        for field in fields:
            old, now = Fraction(old_present[field], totals[0]), Fraction(new_present[field], totals[1])
            drop = (now - old) * 100
            emit(field=field, statement=name, early=[old_present[field], totals[0]], recent=[new_present[field], totals[1]],
                 early_pct=round(100 * float(old), 2), recent_pct=round(100 * float(now), 2),
                 drop_pp=round(float(drop), 2))
            if drop > 5:
                failures.append(field)
    for name, kind, origin in sorted(old_labels.keys() - new_labels.keys()):
        hits = [field for field, _ in fm.hits_of(name, kind, origin)] + fm.core_of(name, kind, origin)
        targets = sorted({"totalDebt" if field in fm.DEBT_LINES else field for field in hits})
        emit(early_only=True, statement=name, type=kind, origin=origin,
             rows=old_labels[name, kind, origin], targets=targets)
    emit(stop=bool(failures), companies=len(sample[earlier]), fields_over_5pp=failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="read previously captured raw records")
    parser.add_argument("--expand", action="store_true", help="fetch missing records for the 20-stock sample")
    parser.add_argument("--output", type=Path, help="optional path for compressed raw records")
    args = parser.parse_args()
    sample = json.loads(gzip.decompress(args.input.read_bytes())) if args.input else {}
    if not args.input or args.expand:
        fetch_sample(sample, SAMPLE + EXTENDED if args.expand else SAMPLE)
    if args.output:
        args.output.write_bytes(gzip.compress(json.dumps(sample, ensure_ascii=False).encode()))
    gate(sample)
