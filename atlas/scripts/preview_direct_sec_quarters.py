"""Bounded replay, offline by default.

python atlas/scripts/preview_direct_sec_quarters.py --cache /tmp/edgar [--budget 24]
Optionally --stage NEW_DIR outside the checkout for valuation replay. The
single-period writer is exercised on disposable copies, never on the inputs.
"""
import argparse
from datetime import date
import gzip
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time

import direct_sec_quarters as direct
from direct_sec_quarters import CIKS, EPS, EX, K, Q, Layout, Pair, read_column
import fill_financial_q4 as manual
from review_historical_q4 import Filing, releases, require
import sec_client


class Cache:
    def __init__(self, path, budget):
        self.path = path
        self.budget = budget
        self.requests = 0

    def read(self, url, name):
        entry = self.path / name
        if not entry.exists():
            if self.requests >= self.budget:
                raise RuntimeError(f"cache miss, request budget exhausted: {name}")
            self.requests += 1
            time.sleep(0.5)
            status, body = sec_client.urllib_opener(sec_client.sec_request(
                url, sec_client.resolve_user_agent(os.environ), "*/*"))
            if body.startswith(b"\x1f\x8b"):
                body = gzip.decompress(body)
            if status != 200 or not body or b"Request Rate Threshold Exceeded" in body or b"Undeclared Automated Tool" in body:
                raise RuntimeError(f"SEC stopped replay: HTTP {status}, {name}")
            self.path.mkdir(parents=True, exist_ok=True)
            with entry.open("xb") as stream:
                stream.write(body)
        return entry.read_text(encoding="utf-8", errors="replace")

    def get_json(self, url):
        require(url == manual.TICKERS_EXCHANGE_URL, "unexpected issuer directory")
        return json.loads(self.read(url, "tickers.json"))

    def get_text(self, url):
        folder, name = url.split("/")[-2:]
        accession = f"{folder[:10]}-{folder[10:12]}-{folder[12:]}"
        return self.read(url, accession + "_" + name)


# These filing columns can only be used for comparison, never for writes.
ACRE_NOTE = Layout(
    Filing("0001529377-19-000006", "2019-02-21", "acreq4-1810k.htm",
           "89d40b6a6f3d1f47e67e9e88e1ad203704f97a6320bf4a930c37461d2c044ee0"),
    K, ('2017-03-31', '2017-06-30', '2017-09-30', '2017-12-31'), 4, (9, 10, 11, 11))
# Item 2.02: acreq4-178k.htm
ACRE_RELEASE = Layout(
    Filing("0001529377-18-000009", "2018-03-01", "acreq4-17exhibit991.htm",
           "06ee0cfd7ee6b674c22992a15fa997b06e6e08e35bcfb9d03cd16fa78888ae85"),
    EX, ('2017-12-31',), 2, (6, 18, 22, 26, 28, 29), 1000, 1, 1)
FLGT_NOTE = Layout(
    Filing("0001564590-20-010617", "2020-03-13", "flgt-10k_20191231.htm",
           "b1cda3e69aab403923feb4f1ebe988112c328194b64e96492d62d5e34391d908"),
    K, ('2019-12-31', '2019-09-30', '2019-06-30', '2019-03-31', '2018-12-31', '2018-09-30', '2018-06-30', '2018-03-31'), 8, (4, 18, 21, 22))
# Item 2.02: flgt-8k_20190228.htm
FLGT_RELEASE = Layout(
    Filing("0001564590-19-005458", "2019-02-28", "flgt-ex991_6.htm",
           "bd4a26e5d2abd158715aef7026cedd6c274235bb56f82f643c46e1e795d0f72e"),
    EX, ('2018-12-31', '2017-12-31'), 4, (9, 24, 26, 27, 29, 30), 1000, 1000, 2)
# Item 2.02: hxl-8k_20210125.htm
HXL20 = Layout(
    Filing("0001564590-21-002086", "2021-01-25", "hxl-ex991_6.htm",
           "6ba3a77aedc13d435eef23c461ffae6993cc85e259f3c8d318a6cd6f04a485e5"),
    EX, ('2020-12-31', '2019-12-31'), 4, (6, 21, 25, 28, 31, 32), 1_000_000, 1_000_000, 2, decimals=1)
# Item 2.02: hxl-20220126.htm
HXL21 = Layout(
    Filing("0000950170-22-000500", "2022-01-26", "hxl-ex99_1.htm",
           "ccd32abd1210524defe33d27deda5d40639293250505ee9da474b975737a4919"),
    EX, ('2021-12-31', '2020-12-31'), 4, (7, 22, 26, 29, 32, 33), 1_000_000, 1_000_000, 2, decimals=1)
# Item 2.02: hxl-20230125.htm
HXL22 = Layout(
    Filing("0000950170-23-001177", "2023-01-25", "hxl-ex99_1.htm",
           "d9ab5c6f05a4bc07cb1009e23a4130be0c824a86818271abd9924d6b0219b9a5"),
    EX, ('2022-12-31', '2021-12-31'), 4, (7, 22, 26, 29, 32, 33), 1_000_000, 1_000_000, 2, decimals=1)
# Item 2.02: synl-20191231x8k.htm
ACNT19 = Layout(
    Filing("0000095953-20-000017", "2020-03-06", "synl-20191231xex991.htm",
           "e7d29fac72235e3bf38101fdd31fb756bdc79fc908bf7bc4c7fe2a9f22849d30"),
    EX, ('2019-12-31', '2018-12-31'), 4, (11, 28, 31, 32, 35, 36), 1000, 1000, 2)
# Item 2.02: synl-20210309.htm
ACNT20 = Layout(
    Filing("0000095953-21-000030", "2021-03-09", "synl-20201231xex991.htm",
           "1381efe22ca2c1974fcc76d441e7666fbbc26dfbe3436813f597154dc25399de"),
    EX, ('2020-12-31', '2019-12-31'), 4, (9, 40, 49, 50, 57, 58), 1000, 1000, 2)

# Independent reference for the 10-Q comparisons, including 2017 Q3.
FLGT_REFERENCE = Layout(
    Filing("0001564590-19-008991", "2019-03-22", "flgt-10k_20181231.htm",
           "77d7852879a8ba2f80a58a018388e6cb768c7a761a90d4300e63ca589e9df907"),
    K, ("2018-12-31", "2018-09-30", "2018-06-30", "2018-03-31",
        "2017-12-31", "2017-09-30", "2017-06-30", "2017-03-31"), 8, (4, 18, 21, 22))

QTRX_REFERENCE = Layout(
    Filing("0001558370-19-010540", "2019-11-08", "qtrx-20190930x10q.htm",
           "5bcc20780be4ea9eab81b2b960e3672b6b2d214b80311724f4d14854814f6f79"),
    Q, ("2019-09-30", "2018-09-30"), 4, (6, 21, 22, 22, 23, 23), 1000, 1)

CONTROLS = (
    ("QTRX", "2019-09-30", direct.QTRX20),
    ("ACRE", "2017-12-31", ACRE_NOTE), ("FLGT", "2018-12-31", FLGT_NOTE),
    ("FLGT", "2017-09-30", direct.FLGT18Q3), ("FLGT", "2018-03-31", direct.FLGT19Q1),
    ("FLGT", "2018-06-30", direct.FLGT19Q2),
    ("ACRE", "2017-12-31", ACRE_RELEASE), ("FLGT", "2017-12-31", FLGT_RELEASE),
    ("FLGT", "2018-12-31", FLGT_RELEASE), ("HXL", "2019-12-31", HXL20), ("HXL", "2020-12-31", HXL20),
)
NEGATIVES = (
    (Pair("ACNT", "2019-12-31", ACNT19, ACNT20), "stored revenue or net income differs"),
    (Pair("HXL", "2021-12-31", HXL21, HXL22), "ambiguous EPS rounding or share basis"),
    (Pair("FLGT", "2019-09-30", direct.FLGT19Q3, direct.FLGT20Q3), "discontinuous diluted shares"),
)


def controls(directory, cache, tickers):
    passed = set()
    matched = set()
    for symbol, end, layout in CONTROLS:
        doc = json.loads((directory / (symbol + ".json")).read_text())
        direct.issuer(doc, symbol, tickers)
        q = doc["quarterly"]
        i = q["end"].index(end)
        require(q["src"][i] == "sec" and q["fy"][i] == int(end[:4]) and
                q["fq"][i] == int(end[5:7]) // 3, "control fiscal period")
        expected = {k: q["values"][k][i] for k in EPS}
        if q["fq"][i] != 4:
            ref = QTRX_REFERENCE if symbol == "QTRX" else FLGT_REFERENCE
            reference, _ = read_column(cache.get_text(ref.filing.receipt(CIKS[symbol])["url"]), ref, end)
            require(ref.filing.accession != layout.filing.accession and all(reference[k] == expected[k] for k in EPS),
                    "missing independent reference")
        else:
            for k in EPS:
                fact = doc["secQ4EpsFacts"][end][k]
                require(fact["form"] == K and fact["accession"] != layout.filing.accession
                        and fact["end"] == end and fact["start"] == end[:4] + "-10-01"
                        and fact["splitFactor"] == 1 and fact["reportedValue"] == expected[k], "bad reference")
        # Extract without passing the stored answer. Check anchors before comparing EPS.
        source, _ = read_column(cache.get_text(layout.filing.receipt(CIKS[symbol])["url"]), layout, end)
        anchors = [k for k in ("revenue", "netIncome", "dilutedShares")
                   if k in source and q["values"][k][i] is not None and q["values"][k][i] != source[k]]
        delta = [round(source[k] - expected[k], 6) for k in EPS]
        print("control", layout.form, symbol, end, "delta", delta, "anchor conflicts", anchors)
        if not anchors:
            require(not any(delta), "unexplained control mismatch")
            passed.add(layout.form)
            matched.add((symbol, end))
    require(passed == {Q, K, EX}, "missing matched control for a filing type")
    print("matched distinct periods", len(matched), "of", len({(s, e) for s, e, _ in CONTROLS}))


def replay(directory, cache, target):
    today = date.today().isoformat()
    tickers = cache.get_json(manual.TICKERS_EXCHANGE_URL)
    controls(directory, cache, tickers)
    for pair, reason in NEGATIVES:
        doc = json.loads((directory / (pair.symbol + ".json")).read_text())
        exhibits = {s.filing.accession: cache.get_text(s.filing.receipt(pair.cik)["url"])
                    for s in (pair.original, pair.comparator)}
        try:
            direct.candidate(doc, pair, tickers, exhibits, today)
        except ValueError as error:
            if str(error) != reason:
                raise
            print("rejected", pair.symbol, pair.end, error)
        else:
            raise ValueError("negative control passed")
    for (symbol, end), pair in direct.REVIEWS.items():
        path = target / (symbol + ".json")
        if not path.exists():
            shutil.copyfile(directory / path.name, path)
        args = manual.parse_target(f"{symbol} {end} {end} {pair.original.filing.accession}")
        status = manual.fill_one(args, cache, target, today=today)
        q = json.loads(path.read_text())["quarterly"]
        print(symbol, end, status, [q["values"][k][q["end"].index(end)] for k in EPS])
    print("new requests", cache.requests)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--financials", type=Path, default=Path(releases.FIN_DIR))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument("--stage", type=Path)
    args = parser.parse_args()
    if not 0 <= args.budget <= 24 or (args.budget and sec_client.refusal_reason(os.environ)):
        parser.error("local replay only, with at most 24 new SEC requests")
    for path in (args.stage, args.cache):
        if path and any(path.resolve().is_relative_to(root.resolve()) for root in (Path(releases.REPO), args.financials)):
            parser.error("keep staging and cache outside the checkout and source")
    with TemporaryDirectory() as tmp:
        replay(args.financials, Cache(args.cache, args.budget), Path(tmp))
        if args.stage:
            shutil.copytree(tmp, args.stage)


if __name__ == "__main__":
    main()
