from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas" / "scripts"))
import fill_us_class_eps as step  # noqa: E402
import sec_class_eps as classes  # noqa: E402
import sec_client  # noqa: E402
import sec_history_heal  # noqa: E402
import sec_merge  # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
A, B, V = ("ClassOfStock=CommonClassA", "ClassOfStock=CommonClassB", "ClassOfStock=CommonClassV")
COVER = [{"symbol": "HSY", "title": "Class A Common Stock, $0.01 par value", "member": "CommonClassA"}]


def data_set(filings, facts):
    """One quarterly zip; facts: (accession, tag, day, quarters, segments, value)."""
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as out:
        out.writestr("sub.txt", "adsh\tcik\tform\tfiled\n" + "".join("\t".join(row) + "\n" for row in filings))
        out.writestr("num.txt", "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote\n" + "".join(
            f"{accession}\t{tag}\tus-gaap/2018\t{day}\t{quarters}\tUSD\t{segments}\t\t{value}\t\n"
            for accession, tag, day, quarters, segments, value in facts))
    return body.getvalue()


def statement(eps, income=None, symbol="HSY", events=(), **columns):
    """Annual file: {year: diluted EPS or None}."""
    years = sorted(eps)
    return {
        "version": 1, "symbol": symbol, "market": "US", "currency": "USD", "quality": {"level": "good", "issues": []},
        "split": {"adjusted": bool(events), "events": [list(event) for event in events]},
        "annual": {"end": [f"{year}-12-31" for year in years], "fy": years, "src": ["sec"] * len(years),
                   "values": {"epsDiluted": [eps[year] for year in years], "netIncome": [income or 1e9] * len(years)}, **columns},
        "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}}}


def filing(filed, members, income=1e9, letter="D"):
    """{member: {year: EPS}} of one 10-K."""
    days = {year for facts in members.values() for year in facts}
    return {"form": "10-K", "filed": filed, "ni": {f"4{year}1231": [income] for year in days},
            "eps": {member: {f"{letter}4{year}1231": value for year, value in facts.items()} for member, facts in members.items()}}


class ReadTests(unittest.TestCase):
    def read(self, facts, form="10-K"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "q.zip"
            path.write_bytes(data_set([("a-19-1", "47111", form, "20190222"), ("b-19-1", "999", "10-K", "20190222")], facts))
            return classes.read_quarter(path, {47111})

    def test_only_one_class_of_the_wanted_companies_is_kept(self):
        tag = "EarningsPerShareDiluted"
        found, newest = self.read([
            ("a-19-1", tag, "20181231", 4, A + ";", "5.5800"), ("a-19-1", tag, "20181231", 1, A + ";", "1.6000"),
            ("a-19-1", tag, "20180930", 3, A + ";", "3.98"),
            ("a-19-1", tag, "20181231", 4, A + ";Restatement=ScenarioPreviouslyReported;", "5.00"),
            ("a-19-1", tag, "20181231", 4, "ClassOfStock=SeriesAPreferredStock;", "9.00"),
            ("a-19-1", tag, "20181231", 4, "BusinessSegments=Candy;", "9.00"),
            ("a-19-1", "NetIncomeLoss", "20181231", 4, "", "1177562000"), ("a-19-1", "NetIncomeLoss", "20181231", 4, A + ";", "5"),
            ("b-19-1", tag, "20181231", 4, A + ";", "1.00")])
        self.assertEqual(found, {47111: {"a-19-1": {"form": "10-K", "filed": "2019-02-22", "ni": {"420181231": [1177562000.0]},
                                                    "eps": {A: {"D120181231": 1.6, "D420181231": 5.58}}}}})
        self.assertEqual(newest, {47111: ["2019-02-22", "a-19-1"]})
        self.assertEqual(self.read([("a-19-1", tag, "20181231", 4, A + ";", "5.58")], form="8-K"), ({}, {}))

    def test_a_value_tagged_twice_with_two_numbers_is_dropped(self):
        tag = "EarningsPerShareDiluted"
        found, _ = self.read([("a-19-1", tag, "20181231", 4, A + ";", "5.58"), ("a-19-1", tag, "20181231", 4, A + ";", "5.60"),
                              ("a-19-1", tag, "20171231", 4, A + ";", "3.66")])
        self.assertEqual(found[47111]["a-19-1"]["eps"], {A: {"D420171231": 3.66}})

    def test_a_continuing_line_is_the_total_only_without_a_discontinued_result(self):
        line, gone = "IncomeLossFromContinuingOperationsPerDilutedShare", "IncomeLossFromDiscontinuedOperationsNetOfTaxPerDilutedShare"
        found, _ = self.read([
            ("a-19-1", line, "20190131", 4, A + ";", "-6.04"), ("a-19-1", gone, "20190131", 4, A + ";", "0.0000"),
            ("a-19-1", line, "20170131", 4, A + ";", "-7.19"), ("a-19-1", gone, "20170131", 4, A + ";", "4.0800"),
            ("a-19-1", line, "20160131", 4, A + ";", "-2.88"), ("a-19-1", gone, "20160131", 4, A + ";", "0.16"),
            ("a-19-1", "DiscontinuedOperationGainLossOnDisposalOfDiscontinuedOperationNetOfTaxPerDilutedShare", "20160131", 4, "", "1.8")])
        self.assertEqual(found[47111]["a-19-1"]["eps"], {A: {"d420160131!": -2.88, "d420170131!": -7.19, "d420190131": -6.04,
                                                                 "e420170131": 4.08}})


class CoverTests(unittest.TestCase):
    HTML = """<tr class="rh"><td><a onclick="Show.showAR( this, 'defref_us-gaap_StatementClassOfStockAxis=us-gaap_CommonClassAMember', window );">A</a></td><td> </td></tr>
      <tr><td><a onclick="Show.showAR( this, 'defref_dei_Security12bTitle', window );">Title</a></td><td>Class A Common Stock</td></tr>
      <tr><td><a onclick="Show.showAR( this, 'defref_dei_TradingSymbol', window );">Symbol</a></td><td>&#160;</td><td>BRK.A</td></tr>
      <tr class="rh"><td><a onclick="Show.showAR( this, 'defref_us-gaap_StatementClassOfStockAxis=us-gaap_CommonClassBMember', window );">B</a></td></tr>
      <tr><td><a onclick="Show.showAR( this, 'defref_dei_Security12bTitle', window );">Title</a></td><td>Class B Common Stock</td></tr>
      <tr><td><a onclick="Show.showAR( this, 'defref_dei_TradingSymbol', window );">Symbol</a></td><td>BRK.B</td></tr>"""

    def test_each_ticker_gets_the_class_of_its_own_line(self):
        cover = classes.parse_cover(self.HTML)
        self.assertEqual([(row["symbol"], row["member"]) for row in cover], [("BRK-A", "CommonClassA"), ("BRK-B", "CommonClassB")])
        for member, first, second in ((A, True, False), ("ClassOfStock=EquivalentClassB", False, True)):
            self.assertIs(classes.on_cover(member, "BRK-A", cover), first)
            self.assertIs(classes.on_cover(member, "BRK-B", cover), second)
        self.assertIsNone(classes.on_cover(A, "XYZ", cover))

    def test_names_are_read_and_never_guessed(self):
        def listed(title, member, own=""):
            return classes.on_cover(member, "T", [{"symbol": "T", "title": title, "member": own}])
        together = "ClassOfStock=CommonClassACommonClassBCommonClassCAndCommonClassD"
        self.assertIs(listed("Class C Common Stock, par value of $0.01 per share", together), True)
        self.assertIs(listed("Class C Common Stock, par value of $0.01 per share", V), False)
        formula = "Series C Liberty Formula One Common Stock"
        self.assertIs(listed(formula, "EconomicPerformanceGroup=LibertyFormulaOneGroup"), True)
        self.assertIsNone(listed(formula, "EconomicPerformanceGroup=LibertyBravesGroup"))
        self.assertIs(listed("Common Units", "PartnerTypeOfPartnersCapitalAccount=LimitedPartnersCommonUnits"), True)
        self.assertIsNone(listed("Common Units", "PartnerTypeOfPartnersCapitalAccount=LimitedPartnersSubordinatedUnits"))
        self.assertIsNone(listed("Common Stock, $0.05 Par Value", A))
        self.assertIsNone(listed("Common Units", "ClassOfStock=CommonStock"))


class FillTests(unittest.TestCase):
    def filled(self, document, filings, cover=None, **options):
        before = json.dumps(document)
        updated, cells, held = classes.fill(document, filings, cover, **options)
        self.assertEqual(json.dumps(document), before)
        column = (updated or document)["annual"]["values"]["epsDiluted"]
        return dict(zip(document["annual"]["fy"], column, strict=True)), {end[:4]: why for (_, end, _), why in held.items()}, updated

    def test_the_class_that_equals_the_known_eps_goes_on_to_older_filings(self):
        filings = {"n": filing("2023-02-20", {A: {2022: 7.96, 2021: 7.11, 2020: 6.11}, B: {2022: 7.2, 2021: 6.5, 2020: 5.6}}),
                   "m": filing("2024-02-20", {A: {2023: 9.06, 2022: 7.96}, B: {2023: 8.3, 2022: 7.2}}),
                   "o": filing("2020-02-20", {"ClassOfStock=CandyCommonStock": {2020: 6.11, 2019: 5.46, 2018: 5.58, 2021: 7.11}})}
        values, held, updated = self.filled(statement({2018: None, 2019: None, 2020: None, 2021: None, 2022: 7.96, 2023: 9.06}), filings)
        self.assertEqual(values, {2018: 5.58, 2019: 5.46, 2020: 6.11, 2021: 7.11, 2022: 7.96, 2023: 9.06})
        self.assertEqual(updated["annual"]["epsClass"][0], {"epsDiluted": {
            "member": "ClassOfStock=CandyCommonStock", "accession": "o", "filed": "2020-02-20", "form": "10-K",
            "concept": "EarningsPerShareDiluted", "reported": 5.58, "proof": "match"}})
        self.assertIsNone(updated["annual"]["epsClass"][-1])

    def test_one_equal_period_or_no_evidence_leaves_the_cell_empty(self):
        one = {"n": filing("2023-02-20", {A: {2022: 7.96, 2021: 7.11}, B: {2022: 7.2, 2021: 6.5}})}
        values, held, _ = self.filled(statement({2021: None, 2022: 7.96}), one)
        self.assertEqual((values[2021], held), (None, {"2021": "class-unproven"}))
        values, held, _ = self.filled(statement({2021: None, 2022: 7.96}), one, COVER)
        self.assertEqual(values[2021], 7.11)

    def test_another_class_is_never_used(self):
        only = {"n": filing("2022-02-20", {B: {2021: 6.5, 2020: 5.6}})}
        values, held, _ = self.filled(statement({2020: None, 2021: None}), only, COVER)
        self.assertEqual((set(values.values()), set(held.values())), ({None}, {"other-class"}))

    def test_equal_classes_need_no_ticker(self):
        same = {"n": filing("2022-02-20", {A: {2021: 6.5, 2020: 5.6}, B: {2021: 6.5, 2020: 5.6}})}
        self.assertEqual(self.filled(statement({2020: None, 2021: None}), same)[0], {2020: 5.6, 2021: 6.5})

    def test_a_split_shows_in_the_periods_two_filings_share(self):
        """V: the four-for-one split of 2015 is not in the file, but its later reports restate the years before."""
        filings = {"n": filing("2016-02-20", {A: {2015: 2.58, 2014: 2.16, 2013: 1.90}}),
                   "o": filing("2015-01-20", {A: {2014: 8.64, 2013: 7.60, 2012: 3.16}})}
        cover = COVER
        self.assertEqual(self.filled(statement({2012: None, 2013: None, 2014: None, 2015: 2.58}), filings, cover)[0],
                         {2012: 0.79, 2013: 1.90, 2014: 2.16, 2015: 2.58})
        # A known later split and no common period: the basis is not proven
        document = statement({2012: None, 2022: 1.0}, events=[("2020-06-01", 4)])
        values, held, _ = self.filled(document, {"o": filing("2013-02-20", {A: {2012: 3.16}})}, cover)
        self.assertEqual((values[2012], held["2012"]), (None, "share-basis"))

    def test_a_file_that_misses_a_listed_split_shows_no_basis(self):
        """PAGP: the quarters of 2015 miss the split of 2016, so equal figures there say nothing about the year before."""
        report = {"o": filing("2016-02-25", {A: {2015: 0.52, 2014: 0.48, 2013: 0.41}})}
        document = statement({2013: None, 2014: 0.48, 2015: 0.52}, events=[("2016-11-16", 0.375)])
        self.assertEqual(self.filled(document, report, COVER)[1], {"2013": "share-basis"})
        document = statement({2013: None, 2014: 1.28, 2015: 1.3867}, events=[("2016-11-16", 0.375)])
        self.assertEqual(self.filled(document, report, COVER)[0][2013], 1.0933)
        # A cent is too much of a small figure that a reverse split scales up
        report["o"]["eps"][A]["D420131231"] = 0.04
        self.assertEqual(self.filled(document, report, COVER)[1], {"2013": "rounding"})

    def test_an_unlisted_split_that_the_stored_rows_miss_leaves_the_gap(self):
        """ODC: two for one in 2025; the file still has the EPS filed before it, so a gap between them stays one."""
        filings = {"n": filing("2025-10-10", {A: {2024: 2.72, 2023: 2.07}}),
                   "o": filing("2024-10-10", {A: {2024: 5.43, 2023: 4.14, 2022: 0.81}})}
        cells = {2021: 1.57, 2022: None, 2023: None, 2024: None, 2025: 3.70}
        self.assertEqual(self.filled(statement(cells), filings, COVER)[0], {2021: 1.57, 2022: 0.405, 2023: 2.07, 2024: 2.72, 2025: 3.7})
        filings["o"]["eps"][A]["D420211231"] = 1.57
        self.assertEqual(self.filled(statement(cells), filings, COVER)[1], {"2022": "share-basis", "2023": "share-basis"})
        # One changed EPS next to the same net income is a split or a wrong tag: the older report is not used
        filings = {"n": filing("2025-10-10", {A: {2024: 2.72}}), "o": filing("2024-10-10", {A: {2024: 5.43, 2022: 0.81}})}
        self.assertEqual(self.filled(statement({2022: None, 2024: None, 2025: 3.7}), filings, COVER)[0], {2022: None, 2024: 2.72, 2025: 3.7})

    def test_a_loss_tagged_as_the_eps(self):
        report = {"n": filing("2026-04-01", {A: {2025: -1897535.0}}, income=-7e6)}
        self.assertEqual(self.filled(statement({2025: None}, income=-7e6), report, COVER)[1], {"2025": "implausible"})

    def test_a_listed_spin_off_is_no_split(self):
        """DELL: 1.973 for the VMware spin-off; the EPS filed before it stand in the file and the shares did not change."""
        report = {"o": filing("2021-03-26", {A: {2018: -6.04, 2019: 6.03, 2020: 4.22}})}
        def document(before, after):
            made = statement({2018: None, 2019: 6.03, 2020: 4.22, 2021: 7.02}, events=[("2021-11-02", 1.973)])
            made["annual"]["values"]["dilutedShares"] = [None, 751e6, before, after]
            made["annual"]["values"]["netIncome"] = [-3.4e9, 4.6e9, 3.25e9, 5.5e9]
            return made
        report["o"]["ni"] = {"420181231": [-3.4e9]}
        self.assertEqual(self.filled(document(767e6, 791e6), report, COVER)[0][2018], -6.04)
        self.assertEqual(self.filled(document(767e6, 767e6 * 1.973), report, COVER)[1], {"2018": "share-basis"})
        # Reports of both sides decide without share counts
        report["n"] = filing("2022-03-24", {A: {2019: 6.03, 2020: 4.22}})
        self.assertEqual(self.filled(document(None, None), report, COVER)[0][2018], -6.04)

    def test_versions_that_differ_with_the_same_net_income_stay_empty(self):
        """DGICB: one annual report shows the EPS of Class A for Class B; what only that report says is not used either."""
        filings = {"n": filing("2020-03-06", {B: {2019: 0.82, 2018: 0.17, 2017: 0.50}}),
                   "o": filing("2019-11-08", {B: {2019: 0.74, 2018: 0.15}})}
        cover = [{**COVER[0], "title": "Class B Common Stock", "member": "CommonClassB"}]
        self.assertEqual(set(self.filled(statement({2017: None, 2018: None, 2019: None}), filings, cover)[1].values()), {"versions-differ"})
        filings["o"]["eps"][B] = {"D420191231": 0.82, "D420181231": 0.17}
        self.assertEqual(self.filled(statement({2017: None, 2018: None, 2019: None}), filings, cover)[0][2017], 0.5)

    def test_a_profit_per_share_next_to_a_loss_needs_the_quarters_to_add_up(self):
        report = {"n": filing("2021-03-04", {A: {2019: 0.13}}, income=-7.3e6)}
        document = statement({2019: None}, income=-7.3e6)
        self.assertEqual(self.filled(document, report, COVER)[1], {"2019": "implausible"})
        document["quarterly"] = {"end": ["2019-03-31", "2019-06-30", "2019-09-30", "2019-12-31"], "fy": [2019] * 4, "fq": [1, 2, 3, 4],
                                 "src": ["sec"] * 4, "values": {"epsDiluted": [0.12, 0.06, 0.21, -0.26], "netIncome": [1e6] * 4}}
        self.assertEqual(self.filled(document, report, COVER)[0], {2019: 0.13})

    def test_a_class_with_the_continuing_figure_under_the_name_of_the_total(self):
        report = {"n": filing("2017-02-28", {A: {2014: 5.14}, B: {2014: 5.14}, "": {2014: 5.14}})}
        self.assertEqual(self.filled(statement({2014: None}), report, COVER)[0], {2014: 5.14})
        report["n"]["eps"][""] = {"d420141231!": 5.14, "D420141231": 5.26}
        self.assertEqual(self.filled(statement({2014: None}), report, COVER)[0], {2014: None})
        # METC: the classes were created during the year, the company's EPS is another one
        report["n"]["eps"][""] = {"D420141231": 5.26}
        self.assertEqual(self.filled(statement({2014: None}), report, COVER)[1], {"2014": "classes-differ"})

    def test_continuing_and_discontinued_lines_of_one_filing_make_the_total(self):
        """DELL's fiscal 2017: no filing states a total for the class; the version is the one of the row's net income."""
        def lines(filed, one, other, income):
            return {"form": "10-K", "filed": filed, "ni": {"420161231": [income]},
                    "eps": {A: {"d420161231!": one, "e420161231": other}}}
        filings = {"n": lines("2019-03-29", -7.19, 4.08, -1.6e9), "o": lines("2017-03-31", -8.52, 4.30, -3e9)}
        values, _, updated = self.filled(statement({2016: None}, income=-1.6e9), filings, COVER)
        self.assertEqual(values, {2016: -3.11})
        tags = "IncomeLossFromContinuingOperationsPerDilutedShare+IncomeLossFromDiscontinuedOperationsNetOfTaxPerDilutedShare"
        self.assertEqual(updated["annual"]["lineTotals"], [{"epsDiluted": tags}])
        self.assertEqual(updated["annual"]["epsClass"][0]["epsDiluted"]["concept"], tags)
        self.assertEqual(self.filled(statement({2016: None}, income=-3e9), filings, COVER)[0], {2016: -4.22})
        # The period has receipts of other fields already
        document = statement({2016: None}, income=-1.6e9, epsClass=[{"epsBasic": {"member": A}}],
                             lineTotals=[{"operatingCashFlow": "a+b"}])
        block = self.filled(document, filings, COVER)[2]["annual"]
        self.assertEqual((set(block["epsClass"][0]), set(block["lineTotals"][0])), (set(classes.EPS), {"operatingCashFlow", "epsDiluted"}))
        for change in ({"D420161231": -3.5}, {"d420161231!": -40000.0, "e420161231": 39996.0}):
            with self.subTest(change):
                held = {"n": {**filings["n"], "eps": {A: {**filings["n"]["eps"][A], **change}}}, "o": filings["o"]}
                income = -3e9 if "D420161231" in change else -1.6e9     # the total is filed, but in another version
                self.assertEqual(self.filled(statement({2016: None}, income=income), held, COVER)[1], {"2016": "discontinued-operations"})

    def test_the_filing_must_show_the_net_income_of_the_row(self):
        filings = {"n": filing("2022-02-20", {A: {2021: 6.5}}, income=5e8), "o": filing("2022-01-20", {A: {2021: 6.4}})}
        self.assertEqual(self.filled(statement({2021: None}), filings, COVER)[0], {2021: 6.4})
        del filings["o"]
        self.assertEqual(self.filled(statement({2021: None}), filings, COVER)[1], {"2021": "income-differs"})

    def test_implausible_zero_reviewed_and_discontinued_figures_stay_out(self):
        report = {"n": filing("2022-02-20", {A: {2021: 6.5}})}
        shares = statement({2021: None})
        shares["annual"]["values"]["dilutedShares"] = [1e9]
        self.assertEqual(self.filled(shares, report, COVER)[1], {"2021": "implausible"})
        reviewed = statement({2021: None}, epsQuality=[{"epsBasic": "A"}])
        self.assertEqual(self.filled(reviewed, report, COVER)[1], {"2021": "reviewed-row"})
        late = {"n": filing("2024-02-20", {A: {2021: 0.0}})}
        self.assertEqual(self.filled(statement({2021: None}), late, COVER)[1], {"2021": "zero-eps"})
        report["n"]["eps"][A] = {"d420211231!": -7.19}
        self.assertEqual(self.filled(statement({2021: None}), report, COVER)[1], {"2021": "discontinued-operations"})

    def test_stored_values_of_another_class_do_not_make_it_the_listed_one(self):
        filings = {"n": filing("2022-02-20", {A: {2021: 1.0, 2020: 0.9, 2019: 0.8}, B: {2021: 6.0, 2020: 5.0, 2019: 4.0}}),
                   "o": filing("2019-02-20", {A: {2019: 0.8, 2018: 0.7}, B: {2019: 4.0, 2018: 3.5}})}
        values, _, _ = self.filled(statement({2018: None, 2019: 4.0, 2020: 5.0, 2021: None}), filings, COVER)
        # Class A disagrees with every stored neighbour in the newer filing, so its share basis is not proven there
        self.assertEqual((values[2018], values[2021]), (0.7, None))

    def test_a_single_basic_line_is_also_the_diluted_eps(self):
        filings = {"n": filing("2025-02-20", {A: {2024: 61900.0, 2023: 66412.0}, B: {2024: 41.27, 2023: 44.27}}, letter="B")}
        sibling = statement({2023: 44.27, 2024: 41.27}, symbol="BRK-B")
        sibling["annual"]["values"]["epsBasic"] = [44.27, 41.27]
        self.assertTrue(classes.one_line([sibling], filings))
        sibling["annual"]["values"]["epsBasic"] = [44.5, 41.27]
        self.assertFalse(classes.one_line([sibling], filings))
        proven = {}
        classes.remember(proven, "BRK-B", [("annual", "2024-12-31", "epsDiluted", ("cover",))], single_line=True)
        self.assertIn(classes.ONE_LINE, proven["BRK-B"])
        self.assertTrue(classes.one_line([statement({2023: None, 2024: None})], filings, before=True))
        self.assertEqual(self.filled(statement({2023: None, 2024: None}), filings, COVER, single_line=True)[0],
                         {2023: 66412.0, 2024: 61900.0})

    def test_a_rebuilt_period_drops_the_receipt_and_is_filled_again(self):
        report = {"n": filing("2022-02-20", {A: {2021: 6.5}})}
        updated = self.filled(statement({2021: None}), report, COVER)[2]
        old = [{"end": "2021-12-31", "values": {"netIncome": 1e9, "epsDiluted": 6.5}, "src": "sec",
                "extra": {"epsClass": updated["annual"]["epsClass"][0]}}]
        new = [{"end": "2021-12-31", "values": {"netIncome": 1e9}, "src": "sec", "extra": {}}]
        merged = sec_merge._merge_section(old, new, "annual", "2026-12-23")[0]
        self.assertNotIn("epsClass", merged[0]["extra"])
        self.assertEqual(self.filled(statement({2021: None}), report, COVER)[2], updated)

    def test_a_class_proven_once_stays_proven_when_a_refresh_drops_the_equal_eps(self):
        filings = {"n": filing("2023-02-20", {A: {2022: 7.96, 2021: 7.11, 2020: 6.11}, B: {2022: 7.2, 2021: 6.5, 2020: 5.6}})}
        _, cells, _ = classes.fill(statement({2020: None, 2021: 7.11, 2022: 7.96}), filings)
        proven = {}
        classes.remember(proven, "HSY", cells)
        self.assertEqual(proven, {"HSY": {A: ["420201231"]}})
        empty = statement({2020: None, 2021: None, 2022: None})
        self.assertEqual(self.filled(empty, filings)[0], {2020: None, 2021: None, 2022: None})
        self.assertEqual(self.filled(empty, filings, proven=proven["HSY"])[0], {2020: 6.11, 2021: 7.11, 2022: 7.96})
        # Stored figures that differ from it still count against it
        self.assertEqual(self.filled(statement({2020: None, 2021: 6.5, 2022: 7.2}), filings, proven=proven["HSY"])[0][2020], 5.6)

    def test_the_healing_may_add_a_total_next_to_one_added_up_here(self):
        """TSQ: basic EPS from the class, diluted EPS from the company's own two lines."""
        before = statement({2018: None}, lineTotals=[{"epsBasic": "a+b"}])
        after = statement({2018: -5.48}, lineTotals=[{"epsBasic": "a+b", "epsDiluted": "c+d"}])
        self.assertTrue(sec_history_heal.kept(before, after))
        after["annual"]["lineTotals"] = [{"epsDiluted": "c+d"}]
        self.assertFalse(sec_history_heal.kept(before, after))

    def test_data_sets_round_period_ends_to_the_month(self):
        self.assertEqual([classes.month_end(day) for day in ("2019-02-01", "2018-12-30", "2024-02-29", "2021-10-31")],
                         ["20190131", "20181231", "20240229", "20211031"])


class Response(io.BytesIO):
    def __init__(self, body, size=None):
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body) if size is None else size)}


class StepTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out, self.store = self.root / "financials", self.root / ".cache" / "store.json"
        self.out.mkdir()
        (self.out / "HSY.json").write_text(json.dumps(statement({2023: None, 2024: 10.92, 2025: 4.34})))
        self.asked = []
        tag = "EarningsPerShareDiluted"
        self.zip = data_set([("a-26-1", "47111", "10-K", "20260220")], [
            ("a-26-1", tag, f"{year}1231", 4, A + ";", value) for year, value in ((2025, "4.34"), (2024, "10.92"), (2023, "9.06"))])

    def run_step(self, answer, **options):
        def opener(request, timeout):
            name = request.full_url[-10:-4]
            self.asked.append(name)
            body = answer(name)
            if isinstance(body, int):
                raise urllib.error.HTTPError(request.full_url, body, "", {}, None)
            return body if isinstance(body, Response) else Response(body)
        client = sec_client.SecClient("name mail@example.com", opener=lambda request: (404, b""), sleeper=lambda _: None)
        with patch("builtins.print") as said:
            result = step.run(self.out, self.store, NOW, client, {"HSY": "0000047111"}, opener=opener, **options)
        return result, " ".join(str(call.args[0]) for call in said.call_args_list)

    def eps(self):
        return json.loads((self.out / "HSY.json").read_text())["annual"]["values"]["epsDiluted"]

    def test_history_is_read_once_and_the_next_quarter_later(self):
        self.assertEqual((step.quarters(NOW.date())[0], step.quarters(NOW.date())[-1]), ("2026q3", "2011q3"))
        empty = data_set([], [])
        self.run_step(lambda name: 404 if name == "2026q3" else self.zip if name == "2026q1" else empty)
        self.assertEqual(self.eps(), [9.06, 10.92, 4.34])
        self.assertEqual(len(self.asked), step.HISTORY_QUARTERS)
        self.asked.clear()
        _, said = self.run_step(lambda name: empty)
        self.assertEqual(self.asked, ["2026q3"])
        self.assertIn("0 to go", said)
        self.assertEqual(sorted(path.name for path in self.root.rglob("*") if path.is_file()), ["HSY.json", "store.json"])

    def test_the_cover_page_is_asked_before_anything_is_written(self):
        """A file that holds the EPS of the other class must not make that class the ticker's."""
        page = "<table>" + CoverTests.HTML.replace("BRK.A", "GEF").replace("BRK.B", "HSY") + "</table>"
        store = step.empty_store()
        store["companies"]["47111"] = {"n": filing("2026-02-20", {A: {2025: 4.34, 2024: 10.92, 2023: 9.06}})}
        store["newest"]["47111"] = ["2026-02-20", "a-26-1"]
        for status, expected, asked in ((503, None, 0), (200, None, 1), (404, 9.06, 1)):
            with self.subTest(status), patch("builtins.print"):
                store["covers"].clear()
                client = sec_client.SecClient("name mail@example.com", opener=lambda request, status=status: (status, page.encode()),
                                              sleeper=lambda _: None, backoff=())
                step.fill_files(store, self.out, {"HSY": "0000047111"}, NOW, client)
                self.assertEqual((self.eps()[0], len(store["covers"])), (expected, asked))

    def test_the_time_budget_leaves_the_rest_for_the_next_run(self):
        clock = iter(range(0, 10 ** 6, 20))
        self.run_step(lambda name: data_set([], []), clock=lambda: next(clock), budget=240)
        done = json.loads(self.store.read_text())["done"]
        self.assertTrue(0 < len(done) < 10)
        self.assertIn("2026q3", done)

    def test_the_first_fill_waits_for_a_data_set_that_fails_but_not_for_ever(self):
        def answer(name):
            return self.zip if name == "2026q1" else 503 if name == "2012q1" else data_set([], [])
        for _ in range(2):          # the second run reads nothing new
            _, said = self.run_step(answer)
            self.assertIn("before the first fill", said)
            self.assertEqual(self.eps(), [None, 10.92, 4.34])
        store = json.loads(self.store.read_text())
        for entry in store["done"].values():
            entry["on"] = step.classes.days_before(NOW.date().isoformat(), step.PATIENCE_DAYS)
        self.store.write_text(json.dumps(store))
        self.run_step(answer)
        self.assertEqual(self.eps(), [9.06, 10.92, 4.34])

    def test_a_failed_download_keeps_what_there_is_and_is_tried_again(self):
        for problem in (503, Response(self.zip, size=10 ** 6), b"<html>Request Rate Threshold Exceeded</html>"):
            with self.subTest(problem):
                self.asked.clear()
                _, said = self.run_step(lambda name, problem=problem: problem)
                self.assertIn("::warning::", said)
                self.assertEqual(self.asked, ["2026q3"])
                self.assertEqual(self.eps(), [None, 10.92, 4.34])
                self.assertEqual(json.loads(self.store.read_text())["done"], {})

    def test_the_step_never_fails_the_job(self):
        with patch.object(sec_client.SecClient, "ticker_map", side_effect=OSError("down")), patch("builtins.print") as said:
            step.main({"SEC_USER_AGENT": "name mail@example.com", "ATLAS_REPORT_DIR": str(self.root)})
            step.main({})
        self.assertIn("::warning::", said.call_args_list[0].args[0])
        self.assertIn("no contact", said.call_args_list[1].args[0])

    def test_the_workflow_runs_it_before_the_growth_data_and_keeps_its_store(self):
        workflow = (ROOT / ".github/workflows/financials.yml").read_text(encoding="utf-8")
        self.assertLess(workflow.index("fill_us_sec_coverage.py"), workflow.index("fill_us_class_eps.py"))
        self.assertLess(workflow.index("fill_us_class_eps.py"), workflow.index("build_growth.py\n", workflow.index("steps:")))
        paths = json.loads((ROOT / ".github/generated-paths.json").read_text(encoding="utf-8"))
        self.assertIn(step.STORE.removeprefix("../"), paths["owners"]["financials"])



class SplitRatioTests(unittest.TestCase):
    def test_a_rounded_reverse_split_is_exact_and_other_ratios_stay(self):
        self.assertEqual([classes.whole_split(ratio) for ratio in (0.033333, 0.006536, 0.027027, 0.5)], [1 / 30, 1 / 153, 1 / 37, 0.5])
        self.assertEqual([classes.whole_split(ratio) for ratio in (0.285714, 0.4, 0.091, 1.5, 4.0)], [0.285714, 0.4, 0.091, 1.5, 4.0])


if __name__ == "__main__":
    unittest.main()
