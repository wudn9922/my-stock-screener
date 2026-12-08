"""Counterfactual dry-run regression tests. No quotes fetched or archive written."""
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest.mock import Mock

from scripts import dry_run_us_source_revision as replay
from tests.test_kline_archive_source_revision_runner import DAYS, OLD, payload


def series(closes, days=DAYS):
    return [[day, close, str(Decimal(close) * Decimal("1.1")), str(Decimal(close) * Decimal(".9")), close, 14]
            for day, close in zip(days, closes, strict=True)]


class PolicyReplayTest(unittest.TestCase):
    def compare(self, *, old=None, fresh=None, splits=()):
        old = series(["100"] * 3)[:2] if old is None else old
        fresh = old + series(["100"], days=DAYS[-1:]) if fresh is None else fresh
        return replay.compare_rules("KMB", old, fresh, split_days=list(splits), completed_sessions=DAYS)

    def test_a_ignores_before_and_at_tip_never_after(self):
        for day in DAYS:
            with self.subTest(day=day):
                r = self.compare(splits=[day])
                self.assertEqual(r["cases"]["baseline"]["reason"], "split-in-range")
                self.assertEqual(r["cases"]["B"]["reason"], "split-in-range")
                self.assertEqual(r["attribution"], "still-held" if day == DAYS[-1] else "A-only")
                if day != DAYS[-1]:
                    self.assertEqual(r["splitDaysInOverlap"], [day])
                else:
                    self.assertEqual(r["reason"], "split-in-range")

    def test_subdollar_and_penny_boundary_inclusive_no_ohl_or_close_shortcut(self):
        for archived, new_close, eligible, tick in [
            ("0.9700", "0.9701", True, .0001), ("0.9700", "0.9701001", False, .0001),
            ("0.9999", "1.0000", True, .0001), ("0.9999", "1.0001", False, .0001),
            ("1.0000", "0.9900", True, .01), ("1", ".9899999", False, .01),
            ("120", "120.01", True, .01), ("120", "120.010001", False, .01)]:
            with self.subTest(archived=archived, new_close=new_close):
                old = series([archived] * 3)[:2]
                fresh = deepcopy(old) + series([archived], days=DAYS[-1:])
                fresh[0][4] = new_close
                r = self.compare(old=old, fresh=fresh)
                self.assertEqual(r["status"] == "would-append", eligible)
                self.assertEqual(r["maxTicksWitness"]["close"]["tickUsd"], tick)
                if eligible:
                    self.assertEqual(r["maxTicksWitness"]["close"]["ticks"], 1)
                self.assertEqual(r["cases"]["baseline"]["status"], "hold")

    def test_b_never_loosens_open_or_low_gate_when_close_crosses_one_dollar(self):
        old = [[day, ".1", "1.01", ".05", "1", 15] for day in DAYS[:2]]
        for i, bad, limit in [(1, ".09899", ".099"), (3, ".04949", ".0495")]:
            with self.subTest(field=i):
                fresh = deepcopy(old) + [deepcopy(old[-1])]
                fresh[-1][0] = DAYS[-1]
                fresh[0][4] = ".991"  # newly allowed close only (0.9 of archived-close tick)
                fresh[0][i] = bad  # less than one cent, more than original O/H/L tolerance
                r = self.compare(old=old, fresh=fresh)
                self.assertEqual(r["reason"], "ohl-outside-tolerance")
                self.assertEqual(r["cases"]["B"]["status"], "hold")
                self.assertEqual(r["cases"]["AB"]["status"], "hold")
                self.assertEqual(r["attribution"], "still-held")
                fresh[0][i] = limit  # exact old O/H/L boundary, not the wider close limit
                r = self.compare(old=old, fresh=fresh)
                self.assertEqual(r["attribution"], "B-only")
                self.assertEqual(r["maxTicksWitness"]["close"]["tickUsd"], .01)

    def test_raw_delta_maximised_in_row_specific_ticks_and_dollars_have_explicit_units(self):
        old = series(["99", ".9"], days=DAYS[:2])
        fresh = deepcopy(old) + series(["10"], days=DAYS[-1:])
        fresh[0][2] = "108.909"  # $.009 at $.01/tick = .9
        fresh[1][2] = ".99024"   # $.00024 at $.0001/tick = 2.4
        row = self.compare(old=old, fresh=fresh)
        witness = row["maxTicksWitness"]["high"]
        self.assertEqual((witness["date"], witness["tickUsd"], witness["ticks"]), (DAYS[1], .0001, 2.4))
        summary = replay.comparison_summary([row])
        self.assertEqual(summary["units"]["maxDifference"]["high"], "USD")
        self.assertEqual(summary["units"]["maxDifference"]["volume"], "shares")
        self.assertEqual(replay.distributions([row])["maxRawDifferenceInTicks"]["high"]["max"], 2.4)

    def test_new_a_b_and_both_required_attributions_computed_on_same_packet(self):
        old = series(["100", "100"], days=DAYS[:2])
        fresh = deepcopy(old) + series(["100"], days=DAYS[-1:])
        fresh[1][4] = "100.005"
        r = self.compare(old=old, fresh=fresh, splits=[DAYS[0]])
        self.assertEqual(r["attribution"], "both-required")
        self.assertFalse(any(r["cases"][key]["status"] == "would-append" for key in ["baseline", "A", "B"]))
        self.assertEqual(r["maxTicksWitness"]["close"]["date"], DAYS[1])
        r2 = self.compare(old=old, fresh=fresh)
        self.assertEqual(r2["attribution"], "B-only")
        # This independent gate pair need not have an either-alone group in real data.
        summary = replay.comparison_summary([dict(r2, symbol=s) for s in ["X", "A", "B", "K"]] + [r])
        self.assertEqual(summary["attributionCounts"]["either-alone"], 0)
        self.assertEqual([x["symbol"] for x in summary["examplesUpToThreePerNewCategory"]["B-only"]],
                         ["A", "B", "K"])
        self.assertEqual(summary["caseCounts"]["AB"]["would-append"], 5)
        self.assertEqual(summary["caseCounts"]["baseline"]["would-append"], 0)

    def test_gap_bad_ohlc_missing_split_evidence_all_still_hold(self):
        old = series(["100","100"], days=DAYS[:2])
        fresh = deepcopy(old) + series(["100"], days=DAYS[-1:])
        for source, days, expected_reason in [(fresh[1:], [], "source-missing-retained-session"),
                                              (fresh[:-1], [], "tail-session-gap"),
                                              (fresh, None, "missing-split-evidence")]:
            r = replay.compare_rules("KMB", old, source, split_days=days, completed_sessions=DAYS)
            self.assertEqual(r["attribution"], "still-held")
            self.assertTrue(all(c["reason"] == expected_reason for c in r["cases"].values()))
        fresh[0][1] = "111"  # above its own high
        self.assertEqual(self.compare(old=old, fresh=fresh)["reason"], "invalid-source-ohlc")

    def test_one_request_for_four_policies_keeps_429_and_non_us_out_of_experiment(self):
        fetch = Mock(return_value=payload("PEP"))
        out = replay.run(["PEP", "4304.TWO"], None, fetch, read=lambda *a: OLD, grid=lambda y: DAYS)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(out["comparison"]["measured"], 1)
        self.assertEqual(out["comparison"]["caseCounts"]["AB"]["would-append"], 1)
        self.assertEqual(out["comparison"]["attributionCounts"]["already-eligible"], 1)
        fetch = Mock(side_effect=replay.Unavailable("yahoo-http-429", stop=True))
        out = replay.run(["PEP", "INTC"], None, fetch, read=lambda *a: OLD, grid=lambda y: DAYS)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(out["comparison"]["measured"], 0)
        self.assertEqual(out["counts"], {"unmeasured": 2})
