from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas" / "scripts"))
import backfill_q4_eps_8k as releases  # noqa: E402
import fill_us_q4_eps as step  # noqa: E402

FIXTURES = ROOT / "tests/fixtures/q4_8k"
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
# Real stored quarters (net income, diluted, basic) and years; the release of UI is a real exhibit
UI = [("2013-09-30", 40528000, .45, .46), ("2013-12-31", 41792000, .47, .48), ("2014-03-31", 45199000, .5, .51),
      ("2014-06-30", 49418000, None, None)]
UI_YEAR = ("2014-06-30", 176937000, 1.97, 2.02)


def document(symbol="UI", quarters=UI, year=UI_YEAR, events=()):
    columns = list(zip(*quarters, strict=True))
    fiscal = int(year[0][:4])
    return {
        "version": 1, "symbol": symbol, "market": "US", "currency": "USD", "quality": {"level": "good", "issues": []},
        "split": {"adjusted": bool(events), "events": [list(event) for event in events]},
        "annual": {"end": [year[0]], "fy": [fiscal], "src": ["sec"],
                   "values": {"netIncome": [year[1]], "epsDiluted": [year[2]], "epsBasic": [year[3]]}},
        "quarterly": {"end": list(columns[0]), "fy": [fiscal] * 4, "fq": [1, 2, 3, 4], "src": ["sec"] * 4,
                      "values": {"netIncome": list(columns[1]), "epsDiluted": list(columns[2]), "epsBasic": list(columns[3])}}}


def release(net, diluted, basic, extra=()):
    """A results table (thousands): quarter, quarter a year ago, year, year before."""
    rows = [("", "Three Months Ended June 30, 2014", "Three Months Ended June 30, 2013", "Year Ended June 30, 2014", "Year Ended June 30, 2013"),
            ("Net income", *net), ("Diluted earnings per share", *diluted), ("Basic earnings per share", *basic), *extra]
    return "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"


NET, DILUTED, BASIC = ("49,418", "24,000", "176,937", "80,000"), (".55", ".27", "1.97", ".90"), (".56", ".28", "2.02", ".92")


class Site:
    """SEC over the real client: one release per company, 30 days after the end of its fourth quarter."""

    def __init__(self, page, symbols=("UI",), filed="2014-08-07", exhibit="ex991.htm"):
        self.pages, self.symbols, self.filed, self.exhibit, self.asked, self.now = page, symbols, filed, exhibit, [], 0.0
        self.error = None

    def __call__(self, request):
        url = request.full_url
        self.asked.append(url)
        self.now += .2
        if self.error and self.error[0] in url:
            raise self.error[1]
        if url == releases.TICKERS_URL:
            return json.dumps({str(i): {"cik_str": 100 + i, "ticker": symbol, "title": symbol}
                               for i, symbol in enumerate(self.symbols)}).encode()
        if "submissions" in url:
            return json.dumps({"filings": {"recent": {
                "form": ["8-K"], "filingDate": [self.filed], "accessionNumber": ["0000000100-14-000001"], "items": ["2.02,9.01"]}}}).encode()
        if url.endswith("index.json"):
            return json.dumps({"directory": {"item": [{"name": "form8k.htm"}, {"name": self.exhibit}]}}).encode()
        if url.endswith("-index.html"):
            return b"<table><tr><td>1</td><td>8-K</td><td>form8k.htm</td><td>8-K</td></tr></table>"
        return self.pages.encode()

    def sec(self, seconds=600):
        return step.Sec("test agent", seconds, opener=self, sleep=lambda wait: None, clock=lambda: self.now)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "financials"
        self.out.mkdir()
        self.ledger = {"version": 1, "items": {}}
        self.said = patch("builtins.print").start()
        self.addCleanup(patch.stopall)

    def put(self, *documents):
        for item in documents:
            (self.out / f"{item['symbol']}.json").write_text(json.dumps(item))

    def stored(self, symbol="UI"):
        return json.loads((self.out / f"{symbol}.json").read_text())

    def eps(self, symbol="UI"):
        values = self.stored(symbol)["quarterly"]["values"]
        return values["epsDiluted"][3], values["epsBasic"][3]

    def run_step(self, site, now=NOW, seconds=600):
        return step.run(site.sec(seconds), self.out, self.ledger, lambda: None, now)

    def why(self, symbol="UI"):
        return {end: item["why"] for end, item in self.ledger["items"].get(symbol, {}).items()}


class ProofTests(Case):
    def test_a_real_release_fills_both_eps_and_keeps_the_receipt(self):
        self.put(document())
        done, *_, left, stopped = self.run_step(Site((FIXTURES / "UI-2014-06-30-L3.html").read_text()))
        self.assertEqual((done, left, stopped), ([("UI", "2014-06-30", ["epsDiluted", "epsBasic"])], 0, None))
        self.assertEqual(self.eps(), (.55, .56))
        receipt = self.stored()["q4EpsSources"]["2014-06-30"]
        self.assertEqual((receipt["accession"], receipt["filingDate"], receipt["grade"], receipt["proof"]),
                         ("0000000100-14-000001", "2014-08-07", "A", "year"))
        self.assertTrue(receipt["url"].endswith("/ex991.htm"))
        self.assertEqual((receipt["reported"]["epsDiluted"], receipt["reported"]["epsBasic"]), (.55, .56))
        self.assertIn("diluted", receipt["reported"]["epsLabel"])
        self.assertEqual(self.stored()["quarterly"]["epsQuality"][3], {
            "epsDiluted": "A", "epsDilutedFiled": "2014-08-07", "epsBasic": "A", "epsBasicFiled": "2014-08-07"})
        before = (self.out / "UI.json").read_text()
        site = Site("")
        self.assertEqual(self.run_step(site)[0], [])
        self.assertEqual((site.asked, (self.out / "UI.json").read_text()), ([], before))

    def test_other_real_releases_with_the_full_year(self):
        for name, target, year, expected in (
                ("URBN-2014-01-31-L2.html", 88682000, (282360000, 1.89, 1.92), (.59, .6)),
                ("UNFI-2019-08-03-L3.html", 19197000, (-285000000, -5.56, -5.56), (.36, .36))):
            found = [result for table in releases.tables_of((FIXTURES / name).read_text())
                     if (result := releases.year_table(table, target, year)[0])]
            self.assertEqual({(result["epsDiluted"], result["epsBasic"]) for result in found}, {expected}, name)

    def test_the_negative_fixtures_prove_nothing(self):
        for name, target, year in (
                ("TXT-2020-01-04-L8-non-gaap-diluted-row-negative.html", 199000000, (815000000, 3.5, 3.52)),
                ("VIAV-2021-07-03-L3.html", 3300000, (67500000, .29, .3)),              # stored after a later restatement
                ("WLY-2018-04-30-L4-negative.html", 53917000, (192186000, 3.32, 3.37))):
            for table in releases.tables_of((FIXTURES / name).read_text()):
                self.assertIsNone(releases.year_table(table, target, year)[0], name)

    def test_without_the_year_in_the_table_the_four_quarters_must_add_up(self):
        page = release(("49,418", "24,000"), (".55", ".27"), (".56", ".28"))
        self.put(document())
        self.run_step(Site(page))
        self.assertEqual((self.eps(), self.stored()["q4EpsSources"]["2014-06-30"]["proof"]), ((.55, .56), "quarters"))
        for year, quarters, reason in ((("2014-06-30", 176937000, 1.2, 2.02), UI, "year-differs"),
                                       (UI_YEAR, [("2013-09-30", 40528000, None, None), *UI[1:]], "basis-unproven")):
            self.put(document(quarters=quarters, year=year))
            self.run_step(Site(page))
            self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": reason}))

    def test_core_earnings_do_not_become_the_eps_when_the_quarters_add_up(self):
        page = release(("49,418", "24,000"), (".56", ".27"), (".57", ".28"))
        for text in (page.replace("Diluted earnings per", "Core diluted earnings per"),
                     page.replace("<tr><td>Diluted earnings per share", "<tr><td>Non-GAAP earnings per share:</td></tr><tr><td>Diluted")):
            self.put(document())
            self.ledger["items"] = {}
            self.run_step(Site(text))
            self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": "other-per-share-row"}))

    def test_a_basic_eps_that_does_not_fit_the_year_is_left_out(self):
        self.put(document(year=("2014-06-30", 176937000, 1.97, 3.5)))
        self.run_step(Site(release(NET, DILUTED, BASIC)))
        self.assertEqual(self.eps(), (.55, None))

    def test_adjusted_figures_are_never_used(self):
        page = release(NET, ("", "", "", ""), ("", "", "", ""), [
            ("Non-GAAP diluted earnings per share", *DILUTED), ("Adjusted diluted earnings per share", *DILUTED)])
        adjusted_income = "<table><tr><td></td><td>Three Months Ended June 30, 2014</td><td>Year Ended June 30, 2014</td></tr>" \
            "<tr><td>Adjusted net income</td><td>49,418</td><td>176,937</td></tr><tr><td>Diluted earnings per share</td><td>.60</td><td>1.97</td></tr></table>"
        for text in (page, adjusted_income):
            self.put(document())
            self.ledger["items"] = {}
            self.run_step(Site(text))
            self.assertEqual(self.eps(), (None, None))

    def test_a_later_split_moves_the_release_to_the_basis_of_the_file(self):
        half = [(end, net, *(eps and eps / 2 for eps in found)) for end, net, *found in UI]
        self.put(document(quarters=half, year=("2014-06-30", 176937000, .985, 1.01), events=[("2020-06-01", 2)]))
        self.run_step(Site(release(NET, DILUTED, BASIC)))
        receipt = self.stored()["q4EpsSources"]["2014-06-30"]
        self.assertEqual((self.eps(), receipt["reported"]["epsDiluted"], receipt["splitFactor"]), ((.275, .28), .55, 2))
        # the file does not know the split's basis: nothing in the release has the year it holds
        self.ledger["items"] = {}
        self.put(document(events=[("2020-06-01", 2)]))
        self.run_step(Site(release(NET, DILUTED, BASIC)))
        self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": "year-differs"}))

    def test_a_few_cents_before_a_reverse_split_say_too_little(self):
        for quarter, expected in ((".27", None), (".55", 5.5)):         # half a cent is 1.9% and 0.9% of the EPS
            page = release(NET, (quarter, ".03", "1.97", ".09"), (quarter, ".03", "2.02", ".09"))
            self.put(document(year=("2014-06-30", 176937000, 19.7, 20.2), events=[("2020-06-01", .1)]))
            self.ledger["items"] = {}
            self.run_step(Site(page))
            self.assertEqual(self.eps(), (expected, expected))
        # nor does a full year of some cents show the basis
        self.put(document(year=("2014-06-30", 176937000, .025, .025), events=[("2020-06-01", 2)]))
        self.run_step(Site(release(NET, (".55", ".03", ".05", ".09"), (".55", ".03", ".05", ".09"))))
        self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": "too-coarse"}))

    def test_a_stored_eps_is_kept_and_must_agree(self):
        for diluted, expected in ((.55, (.55, .56)), (.7, (.7, None))):
            self.put(document(quarters=[*UI[:3], ("2014-06-30", 49418000, diluted, None)]))
            self.run_step(Site(release(NET, DILUTED, BASIC)))
            self.assertEqual(self.eps(), expected)
        self.assertEqual(self.why(), {"2014-06-30": "other-eps-differs"})

    def test_a_value_that_sec_refuted_does_not_come_back(self):
        item = document()
        item["quality"]["revisions"] = [{"kind": sorted(step.fin.PROVEN_KINDS)[0], "period": "quarterly", "end": "2014-06-30",
                                         "field": "epsDiluted", "old": .55, "new": None}]
        self.put(item)
        self.run_step(Site(release(NET, DILUTED, BASIC)))
        self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": "refuted"}))

    def test_only_an_exhibit_99_is_read(self):
        self.put(document())
        self.run_step(Site(release(NET, DILUTED, BASIC), exhibit="other.htm"))
        self.assertEqual((self.eps(), self.why()), ((None, None), {"2014-06-30": "no-exhibit"}))


def rows(*lines):
    """A table from "label | value | value" lines."""
    return [[cell.strip() for cell in line.split("|")] for line in lines]


class LayoutTests(unittest.TestCase):
    YEAR = (UI_YEAR[1], 1.97, 2.02)
    NET = "Net income | 49,418 | 24,000 | 176,937 | 80,000"

    def read(self, *lines, year=YEAR):
        result, _ = releases.year_table(rows(*lines), 49418000, year)
        return result and (result["epsDiluted"], result["epsBasic"], result["dilutedShares"])

    def test_basic_and_diluted_below_a_heading_of_a_real_release(self):
        table, = releases.tables_of((FIXTURES / "LOCL-2024-12-31-heading.html").read_text())
        result, _ = releases.year_table(table, -36258000, (-119902000, -14.14, -14.14))
        self.assertEqual((result["epsDiluted"], result["epsBasic"], result["dilutedShares"], result["net"]),
                         (-4.21, -4.21, 8609861, -36258000))

    def test_the_total_below_a_heading_after_continuing_and_discontinued_operations(self):
        self.assertEqual(self.read(
            self.NET, "Basic earnings per common share:", "Income from continuing operations | .57 | .28 | 2.03 | .92",
            "Loss from discontinued operations | (.01) | - | (.01) | -", "Net income | .56 | .28 | 2.02 | .92",
            "Diluted earnings per common share:", "Income from continuing operations | .56 | .27 | 1.97 | .90",
            "Loss from discontinued operations | (.01) | - | (.01) | -", "Net income | .55 | .27 | 1.97 | .90",
            "Weighted average shares outstanding:", "Basic | 88,246 | 88,000 | 87,500 | 87,000", "Diluted | 89,851 | 89,000 | 89,800 | 88,800",
        ), (.55, .56, 89851000))

    def test_kinds_below_their_own_headings_and_other_words_for_diluted(self):
        self.assertEqual(self.read(self.NET, "Net income per share attributable to common stockholders:", "Basic:", "Net income | .56 | .28 | 2.02 | .92",
                                   "Diluted:", "Net income | .55 | .27 | 1.97 | .90"), (.55, .56, None))
        self.assertEqual(self.read(self.NET, "Earnings per common share | .56 | .28 | 2.02 | .92",
                                   "Earnings per common share - assuming dilution | .55 | .27 | 1.97 | .90"), (.55, None, None))

    def test_other_per_share_rows_are_never_the_eps(self):
        for label in ("Adjusted net income per diluted share", "Core earnings per diluted share", "FFO per diluted share", "Dividends per diluted share",
                      "Diluted earnings per share from continuing operations", "Operating earnings per diluted share", "Basic earnings per share"):
            self.assertIsNone(self.read(self.NET, f"{label} | .60 | .27 | 1.97 | .90"), label)
        for heading in ("Non-GAAP earnings per share:", "Funds from operations per share:", "Dividends per share:"):
            self.assertIsNone(self.read(self.NET, heading, "Diluted | .60 | .27 | 1.97 | .90", "Net income - diluted | .60 | .27 | 1.97 | .90"), heading)

    def test_two_different_rows_that_fit_the_year_are_refused(self):
        self.assertIsNone(self.read(self.NET, "Diluted earnings per share, Class A | .55 | .27 | 1.97 | .90",
                                    "Diluted earnings per share, Class B | .54 | .27 | 1.97 | .90"))

    def test_the_eps_in_another_table_needs_the_shares_of_the_column(self):
        net = rows(self.NET)
        eps = "Diluted earnings per share | .55 | .27 | 1.97 | .90"
        shares = "Diluted weighted average shares outstanding | 89.9 | 89.0 | 89.8 | 88.8"
        result, _ = releases.year_across([net, rows(eps, shares)], 49418000, self.YEAR)
        self.assertEqual((result["epsDiluted"], result["dilutedShares"], result["proof"]), (.55, 89900000, "year"))
        self.assertEqual(releases.year_across([net, rows(eps)], 49418000, self.YEAR), (None, None))
        swapped = rows("Diluted earnings per share | .27 | .55 | 1.97 | .90", shares)
        self.assertEqual(releases.year_across([net, swapped], 49418000, self.YEAR), (None, None))

    def test_the_quarter_and_the_year_in_two_tables_need_the_same_labels(self):
        quarter = rows("Net income | 49,418 | 24,000", "Basic earnings per share | .56 | .28", "Diluted earnings per share | .55 | .27")
        full = rows("Net income | 176,937 | 80,000", "Basic earnings per share | 2.02 | .92", "Diluted earnings per share | 1.97 | .90")
        result, _ = releases.year_across([quarter, full], 49418000, self.YEAR)
        self.assertEqual((result["epsDiluted"], result["epsBasic"], result["proof"]), (.55, .56, "year"))
        for table in (rows("Net income available to common | 176,937 | 80,000", "Diluted earnings per share | 1.97 | .90"),
                      rows("Net income | 176,937 | 80,000", "Diluted net income per share | 1.97 | .90"),
                      rows("Net income | 176,937 | 80,000", "Diluted earnings per share | 2.40 | .90")):
            self.assertEqual(releases.year_across([quarter, table], 49418000, self.YEAR), (None, None))

    def test_an_exhibit_with_two_tables_is_read_as_one(self):
        quarter = "<table><tr><td>Net income</td><td>49,418</td></tr><tr><td>Diluted earnings per share</td><td>.55</td></tr></table>"
        full = "<table><tr><td>Net income</td><td>176,937</td></tr><tr><td>Diluted earnings per share</td><td>1.97</td></tr></table>"
        filing = {"accessionNumber": "0000000100-14-000001", "filingDate": "2014-08-07"}
        result, reason = releases.from_filing(Site(quarter + full).sec(), 100, filing, 49418000, "2014-06-30", annual=UI_YEAR[1],
                                              year_of=lambda day: self.YEAR)
        self.assertEqual((reason, result["epsDiluted"], result["proof"]), (None, .55, "year"))


class QueueTests(Case):
    def shifted(self, symbol, years):
        def move(end):
            return f"{int(end[:4]) + years}{end[4:]}"
        return document(symbol, [(move(end), *rest) for end, *rest in UI], (move(UI_YEAR[0]), *UI_YEAR[1:]))

    def test_the_newest_quarter_goes_first(self):
        self.put(self.shifted("A", 0), self.shifted("B", 12), self.shifted("C", 5))
        waiting = step.queue(self.out, self.ledger, NOW.date())
        self.assertEqual([symbol for symbol, _ in waiting], ["B", "C", "A"])

    def test_a_refused_quarter_is_asked_again_only_when_its_figures_change(self):
        self.put(document())
        self.run_step(Site("<table><tr><td>Revenue</td><td>5</td></tr></table>"))
        self.assertEqual(self.why(), {"2014-06-30": "no-quarter-table"})
        for days in (1, 400):
            self.assertEqual(step.queue(self.out, self.ledger, NOW.date() + timedelta(days=days)), [])
        with patch.object(step, "RULES", step.RULES + 1):
            self.assertEqual(len(step.queue(self.out, self.ledger, NOW.date())), 1)
        self.put(document(year=("2014-06-30", 176937000, 1.98, 2.02)))
        self.assertEqual(len(step.queue(self.out, self.ledger, NOW.date())), 1)

    def test_a_release_that_is_not_out_yet_is_asked_for_again(self):
        self.put(self.shifted("UI", 12))                        # ends 2026-06-30
        now = datetime(2026, 7, 20, tzinfo=timezone.utc)
        self.run_step(Site("", filed="2026-04-30"), now)
        self.assertEqual(self.why(), {"2026-06-30": "no-release"})
        self.assertEqual([len(step.queue(self.out, self.ledger, now.date() + timedelta(days=days))) for days in (1, 3)], [0, 1])
        self.ledger["items"]["UI"]["2026-06-30"]["on"] = "2027-03-01"
        self.assertEqual(step.queue(self.out, self.ledger, date(2028, 1, 1)), [])

    def test_nothing_is_asked_that_the_file_cannot_prove(self):
        self.put(document(year=("2014-06-30", 176937000, None, None)))
        site = Site("")
        self.run_step(site)
        self.assertEqual((site.asked, self.why()), ([], {"2014-06-30": "no-year-eps"}))
        foreign = document("F")
        foreign["currency"] = "EUR"
        self.put(foreign)
        self.assertEqual(step.queue(self.out, self.ledger, NOW.date()), [])

    def test_the_ledger_forgets_filled_quarters_and_removed_files(self):
        self.put(document(quarters=[*UI[:3], ("2014-06-30", 49418000, .55, .56)]))
        self.ledger["items"] = {"UI": {"2014-06-30": {"on": "2026-01-01", "why": "x", "of": 1}}, "GONE": {"2014-06-30": {}}}
        step.queue(self.out, self.ledger, NOW.date())
        self.assertEqual(self.ledger["items"], {})


class RunTests(Case):
    def test_the_time_limit_keeps_what_was_read_and_the_next_run_goes_on(self):
        self.put(document("A"), document("B"), document("C"))
        page = release(NET, DILUTED, BASIC)
        done, _, left, stopped = self.run_step(Site(page, "ABC"), seconds=1.5)
        self.assertEqual(([cell[0] for cell in done], left, stopped), (["A"], 2, "budget used"))
        done, _, left, stopped = self.run_step(Site(page, "ABC"))
        self.assertEqual(([cell[0] for cell in done], left, stopped), (["B", "C"], 0, None))

    def test_the_request_limit(self):
        self.put(document("A"), document("B"))
        with patch.object(step, "MAX_REQUESTS", 6):
            site = Site(release(NET, DILUTED, BASIC), "AB")
            self.assertEqual(self.run_step(site)[2:], (1, "budget used"))
        self.assertEqual(len(site.asked), 6)

    def test_a_refusal_ends_the_run_and_marks_nothing(self):
        self.put(document("A"), document("B"))
        site = Site("", "AB")
        site.error = ("submissions", urllib.error.HTTPError("u", 403, "no", {}, None))
        done, _, left, stopped = self.run_step(site)
        self.assertEqual((done, left, stopped, len(site.asked)), ([], 2, "SEC refused the request (403)", 2))
        self.assertFalse(any(self.ledger["items"].values()))

    def test_one_broken_company_does_not_hold_up_the_others(self):
        self.put(document("A"), document("B"))
        site = Site(release(NET, DILUTED, BASIC), "AB")
        site.error = ("CIK0000000100", urllib.error.URLError("down"))
        self.assertEqual([cell[0] for cell in self.run_step(site)[0]], ["B"])
        self.assertEqual(self.why("A"), {})

    def test_an_unreachable_sec_ends_the_run_after_a_few_companies(self):
        self.put(*(document(symbol) for symbol in "ABCDE"))
        site = Site("", "ABCDE")
        site.error = ("submissions", urllib.error.URLError("down"))
        self.assertEqual(self.run_step(site)[2:], (5, f"{step.MAX_FAILURES} companies in a row not read"))

    def test_a_missing_ticker_list_marks_nothing(self):
        self.put(document())
        self.assertEqual(self.run_step(Site("", ()))[2:], (1, "no ticker list"))
        self.assertEqual(self.why(), {})

    def test_the_job_never_fails_and_the_contact_is_never_printed(self):
        self.put(document())
        ledger = self.out.parent / "cache" / "ledger.json"
        environ = {"SEC_USER_AGENT": "private contact", "ATLAS_REPORT_DIR": str(self.out.parent), "US_Q4_EPS_LEDGER": str(ledger)}
        with patch.object(releases.Sec, "get", side_effect=releases.NetworkError("down")):
            step.main(environ)
        self.assertIn("::warning::", self.said.call_args.args[0])
        with patch.object(releases.Sec, "_open", side_effect=urllib.error.HTTPError("u", 403, "no", {}, None)) as opened:
            step.main({**environ, "JOB_STARTED": "1"})
            step.main({**environ, "SEC_USER_AGENT": ""})
            self.assertFalse(opened.called)
        site = Site(release(NET, DILUTED, BASIC))
        with patch.object(releases.Sec, "_open", side_effect=site), patch.object(releases, "REQUEST_INTERVAL", 0):
            step.main(environ)
        self.assertEqual((self.eps(), json.loads(ledger.read_text())), ((.55, .56), {"version": 1, "items": {}}))
        self.assertNotIn("private contact", str(self.said.call_args_list))

    def test_the_step_only_gets_the_time_the_job_has_left(self):
        started = {"JOB_STARTED": "1000"}
        self.assertEqual([step.time_left(started, 1000 + spent) for spent in (600, 3300, 3700)], [600, 300, -100])
        self.assertLess(step.time_left({}, 1000), step.BUDGET_SECONDS)

    def test_a_damaged_ledger_starts_again(self):
        path = self.out.parent / "ledger.json"
        for text in ("{", "[]", '{"items": 3}'):
            path.write_text(text)
            self.assertEqual(step.load_ledger(path), {"version": 1, "items": {}})

    def test_the_workflow_runs_it_before_the_growth_data_and_keeps_its_ledger(self):
        text = (ROOT / ".github/workflows/financials.yml").read_text(encoding="utf-8")
        steps = [text.index(part) for part in (">> \"$GITHUB_ENV\"", "uses: actions/checkout", "scripts/correct_us_eps.py",
                                               "scripts/fill_us_q4_eps.py", "-u scripts/build_growth.py")]
        self.assertEqual(steps, sorted(steps))
        paths = json.loads((ROOT / ".github/generated-paths.json").read_text(encoding="utf-8"))
        self.assertIn(step.LEDGER.removeprefix("../"), paths["owners"]["financials"])


if __name__ == "__main__":
    unittest.main()
