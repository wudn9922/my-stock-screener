"""New US evidence can authorize an immutable tail, never a history correction."""
from decimal import Decimal
from struct import pack, unpack
from unittest.mock import Mock

from scripts import us_revision_evidence as rev
from tests.test_kline_archive import _ArchiveCase, NOW, bu, frame, ka


def bar(day, close=".7227"):
    return ka.normalize([day, ".72", ".75", ".68", close, 1000])


class USSafeTailTests(_ArchiveCase):
    symbol = "BLRX"

    def setUp(self):
        super().setUp()
        self.days = rev.completed("2026-10-05", NOW)
        self.old = [bar(d) for d in self.days[:-2]]
        self.tail = [bar(d) for d in self.days[-2:]]
        self.seed(self.symbol, self.old)
        self.base = self.checkpoint()
        self.cache_rows(self.symbol, self.old)
        args = bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                              "--markets", "US", "--budget", "120"])
        self.job = bu.Run(args, now=NOW, log=Mock(), sleep=lambda _: None)
        self.job.listing = {"US": {self.symbol: {}}}
        self.entry = self.job.entry(self.symbol)
        self.entry.update(archiveAdjustmentBlocked=True, archiveAdjustmentBlockReason="us-source-revision",
                          failReason="US source revision held: close-mismatch", retryAfter="2026-10-31")

    def source(self, *, skip=0, splits=(), close=None):
        rows = [list(r) for r in self.old[skip:] + self.tail]
        if close is not None:
            rows[-3][4] = close
        return {
            "meta": dict(symbol=self.symbol, currency="USD", dataGranularity="1d",
                         instrumentType="EQUITY", exchangeTimezoneName="America/New_York"),
            "splitDays": list(splits),
            "rows": rows,
        }

    def collect(self, packet, *, early=True):
        observed = frame(packet["rows"])
        observed.attrs[rev.ATTR] = packet
        self.job.fetch_chart = Mock(return_value=observed)
        self.job.tail_reviews = {self.symbol} if early else set()
        self.job.execute([(self.symbol, "full", "adjusted")])
        self.job.save()

    def checked(self, packet, *, archive=None, accepted=None):
        return rev.checked_candidate(self.symbol, self.old if archive is None else archive, packet,
                                     NOW, version=rev.SAFE_TAIL_PROOF, accepted=accepted)

    def publish_untouched_rows(self, close_match):
        before = (self.archive / "us" / self.symbol / "2026.csv").read_bytes()
        plan = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertFalse(plan["skipped"])
        self.assertEqual(len(plan["symbols"]), 1)
        self.assertIn("revisionProofId", plan["symbols"][0])
        result = ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual((result["added"], result["corrected"]), (2, 0))
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.old + self.tail)
        self.assertTrue((self.archive / "us" / self.symbol / "2026.csv").read_bytes().startswith(before))
        [event] = [e for e in ka.ki.read_log(self.archive / ka.LOG)["events"] if e.get("reason") == rev.REASON]
        self.assertEqual(event["proofVersion"], rev.SAFE_TAIL_PROOF)
        self.assertEqual(event["revision"]["closeMatch"], close_match)
        ka.verify(self.archive, self.base)
        self.assertEqual(ka.apply_operations(self.archive, self.payload, now=NOW)["added"], 0)
        return event["revision"]

    def assert_held(self, reason):
        self.assertTrue(self.entry["archiveAdjustmentBlocked"])
        self.assertIn(reason, self.entry["failReason"])
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.old)

    def test_new_tail_on_exact_closes_preserves_old_ohl_and_records_all_overlap(self):
        packet = self.source(skip=2)
        packet["rows"][0][1] = ".735"  # before the former five-row check
        packet["rows"][-3][1:4] = [".65", ".9", ".6"]
        with self.assertRaisesRegex(ValueError, "ohl-outside-tolerance"):
            rev.checked_candidate(self.symbol, self.old, packet, NOW, version=rev.RECENT_PROOF)
        self.collect(packet)
        self.assertFalse(self.entry.get("archiveAdjustmentBlocked"), self.entry.get("failReason"))
        self.assertEqual(self.job.fetch_chart.call_count, 1)
        receipt = self.publish_untouched_rows("exact")
        self.assertEqual(receipt["comparedDays"], len(self.old) - 2)
        self.assertEqual(receipt["comparedFrom"], self.old[2][0])
        self.assertEqual(receipt["changedByField"], dict(open=2, high=1, low=1, close=0, volume=0))
        self.assertEqual(receipt["maxDifference"]["high"], .15)

    def test_rounded_cent_with_yahoo_float32_and_known_old_dispute(self):
        cents = unpack(">f", pack(">f", .72))[0]
        packet = self.source(skip=2)
        packet["rows"][0][4] = cents  # the dispute is outside the last five sessions
        self.entry["archiveRejectedClose"] = {"date": self.old[2][0], "archive": ".7227", "yahoo": ".72"}
        self.collect(packet)
        self.assertFalse(self.entry.get("archiveAdjustmentBlocked"), self.entry.get("failReason"))
        receipt = self.publish_untouched_rows("cent-rounded")
        self.assertEqual(receipt["changedByField"]["close"], 1)
        self.assertEqual(receipt["maxDifference"]["close"], .0027)
        self.assertLess(receipt["maxRelativeCloseDifference"], .005)

    def test_due_nonreview_hold_can_use_the_same_cent_proof(self):
        packet = self.source(close=".72")
        self.collect(packet, early=False)
        self.assertFalse(self.entry.get("archiveAdjustmentBlocked"), self.entry.get("failReason"))
        self.publish_untouched_rows("cent-rounded")

    def test_cent_rules_are_exact_half_up_and_cap_low_price_moves(self):
        for old_close, source_close, expected in [
            ("1.0050", "1.01", True),  # precisely half a cent switches up
            ("1.0050", "1.00", False),  # equally close but not the rounded value
            (".1990", ".20", False),  # a true cent rounding of 0.5025%
            (".2010", ".20", True),  # a true cent rounding of 0.4975%
            (".7227", ".72004", False),  # four-place storage alone would conceal the extra precision
            (".7227", ".724", False),  # below 0.5%, but not the cent-rounded value
        ]:
            with self.subTest(old=old_close, source=source_close):
                old = ka.normalize([self.days[0], old_close, 2, ".1", old_close, 1000])
                new = ka.normalize([self.days[0], old_close, 2, ".1", source_close, 1000])
                self.assertEqual(rev.policy.is_cent_rounding(Decimal(old[4]), Decimal(new[4]), source_close),
                                 expected)

    def test_three_decimal_closes_append_only_the_new_tail(self):
        """Yahoo shows 0.7227 as 0.723; that is the same price, not a revision."""
        mills = unpack(">f", pack(">f", .723))[0]
        packet = self.source(skip=2, close=".72")
        packet["rows"][0][4] = mills
        self.entry["archiveRejectedClose"] = {"date": self.old[2][0], "archive": ".7227", "yahoo": ".723"}
        self.collect(packet)
        self.assertFalse(self.entry.get("archiveAdjustmentBlocked"), self.entry.get("failReason"))
        receipt = self.publish_untouched_rows("mill-rounded")
        self.assertEqual(receipt["changedByField"]["close"], 2)
        [event] = [e for e in ka.ki.read_log(self.archive / ka.LOG)["events"] if e.get("reason") == rev.REASON]
        self.assertTrue(rev._valid_safe_close_summary(event["revision"]))
        # A receipt that claims cents may not hide a three-decimal witness, nor any other price.
        witness = {**event["revision"]["maxUsdWitness"], "close": dict(archivedUsd=.7227, sourceUsd=.723)}
        self.assertFalse(rev._valid_safe_close_summary(
            {**event["revision"], "closeMatch": "cent-rounded", "maxUsdWitness": witness}))
        witness["close"] = dict(archivedUsd=.7227, sourceUsd=.725)
        self.assertFalse(rev._valid_safe_close_summary({**event["revision"], "maxUsdWitness": witness}))

    def test_mill_rules_need_the_exact_grid_within_half_a_mill(self):
        for old_close, source_close, expected in [
            ("0.9312", ".931", True),
            ("2.1608", "2.161", True),
            ("0.8145", ".815", True),  # an exact half: the archived digit is itself rounded
            ("0.8145", ".814", True),
            ("0.9312", ".930", False),  # on the grid but not this price
            ("0.9312", ".9311", False),
            ("0.9312", ".93104", False),  # four-place storage alone would conceal the extra precision
            ("0.0804", ".080", True),
            ("0.0804", ".081", False),
            ("0.0604", ".060", False),  # beyond 0.5%
        ]:
            with self.subTest(old=old_close, source=source_close):
                old = ka.normalize([self.days[0], old_close, 3, ".01", old_close, 1000])
                new = ka.normalize([self.days[0], old_close, 3, ".01", source_close, 1000])
                self.assertEqual(rev.policy.is_mill_rounding(Decimal(old[4]), Decimal(new[4]), source_close),
                                 expected)

    def test_real_old_close_conflict_is_not_hidden_by_exact_recent_closes(self):
        packet = self.source(skip=1, close=".72")
        packet["rows"][0][4] = ".7290"
        self.collect(packet)
        self.assert_held("close-mismatch")
        self.assertEqual(self.entry["archiveRejectedClose"]["date"], self.old[1][0])

    def test_historical_witness_before_packet_still_blocks(self):
        packet = self.source(skip=2, close=".72")
        self.entry["archiveRejectedClose"] = {"date": self.old[0][0], "archive": ".7227", "yahoo": "1.12"}
        self.collect(packet)
        self.assert_held("close-mismatch")

    def test_split_blocks_new_proof_and_old_settled_split_needs_exact_basis(self):
        with self.assertRaisesRegex(ValueError, "split-in-range"):
            self.checked(self.source(splits=[self.days[-1]], close=".72"))
        split = self.old[-2][0]
        packet = self.source(splits=[split])
        packet["rows"][-6][4] = ".72"  # away from the two split anchors
        self.checked(packet)
        packet["rows"][-5][4] = ".72"  # immediately before the split, not settled exactly
        with self.assertRaisesRegex(ValueError, "split-in-range"):
            self.checked(packet)

    def test_existing_full_ohl_proof_does_not_require_the_new_stricter_close_match(self):
        # $0.01 on a $100 stock is within the existing full-history tick
        # guard, but it is neither exact nor rounding of the original close.
        self.symbol = "FULL"
        self.old = [ka.normalize([d, 100, 101, 99, 100, 1000]) for d in self.days[:-2]]
        self.tail = [ka.normalize([d, 100, 101, 99, 100, 1000]) for d in self.days[-2:]]
        self.seed(self.symbol, self.old)
        self.cache_rows(self.symbol, self.old)
        self.entry = self.job.entry(self.symbol)
        self.entry.update(archiveAdjustmentBlocked=True, archiveAdjustmentBlockReason="us-source-revision",
                          failReason="US source revision held: ohl-outside-tolerance")
        packet = self.source(close="100.01")
        packet["rows"][-3][2] = "104.0000"
        self.collect(packet)
        proof = ka.json_read(rev.proof_path(self.cache, self.symbol), None)
        self.assertIsNotNone(proof, self.entry.get("failReason"))
        self.assertEqual(proof["version"], rev.MINOR_PROOF)
        self.assertEqual(self.job.fetch_chart.call_count, 2)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.old)

    def test_rejected_safe_tail_split_never_enters_the_rewrite_lane(self):
        self.entry["archiveRejectedClose"] = {"date": self.old[-1][0], "archive": ".7227", "yahoo": ".72"}
        self.collect(self.source(splits=[self.days[-1]], close=".72"))
        self.assert_held("split-in-range")
        self.assertEqual(self.job.fetch_chart.call_count, 1)

    def test_short_overlap_and_each_gap_stay_blocked(self):
        packet = self.source(skip=len(self.old) - 4, close=".72")
        with self.assertRaisesRegex(ValueError, "insufficient-overlap"):
            self.checked(packet)
        packet = self.source(close=".72")
        with self.assertRaisesRegex(ValueError, "archive-session-gap"):
            self.checked(packet, archive=self.old[:1] + self.old[2:])
        packet["rows"].pop(1)
        with self.assertRaisesRegex(ValueError, "source-missing-retained-session"):
            self.checked(packet)
        packet = self.source(close=".72")
        packet["rows"].pop(-2)
        self.collect(packet)
        self.assert_held("tail-session-gap")

    def test_unexplained_transition_stays_blocked_even_with_roundable_closes(self):
        packet = self.source(close=".72")
        packet["rows"][-2][1:5] = [".43", ".45", ".4", ".44"]
        self.collect(packet)
        self.assert_held("unexplained-price-gap")

    def test_other_packet_or_invalid_tail_cannot_prove_the_write(self):
        packet = self.source(close=".72")
        accepted = [ka.normalize(r) for r in packet["rows"]]
        accepted[-1] = ka.normalize([self.days[-1], ".72", ".75", ".66", ".72", 1010])
        with self.assertRaisesRegex(ValueError, "accepted-frame-disagrees-with-yahoo-packet"):
            self.checked(packet, accepted=accepted)
        packet["rows"][-1][5] = None
        with self.assertRaisesRegex(ValueError, "invalid-source-row"):
            self.checked(packet)
