"""Shared synthetic fixtures and network guard for the split SEC seeder tests."""
import contextlib
import copy
import gzip
import io
import json
import os
import shutil
import tempfile
from datetime import date, datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "atlas", "scripts")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "financials")
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import build_financials as fin  # noqa: E402
import seed_financials_sec as sec  # noqa: E402

_REAL_YAHOO_GUARD = None


def setUpModule():
    """No test may ever open a real Yahoo session (main() without an injected factory included)."""
    global _REAL_YAHOO_GUARD
    _REAL_YAHOO_GUARD = mock.patch.object(sec, "_default_yahoo", side_effect=AssertionError("real Yahoo"))
    _REAL_YAHOO_GUARD.start()


def tearDownModule():
    _REAL_YAHOO_GUARD.stop()

NOW = datetime(2026, 10, 11, 9, 0, tzinfo=timezone.utc)
TODAY = NOW.date().isoformat()
D = date.fromisoformat
B = 1_000_000_000


# ---------------------------------------------------------------------------------------------
# SYNTHETIC companyfacts of "Synthetic Inc.": FY2020-FY2024 complete (September fiscal year, FY2023
# is a 53-week year), FY2025 in progress (Q1-Q3). 10-Q: 3-month values (income statement) and
# year-to-date values (cash flow only YTD), 10-K: annual values restated one year later.
# ---------------------------------------------------------------------------------------------
FYS = {
    2020: ("2019-09-29", ["2019-12-28", "2020-03-28", "2020-06-27", "2020-09-26"]),
    2021: ("2020-09-27", ["2020-12-26", "2021-03-27", "2021-06-26", "2021-09-25"]),
    2022: ("2021-09-26", ["2021-12-25", "2022-03-26", "2022-06-25", "2022-09-24"]),
    2023: ("2022-09-25", ["2022-12-31", "2023-04-01", "2023-07-01", "2023-09-30"]),   # 53 weeks
    2024: ("2023-10-01", ["2023-12-30", "2024-03-30", "2024-06-29", "2024-09-28"]),
    2025: ("2024-09-29", ["2024-12-28", "2025-03-29", "2025-06-28"]),                  # in progress
}
REV = {
    2020: [82.0, 68.0, 60.0, 64.5],
    2021: [111.0, 89.5, 81.0, 84.3],
    2022: [124.0, 103.0, 91.0, 95.7],
    2023: [117.0, 95.0, 82.0, 89.3],
    2024: [119.6, 90.8, 86.0, 94.9],
    2025: [124.3, 95.4, 94.0],
}
SHARES = {fy: [int((16.5 - 0.2 * (fy - 2020) - 0.05 * q) * B) for q in range(4)] for fy in FYS}
RATIO = {"cost": 0.55, "oi": 0.30, "pretax": 0.31, "tax": 0.05, "ni": 0.26, "int": 0.002,
         "ocf": 0.29, "capex": 0.03, "div": 0.035, "buy": 0.2}
FLOW_CONCEPT = {
    "cost": "CostOfRevenue", "oi": "OperatingIncomeLoss",
    "pretax": "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "tax": "IncomeTaxExpenseBenefit", "ni": "NetIncomeLoss", "int": "InterestExpense",
    "ocf": "NetCashProvidedByUsedInOperatingActivities", "capex": "PaymentsToAcquirePropertyPlantAndEquipment",
    "div": "PaymentsOfDividends", "buy": "PaymentsForRepurchaseOfCommonStock",
}
CASH_FLOW = {"ocf", "capex", "div", "buy"}
NI_RESTATE = 1.03            # FY2021 net income restated in the later 10-Ks


def rev(fy, q):
    return int(REV[fy][q] * B)


def item(kind, fy, q):
    if kind == "rev":
        return rev(fy, q)
    if kind == "gp":
        return rev(fy, q) - int(rev(fy, q) * RATIO["cost"])
    return int(rev(fy, q) * RATIO[kind])


def eps(fy, q):
    return round(item("ni", fy, q) / SHARES[fy][q], 2)


def annual(kind, fy, restated=False):
    total = sum(item(kind, fy, q) for q in range(4))
    if kind == "ni" and fy == 2021 and restated:
        total = int(total * NI_RESTATE)
    return total


def annual_eps(fy, restated=False):
    return round(annual("ni", fy, restated) / (sum(SHARES[fy]) / 4), 2)


def rev_concept(fy):
    return "Revenues" if fy <= 2021 else "RevenueFromContractWithCustomerExcludingAssessedTax"


def q_start(fy, q):
    start, ends = FYS[fy]
    return start if q == 0 else (D(ends[q - 1]) + timedelta(days=1)).isoformat()


def build_companyfacts():
    facts = {}

    def add(concept, unit, point):
        facts.setdefault(concept, {}).setdefault(unit, []).append(point)

    def flows(fy, q, form, filed, accn):
        """3M and YTD facts of quarter q (0-based) of fy as filed in a 10-Q (cash flow: YTD only)."""
        start, ends = FYS[fy]
        end = ends[q]
        base = {"form": form, "filed": filed, "accn": accn, "fy": 2099, "fp": "Q9"}
        for kind in ["rev", "gp"] + list(FLOW_CONCEPT):
            concept = rev_concept(fy) if kind == "rev" else "GrossProfit" if kind == "gp" else FLOW_CONCEPT[kind]
            ytd = sum(item(kind, fy, k) for k in range(q + 1))
            if kind not in CASH_FLOW:
                add(concept, "USD", dict(base, start=q_start(fy, q), end=end, val=item(kind, fy, q)))
            if q > 0 or kind in CASH_FLOW:
                add(concept, "USD", dict(base, start=start, end=end, val=ytd))
        add("EarningsPerShareDiluted", "USD/shares", dict(base, start=q_start(fy, q), end=end, val=eps(fy, q)))
        add("EarningsPerShareBasic", "USD/shares",
            dict(base, start=q_start(fy, q), end=end, val=round(eps(fy, q) + 0.02, 2)))
        add("WeightedAverageNumberOfDilutedSharesOutstanding", "shares",
            dict(base, start=q_start(fy, q), end=end, val=SHARES[fy][q]))

    def balance(end, form, filed, accn, fy):
        base = {"form": form, "filed": filed, "accn": accn, "fy": 2099, "fp": "FY"}
        add("StockholdersEquity", "USD", dict(base, end=end, val=70 * B + fy))
        add("Assets", "USD", dict(base, end=end, val=360 * B))
        add("CashAndCashEquivalentsAtCarryingValue", "USD", dict(base, end=end, val=30 * B))
        add("MarketableSecuritiesCurrent", "USD", dict(base, end=end, val=25 * B))
        if end == "2020-09-26":
            add("LongTermDebt", "USD", dict(base, end=end, val=110 * B))
            add("DebtCurrent", "USD", dict(base, end=end, val=0))                # explicit zero current
        else:
            add("LongTermDebtNoncurrent", "USD", dict(base, end=end, val=90 * B))
            add("LongTermDebtCurrent", "USD", dict(base, end=end, val=10 * B))

    for fy, (_start, ends) in FYS.items():
        for q in range(min(3, len(ends))):
            filed = (D(ends[q]) + timedelta(days=35)).isoformat()
            accn = f"0000320193-{fy % 100:02d}-0000{q + 1}"
            flows(fy, q, "10-Q", filed, accn)
            balance(ends[q], "10-Q", filed, accn, fy)
            if fy - 1 in FYS:       # prior-year comparative columns of the same 10-Q
                balance(FYS[fy - 1][1][3], "10-Q", filed, accn, fy - 1)
                flows(fy - 1, q, "10-Q", filed, accn)
        if len(ends) == 4:
            filed = (D(ends[3]) + timedelta(days=40)).isoformat()
            accn = f"0000320193-{fy % 100:02d}-00010"
            for year in (fy, fy - 1, fy - 2):          # a 10-K also carries the two prior years
                if year not in FYS or len(FYS[year][1]) < 4:
                    continue
                restated = fy >= 2022
                span = {"form": "10-K", "filed": filed, "accn": accn, "fy": fy, "fp": "FY",
                        "start": FYS[year][0], "end": FYS[year][1][3]}
                add(rev_concept(year), "USD", dict(span, val=annual("rev", year)))
                add("GrossProfit", "USD", dict(span, val=annual("gp", year)))
                for kind, concept in FLOW_CONCEPT.items():
                    add(concept, "USD", dict(span, val=annual(kind, year, restated)))
                add("EarningsPerShareDiluted", "USD/shares", dict(span, val=annual_eps(year, restated)))
                add("EarningsPerShareBasic", "USD/shares", dict(span, val=round(annual_eps(year, restated) + 0.02, 2)))
                add("WeightedAverageNumberOfDilutedSharesOutstanding", "shares",
                    dict(span, val=int(sum(SHARES[year]) / 4)))
            balance(ends[3], "10-K", filed, accn, fy)
            if fy - 1 in FYS:
                balance(FYS[fy - 1][1][3], "10-K", filed, accn, fy - 1)

    # Noise that must be ignored: other units, a frame duplicate, a non-finite value, an 8-K
    add("Revenues", "EUR", {"start": "2019-09-29", "end": "2020-09-26", "val": 1, "form": "10-K",
                            "filed": "2030-01-01", "accn": "x"})
    add("EarningsPerShareDiluted", "USD", {"start": "2019-09-29", "end": "2020-09-26", "val": 999,
                                           "form": "10-K", "filed": "2030-01-01", "accn": "x"})
    add("Revenues", "USD", {"start": "2019-09-29", "end": "2020-09-26", "val": annual("rev", 2020),
                            "form": "10-K", "filed": "2020-01-01", "accn": "0", "frame": "CY2020"})
    add("Revenues", "USD", {"start": "2019-09-29", "end": "2020-09-26", "val": "NaN", "form": "10-K",
                            "filed": "2031-01-01", "accn": "z"})
    add("Revenues", "USD", {"start": "2019-09-29", "end": "2020-09-26", "val": 5, "form": "8-K",
                            "filed": "2031-01-01", "accn": "z"})
    return {
        "cik": 320193, "entityName": "Synthetic Inc.",
        "facts": {
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
                {"end": "2025-07-20", "val": 15 * B, "form": "10-Q", "filed": "2025-08-02", "accn": "q"}]}}},
            "us-gaap": {concept: {"label": concept, "units": units} for concept, units in facts.items()},
        },
    }


SYNTHETIC = build_companyfacts()
SYNTHETIC_BYTES = json.dumps(SYNTHETIC).encode("utf-8")


def facts():
    return copy.deepcopy(SYNTHETIC)


def mini(points):
    """{concept: [(start, end, value, form, filed, accn)]} → a minimal synthetic companyfacts payload."""
    gaap = {}
    for concept, rows in points.items():
        unit = "USD/shares" if concept.startswith("EarningsPerShare") else "USD"
        gaap[concept] = {"units": {unit: [
            {"start": start, "end": end, "val": value, "form": form, "filed": filed, "accn": accn}
            for start, end, value, form, filed, accn in rows
        ]}}
    return {"cik": 1, "entityName": "Synthetic Mini", "facts": {"us-gaap": gaap}}


def k(start, end, value, filed="2022-02-01", accn="a-1", form="10-K"):
    return (start, end, value, form, filed, accn)


def strip(document):
    return {key: value for key, value in document.items() if key not in ("generatedAt", "checkedAt")}


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as file:
        return json.load(file)


def read_bytes(path):
    with open(path, "rb") as file:
        return file.read()


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(value, file)


def read_json(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def ok(payload, gzipped=False):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return 200, gzip.compress(body) if gzipped else body


class FakeSec:
    """Offline stand-in for SEC (the SecClient `opener`): URL → scripted responses, the last one repeats."""

    def __init__(self, events=None):
        self.routes, self.calls, self.requests = {}, {}, []
        self.events = events if events is not None else []

    def route(self, url, *responses):
        self.routes[url] = list(responses)
        self.calls[url] = 0

    def __call__(self, request):
        url = request.full_url
        self.requests.append(request)
        self.events.append(("request", url))
        responses = self.routes.get(url)
        if responses is None:
            return 404, b"{}"
        response = responses[min(self.calls[url], len(responses) - 1)]
        self.calls[url] += 1
        if isinstance(response, BaseException):
            raise response
        return response

    def urls(self):
        return [request.full_url for request in self.requests]


def world(entries):
    """entries: ticker → (cik, payload bytes | int HTTP status) → FakeSec serving them."""
    fake = FakeSec()
    fake.route(sec.TICKERS_URL, ok({
        str(index): {"cik_str": cik, "ticker": ticker, "title": ticker + " Synthetic"}
        for index, (ticker, (cik, _)) in enumerate(entries.items())
    }))
    for _ticker, (cik, payload) in entries.items():
        url = sec.FACTS_URL.format(cik=sec.cik10(cik))
        fake.route(url, (payload, b"{}") if isinstance(payload, int) else ok(payload))
    return fake


FOREIGN_BYTES = json.dumps({"cik": 1046179, "entityName": "Synthetic Foreign Ltd", "facts": {
    "ifrs-full": {"Revenue": {"units": {"USD": [
        {"start": "2022-01-01", "end": "2022-12-31", "val": 5, "form": "20-F", "filed": "2023-03-01"}]}}},
    "dei": {"X": {"units": {"shares": [{"end": "2023-01-01", "val": 1, "form": "20-F", "filed": "2023-03-01"}]}}},
}}).encode("utf-8")


class Runner:
    """Runs main() against a FakeSec in a temporary directory; no sleeping, stdout captured."""

    def __init__(self, test):
        self.tmp = tempfile.mkdtemp(prefix="sec-seed-test-")
        test.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "financials")
        self.report = os.path.join(self.tmp, "report")
        self.data = os.path.join(self.tmp, "data")
        self.sleeps = []
        self.yahoo_sleeps = []          # split checks: connect retries and REQUEST_DELAY (never really slept)
        self.unexpected_yahoo = []

    def path(self, name):
        return os.path.join(self.out, name)

    def files(self):
        return sorted(os.listdir(self.out)) if os.path.isdir(self.out) else []

    def _no_yahoo(self):
        self.unexpected_yahoo.append(1)
        raise AssertionError("Yahoo must not be contacted in this test")

    def run(self, fake, *args, environ=None, now=NOW, dirs=True, yahoo=None, clock=None):
        """yahoo: the injected Yahoo session factory; by default any Yahoo use fails the test. clock: --budget."""
        argv = list(args)
        if dirs:
            argv += ["--out", self.out, "--report-dir", self.report, "--data-dir", self.data]
        client = sec.SecClient("Test Agent test@example.com", opener=fake, sleeper=self.sleeps.append)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = sec.main(argv, client=client, now=now, environ={} if environ is None else environ,
                            yahoo_factory=yahoo or self._no_yahoo, sleep=self.yahoo_sleeps.append, clock=clock)
        self.client = client
        if yahoo is None:
            assert not self.unexpected_yahoo, "Yahoo was contacted"
        return code, buffer.getvalue()


def three_year_payload(income=True):
    """Mini payload with 3 annual periods (FY2019-FY2021, calendar years)."""
    rows = [k("2019-01-01", "2019-12-31", 100), k("2020-01-01", "2020-12-31", 110, filed="2021-02-01"),
            k("2021-01-01", "2021-12-31", 121, filed="2022-02-01")]
    points = {"Revenues": rows}
    if income:
        points["NetIncomeLoss"] = [k(s, e, v // 10, f, f) for (s, e, v, _, f, _) in
                                   [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]]
    return mini(points)


# ---------------------------------------------------------------------------------------------
# Regression tests for the audit findings A-D. Every payload is SYNTHETIC (calendar years, round
# made-up numbers); each mimics the SHAPE of a real filer's data named in the comment, nothing more.
# ---------------------------------------------------------------------------------------------
Q_SPANS = (("01-01", "03-31", "05-10"), ("04-01", "06-30", "08-10"), ("07-01", "09-30", "11-10"))


def quarters(year, values, prefix="q", form="10-Q", filed_year=None):
    """3-month rows of Q1..Q3 of `year` (10-Q, filed after each quarter unless filed_year is given)."""
    return [k(f"{year}-{start}", f"{year}-{end}", value, form=form,
              filed=f"{filed_year or year}-{filed}", accn=f"{prefix}{year}{index}")
            # A short fixture can omit trailing quarters.
            for index, ((start, end, filed), value) in enumerate(zip(Q_SPANS, values, strict=False)) if value is not None]


def ytd(year, months, value, filed=None, accn=None):
    """A 6- or 9-month YTD row of `year` (10-Q)."""
    end = {6: "06-30", 9: "09-30"}[months]
    return k(f"{year}-01-01", f"{year}-{end}", value, form="10-Q",
             filed=filed or f"{year}-{'08-10' if months == 6 else '11-10'}",
             accn=accn or f"q{year}{1 if months == 6 else 2}")


def year(year_, value, filed=None, accn=None, form="10-K"):
    """An annual row of `year_` (10-K filed the next February unless given)."""
    return k(f"{year_}-01-01", f"{year_}-12-31", value, form=form, filed=filed or f"{year_ + 1}-02-15",
             accn=accn or f"k{year_}")


def q4(year_, value, filed=None, accn=None):
    """A 3-month Q4 row of `year_` as a 10-K reports it."""
    return k(f"{year_}-10-01", f"{year_}-12-31", value, filed=filed or f"{year_ + 1}-02-15", accn=accn or f"k{year_}")


def by_end(rows, name):
    return {p["end"]: p["values"].get(name) for p in rows}


# ---------------------------------------------------------------------------------------------
# Regression tests for the second audit. Every payload is SYNTHETIC (round made-up numbers); each
# mimics the SHAPE of a real filer's data named in the comment, nothing more.
# ---------------------------------------------------------------------------------------------
SHARES_CONCEPT = "WeightedAverageNumberOfDilutedSharesOutstanding"
EXCL = "RevenueFromContractWithCustomerExcludingAssessedTax"
LEASE = "OperatingLeaseLeaseIncome"


def with_shares(payload, rows):
    """Adds diluted share-count rows (unit "shares") to a mini() payload."""
    payload["facts"]["us-gaap"][SHARES_CONCEPT] = {"units": {"shares": [
        {"start": start, "end": end, "val": value, "form": form, "filed": filed, "accn": accn}
        for start, end, value, form, filed, accn in rows
    ]}}
    return payload


def yahoo_document(annual, quarterly=None, key="TEST"):
    """A SYNTHETIC Yahoo-only stored file: {end: revenue} per section (net income 1 everywhere)."""
    def section(points):
        ends = sorted(points)
        return {"end": ends, "values": {"revenue": [points[e] for e in ends], "netIncome": [1] * len(ends)}}
    return {"version": 1, "symbol": key, "market": "US", "currency": "USD", "fyEndMonth": 12,
            "annual": section(annual), "quarterly": section(quarterly or {})}


def lessor_payload():
    """CPT-like: the contract-revenue tag holds a narrow fee line (~1%), lease income is the total."""
    years = range(2019, 2025)
    return mini({
        EXCL: [row for y in years for row in quarters(y, [2, 2, 2], prefix="e") + [year(y, 8 + y - 2019)]],
        LEASE: [row for y in years for row in quarters(y, [220 + 10 * (y - 2019)] * 3, prefix="l")
                + [year(y, 900 + 50 * (y - 2019))]],
        "NetIncomeLoss": [year(y, 100) for y in years],
    })


LESSOR_YAHOO = {"2022-12-31": 1050, "2023-12-31": 1100, "2024-12-31": 1150}


# ---------------------------------------------------------------------------------------------
# Splits. SYNTHETIC "Synthetic Splits Corp." (made-up round numbers, calendar fiscal years
# 2010-2023, 10-Qs up to 2024 Q3) with an AAPL-like 7:1 split on 2014-06-09 and 4:1 split on
# 2020-08-31. As in real companyfacts every value is "as reported": a 10-K carries its year and the
# two before, a 10-Q the same quarter of the year before, and the latest filing of a period wins, so
# only the periods restated after a split are on the new basis: the series mixes raw and adjusted
# periods (FY2011 on the 2013 basis ÷28, FY2012-FY2017 ÷4, FY2018+ on today's basis).
# ---------------------------------------------------------------------------------------------
SPLITS = (("2014-06-09", 7), ("2020-08-31", 4))
Q_ENDS = (("01-01", "03-31", "05-10"), ("04-01", "06-30", "08-09"), ("07-01", "09-30", "11-09"))


def today_shares(year):
    """Diluted share count of `year` on today's basis (divisible by 28: adjusted values are exact)."""
    return 28 * (1000 - 20 * (year - 2010)) * 1_000_000


def issuer_shares(year):
    """No split, but shares issued for an acquisition in 2018: × 1.9 (a real share-count change)."""
    return (1_900_000_000 if year >= 2018 else 1_000_000_000) - 10_000_000 * (year - 2010)


def split_income(year):
    return (10 + year - 2010) * B


def split_divisor(filed, splits):
    """How many times smaller than today's a share count reported on `filed` is (splits after it)."""
    divisor = 1
    for day, ratio in splits:
        if day > filed:
            divisor *= ratio
    return divisor


def split_companyfacts(splits=SPLITS, shares=today_shares, name="Synthetic Splits Corp."):
    gaap = {}

    def add(concept, unit, start, end, value, form, filed):
        gaap.setdefault(concept, {"units": {}})["units"].setdefault(unit, []).append(
            {"start": start, "end": end, "val": value, "form": form, "filed": filed, "accn": f"{form}-{filed}"})

    def report(start, end, income, count, form, filed):
        raw = count // split_divisor(filed, splits)
        add("Revenues", "USD", start, end, 4 * income, form, filed)
        add("NetIncomeLoss", "USD", start, end, income, form, filed)
        add("EarningsPerShareDiluted", "USD/shares", start, end, round(income / raw, 2), form, filed)
        add("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", start, end, raw, form, filed)

    for fy in range(2010, 2024):
        for year in (fy, fy - 1, fy - 2):
            if year >= 2010:
                report(f"{year}-01-01", f"{year}-12-31", split_income(year), shares(year), "10-K", f"{fy + 1}-02-15")
    for fy in range(2010, 2025):
        for start, end, filed in Q_ENDS:
            for year in (fy, fy - 1):
                if 2010 <= year <= 2023:
                    report(f"{year}-{start}", f"{year}-{end}", split_income(year) // 4, shares(year), "10-Q",
                           f"{fy}-{filed}")
    return {"cik": 4242, "entityName": name, "facts": {"us-gaap": gaap}}


def chart(*events):
    """SYNTHETIC Yahoo chart payload (events=split) with the given (day, numerator, denominator)."""
    splits = {}
    for day, numerator, denominator in events:
        stamp = int(datetime.fromisoformat(day + "T13:30:00+00:00").timestamp())
        splits[str(stamp)] = {"date": stamp, "numerator": numerator, "denominator": denominator,
                              "splitRatio": f"{numerator}:{denominator}"}
    result = {"meta": {"symbol": "SYN"}, "events": {"splits": splits}} if splits else {"meta": {"symbol": "SYN"}}
    return {"chart": {"result": [result], "error": None}}


SPLIT_CHART = chart(("2014-06-09", 7, 1), ("2020-08-31", 4, 1))
SPLIT_FACTS = split_companyfacts()
SPLIT_BYTES = json.dumps(SPLIT_FACTS).encode("utf-8")
ISSUER_FACTS = split_companyfacts(splits=(), shares=issuer_shares, name="Synthetic Issuer Corp.")
ISSUER_BYTES = json.dumps(ISSUER_FACTS).encode("utf-8")


class Fetch:
    """fetch_splits stand-in: returns `payload` (or raises it), counting calls."""

    def __init__(self, payload=None):
        self.payload, self.calls = payload, 0

    def __call__(self):
        self.calls += 1
        if isinstance(self.payload, BaseException):
            raise self.payload
        return self.payload


def columns(document, frequency):
    section = document[frequency]
    return {end: {name: column[i] for name, column in section["values"].items()}
            for i, end in enumerate(section["end"])}


class FakeYahoo:
    """SYNTHETIC Yahoo session: get_json(url, params) → scripted chart payloads (recorded)."""

    def __init__(self, charts, log):
        self.charts, self.log = charts, log

    def get_json(self, url, params):
        self.log.append(("chart", url, dict(params)))
        payload = self.charts.get(url)
        if payload is None or isinstance(payload, BaseException):
            raise payload or RuntimeError("HTTP 404")
        return payload


# ---------------------------------------------------------------------------------------------
# Third audit (B1-B6 + follow-ups). Every payload, stored file and chart below is SYNTHETIC: hand-made
# numbers that only mimic the shape of the filings named in the comments (no SEC / Yahoo data).
# ---------------------------------------------------------------------------------------------
M = 1_000_000


def facts_of(points, name="Synthetic Seven"):
    """SYNTHETIC companyfacts: {concept: [(start | None, end, value, form, filed, accn)]}, unit by concept."""
    gaap = {}
    for concept, rows in points.items():
        gaap[concept] = {"units": {sec._UNIT_OF_CONCEPT[concept]: [
            {"start": start, "end": end, "val": value, "form": form, "filed": filed, "accn": accn}
            for start, end, value, form, filed, accn in rows
        ]}}
    return {"cik": 7, "entityName": name, "facts": {"us-gaap": gaap}}


PLAIN_COMPANY_YEARS = range(2015, 2025)


def plain_company(years=PLAIN_COMPANY_YEARS, shares=500 * M, income=250 * M):
    """SYNTHETIC calendar-year filer: 10-Q Q1-Q3 and 10-K years of revenue, net income, EPS, share count."""
    eps_q, eps_y = round(income / shares, 2), round(4 * income / shares, 2)
    rows = {"Revenues": [], "NetIncomeLoss": [], "EarningsPerShareDiluted": [], SHARES_CONCEPT: []}
    for y in years:
        for concept, quarter, annual_value in (("Revenues", 4 * income, 16 * income),
                                               ("NetIncomeLoss", income, 4 * income),
                                               ("EarningsPerShareDiluted", eps_q, eps_y),
                                               (SHARES_CONCEPT, shares, shares)):
            rows[concept] += quarters(y, [quarter] * 3, prefix=concept[:4]) + [year(y, annual_value)]
    return rows


def replace_row(rows, end, value, form=None):
    """rows with the value of the fact ending on `end` (of the given form, if any) replaced."""
    return [row[:2] + (value,) + row[3:] if row[1] == end and (form is None or row[3] == form) else row
            for row in rows]


def values_by_end(items, name):
    return {p["end"]: p["values"].get(name) for p in items}


def quarter_doc(annual, quarterly, key="TEST", fy_end=12):
    """SYNTHETIC stored Yahoo-only file: {end: revenue or None} per section (None: an empty period)."""
    def section(points):
        ends = sorted(points)
        return {"end": ends, "values": {"revenue": [points[e] for e in ends],
                                        "netIncome": [None if points[e] is None else 1 for e in ends]}}
    return {"version": 1, "symbol": key, "market": "US", "currency": "USD", "fyEndMonth": fy_end,
            "annual": section(annual), "quarterly": section(quarterly)}


def sec_result(annual, quarterly):
    """SYNTHETIC SecResult: {end: revenue} per section (net income 1)."""
    result = sec.SecResult()
    result.annual = [fin.period(end, {"revenue": value, "netIncome": 1}, "sec") for end, value in sorted(annual.items())]
    result.quarterly = [fin.period(end, {"revenue": value, "netIncome": 1}, "sec", {"derived": None})
                        for end, value in sorted(quarterly.items())]
    return result


def yahoo_payload(document):
    """A SYNTHETIC Yahoo timeseries payload carrying the Yahoo periods of a stored file (values as stored)."""
    series = []
    for frequency, prefix, kind in (("annual", "annual", "12M"), ("quarterly", "quarterly", "3M")):
        section = document[frequency]
        for name, yahoo_type in (("revenue", "TotalRevenue"), ("netIncome", "NetIncome")):
            points = [{"asOfDate": end, "periodType": kind, "currencyCode": "USD", "reportedValue": {"raw": value}}
                      for end, value in zip(section["end"], section["values"][name], strict=False) if value is not None]
            series.append({"meta": {"type": [prefix + yahoo_type]}, prefix + yahoo_type: points})
    return {"timeseries": {"result": series}}


def labels_unique(test, document):
    for frequency in ("annual", "quarterly"):
        section = document[frequency]
        labels = list(zip(section["fy"], section.get("fq", [0] * len(section["fy"])), strict=False))
        test.assertEqual(len(labels), len(set(labels)), (frequency, labels))
        gap = 340 if frequency == "annual" else 80
        # Compare adjacent end dates for the minimum spacing check.
        for a_, b_ in zip(section["end"], section["end"][1:], strict=False):
            test.assertGreaterEqual(fin.days_between(a_, b_), gap, (frequency, a_, b_))
