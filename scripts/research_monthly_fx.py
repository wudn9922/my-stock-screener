"""Official reference conversions: USD per unit, never a transaction price or a filled gap."""
from __future__ import annotations

import argparse
import calendar
import csv
import io
from http.client import HTTPException
import json
import math
import re
import statistics
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zipfile import BadZipFile, ZipFile

from research_ecb_calendar import target_session
from research_io import ROOT, read, write

PATH = Path("docs/report/fx/usd-monthly.json")
STAGED = "_usd-monthly.json"
START = "2010-01"
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
FED_URL = "https://www.federalreserve.gov/releases/h10/data/FRB_h10_xml.zip"
TREASURY_URL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange"
PAGES = {
    "ECB": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html",
    "H.10": "https://www.federalreserve.gov/releases/h10/",
    "Treasury": "https://fiscaldata.treasury.gov/datasets/treasury-reporting-rates-exchange/",
}
ATTRIBUTION = {
    "ECB": {"terms": "https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html",
            "note": "European Central Bank. Free reference data; Atlas calculates USD cross-rates and monthly statistics."},
    "H.10": {"terms": "https://www.federalreserve.gov/disclaimer.htm",
             "note": "Federal Reserve Board H.10 public-domain bilateral rates. Converted to USD per unit by Atlas."},
    "Treasury": {"terms": "https://fiscaldata.treasury.gov/about-us/",
                 "note": "U.S. Treasury Fiscal Data. Inverted quarter-end government reporting rates, not monthly means."},
}
# Exact official currency issues; do not identify an issue by a country or substring.
TREASURY_KEYS = {
    "CNY": ["China-Renminbi"], "CAD": ["Canada-Dollar"], "EUR": ["Euro Zone-Euro"],
    "HKD": ["Hong Kong-Dollar"], "BRL": ["Brazil-Real"], "GBP": ["United Kingdom-Pound", "United Kingdom-Pound Sterling"],
    "SGD": ["Singapore-Dollar"], "JPY": ["Japan-Yen"], "ARS": ["Argentina-Peso"],
    "MXN": ["Mexico-New Peso", "Mexico-Peso"], "KRW": ["Korea-Won"], "AUD": ["Australia-Dollar"],
    "MYR": ["Malaysia-Ringgit"], "INR": ["India-Rupee"], "CHF": ["Switzerland-Franc"],
    "CLP": ["Chile-Peso"], "TWD": ["Taiwan-Dollar"], "ZAR": ["South Africa-Rand"],
    "PEN": ["Peru-Nuevo Sol", "Peru-Sol"], "ILS": ["Israel-Shekel"], "TRY": ["Turkey-New Lira", "Turkey-Lira"],
    "IDR": ["Indonesia-Rupiah"], "DKK": ["Denmark-Krone"], "COP": ["Colombia-Peso"], "VND": ["Vietnam-Dong"],
    "SEK": ["Sweden-Krona"], "PHP": ["Philippines-Peso"], "KZT": ["Kazakhstan-Tenge"], "THB": ["Thailand-Baht"],
    "AED": ["United Arab Emirates-Dirham"],
}
QUARTERLY = set("ARS CLP PEN COP VND KZT AED".split())
ECB_CODES = set(TREASURY_KEYS) - QUARTERLY - {"TWD"}
# Board's RXI$US_N daily observations are USD/foreign; RXI_N daily are foreign/USD.
FED_CODES = dict(zip("AUD EUR GBP ZAR BRL CAD CNY DKK HKD INR JPY MYR MXN SGD KRW SEK CHF TWD THB".split(),
                     "AL EU UK SF BZ CA CH DN HK IN JA MA MX SI KO SD SZ TA TH".split(), strict=True))
MIN_DATE = date(2010, 1, 1)
MAX_BYTES = 8_000_000


def source(code):
    return "Treasury" if code in QUARTERLY else "H.10" if code == "TWD" else "ECB"


def positive(raw):
    if isinstance(raw, bool):
        raise ValueError("Boolean is not an exchange rate")
    n = float(raw)
    if not math.isfinite(n) or n <= 0:
        raise ValueError("Non-positive or non-finite exchange rate")
    return n


def unzip(body, member):
    with ZipFile(io.BytesIO(body)) as z:
        if z.namelist().count(member) != 1 or z.getinfo(member).file_size > 64_000_000:
            raise ValueError("Unexpected official ZIP contents")
        return z.read(member)


def add(rows, code, day, value):
    old = rows[code].get(day)
    if old is not None and old != value:
        raise ValueError(f"Conflicting observations: {code} {day}")
    rows[code][day] = value


def ecb_daily(body):
    table = csv.DictReader(io.StringIO(unzip(body, "eurofxref-hist.csv").decode("utf-8-sig")))
    required = (ECB_CODES - {"EUR"}) | {"Date", "USD"}
    if not required <= set(table.fieldnames or []) or len(table.fieldnames) != len(set(table.fieldnames)):
        raise ValueError("ECB headers changed")
    out, seen = defaultdict(dict), set()
    for row in table:
        day = date.fromisoformat(row["Date"])
        if day < MIN_DATE:
            continue
        if day in seen:
            raise ValueError("Duplicate ECB date")
        seen.add(day)
        usd = positive(row["USD"])
        for code in sorted(ECB_CODES):
            base = "1" if code == "EUR" else row[code]
            if base not in ("", "N/A"):
                add(out, code, day, usd / positive(base))
    if not seen:
        raise ValueError("Empty ECB release")
    return out, {code: max(seen) for code in out}


def fed_daily(body):
    raw = unzip(body, "H10_data.xml")
    ns = {"h": "http://www.federalreserve.gov/structure/compact/H10_H10",
          "f": "http://www.federalreserve.gov/structure/compact/common"}
    out, through = defaultdict(dict), {}
    # Only closed XML Series are parsed; discard each after use to bound memory.
    for _, series in ET.iterparse(io.BytesIO(raw), events=("end",)):
        if series.tag != "{" + ns["h"] + "}Series":
            continue
        code = series.get("CURRENCY")
        if code in FED_CODES and series.get("FREQ") == "9":
            direct = code in {"AUD", "EUR", "GBP"}
            expected = ("RXI$US_N.B." if direct else "RXI_N.B.") + FED_CODES[code]
            if (code in through or series.get("SERIES_NAME") != expected
                    or (series.get("UNIT"), series.get("UNIT_MULT")) != ("Currency", "1")):
                raise ValueError(f"Unverified H.10 direction/unit: {code}")
            for obs in series.findall("f:Obs", ns):
                day = date.fromisoformat(obs.attrib["TIME_PERIOD"])
                if day < MIN_DATE:
                    continue
                through[code] = max(through.get(code, day), day)
                if obs.get("OBS_STATUS") == "ND":
                    continue
                if obs.get("OBS_STATUS") != "A":
                    raise ValueError("Unknown H.10 observation status")
                value = positive(obs.attrib["OBS_VALUE"])
                add(out, code, day, value if direct else 1 / value)
        series.clear()
    if set(through) != set(FED_CODES):
        raise ValueError("H.10 daily currency series missing")
    return out, through


def month_end(month):
    day = date.fromisoformat(month + "-01")
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def monthly(daily, through, today, session):
    rates = {}
    for code, dates in daily.items():
        buckets = defaultdict(list)
        for day, usd in sorted(dates.items()):
            if day < today.replace(day=1):
                buckets[day.isoformat()[:7]].append((day, usd))
        by_month = {}
        for month, quotes in buckets.items():
            last = month_end(month)
            while not session(last):
                last -= timedelta(days=1)
            # Even if January has started, last week's December H.10 release is
            # not the last quote of December. ND is a reported no-quote day.
            if through[code] >= last:
                by_month[month] = (statistics.fmean(n for _, n in quotes), quotes[-1][1], quotes[-1][0].isoformat())
        rates[code] = by_month
    return rates


def treasury_rows(pages, today):
    names = {name: code for code, names in TREASURY_KEYS.items() for name in names}
    rows = defaultdict(dict)
    for data in pages:
        for r in data:
            code = names.get(r["country_currency_desc"])
            if code is None:
                continue
            day = date.fromisoformat(r["record_date"])
            month = day.isoformat()[:7]
            if (day < MIN_DATE or day >= today.replace(day=1) or day.month not in {3, 6, 9, 12}
                    or day != month_end(month) or r["effective_date"] != day.isoformat()):
                continue  # A subsequent effective date is an intra-quarter amendment, not the closing date.
            add(rows, code, month, (None, 1 / positive(r["exchange_rate"]), day.isoformat()))
    return rows


def treasury_pages(fetch):
    seen = 0
    count = None
    for page in range(1, 7):  # Bounds future growth and fails closed if pagination is incomplete.
        query = urlencode({"filter": "record_date:gte:2010-01-01",
                           "fields": "record_date,country_currency_desc,exchange_rate,effective_date",
                           "sort": "record_date,country_currency_desc,effective_date",
                           "page[size]": 10000, "page[number]": page})
        packet = json.loads(fetch(TREASURY_URL + "?" + query))
        info, rows = packet["meta"], packet["data"]
        total, pages = info["total-count"], info["total-pages"]
        if (not isinstance(rows, list) or not rows or len(rows) != info["count"] or type(total) is not int
                or pages != math.ceil(total / 10000) or pages < page or (count is not None and total != count)):
            raise ValueError("Invalid Treasury pagination")
        seen += len(rows)
        count = total
        yield rows
        if page == pages:
            if seen != total:
                raise ValueError("Incomplete Treasury pages")
            return
    raise ValueError("Treasury page limit exceeded")


def rounded(value):
    return float(format(value, ".12g"))


def calculate(fetch, now):
    from itertools import combinations
    today = now.date()
    ecb = monthly(*ecb_daily(fetch(ECB_URL)), today, target_session)
    fed = monthly(*fed_daily(fetch(FED_URL)), today, lambda d: d.weekday() < 5)
    sources = {"ECB": ecb, "H.10": fed, "Treasury": treasury_rows(treasury_pages(fetch), today)}
    currencies, checks = {}, []
    for code in TREASURY_KEYS:
        provider = source(code)
        data = sources[provider].get(code)
        if not data:
            raise ValueError(f"Missing primary source: {code}")
        currencies[code] = {"source": provider, "sourceUrl": PAGES[provider],
                            "method": "quarterly" if code in QUARTERLY else "monthly",
                            "average": {m: rounded(v[0]) for m, v in sorted(data.items()) if v[0] is not None},
                            "end": {m: rounded(v[1]) for m, v in sorted(data.items())}}
        for (a, rows1), (b, rows2) in combinations(sources.items(), 2):
            x, y = rows1.get(code, {}), rows2.get(code, {})
            for month in sorted(x.keys() & y.keys()):
                for i, metric in enumerate(("average", "end")):
                    left, right = x[month][i], y[month][i]
                    if left is not None and right is not None and abs(left / right - 1) > 0.01:
                        checks.append((code, month, metric, a, rounded(left), x[month][2],
                                       b, rounded(right), y[month][2], rounded(100 * (left / right - 1))))
    return {"version": 1, "generatedAt": now.isoformat(), "unit": "USD per 1 currency unit",
            "attribution": ATTRIBUTION, "currencies": currencies}, checks


def validate(value, previous=None):
    if (not isinstance(value, dict) or set(value) != {"version", "unit", "generatedAt", "currencies", "attribution"}
            or type(value["version"]) is not int or value["version"] != 1 or value["unit"] != "USD per 1 currency unit" or value["attribution"] != ATTRIBUTION
            or set(value["currencies"]) != set(TREASURY_KEYS)):
        raise ValueError("Invalid monthly FX schema")
    stamp = datetime.fromisoformat(value["generatedAt"])
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("Expected UTC collection time")
    for code, series in value["currencies"].items():
        mode = "quarterly" if code in QUARTERLY else "monthly"
        if (not isinstance(series, dict) or set(series) != {"source", "sourceUrl", "method", "end", "average"}
                or not isinstance(series["average"], dict) or not isinstance(series["end"], dict)
                or (series["source"], series["sourceUrl"], series["method"]) != (source(code), PAGES[source(code)], mode)
                or not series["end"] or (mode == "quarterly" and series["average"])
                or (mode == "monthly" and set(series["average"]) != set(series["end"]))):
            raise ValueError(f"Invalid source/frequency: {code}")
        for field in ("average", "end"):
            for m, v in series[field].items():
                if (not re.fullmatch(r"\d{4}-(?:0[1-9]|1[012])", m) or not START <= m < stamp.strftime("%Y-%m")
                        or (mode == "quarterly" and m[-2:] not in {"03", "06", "09", "12"})
                        or type(v) not in (int, float)):
                    raise ValueError(f"Invalid {code} {field} month/value")
                positive(v)
            if previous and not previous["currencies"][code][field].keys() <= series[field].keys():
                raise ValueError(f"Missing previously published {code} {field} month(s)")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Atlas public monthly exchange-rate statistics"})
    with urllib.request.urlopen(req, timeout=25) as response:
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES or (response.getheader("Content-Length") and len(body) != int(response.getheader("Content-Length"))):
            raise ValueError("Unexpected official response size")
        return body


def collect(previous, output, *, now, fetch=get, audit=None):
    old = read(previous)
    if old:
        validate(old)
        if old["generatedAt"][:10] >= now.date().isoformat():
            return False
    document, differences = calculate(fetch, now)
    validate(document, old)
    if audit is not None:
        with audit.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["currency", "month", "field", "left", "leftUsd", "leftLastDate",
                             "right", "rightUsd", "rightLastDate", "percentDifference"])
            writer.writerows(differences)
    print(f"Monthly FX: {len(document['currencies'])} currencies; {len(differences)} official comparisons >1%.")
    if old and old["currencies"] == document["currencies"]:
        return False
    if audit is None and differences:
        # Keep a dated per-pair record in the normal job log on changed publications,
        # not just an aggregate count; never trigger a notification for these checks.
        print("Official FX comparisons above 1% (USD/unit; left versus right):")
        for code, month, metric, a, left, a_date, b, right, b_date, difference in differences:
            print(f"{code} {month} {metric}: {a} {left} ({a_date}) / {b} {right} ({b_date}): {difference:+.4f}%")
    write(output, document)
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--previous", type=Path, default=ROOT / PATH)
    p.add_argument("--output", type=Path, default=ROOT / PATH)
    p.add_argument("--audit", type=Path, help="All comparable month-average/month-end differences above 1%")
    p.add_argument("--inputs", type=Path, help="Offline directory: ecb.zip, h10.zip, treasury-1.json, etc.")
    p.add_argument("--as-of", type=date.fromisoformat, help="Reproduce a historical calendar cutoff (not a vintage snapshot)")
    p.add_argument("--best-effort", action="store_true", help="Optional data in the existing world job; keep old data on source errors")
    args = p.parse_args()
    def fetch(url):
        if args.inputs is None:
            return get(url)
        from urllib.parse import parse_qs, urlsplit
        name = {ECB_URL: "ecb.zip", FED_URL: "h10.zip"}.get(url)
        if not name:
            name = "treasury-" + parse_qs(urlsplit(url).query)["page[number]"][0] + ".json"
        return (args.inputs / name).read_bytes()
    now = datetime.now(timezone.utc) if not args.as_of else datetime.combine(args.as_of, datetime.min.time(), tzinfo=timezone.utc)
    try:
        collect(args.previous, args.output, now=now, fetch=fetch, audit=args.audit)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, BadZipFile, ET.ParseError) as exc:
        if not args.best_effort:
            raise
        print(f"Monthly FX not staged; previous publication retained: {exc}")


if __name__ == "__main__":
    main()
