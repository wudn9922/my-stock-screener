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
