"""Reduce SEC quarterly archives to dated, as-filed YoY observations."""

import csv
import io
import json
import sys
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

REVENUE = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
)
EPS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")


def growth(values, tags, end):
    for tag in tags:
        series = values[tag]
        if end in series:
            for day in sorted(series, reverse=True):
                if 350 <= (end - day).days <= 380 and series[day] > 0:
                    return series[end] / series[day] - 1
    return None


def extract(path, ciks):
    with zipfile.ZipFile(path) as z:
        with z.open("sub.txt") as src:
            records = csv.DictReader(
                io.TextIOWrapper(src, encoding="latin1"),
                delimiter="\t",
                quoting=csv.QUOTE_NONE,
            )
            subs = {
                r["adsh"]: r
                for r in records
                if r["form"] in ("10-K", "10-Q")
                and int(r["cik"]) in ciks
                and r["period"]
            }
        facts = defaultdict(lambda: defaultdict(dict))
        with z.open("num.txt") as src:
            fields = next(src).decode().strip().split("\t")
            assert (
                fields[:9]
                == "adsh tag version ddate qtrs uom segments coreg value".split()
            )
            tags = {t.encode() for t in EPS + REVENUE}
            for line in src:
                if line.split(b"\t", 2)[1] not in tags:
                    continue
                adsh, tag, _, day, span, unit, seg, coreg, value = line.decode(
                    "latin1"
                ).split("\t")[:9]
                if adsh not in subs or seg or coreg or not value:
                    continue
                if span != ("4" if subs[adsh]["form"] == "10-K" else "1"):
                    continue
                if unit == "USD" or (tag in EPS and unit == "USD/shares"):
                    facts[adsh][tag][datetime.strptime(day, "%Y%m%d")] = float(value)
        for adsh, r in subs.items():
            end = datetime.strptime(r["period"], "%Y%m%d")
            if r["filed"] >= r["period"]:
                yield (
                    int(r["cik"]),
                    r["filed"],
                    r["period"],
                    r["sic"].zfill(4)[:2] if r["sic"] else "",
                    growth(facts[adsh], REVENUE, end),
                    growth(facts[adsh], EPS, end),
                )


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    ciks = {r[1] for r in json.loads(Path(sys.argv[2]).read_text())["rows"]}
    for i in range(23):
        file = directory / f"{2021+i//4}q{i%4+1}.zip"
        target = file.with_suffix(".yoy.csv")
        if target.exists():
            continue
        rows = sorted(extract(file, ciks), key=lambda r: r[:3])
        with target.open("w") as f:
            csv.writer(f).writerows(rows)
        print(file, len(rows), flush=True)
    import gzip

    with gzip.GzipFile(
        filename="",
        fileobj=open(Path(__file__).with_name("d5_sec.csv.gz"), "wb"),
        mode="wb",
        mtime=0,
    ) as out:
        out.write(b"cik,filed,period,sic,rev,eps\n")
        for i in range(23):
            out.write((directory / f"{2021+i//4}q{i%4+1}.yoy.csv").read_bytes())
