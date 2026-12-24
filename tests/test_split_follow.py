"""Stored US files on two share bases after a split nobody told them about (split_follow.py). Offline; RUSHA and TOVX
figures are the published ones, the chart answers have Yahoo's shape."""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import refresh_financials_us_rotation as rotation
import split_follow
from test_refresh_sec_eps_gaps import history

ENDS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
TODAY = date(2026, 12, 22)


def section(ends, eps, shares, income, **more):
    return {"end": ends, "fy": [int(end[:4]) for end in ends], "src": ["sec"] * len(ends),
            "values": {"epsDiluted": eps, "netIncome": income, "dilutedShares": shares}, **more}


def rusha(symbol="RUSHA"):
    document = history(symbol)
    document["annual"] = section(["2024-12-31", "2025-12-31"], [3.72, 3.27], [81_818_000, 80_726_000], [304_153_000, 263_778_000])
    document["quarterly"] = section(
        ENDS, [0.73, 0.90, 0.83, 0.81, 0.77, 0.91, 0.65],
        [82_381_000, 80_487_000, 80_593_000, None, 79_871_000, 80_215_000, 120_455_000],
        [60_322_000, 72_438_000, 66_690_000, 64_328_000, 61_454_000, 72_761_000, 78_043_000],
        fq=[1, 2, 3, 4, 1, 2, 3], derived=[None] * 3 + [1] + [None] * 3)
    document["split"] = {"adjusted": False, "events": []}
    return document


def chart(*events):
    return {"chart": {"result": [{"events": {"splits": {str(i): {
        "date": int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()), "numerator": new, "denominator": old}
        for i, (day, new, old) in enumerate(events)}}}]}}


class FollowTests(unittest.TestCase):
    def test_every_period_moves_to_the_newest_share_count(self):
        document = rusha()
        original = deepcopy(document)
        self.assertEqual(split_follow.unexplained(document), [("2026-06-30", "2026-09-30")])
        moved = split_follow.follow(document, [["2026-09-01", 1.5]])
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [2.48, 2.18])
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [0.4867, 0.6, 0.5533, 0.54, 0.5133, 0.6067, 0.65])
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"][3:], [None, 119_806_500, 120_322_500, 120_455_000])
        self.assertEqual(moved["quarterly"]["values"]["netIncome"], document["quarterly"]["values"]["netIncome"])
        self.assertEqual(moved["split"], {"adjusted": True, "events": [["2026-09-01", 1.5]]})
        self.assertIn("split-adjusted", moved["quality"]["issues"])
        self.assertEqual(document, original)
        self.assertEqual(split_follow.unexplained(moved), [])
        self.assertIsNone(split_follow.follow(moved, [["2026-09-01", 1.5]]))

    def test_a_jump_the_events_do_not_explain_stays_as_filed(self):
        for reason, events in (("merger or IPO: no split", []), ("another ratio", [["2026-09-01", 4]]),
                               ("a split after the newest report (TOVX 2026-12-02)", [["2026-12-02", 1.5]]),
                               ("an old split", [["2011-05-19", 2]])):
            with self.subTest(reason):
                self.assertIsNone(split_follow.follow(rusha(), events))

    def test_only_split_sized_steps_with_matching_eps_are_asked_about(self):
        steady, share_issue, unrelated, known = rusha(), rusha(), rusha(), rusha()
        steady["quarterly"]["values"].update(dilutedShares=[80_000_000] * 7, epsDiluted=[0.75, 0.9, 0.83, 0.8, 0.77, 0.91, 0.98])
        share_issue["quarterly"]["values"]["dilutedShares"][-1] = 100_000_000
        share_issue["quarterly"]["values"]["epsDiluted"][-1] = 0.78
        unrelated["quarterly"]["values"]["epsDiluted"][-1] = 0.98
        known["split"]["events"] = [["2026-09-01", 1.5]]
        for reason, document in (("no step", steady), ("a quarter more shares", share_issue), ("EPS on another count", unrelated),
                                 ("split already in the file", known), ("Taiwan", {**rusha(), "market": "TW"})):
            with self.subTest(reason):
                self.assertEqual(split_follow.unexplained(document), [])


class RotationTests(unittest.TestCase):
    def run_once(self, docs, splits, index, today=TODAY, caps=None):
        with TemporaryDirectory() as folder:
            names = rotation.follow_splits(docs, Path(folder), index, splits, caps or {}, today, 1, lambda: 0)
            return names, {path.stem: json.loads(path.read_text()) for path in Path(folder).iterdir()}

    def test_a_restated_file_is_written_and_an_unexplained_one_is_asked_again_a_month_later(self):
        docs = {"RUSHA": rusha(), "MERGED": rusha("MERGED"), "STEADY": history("STEADY")}
        splits = Mock(failed=None)
        splits.fetch_chart.side_effect = lambda key: chart(("2026-09-01", 3, 2)) if key == "RUSHA" else chart()
        index = {}
        names, files = self.run_once(docs, splits, index)
        self.assertEqual((names, list(files)), (["RUSHA"], ["RUSHA"]))
        self.assertEqual(files["RUSHA"]["annual"]["values"]["epsDiluted"], [2.48, 2.18])
        self.assertEqual(docs["RUSHA"]["annual"]["values"]["epsDiluted"], [2.48, 2.18])
        self.assertEqual(splits.fetch_chart.call_count, 2)
        for today, calls in ((date(2027, 1, 10), 2), (date(2027, 1, 21), 3)):
            self.run_once(docs, splits, index, today)
            self.assertEqual(splits.fetch_chart.call_count, calls)
        self.assertEqual(index[rotation.fin.SPLIT_CHECKS_KEY], {"MERGED": "2027-01-21"})

    def test_requests_are_capped_largest_first_and_an_unreachable_yahoo_ends_them(self):
        docs = {f"S{i}": rusha(f"S{i}") for i in range(rotation.SPLIT_QUESTIONS + 5)}
        splits = Mock(failed=None)
        splits.fetch_chart.return_value = chart()
        index = {}
        self.run_once(docs, splits, index, caps={"S7": 10})
        self.assertEqual(splits.fetch_chart.call_args_list[0].args, ("S7",))
        self.assertEqual(splits.fetch_chart.call_count, rotation.SPLIT_QUESTIONS)
        down = Mock(failed="Yahoo connection failed")
        down.fetch_chart.side_effect = OSError("down")
        index = {}
        self.assertEqual(self.run_once(docs, down, index), ([], {}))
        self.assertEqual((down.fetch_chart.call_count, index[rotation.fin.SPLIT_CHECKS_KEY]), (1, {}))
        self.assertEqual(self.run_once(docs, None, {}), ([], {}))


def stated(eps, end="2025-12-31", **more):
    return {"epsAnnual": eps, "annualPeriodEnd": end, "source": "Yahoo Finance", **more}


def hon():
    """Honeywell: 1-for-2 with the spin-off of 2026-06-29, which Yahoo lists as 1907:2000. SEC and Yahoo figures."""
    document = history("HON")
    document["annual"] = section(["2023-12-31", "2024-12-31", "2025-12-31"], [8.47, 8.71, 7.36],
                                 [668_200_000, 655_300_000, 642_800_000], [5_658_000_000, 5_705_000_000, 4_729_000_000])
    document["quarterly"] = section(
        ENDS, [2.22, 4.90, 2.86, -0.18, 1.29, 17.83, 2.08],
        [651_700_000, 320_500_000, 638_800_000, None, 638_400_000, 318_600_000, 319_200_000],
        [1_449_000_000, 1_570_000_000, 1_825_000_000, -115_000_000, 821_000_000, 5_682_000_000, 664_000_000],
        fq=[1, 2, 3, 4, 1, 2, 3], derived=[None] * 3 + [1] + [None] * 3)
    document["quarterly"]["src"][-1] = "yahoo"
    document["split"] = {"adjusted": False, "events": [["1997-09-16", 2]]}
    return document


def irla():
    """IRIDEX-like small company: 1-for-10 and 1-for-20 in one year, shares issued all along (published figures)."""
    document = history("IRLA")
    document["annual"] = section(["2024-12-31", "2025-12-31"], [-262.0, -1.68], [130_000, 30_000_000], [-34_000_000, -50_400_000])
    document["quarterly"] = section(
        ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"], [-68.4, -0.25, None, 2.88, -12.31],
        [220_000, 54_000_000, None, 9_200_000, 6_130_000], [-15_000_000, -13_500_000, -9_000_000, 26_500_000, -75_500_000],
        fq=[2, 3, 4, 1, 2], derived=[None, None, 1, None, None])
    document["split"] = {"adjusted": True, "events": [["2026-04-13", 0.1], ["2026-06-30", 0.05]]}
    return document


class YearTests(unittest.TestCase):
    """The year's EPS as Yahoo restates it proves a split where issued shares or Yahoo's own ratio hide it."""

    def test_a_ratio_yahoo_lists_with_the_spin_off_in_it_comes_from_the_filed_counts(self):
        document, record, fetched = hon(), stated(14.72), [["1997-09-16", 2], ["2026-06-29", 0.9535]]
        original = deepcopy(document)
        self.assertIsNone(split_follow.follow(document, fetched))
        self.assertIsNone(split_follow.by_year(document, record))           # Yahoo's events come first
        moved = split_follow.by_year(document, record, fetched)
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [16.94, 17.42, 14.72])
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [4.44, 4.90, 5.72, -0.36, 2.58, 17.83, 2.08])
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"],
                         [325_850_000, 320_500_000, 319_400_000, None, 319_200_000, 318_600_000, 319_200_000])
        self.assertEqual(moved["split"], {"adjusted": True, "events": [["1997-09-16", 2], ["2026-06-29", 0.9535], ["2026-06-30", 0.5]]})
        self.assertIn("split-adjusted", moved["quality"]["issues"])
        self.assertEqual(document, original)
        self.assertEqual(split_follow.unexplained(moved), [])
        self.assertIsNone(split_follow.by_year(moved, record, fetched))

    def test_only_the_rows_that_miss_the_split_move(self):
        document = history("CVNA")
        document["annual"] = section(["2023-12-31", "2024-12-31", "2025-12-31"], [0.75, 0.318, 8.45],
                                     [200_578_000, 661_030_000, 224_277_000], [450_000_000, 210_000_000, 1_407_000_000])
        document["quarterly"] = section(["2025-09-30", "2025-12-31", "2026-03-31"], [0.206, 0.844, 0.338], [731_370_000, None, 740_425_000],
                                        [151_000_000, 857_000_000, 250_000_000], fq=[3, 4, 1], derived=[None, 1, None])
        document["split"] = {"adjusted": True, "events": [["2026-05-08", 5]]}
        moved = split_follow.by_year(document, stated(1.69))
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [0.15, 0.318, 1.69])
        self.assertEqual(moved["quarterly"], document["quarterly"])

    def test_a_report_between_two_splits_misses_the_second_only(self):
        moved = split_follow.by_year(irla(), stated(-336.0))
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [-262.0, -336.0])
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [-68.4, -50.0, None, 57.6, -12.31])
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"], [220_000, 270_000, None, 460_000, 6_130_000])

    def test_a_split_newer_than_every_report_moves_the_whole_file_once(self):
        document = history("NFE")
        document["annual"] = section(["2024-12-31", "2025-12-31"], [-1.26, -6.63], [218_622_419, 278_474_487], [-244_537_000, -1_831_953_000])
        document["quarterly"] = section(["2025-12-31", "2026-03-31", "2026-06-30"], [-3.03, -1.4, -1.3], [None, 285_702_846, 285_607_906],
                                        [-862_000_000, -400_604_000, -372_955_000], fq=[4, 1, 2], derived=[1, None, None])
        document["secQ4EpsFacts"] = {"2025-12-31": {"epsDiluted": {"value": -3.03}}}
        document["split"] = {"adjusted": False, "events": [["2026-09-14", 0.02]]}
        moved = split_follow.by_year(document, stated(-331.5))
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [-63.0, -331.5])
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [-151.5, -70.0, -65.0])
        self.assertEqual(moved["split"]["carried"], "2026-09-14")
        self.assertEqual(moved["secQ4EpsFacts"]["2025-12-31"]["epsDiluted"], {"value": -151.5, "splitFactor": 0.02})
        # carry() finds nothing left to do: the count of the newest report is today's
        self.assertIsNone(split_follow.carry(moved, [["2026-09-14", 0.02]], 1.1))

    def test_nothing_moves_without_an_exact_independent_witness(self):
        ads = history("ONC")
        ads["annual"] = section(["2024-12-31", "2025-12-31"], [-0.47, 0.19], [1_370_000_000, 1_500_000_000], [-644_786_000, 286_933_000])
        ads["split"] = {"adjusted": False, "events": []}
        for reason, document, record, events in (
                ("one share in thirteen is an ADS, not a split", ads, stated(2.47), []),
                ("copied from this file", irla(), stated(-336.0, annualSource="SEC EDGAR"), None),
                ("another year", irla(), stated(-336.0, "2026-12-31"), None), ("the other direction", irla(), stated(-0.0084), None),
                ("near a ratio only", irla(), stated(-320.0), None), ("opposite sign", irla(), stated(336.0), None),
                ("no record", irla(), None, None), ("already restated", irla(), stated(-1.68), None),
                ("EPS per ADR", {**irla(), "adrRatio": {"epsFactor": 2}}, stated(-336.0), None),
                ("Taiwan", {**irla(), "market": "TW"}, stated(-336.0), None), ("no split-sized step", rusha(), stated(1.6352), [])):
            with self.subTest(reason):
                self.assertIsNone(split_follow.by_year(document, record, events))

    def test_the_daily_run_uses_the_stored_events_first_and_asks_yahoo_about_the_rest(self):
        docs = {"IRLA": irla(), "HON": hon(), "STEADY": history("STEADY")}
        splits = Mock(failed=None)
        splits.fetch_chart.return_value = chart(("2026-06-29", 1907, 2000))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "report").mkdir()
            (root / "atlas/valuation").mkdir(parents=True)
            self.assertEqual(rotation.stated_years(root / "report"), {})
            (root / "atlas/valuation/us.json").write_text(json.dumps({"items": {"IRLA": stated(-336.0), "HON": stated(14.72)}}))
            years = rotation.stated_years(root / "report")
            names = rotation.follow_splits(docs, root / "report", {}, splits, {}, TODAY, 1, lambda: 0, years)
            self.assertEqual(json.loads((root / "report/HON.json").read_text())["annual"]["values"]["epsDiluted"][-1], 14.72)
            offline = rotation.follow_splits({"IRLA": irla(), "HON": hon()}, root / "report", {}, None, {}, TODAY, 1, lambda: 0, years)
        self.assertEqual((names, offline), (["IRLA", "HON"], ["IRLA"]))
        self.assertEqual([call.args for call in splits.fetch_chart.call_args_list], [("HON",)])


def sndk(symbol="SNDK"):
    """The published file (SEC and Yahoo figures) one month after the 8-for-1 split of 2026-11-20."""
    document = history(symbol)
    document["annual"] = section(["2025-06-27", "2026-07-03"], [-11.32, 73.76], [145_000_000, 155_000_000],
                                 [-1_641_000_000, 11_433_000_000])
    document["quarterly"] = section(
        ["2025-10-03", "2026-01-02", "2026-04-03", "2026-07-03", "2026-09-30"], [0.75, 5.15, 23.03, 44.83, 52.6],
        [149_000_000, 156_000_000, 157_000_000, None, 154_000_000],
        [112_000_000, 803_000_000, 3_615_000_000, 6_903_000_000, 8_101_000_000], fq=[1, 2, 3, 4, 1], derived=[None] * 3 + [1, None])
    document["secQ4EpsFacts"] = {"2026-07-03": {"epsDiluted": {"value": 44.83}}}
    document["split"] = {"adjusted": False, "events": []}
    return document


SNDK_VALUE = (117_623_621_237, 91.85)
SNDK_SPLIT = [["2026-11-20", 8]]


class CarryTests(unittest.TestCase):
    def test_a_split_after_the_newest_report_moves_every_period(self):
        document = sndk()
        original, gap = deepcopy(document), split_follow.share_gap(document, *SNDK_VALUE)
        self.assertAlmostEqual(gap, 8.316, 3)
        moved = split_follow.carry(document, SNDK_SPLIT, gap)
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"], [0.0938, 0.6438, 2.8788, 5.6037, 6.575])
        self.assertEqual(moved["annual"]["values"]["epsDiluted"], [-1.415, 9.22])
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"][2:], [1_256_000_000, None, 1_232_000_000])
        self.assertEqual(moved["quarterly"]["values"]["netIncome"], document["quarterly"]["values"]["netIncome"])
        self.assertEqual(moved["secQ4EpsFacts"]["2026-07-03"]["epsDiluted"], {"value": 5.6037, "splitFactor": 8})
        self.assertEqual(moved["split"], {"adjusted": True, "events": SNDK_SPLIT, "carried": "2026-11-20"})
        self.assertIn("split-adjusted", moved["quality"]["issues"])
        self.assertEqual(document, original)
        after = split_follow.share_gap(moved, *SNDK_VALUE)
        self.assertFalse(split_follow.worth_asking(after, None))
        self.assertIsNone(split_follow.carry(moved, SNDK_SPLIT, after))

    def test_shares_issued_since_are_allowed_next_to_a_large_ratio_only(self):
        for gap, ratio, expected in ((0.0317, 1 / 30, True), (0.0905, 0.05, True), (0.03, 0.125, False), (2.6, 2, False), (1.98, 2, True)):
            with self.subTest(gap=gap, ratio=ratio):
                self.assertEqual(split_follow.carry(sndk(), [["2026-11-20", ratio]], gap) is not None, expected)

    def test_a_gap_no_newer_split_explains_stays_as_filed(self):
        for reason, events, gap in (("a merger or a second share class", [], 8.3), ("another ratio", [["2026-11-20", 3]], 8.3),
                                    ("the split is older than the report", [["2026-09-15", 8]], 8.3),
                                    ("the report already carries it", SNDK_SPLIT, 1.04)):
            with self.subTest(reason):
                self.assertIsNone(split_follow.carry(sndk(), events, gap))

    def test_a_newest_quarter_that_comes_back_on_the_old_basis_moves_alone(self):
        moved = split_follow.carry(sndk(), SNDK_SPLIT, 8.316)
        mixed = deepcopy(moved)
        mixed["quarterly"]["values"]["epsDiluted"][-1], mixed["quarterly"]["values"]["dilutedShares"][-1] = 52.6, 154_000_000
        again = split_follow.carry(mixed, SNDK_SPLIT, split_follow.share_gap(mixed, *SNDK_VALUE))
        for kind in ("annual", "quarterly"):
            self.assertEqual(again[kind]["values"], moved[kind]["values"])
        self.assertEqual(again["split"], moved["split"])

    def test_shares_issued_since_do_not_move_a_followed_file_again(self):
        """CALC: older counts are half of the newest, as if they still missed the 2-for-1 split the file has followed."""
        document = sndk()
        block = document["quarterly"]["values"]
        block["dilutedShares"][0] = block["dilutedShares"][-1] / 2
        moved = split_follow.carry(document, [["2026-11-20", 2]], 2)
        self.assertEqual(moved["quarterly"]["values"]["dilutedShares"][0], block["dilutedShares"][-1])
        self.assertIsNone(split_follow.follow(moved, [["2026-11-20", 2]]))
        rows, split = split_follow.fin.read_sections(moved), moved["split"]
        followed = split_follow.fin.followed_rows(rows, split)
        self.assertFalse(split_follow.fin.adjust_splits([rows["annual"], rows["quarterly"]], split["events"], followed))
        self.assertTrue(split_follow.fin.adjust_splits([rows["annual"], rows["quarterly"]], split["events"]))

    def test_the_last_of_several_splits_can_be_the_one_missing(self):
        moved = split_follow.carry(sndk(), [["2026-10-20", 0.1], ["2026-12-07", 0.2]], 0.21)
        self.assertEqual(moved["quarterly"]["values"]["epsDiluted"][-1], 263)

    def test_a_lasting_gap_is_measured_from_where_it_was(self):
        """Two share classes: the market value counts twice the filed shares, before and after a 2-for-1 split."""
        self.assertFalse(split_follow.worth_asking(2.05, 2.0))
        self.assertTrue(split_follow.worth_asking(4.0, 2.0))
        self.assertIsNone(split_follow.carry(sndk(), [["2026-11-20", 2]], 4.0))
        self.assertIsNotNone(split_follow.carry(sndk(), [["2026-11-20", 2]], 4.0, 2.0))

    def test_the_gap_needs_a_domestic_file_with_a_recent_count(self):
        implied, unknown = sndk(), sndk()
        implied["quarterly"]["values"]["dilutedShares"] = [None] * 5
        self.assertAlmostEqual(split_follow.share_gap(implied, *SNDK_VALUE), 8.315, 3)
        unknown["quarterly"]["values"].update(dilutedShares=[149_000_000, 156_000_000, 157_000_000, None, None], epsDiluted=[None] * 5)
        for reason, document, value in (("no count", unknown, SNDK_VALUE), ("no price", sndk(), (SNDK_VALUE[0], None)),
                                        ("no market value", sndk(), (0, 91.85)), ("Taiwan", {**sndk(), "market": "TW"}, SNDK_VALUE),
                                        ("foreign filer", {**sndk(), "foreignReporter": True}, SNDK_VALUE)):
            with self.subTest(reason):
                self.assertIsNone(split_follow.share_gap(document, *value))


class CarryRotationTests(unittest.TestCase):
    def run_once(self, docs, splits, index, values, today=TODAY):
        with TemporaryDirectory() as folder:
            names = rotation.carry_splits(docs, Path(folder), index, splits, values, today, 1, lambda: 0)
            return names, {path.stem: json.loads(path.read_text()) for path in Path(folder).iterdir()}

    def test_a_moved_file_is_written_once_and_a_lasting_gap_is_asked_again_when_it_moves_or_after_a_month(self):
        docs, index = {"SNDK": sndk(), "CLASSES": sndk("CLASSES"), "STEADY": history("STEADY")}, {}
        splits = Mock(failed=None)
        splits.fetch_chart.side_effect = lambda key: chart(("2026-11-20", 8, 1)) if key == "SNDK" else chart()
        values = {"SNDK": SNDK_VALUE, "CLASSES": (30_800_000_000, 100)}
        names, files = self.run_once(docs, splits, index, values)
        self.assertEqual((names, list(files)), (["SNDK"], ["SNDK"]))
        self.assertEqual(files["SNDK"]["quarterly"]["values"]["epsDiluted"][-1], 6.575)
        self.assertEqual(index[rotation.fin.SHARE_GAPS_KEY], {"CLASSES": ["2026-12-22", 2.0]})
        for today, value, calls in ((date(2026, 12, 23), 100, 2), (date(2026, 12, 24), 50, 3), (date(2027, 1, 10), 50, 3),
                                    (date(2027, 1, 23), 50, 4)):
            self.run_once(docs, splits, index, {**values, "CLASSES": (30_800_000_000, value)}, today)
            self.assertEqual(splits.fetch_chart.call_count, calls, today)

    def test_new_questions_come_first_by_market_value_and_are_capped(self):
        docs = {f"S{i}": sndk(f"S{i}") for i in range(rotation.GAP_QUESTIONS + 5)}
        values = {key: (30_800_000_000 + i, 100) for i, key in enumerate(docs)}
        last = f"S{rotation.GAP_QUESTIONS + 4}"
        splits = Mock(failed=None)
        splits.fetch_chart.return_value = chart()
        index = {rotation.fin.SHARE_GAPS_KEY: {last: ["2026-11-01", 2.0], "GONE": "damaged"}}
        self.run_once(docs, splits, index, values)
        asked = [call.args[0] for call in splits.fetch_chart.call_args_list]
        self.assertEqual((asked[0], len(asked), last in asked), (f"S{rotation.GAP_QUESTIONS + 3}", rotation.GAP_QUESTIONS, False))
        down = Mock(failed="Yahoo connection failed")
        down.fetch_chart.side_effect = OSError("down")
        index = {}
        self.assertEqual(self.run_once(docs, down, index, values), ([], {}))
        self.assertEqual((down.fetch_chart.call_count, index[rotation.fin.SHARE_GAPS_KEY]), (1, {}))
        self.assertEqual(self.run_once(docs, None, {}, values), ([], {}))


if __name__ == "__main__":
    unittest.main()
