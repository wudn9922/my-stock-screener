"""Diluted EPS of proven quarters, read from the announcements on the basis of the stored annual EPS."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas" / "scripts"), str(ROOT / "tests")]
from test_foreign_release_quarters import FILED, M, NOW, YEARS, read, stored, table, total  # noqa: E402
import fill_foreign_release_quarters as step  # noqa: E402
import foreign_release_eps as per_share  # noqa: E402
import foreign_release_quarters as announced  # noqa: E402

SHARES = 200                    # million; one ADS is two shares below


def figure(value):
    return f"({abs(value):.2f})" if value < 0 else f"{value:.2f}"


def page(year, month, shares=SHARES, heading="Earnings/(loss) per share attributable to owners of the parent", scale=1, rows=None):
    columns = [total(year), YEARS[year][3]] if month == 12 else [YEARS[year][month // 3 - 1]]
    if month == 9:
        columns += [total(year, 3)]
    lines = [(heading,), ("Diluted", *(figure(profit * scale / shares) for _, profit in columns))]
    return table(*columns, extra=rows(columns) if rows else lines)


def pages(**options):
    return [(f"{year + (month == 12)}-{day}", page(year, month, **options)) for year in YEARS for month, day in FILED.items()]


def document(eps=lambda profit: profit / SHARES, ratio=1):
    found = {**stored(), "adrRatio": {"epsFactor": ratio, "basis": "ADR"}}
    found["annual"]["values"]["epsDiluted"] = [round(eps(total(year)[1]), 2) for year in YEARS]
    return found


def eps_of(filed, document):
    # the nine months are repeated a year later, as the proof of the quarters wants
    filed = filed + [(f"{year + 1}-11-02", table(total(year, 3))) for year in YEARS if year + 1 in YEARS]
    readings = [item for number, (day, text) in enumerate(filed)
                for item in per_share.readings(announced.pairs_of(day, str(number), text), text)]
    proven = read(filed)[0]
    return proven, per_share.eps_of(document, proven, readings)


class ReadTests(unittest.TestCase):
    def expect(self, found, year=2019, scale=1):
        values = list(found[f"{year}-12-31"].values())
        self.assertEqual(len(values), 4)
        for value, (_, profit) in zip(values, YEARS[year], strict=True):
            self.assertAlmostEqual(value, profit * scale / SHARES, delta=.0051 * scale)

    def test_the_diluted_line_below_its_heading(self):
        found = eps_of(pages(), document())[1]
        self.expect(found)
        self.expect(found, 2018)

    def test_a_figure_per_share_is_put_on_the_basis_of_the_file(self):
        self.expect(eps_of(pages(), document(lambda profit: 2 * profit / SHARES, ratio=2))[1], scale=2)

    def test_both_a_line_per_share_and_one_per_ads(self):
        def rows(columns):
            return [("Diluted earnings per share", *(figure(profit / SHARES) for _, profit in columns)),
                    ("Diluted earnings per ADS", *(figure(2 * profit / SHARES) for _, profit in columns))]
        self.expect(eps_of(pages(rows=rows), document(lambda profit: 2 * profit / SHARES, ratio=2))[1], scale=2)

    def test_a_split_after_the_year(self):
        """NVO 2019: 16.38 as printed, 8.19 in the file since the shares were split in two."""
        found = eps_of(pages(shares=2), document(lambda profit: profit / 4))[1]
        self.assertEqual(found["2019-12-31"]["2019-03-31"], -35.5)

    def test_an_adjusted_figure_and_a_share_count_are_not_eps(self):
        for line in ("Adjusted diluted earnings per share", "Weighted average number of shares, diluted earnings per share",
                     "Diluted earnings per share from continuing operations"):
            def rows(columns, line=line):
                return [(line, *(figure(profit / SHARES) for _, profit in columns))]
            self.assertEqual(eps_of(pages(rows=rows), document())[1], {}, line)

    def test_a_quarter_whose_share_count_does_not_fit_is_left_empty(self):
        filed = [(day, page(2019, 6, shares=40) if day.startswith("2019-07") else text) for day, text in pages()]
        self.assertEqual(sorted(eps_of(filed, document())[1]["2019-12-31"]), ["2019-03-31", "2019-09-30", "2019-12-31"])

    def test_two_figures_for_a_quarter_are_no_answer(self):
        self.assertIsNone(per_share.quarter_eps([((1, 1), "", False, .01)], 1, 6, {False: {16.0}}, (.5, 2)))     # too coarse
        self.assertIsNone(per_share.quarter_eps([((1, 1), "", False, .5), ((1, 1), "", False, .6)], 100, 200, {False: {1.0}}, (.5, 2)))
        self.assertEqual(per_share.quarter_eps([((1, 1), "", False, .5), ((1, 1), "", False, .504)], 100, 200, {False: {1.0}}, (.5, 2)), .504)

    def test_a_coarse_figure_does_not_invent_a_split(self):
        """YQ: 0.07 a share against 3.50 in the file would fit several ratios."""
        self.assertIsNone(per_share.factor_of(.22, 3.5, 60))
        self.assertEqual(per_share.factor_of(16.38, 8.19, 1), .5)
        self.assertEqual(per_share.factor_of(809.85, 161.97, 1), .2)

    def test_a_statement_that_goes_on_in_the_next_table(self):
        """PDD: the page break comes between the net loss and the loss per ADS, and the loss is repeated."""
        def cut(year, month):
            columns = [total(year), YEARS[year][3]] if month == 12 else [YEARS[year][month // 3 - 1]]
            columns += [total(year, 3)] if month == 9 else []
            return table(*columns) + "<table>" + "".join("<tr>" + "".join(f"<td>{text}</td>" for text in row) + "</tr>" for row in (
                ("Net loss", *(profit for _, profit in columns)),
                ("Diluted loss per share", *(figure(profit / SHARES) for _, profit in columns)))) + "</table>"
        self.expect(eps_of([(f"{year + (month == 12)}-{day}", cut(year, month)) for year in YEARS for month, day in FILED.items()],
                           document())[1])

    def test_a_year_whose_stored_eps_is_from_before_a_split_gets_none(self):
        """PDS 2018: one new share for twenty old ones, and only the years since are on the new basis."""
        base = document(lambda profit: 20 * profit / SHARES)
        base["annual"]["values"]["epsDiluted"][0] /= 20
        found = eps_of([(day, page(int(day[:4]) - (day[5:7] == "02"), {"04": 3, "07": 6, "11": 9, "02": 12}[day[5:7]],
                                   shares=SHARES if day < "2019-03" else SHARES / 20)) for day, _ in pages()], base)[1]
        self.assertEqual(list(found), ["2019-12-31"])

    def test_a_file_without_a_known_basis_gets_none(self):
        self.assertEqual(eps_of(pages(), {**document(), "adrRatio": None})[1], {})


class FillTests(unittest.TestCase):
    def test_eps_goes_in_with_the_quarter_and_never_over_a_stored_one(self):
        base = document()
        proven, eps = eps_of(pages(), base)
        base["quarterly"] = stored([("2019-06-30", 1667 * M, -76 * M)])["quarterly"]
        base["quarterly"]["values"]["epsDiluted"] = [-.4]
        updated, _, refused = step.fill(base, "SPOT", proven, NOW, proven, eps)
        self.assertEqual(refused, {})
        found = dict(zip(updated["quarterly"]["end"], updated["quarterly"]["values"]["epsDiluted"], strict=True))
        self.assertEqual((found["2019-03-31"], found["2019-06-30"], found["2019-12-31"]), (-.71, -.4, -1.04))
        self.assertIn("epsDiluted", updated["quarterly"][step.COLUMN][0]["fields"])
        self.assertEqual(step.fill(updated, "SPOT", proven, NOW, proven, eps)[1], [])

    def test_eps_is_added_to_quarters_that_are_there(self):
        base = document()
        proven, eps = eps_of(pages(), base)
        without = step.fill(base, "SPOT", proven, NOW, proven)[0]
        updated, filled, _ = step.fill(without, "SPOT", proven, NOW, proven, eps)
        self.assertEqual({tuple(names) for _, names in filled}, {("epsDiluted",)})
        self.assertEqual(updated["quarterly"][step.COLUMN][0]["fields"], ["epsDiluted", "netIncome", "revenue"])
        self.assertEqual(updated["quarterly"]["values"]["netIncome"], without["quarterly"]["values"]["netIncome"])


if __name__ == "__main__":
    unittest.main()
