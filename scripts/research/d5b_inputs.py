"""Freeze public filing observations for D5-B. No live requests in the study."""

import csv
import gzip
import io
import json
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from datetime import datetime

HERE = Path(__file__).parent
TAGS = {
    "Assets",
    "GrossProfit",
    "StockholdersEquity",
    "EntityCommonStockSharesOutstanding",
    "CommonStockSharesOutstanding",
    "EarningsPerShareDiluted",
}


def sec_rows(file, ciks):
    with zipfile.ZipFile(file) as z:
        with z.open("sub.txt") as raw:
            rows = csv.DictReader(
                io.TextIOWrapper(raw, encoding="latin1"),
                delimiter="\t",
                quoting=csv.QUOTE_NONE,
            )
            subs = {
                r["adsh"]: r
                for r in rows
                if r["form"] in ("10-K", "10-Q")
                and int(r["cik"]) in ciks
                and r["period"]
                and r["period"] <= r["filed"]
            }
        data = defaultdict(lambda: defaultdict(dict))
        with z.open("num.txt") as raw:
            tags = {s.encode() for s in TAGS}
            assert (
                raw.readline().split()[:9]
                == b"adsh tag version ddate qtrs uom segments coreg value".split()
            )
            for line in raw:
                if line.split(b"\t", 2)[1] not in tags:
                    continue
                a, t, _, d, q, u, seg, co, v = line.decode("latin1").split("\t")[:9]
                if not v or seg or co or a not in subs or d > subs[a]["filed"]:
                    continue
                if t.endswith("Outstanding"):
                    if q == "0" and u.lower() == "shares" and float(v) > 0:
                        data[a][t][d] = int(float(v))
                elif t == "EarningsPerShareDiluted":
                    if q == "1" and u in ("USD", "USD/shares"):
                        data[a][t][d] = float(v)
                elif q == ("4" if t == "GrossProfit" else "0") and u == "USD":
                    data[a][t][d] = float(v)
        for a, r in subs.items():
            d = r["period"]
            f = data[a]
            shares = {
                day: v
                for tag in (
                    "CommonStockSharesOutstanding",
                    "EntityCommonStockSharesOutstanding",
                )
                for day, v in f[tag].items()
                if day >= d
            }
            last = max(shares, default="")
            eps = f["EarningsPerShareDiluted"]
            day = lambda x: datetime.strptime(x, "%Y%m%d")

            def prior(series, day=day, d=d):
                return next(
                    (
                        series[t]
                        for t in sorted(series, reverse=True)
                        if 350 <= (day(d) - day(t)).days <= 380
                    ),
                    None,
                )

            yield (
                r["cik"],
                r["filed"],
                d,
                r["form"],
                last,
                shares.get(last),
                f["Assets"].get(d),
                prior(f["Assets"]),
                f["StockholdersEquity"].get(d),
                f["GrossProfit"].get(d),
                eps.get(d),
                prior(eps),
            )


def save(name, header, rows):
    with (
        (HERE / name).open("wb") as target,
        gzip.GzipFile(fileobj=target, filename="", mtime=0, mode="wb") as zipped,
        io.TextIOWrapper(zipped) as stream,
    ):
        writer = csv.writer(stream)
        writer.writerow(header.split())
        writer.writerows(rows)


def sec(root, generated):
    ciks = {
        r[1]
        for r in json.loads(
            (generated / "docs/report/fundamentals/us-sec.json").read_text()
        )["rows"]
    }
    rows = []
    for i in range(23):
        file = root / f"{2021 + i // 4}q{i % 4 + 1}.zip"
        rows.extend(sec_rows(file, ciks))
        print(file, len(rows), flush=True)
    save(
        "d5b_filings.csv.gz",
        "cik filed end form shares_date shares assets prior_assets book gp eps prior_eps",
        rows,
    )


if __name__ == "__main__":
    sec(Path(sys.argv[1]), Path(sys.argv[2]))
