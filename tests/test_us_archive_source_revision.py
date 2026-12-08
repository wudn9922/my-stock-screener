"""Offline contract for the US-only dry-run gate; no network or archive writer."""
import copy
import json
import unittest

from scripts.us_archive_source_revision import evaluate_revision

DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]


def bar(day, price=100, **updates):
    row = dict(open=price, high=price+2, low=price-2, close=price, volume=1000)
    row.update(updates)
    return [day, *row.values()]


class SourceRevisionTest(unittest.TestCase):
    def setUp(self):
        self.old = [bar(day) for day in DAYS[:3]]
        self.fresh = [bar(day) for day in DAYS]

    def evaluate(self, *, symbol="KMB", **args):
        return evaluate_revision(symbol, self.old, self.fresh,
                                 **({"split_days": [], "completed_sessions": DAYS} | args))

    def test_preview_preserves_archive_and_audits_each_changed_field_without_volume_limit(self):
        self.fresh[0] = bar(DAYS[0], high=103.02, volume=2_000_000)
        self.fresh[2] = bar(DAYS[2], open=99, low=97.02, volume=0)
        old_before, fresh_before = map(copy.deepcopy, (self.old, self.fresh))
        a = self.evaluate()
        self.assertEqual((a["status"], a["changedDays"], a["appendCount"]), ("would-append", 2, 2))
        r = a["receipt"]
        self.assertEqual(r["appendFrom"], DAYS[3])
        self.assertEqual(r["preservedThrough"], DAYS[2])
        self.assertEqual(r["maxDifference"],
                         {"open": 1, "high": 1.02, "low": .98, "close": 0, "volume": 1999000})
        self.assertEqual(r["changedByField"], {"open": 1, "high": 1, "low": 1, "close": 0, "volume": 2})
        self.assertEqual(self.old, old_before)
        self.assertEqual(self.fresh, fresh_before)
        json.dumps(a, allow_nan=False)

    def test_float_representation_does_not_create_phantom_revision_days(self):
        self.fresh[0] = bar(DAYS[0], close=100.00000762939453)
        a = self.evaluate()
        self.assertEqual((a["status"], a["changedDays"]), ("would-append", 0))
        for c in (100.01, 100.0002):
            with self.subTest(close=c):
                self.fresh[0] = bar(DAYS[0], close=c)
                a = self.evaluate(tick=".01")
                self.assertEqual(a["reason"], "close-mismatch")
                self.assertIsNone(a["receipt"])

    def test_unverified_tick_is_not_assumed_to_be_a_cent(self):
        self.old[0] = [DAYS[0], ".0010", ".0011", ".0009", ".0010", 0]
        self.fresh[0] = [DAYS[0], ".0010", ".0012", ".0009", ".0010", 0]
        self.assertEqual(self.evaluate()["status"], "would-append")
        self.fresh[0][2] = ".00121"
        self.assertEqual(self.evaluate()["reason"], "ohl-outside-tolerance")
        self.assertEqual(self.evaluate(tick=float("nan"))["reason"], "invalid-tick")

    def test_one_bad_overlap_bar_holds_the_entire_candidate(self):
        self.fresh[1] = bar(DAYS[1], open=101.001)
        a = self.evaluate()
        self.assertEqual((a["status"], a["reason"], a["appendCount"]),
                         ("hold", "ohl-outside-tolerance", 0))
        self.assertEqual(a["changedDays"], 1)

    def test_reject_impossible_input_even_in_tail_before_any_rounding(self):
        for updates in ({"low": 100.0000001}, {"high": 99.9999999}, {"close": float("inf")},
                        {"volume": -1}, {"volume": .5}, {"open": None}):
            with self.subTest(updates=updates):
                self.fresh[-1] = bar(DAYS[-1], **updates)
                self.assertEqual(self.evaluate()["status"], "hold")
                self.assertIsNone(self.evaluate()["receipt"])

    def test_split_proof_required_on_overlap_tip_and_tail(self):
        for day in (DAYS[0], DAYS[2], DAYS[-1]):
            self.assertEqual(self.evaluate(split_days=[day])["reason"], "split-in-range")
        self.assertEqual(self.evaluate(split_days=None)["reason"], "missing-split-evidence")
        self.assertEqual(self.evaluate(split_days=["1990-03-02"])["status"], "would-append")
        self.assertEqual(self.evaluate(split_days=["wrong"])["status"], "hold")

    def test_fresh_must_cover_all_archived_days_including_beginning(self):
        self.fresh.pop(0)
        self.assertEqual(self.evaluate()["reason"], "source-missing-retained-session")

    def test_missing_shared_overlap_day_is_not_proof_of_continuity(self):
        self.fresh.pop(1)
        self.old.pop(1)
        self.assertEqual(self.evaluate()["reason"], "archive-session-gap")

    def test_only_completed_contiguous_sessions_never_weekends_or_partial(self):
        self.assertEqual(self.evaluate(completed_sessions=DAYS[:-1])["reason"], "source-outside-completed-sessions")
        self.fresh.insert(-1, bar("2026-12-05"))
        self.assertEqual(self.evaluate()["reason"], "source-outside-completed-sessions")
        self.fresh.pop(-2)
        self.fresh.pop(-2)
        self.assertEqual(self.evaluate()["reason"], "tail-session-gap")

    def test_no_tail_or_missing_latest_or_unverified_calendar(self):
        self.fresh = self.old[:]
        self.assertEqual(self.evaluate(completed_sessions=DAYS[:3])["reason"], "no-completed-new-sessions")
        self.assertEqual(self.evaluate()["reason"], "tail-session-gap")
        self.assertEqual(self.evaluate(completed_sessions=None)["reason"], "missing-session-evidence")

    def test_no_tw_indices_or_duplicate_dates_and_no_source_suffix_normalization(self):
        for symbol in ("2330.TW", "4207.TWO", "^GSPC", "000001.SS", "BTC-USD"):
            self.assertEqual(self.evaluate(symbol=symbol)["reason"], "not-us-equity")
        self.fresh.insert(2, self.fresh[1][:])
        self.assertEqual(self.evaluate()["reason"], "invalid-source-order")


if __name__ == "__main__":
    unittest.main()
