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


if __name__ == "__main__":
    unittest.main()
