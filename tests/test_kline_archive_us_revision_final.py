from copy import deepcopy
import unittest

from scripts.us_revision_append import evaluate_final


class CanonicalRevisionTests(unittest.TestCase):
    days = ["2026-12-03", "2026-12-04", "2026-12-07"]

    def sample(self, close):
        a, b, c = self.days
        # BLRX 2026 replay: original Yahoo quote was .9399999976158142,
        # not a decimal .9400; the permanent archived close was .9401.
        old = [[a, ".94", ".98", ".93", ".9401", 123], [b, "1", "1.1", ".9", "1", 150]]
        fresh = [old[0][:], old[1][:], [c, 1, 1.2, .96, 1.05, 100]]
        fresh[0][4] = close
        return old, fresh

    def gate(self, close, **kw):
        return evaluate_final("BLRX", *self.sample(close), completed_sessions=self.days, split_days=[], **kw)

    def test_blrx_float32_normalizes_to_exactly_one_tick(self):
        r = self.gate(.9399999976158142)
        self.assertEqual(r["status"], "would-append")
        self.assertEqual(r["maxTicksWitness"]["close"]["ticks"], 1)
        self.assertEqual(r["maxDifference"]["close"], .0001)
        self.assertEqual(self.gate(".9400")["receipt"], r["receipt"])
        self.assertEqual(self.gate(".9399")["reason"], "close-mismatch")

    def test_validate_raw_ohlc_and_do_not_round_away_an_invalid_bar(self):
        old, src = self.sample(.94)
        src[-1][2] = 1.0499999  # high below close; equal only after rounding
        result = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])
        self.assertEqual(result["reason"], "invalid-source-row")

    def test_usd_and_tick_extrema_occur_on_different_days(self):
        old, src = self.sample(.9399999976158142)
        src[0][2] = ".9803"  # $.0003, 3 ticks
        src[1][2] = "1.109"  # $.009, 0.9 ticks
        src[1][5] = 0
        out = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[self.days[1]])
        r = out["receipt"]
        self.assertEqual(r["maxTicksWitness"]["high"]["date"], self.days[0])
        self.assertEqual(r["maxUsdWitness"]["high"]["date"], self.days[1])
        self.assertEqual(r["maxDifference"]["volume"], 150)
        self.assertEqual(r["units"]["volume"], "shares")
        self.assertEqual(r["appendCount"], 1)
        self.assertEqual(evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[self.days[2]])["reason"], "split-in-range")

    def test_ohl_tolerances_use_storage_grid_but_do_not_widen_cross_one_dollar(self):
        old, src = self.sample(.94)
        old[1][1:4] = [".1","1.11",".09"]
        src[1][1:4] = [".0989","1.11",".09"]
        beyond = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])
        self.assertEqual(beyond["status"], "would-append")
        self.assertTrue(beyond["receipt"]["ohlBeyondMinor"])
        src[1][1] = .098999999
        within = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])
        self.assertEqual(within["status"], "would-append")
        self.assertFalse(within["receipt"]["ohlBeyondMinor"])

    def test_minor_route_needs_a_current_difference_within_close_ratio_even_if_one_tick(self):
        dates = self.days[:2]
        old = [[dates[0], 1, 1.1, .9, 1, 100]]
        new = [old[0][:], [dates[1],1,1.1,.9,1,100]]
        def check():
            return evaluate_final("BLRX", old, new, completed_sessions=dates, split_days=[])
        self.assertEqual(check()["reason"], "not-a-current-minor-revision")
        new[0][4] = 1.01  # one grid tick but 1%, above the small-source route's 0.5% envelope
        self.assertEqual(check()["reason"], "not-a-current-minor-revision")
        new[0][4] = 1.005
        self.assertEqual(check()["status"], "would-append")

    def test_invalid_archive_diagnostic_does_not_expose_untrusted_values(self):
        old, src = self.sample(.94)
        old[0][5] = "private-value\n::warning::raw"
        result = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])
        self.assertEqual(result["reason"], "invalid-archive-row")
        self.assertEqual(result["invalidRow"], {
            "scope": "archive", "row": 1, "date": self.days[0], "field": "volume", "category": "non-numeric",
        })
        self.assertNotIn("private-value", str(result))

    def test_required_invalid_source_rows_have_safe_distinct_categories(self):
        old, src = self.sample(.94)
        for column, value, field, category in [
            (1, None, "open", "missing"),
            (2, 1.0499999, "high", "ohlc-bounds"),
            (3, "NaN", "low", "nonfinite"),
            (4, 0, "close", "nonpositive"),
            (5, None, "volume", "missing"),
            (5, 100.5, "volume", "fractional"),
            (5, -1, "volume", "negative"),
            (0, self.days[1], "date", "duplicate-session"),
        ]:
            with self.subTest(field=field, category=category):
                rows = deepcopy(src)
                rows[-1][column] = value
                result = evaluate_final("BLRX", old, rows, completed_sessions=self.days, split_days=[])
                self.assertEqual(result["reason"], "invalid-source-row")
                self.assertEqual(result["invalidRow"]["field"], field)
                self.assertEqual(result["invalidRow"]["category"], category)
                self.assertEqual(result["invalidRow"]["row"], 3)
                self.assertIsNone(result["receipt"])

    def test_exact_ohl_boundary_does_not_change_history_or_admit_larger_changes(self):
        old, src = self.sample(".9401")
        src[0][2] = ".9898"  # exactly 1% above the archived high of .9800
        def check():
            return evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])

        unchanged = deepcopy(old)
        result = check()
        self.assertEqual(result["status"], "would-append")
        self.assertEqual(result["appendCount"], 1)
        self.assertEqual(result["maxDifference"]["close"], 0)
        self.assertEqual(old, unchanged)
        self.assertFalse(result["receipt"]["ohlBeyondMinor"])
        src[0][2] = ".9899"
        beyond = check()
        self.assertEqual(beyond["status"], "would-append")
        self.assertTrue(beyond["receipt"]["ohlBeyondMinor"])
        self.assertEqual(old, unchanged)

    def test_ohl_only_revision_appends_but_any_close_beyond_one_tick_still_holds(self):
        old, src = self.sample(".9401")
        src[0][1:4] = [".80", "1.20", ".70"]  # open/high/low revised far beyond 1%
        result = evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])
        self.assertEqual(result["status"], "would-append")
        self.assertTrue(result["receipt"]["ohlBeyondMinor"])
        self.assertEqual(result["receipt"]["preservedThrough"], old[-1][0])
        src[0][4] = ".9200"  # a close outside one tick is still not admitted
        self.assertEqual(evaluate_final("BLRX", old, src, completed_sessions=self.days, split_days=[])["reason"],
                         "close-mismatch")
