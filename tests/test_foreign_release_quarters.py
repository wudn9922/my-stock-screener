from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas" / "scripts"))
import backfill_q4_eps_8k as releases  # noqa: E402
import fill_foreign_release_quarters as step  # noqa: E402
import foreign_release_quarters as announced  # noqa: E402

M = 10 ** 6
NOW = datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
# Spotify 2018-2019 as filed (EUR million): the fourth quarter is never printed below
YEARS = {2018: [(1139, -169), (1273, -394), (1352, 43), (1495, 442)], 2019: [(1511, -142), (1667, -76), (1731, 241), (1855, -209)],
         2020: [(1848, 1), (1889, -356), (1975, -101), (2168, -125)]}
OWNERS = "Net income/(loss) attributable to owners of the parent"
FILED = {3: "04-28", 6: "07-28", 9: "11-02", 12: "02-08"}


def total(year, count=4):
    return tuple(sum(quarter[at] for quarter in YEARS[year][:count]) for at in (0, 1))


def cell(value):
    return f"({abs(value):,})" if value < 0 else f"{value:,}"


def table(*columns, line=OWNERS, extra=()):
    rows = [("Revenue", *(cell(sales) for sales, _ in columns)), (line, *(cell(profit) for _, profit in columns)), *extra]
    return "<table>" + "".join("<tr>" + "".join(f"<td>{text}</td>" for text in row) + "</tr>" for row in rows) + "</table>"


def announcement(year, month, printed_fourth=False, line=OWNERS):
    """The results table of one quarter with the year before next to it, as these companies print it."""
    at = month // 3
    old = year - 1 if year - 1 in YEARS else None
    if month == 12:
        columns = [total(year), *([total(old)] if old else [])]
        return table(*([YEARS[year][3]] if printed_fourth else []), *columns, line=line)
    columns = [YEARS[year][at - 1], *([YEARS[old][at - 1]] if old else [])]
    if month == 9:
        columns += [total(year, 3), *([total(old, 3)] if old else [])]
    return table(*columns, line=line)


def filings(**options):
    """[(day, page)] of every quarter."""
    return [(f"{year + (month == 12)}-{day}", announcement(year, month, **options))
            for year in YEARS for month, day in FILED.items()]


def annual(years=YEARS, change=None):
    totals = {year: total(year) for year in years} | (change or {})
    return {"end": [f"{year}-12-31" for year in totals], "fy": list(totals), "src": ["sec"] * len(totals),
            "values": {"revenue": [sales * M for sales, _ in totals.values()], "netIncome": [profit * M for _, profit in totals.values()]}}


def read(pages, years=None):
    pairs = [pair for number, (day, page) in enumerate(pages) for pair in announced.pairs_of(day, str(number), page)]
    return announced.quarters(years or annual(), pairs)


class TableTests(unittest.TestCase):
    def test_numbers_as_filers_print_them(self):
        for text, value in (("1,234.5", 1234.5), ("(166)", -166), ("€ 5,285", 5285), ("—12", -12), ("1.234.567", 1234567), ("5,3", 5.3)):
            self.assertEqual(announced.number(text), value, text)
        for text in ("12%", "—", "n/a", "", "Q3 2019", "1)"):
            self.assertIsNone(announced.number(text), text)

    def test_a_column_is_the_grid_position_not_the_order(self):
        page = ('<table><tr><td>Net revenues</td><td colspan="2">500</td><td colspan="2">450</td></tr>'
                '<tr><td>Owners of the parent</td><td></td><td>50</td><td></td><td>45</td></tr></table>')
        self.assertEqual({pair.amounts for pair in announced.pairs_of("2020-01-01", "a", page)}, {(500, 50), (450, 45)})

    def test_other_profits_are_not_read(self):
        page = table((500, 50), line="Adjusted net profit", extra=[("Non-controlling interests", "3"), ("Profit before tax", "70"),
                                                                    ("Comprehensive income attributable to owners", "60")])
        self.assertEqual(announced.pairs_of("2020-01-01", "a", page), [])

    def test_quarter_ends(self):
        self.assertEqual([announced.quarter_end(date(2020, 3, 31), months).isoformat() for months in (9, 6, 3, 0, -9)],
                         ["2019-06-30", "2019-09-30", "2019-12-31", "2020-03-31", "2020-12-31"])


class ProofTests(unittest.TestCase):
    def test_nine_months_and_the_year_give_a_fourth_quarter_that_was_never_printed(self):
        found, reasons = read(filings())
        proof, quarters = found["2019-12-31"]
        self.assertEqual(proof, "nine-months")
        self.assertEqual(quarters, [("2019-03-31", 1511 * M, -142 * M, True), ("2019-06-30", 1667 * M, -76 * M, True),
                                    ("2019-09-30", 1731 * M, 241 * M, True), ("2019-12-31", 1855 * M, -209 * M, False)])
        self.assertIn("2018-12-31", found)
        # nobody has repeated the nine months of the newest year yet
        self.assertEqual(reasons, {"2020-12-31": "no-proof"})

    def test_a_printed_fourth_quarter_must_agree(self):
        pages = filings(printed_fourth=True)
        found, _ = read(pages)
        self.assertTrue(found["2019-12-31"][1][3][3])
        wrong = [(day, page.replace("(209)", "(150)")) for day, page in pages]
        self.assertNotIn("2019-12-31", read(wrong)[0])

    def test_nine_months_that_were_restated_a_year_later_prove_nothing(self):
        pages = [(day, page.replace("4,909", "4,809") if day.startswith("2020-11") else page) for day, page in filings()]
        found, reasons = read(pages)
        self.assertNotIn("2019-12-31", found)
        self.assertEqual(reasons["2019-12-31"], "no-proof")

    def test_the_line_must_show_the_stored_annual_profit(self):
        """Another accounting standard under the same words (ASML): three quarters add up, but not to this year."""
        found, reasons = read(filings(line="Net income"), annual(change={year: (total(year)[0], total(year)[1] + 90) for year in YEARS}))
        self.assertEqual(found, {})
        self.assertEqual(set(reasons.values()), {"no-line"})

    def test_a_year_with_a_second_total_under_the_line_is_left_alone(self):
        """SAP 2023: the owners' profit with and without the discontinued operations."""
        pages = filings() + [("2020-02-08", table((total(2019)[0], total(2019)[1] - 800)))]
        self.assertNotIn("2019-12-31", read(pages)[0])

    def test_four_printed_quarters_in_one_row_need_no_trusted_line(self):
        """ASML prints the last five quarters; "net income" is US GAAP in one exhibit and IFRS in the other."""
        line, four = "Net income", YEARS[2019]
        overview = [(f"2020-{day}", table(*four, line=line)) for day in ("02-08", "04-28")]
        own = [(f"2019-{FILED[month]}", table(four[month // 3 - 1], line=line)) for month in (3, 6, 9)]
        ifrs = [(day, table(*((sales, profit + 7) for sales, profit in four), line=line)) for day, _ in overview]
        found, _ = read(own + overview + ifrs, annual([2019]))
        self.assertEqual(found["2019-12-31"][0], "year")
        self.assertEqual([quarter[2] for quarter in found["2019-12-31"][1]], [profit * M for _, profit in four])

    def test_the_year_before_is_not_mistaken_for_the_year(self):
        """RACE 2020: the comparatives of 2019 in the announcements of 2020 look like quarters of 2020."""
        later = [(day, page) for day, page in filings() if day > "2019-03-31"]
        for end, (_, quarters) in read(later)[0].items():
            self.assertEqual([quarter[1] for quarter in quarters], [sales * M for sales, _ in YEARS[int(end[:4])]])


def stored(quarters=(), years=annual):
    """A foreign file with its years and a few Yahoo quarters: [(end, revenue, net income)]."""
    return {"version": 1, "symbol": "SPOT", "market": "US", "currency": "EUR", "foreignReporter": True, "source": "SEC",
            "generatedAt": "2026-12-01T00:00:00Z", "fyEndMonth": 12, "split": {"adjusted": False, "events": []},
            "quality": {"level": "good", "issues": []}, "annual": years(),
            "quarterly": {"end": [end for end, *_ in quarters], "fy": [int(end[:4]) for end, *_ in quarters],
                          "fq": [int(end[5:7]) // 3 for end, *_ in quarters],
                          "values": {name: [quarter[at] for quarter in quarters] for at, name in enumerate(step.FIELDS, 1)}}}


class FillTests(unittest.TestCase):
    def setUp(self):
        self.proven = read(filings())[0]

    def test_missing_quarters_are_added_and_marked(self):
        document, filled, refused = step.fill(stored([("2020-03-31", 1848 * M, 1 * M)]), "SPOT", self.proven, NOW, self.proven)
        quarterly = document["quarterly"]
        self.assertEqual(refused, {})
        self.assertEqual(len(filled), 8)
        self.assertEqual(quarterly["end"][:4], ["2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31"])
        self.assertEqual(quarterly["fq"], [1, 2, 3, 4, 1, 2, 3, 4, 1])
        self.assertEqual(quarterly["values"]["netIncome"][7], -209 * M)
        self.assertEqual(quarterly[step.COLUMN][7], {"proof": "nine-months", "form": "6-K", "fields": ["netIncome", "revenue"], "subtracted": True})
        self.assertNotIn("subtracted", quarterly[step.COLUMN][6])
        self.assertIsNone(quarterly[step.COLUMN][8])
        self.assertNotIn("epsDiluted", quarterly["values"])
        self.assertEqual(step.fill(document, "SPOT", self.proven, NOW, self.proven)[1], [])
        only = step.fill(stored(), "SPOT", self.proven, NOW, {"2018-12-31"})[1]
        self.assertEqual({end[:4] for end, _ in only}, {"2018"})

    def test_a_stored_number_never_changes(self):
        rows = [("2019-06-30", 1667 * M, None), ("2018-06-30", 1300 * M, -394 * M)]
        document, _, refused = step.fill(stored(sorted(rows)), "SPOT", self.proven, NOW, self.proven)
        self.assertEqual(refused, {"2018-12-31": "stored-differs"})
        at = document["quarterly"]["end"].index("2019-06-30")
        self.assertEqual(document["quarterly"]["values"]["netIncome"][at], -76 * M)
        self.assertEqual(document["quarterly"]["fieldSrc"][at], {"netIncome": "sec"})
        self.assertEqual(document["quarterly"]["end"].count("2018-03-31"), 0)

    def test_years_with_the_profit_before_minorities_are_not_mixed_with_quarters_of_the_owners(self):
        """JD: the announcements prove the stored year, but every stored quarter is another profit."""
        rows = [("2019-06-30", 1667 * M, -90 * M), ("2019-09-30", 1731 * M, 220 * M)]
        document, _, refused = step.fill(stored(rows), "SPOT", self.proven, NOW, self.proven)
        self.assertIsNone(document)
        self.assertEqual(set(refused.values()), {"income-basis-differs"})
        whole = {**stored(), "secConcepts": {"netIncome": ["NetIncomeLoss", "ProfitLoss"]}}
        self.assertEqual(set(step.fill(whole, "SPOT", self.proven, NOW, self.proven)[2].values()), {"income-basis-unproven"})
        whole["quarterly"] = stored([("2019-06-30", None, -76 * M)])["quarterly"]
        self.assertEqual(len(step.fill(whole, "SPOT", self.proven, NOW, self.proven)[1]), 8)

    def test_a_value_that_filings_refuted_does_not_come_back(self):
        document = stored([("2019-03-31", None, None)])
        document["quality"]["revisions"] = [{"kind": "foreign-filing-basis", "period": "quarterly", "end": "2019-03-31",
                                             "field": "revenue", "old": 1511 * M, "new": None, "seen": "2026-12-01"}]
        self.assertEqual(step.fill(document, "SPOT", self.proven, NOW, self.proven)[2], {"2019-12-31": "refuted"})


class Site:
    """SEC with one 6-K per quarter, over the real client."""

    def __init__(self, pages, error=None):
        self.pages, self.error, self.asked, self.now = pages, error, [], 0.0

    def __call__(self, request):
        url = request.full_url
        self.asked.append(url)
        self.now += .3
        if self.error and self.error in url:
            raise OSError("reset")
        if url == releases.TICKERS_URL:
            return json.dumps({"0": {"cik_str": 1639920, "ticker": "SPOT", "title": "Spotify"}}).encode()
        if "submissions" in url:
            names = [f"0001639920-20-{number:06d}" for number in range(len(self.pages))]
            return json.dumps({"filings": {"files": [], "recent": {
                "form": ["6-K"] * len(names), "accessionNumber": names, "filingDate": [day for day, _ in self.pages],
                "size": [90000] * len(names)}}}).encode()
        number = int(url.split("/")[-2][-6:]) if "/ex" in url else int(url[-16:-10])
        if url.endswith("-index.htm"):
            path = f"/Archives/edgar/data/1639920/000163992020{number:06d}/ex{number}.htm"
            return (f'<table><tr><td scope="row">1</td><td>RELEASE</td><td><a href="{path}">ex.htm</a></td><td>EX-99.1</td>'
                    '<td>80000</td></tr></table>').encode()
        return self.pages[number][1].encode()


class RunTests(unittest.TestCase):
    def run_once(self, site, folder, ledger, seconds=1000):
        sec = step.Sec("test", seconds, opener=site, sleep=lambda period: None, clock=lambda: site.now)
        return step.run(sec, Path(folder), Path(folder), ledger, lambda: None, NOW)

    def files(self, folder, document=None, freq="quarterly"):
        (Path(folder) / "SPOT.json").write_text(json.dumps(document or stored()))
        (Path(folder) / "index.json").write_text(json.dumps({"items": {}, step.fin.FOREIGN_COVERAGE_KEY: {
            "files": {"SPOT": {"freq": freq, "state": "none"}}}}))

    def test_a_company_is_filled_once_and_what_failed_is_remembered(self):
        with tempfile.TemporaryDirectory() as folder:
            self.files(folder)
            ledger, site = {"items": {}}, Site(filings())
            done, reasons, left, stopped = self.run_once(site, folder, ledger)
            self.assertEqual([(key, len(filled), years) for key, filled, years in done], [("SPOT", 8, ["2018-12-31", "2019-12-31"])])
            self.assertEqual((dict(reasons), left, stopped), ({"no-proof": 1}, 0, None))
            self.assertEqual(list(ledger["items"]["SPOT"]), ["2020-12-31"])
            self.assertIn("SPOT", json.loads((Path(folder) / "index.json").read_text())["items"])
            self.assertEqual(len(site.asked), len(set(site.asked)))
            again = Site(filings())
            self.assertEqual(self.run_once(again, folder, ledger), ([], {}, 0, None))
            self.assertEqual(again.asked, [])

    def test_no_company_is_started_without_the_time_to_finish_it(self):
        with tempfile.TemporaryDirectory() as folder:
            self.files(folder)
            ledger = {"items": {}}
            done, _, left, stopped = self.run_once(Site(filings()), folder, ledger, step.COMPANY_SECONDS - 1)
            self.assertEqual((done, left, stopped, ledger["items"]), ([], 1, "budget used", {}))

    def test_an_unreachable_source_leaves_the_file_and_the_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            self.files(folder)
            before, ledger = (Path(folder) / "SPOT.json").read_text(), {"items": {}}
            done, *_ = self.run_once(Site(filings(), error="Archives"), folder, ledger)
            self.assertEqual((done, ledger["items"], (Path(folder) / "SPOT.json").read_text()), ([], {}, before))

    def test_half_year_reporters_are_not_asked(self):
        with tempfile.TemporaryDirectory() as folder:
            self.files(folder, freq="semiannual")
            self.assertEqual(step.queue(Path(folder), Path(folder), {"items": {}}, NOW.date()), [])

    def test_the_time_left_of_the_job(self):
        self.assertEqual(step.time_left({"JOB_STARTED": "1000"}, 1000 + step.JOB_SECONDS - 500), 500)
        self.assertEqual(step.time_left({"JOB_STARTED": "1000"}, 1100), step.BUDGET_SECONDS)


if __name__ == "__main__":
    unittest.main()
