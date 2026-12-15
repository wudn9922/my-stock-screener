"""Offline build → block log/cache → exported artifact. Never request market data."""
from copy import deepcopy
import json
from unittest.mock import Mock, patch

from scripts import archive_block_snapshot as audit
from scripts import kline_archive_hold_diagnostics as diag
from tests.test_kline_archive import _ArchiveCase, bu, ka, frame, row, NOW


class HoldDiagnosticsTests(_ArchiveCase):
    def test_execute_tw_us_holds_preserve_archive_log_and_whitelisted_artifact_match(self):
        # The US cases use incomplete history so the minor-revision route is not bypassed.
        for symbol in ("AAPL", "4558.TWO"):
            with self.subTest(symbol=symbol):
                prior = [row("2026-10-20"), row("2026-10-21"), row("2026-10-22")]
                self.seed(symbol, prior)
                self.cache_rows(symbol, prior)
                messages = []
                job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                                            "--markets", "TW,US"]), net=Mock(spec=bu.Network), now=NOW,
                             sleep=lambda _: None, log=messages.append)
                # Taiwan volume-only revisions are accepted, so a sub-tolerance high revision holds.
                fresh = prior[1:] if symbol == "AAPL" else [
                    ka.normalize(["2026-10-20", 100, 101.5, 99, 100, 1000]), prior[1],
                    ka.normalize(["2026-10-22", 100, 101.2, 99, 100, 1000])]
                with patch.object(job, "fetch_chart", return_value=frame(fresh)):
                    job.execute([(symbol, "full", "adjusted")])
                artifact = self.root / "artifact" / (symbol + ".json")
                self.assertEqual(audit.main([str(self.cache / "state.json"), str(artifact)]), 0)
                case = next(x for x in json.loads(artifact.read_text()) if x["symbol"] == symbol)
                detail = case["holdDiagnostic"]
                logged = [s.split(": ", 1)[1] for s in messages if s.startswith(f"Archive hold detail {symbol}: ")]
                self.assertEqual([json.loads(s) for s in logged], [detail])
                self.assertEqual(ka.symbol_rows(self.archive, symbol), prior)
                self.assertEqual(case["fails"], 1)
                self.assertEqual(detail["comparison"], "archive/source")
                if symbol == "AAPL":
                    self.assertEqual(case["blockReason"], "incomplete-history")
                    self.assertEqual(detail["firstFields"], {})
                    self.assertEqual(detail["missingDates"], ["2026-10-20"])
                    self.assertEqual(detail["differentDays"], 1)
                else:
                    self.assertEqual(case["blockReason"], "inconsistent-history")
                    self.assertEqual(detail["firstFields"], {"H": {"old": 101.0, "new": 101.5,
                                                               "relativePct": 0.49504950495049505}})
                    self.assertEqual((detail["priceDays"], detail["firstPriceDate"]), (2, "2026-10-20"))
                    self.assertEqual(set(detail["firstPriceFields"]), {"H"})
                    self.assertEqual((detail["differentDays"], detail["firstDate"], detail["lastDate"]),
                                     (2, "2026-10-20", "2026-10-22"))
                # Latest successful full verification clears both the block and its diagnostic.
                with patch.object(job, "fetch_chart", return_value=frame(prior)):
                    job.execute([(symbol, "full", "adjusted")])
                self.assertNotIn(diag.KEY, job.entry(symbol))
                self.assertNotIn(symbol, {r["symbol"] for r in audit.snapshot(job.state)})

    def test_tw_volume_only_revision_keeps_archive_and_clears_hold(self):
        # Yahoo later revises Taiwan session volume (e.g. without odd lots) with identical OHLC.
        for symbol in ("4806.TWO", "6994.TW"):
            with self.subTest(symbol=symbol):
                prior = [row("2026-10-20"), row("2026-10-21"), row("2026-10-22")]
                self.seed(symbol, prior)
                self.cache_rows(symbol, prior)
                messages = []
                job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                                            "--markets", "TW,US"]), net=Mock(spec=bu.Network), now=NOW,
                             sleep=lambda _: None, log=messages.append)
                job.entry(symbol).update(archiveAdjustmentBlocked=True, archiveAdjustmentBlockReason="inconsistent-history")
                fresh = [row("2026-10-20", volume=563), prior[1], row("2026-10-22", volume="")]
                with patch.object(job, "fetch_chart", return_value=frame(fresh)):
                    job.execute([(symbol, "full", "adjusted")])
                self.assertEqual(ka.symbol_rows(self.archive, symbol), prior)
                entry = job.entry(symbol)
                self.assertNotIn("archiveAdjustmentBlocked", entry)
                self.assertNotIn(diag.KEY, entry)
                self.assertFalse(any(" 永久封存調整延後" in w for w in job.warnings if w.startswith(symbol)))
                self.assertIn(f"Archive volume-only revision kept {symbol}: 2 retained sessions "
                              "(2026-10-20..2026-10-22)", messages)
                self.assertFalse(list((self.cache / "archive-adjustments").glob(symbol + ".*")))

    def test_us_volume_only_difference_without_minor_route_still_holds(self):
        symbol = "^GSPC"
        prior = [row("2026-10-20"), row("2026-10-21"), row("2026-10-22")]
        self.seed(symbol, prior)
        job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive)]),
                     net=Mock(spec=bu.Network), now=NOW, sleep=lambda _: None, log=lambda _: None)
        fresh = [row("2026-10-20", volume=1015), prior[1], prior[2]]
        with self.assertRaises(bu.AdjustmentHold) as error:
            job.adjustment_source(symbol, frame(fresh))
        self.assertEqual(error.exception.reason, "inconsistent-history")

    def test_volume_first_difference_still_locates_later_price_difference(self):
        old = {r[0]: r for r in (row("2026-10-27"), row("2026-10-28"), row("2026-10-29"), row("2026-10-30"))}
        new = dict(old)
        new["2026-10-27"] = row("2026-10-27", volume=563)
        new["2026-10-29"] = ka.normalize(["2026-10-29", 100, 101, 99, 100.05, 980])
        d = diag.compare(old, new, "archive/source", "inconsistent-history")
        self.assertEqual((d["differentDays"], d["firstDate"], list(d["firstFields"])), (2, "2026-10-27", ["V"]))
        self.assertEqual((d["priceDays"], d["firstPriceDate"]), (1, "2026-10-29"))
        self.assertEqual(d["firstPriceFields"], {"C": {"old": 100.0, "new": 100.05, "relativePct": 0.05}})
        volume_only = diag.compare(old, {**old, "2026-10-27": new["2026-10-27"]}, "archive/source", "inconsistent-history")
        self.assertEqual((volume_only["priceDays"], volume_only["firstPriceDate"], volume_only["firstPriceFields"]),
                         (0, None, {}))

    def test_project_accepts_older_cached_detail_and_rejects_malformed_price_fields(self):
        old = {r[0]: r for r in (row("2026-10-27"), row("2026-10-28"))}
        d = diag.compare(old, {**old, "2026-10-28": row("2026-10-28", 101)}, "archive/source", "inconsistent-history")
        legacy = {k: v for k, v in d.items() if not k.startswith(("priceDays", "firstPrice"))}
        self.assertEqual(diag.project(legacy, "inconsistent-history"), legacy)
        self.assertEqual(diag.project(d, "inconsistent-history"), d)
        for bad in ({"priceDays": 3}, {"priceDays": -1}, {"priceDays": True}, {"firstPriceDate": "2026-10-26"},
                    {"firstPriceFields": {"V": {"old": 1, "new": 2}}}, {"firstPriceFields": {}},
                    {"priceDays": 0}, {"firstPriceFields": {"C": {"old": 101.0, "new": 101.0}}}):
            with self.subTest(bad=bad):
                self.assertIsNone(diag.project({**d, **bad}, "inconsistent-history"))

    def test_endpoint_mismatch_labels_sources_without_changing_reason(self):
        symbol = "AAPL"
        prior = [row("2026-10-20"), row("2026-10-21"), row("2026-10-22")]
        self.seed(symbol, prior)
        job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive)]),
                     net=Mock(spec=bu.Network), now=NOW, sleep=lambda _: None, log=lambda _: None)
        complete = [prior[0], row("2026-10-21", 70), prior[2]]
        with patch.object(job, "fetch_chart", return_value=frame(complete)):
            with self.assertRaises(bu.AdjustmentHold) as error:
                job.adjustment_source(symbol, frame(prior[1:]))
        self.assertEqual(error.exception.reason, "inconsistent-history")
        d = error.exception.diagnostic
        self.assertEqual(d["comparison"], "source/period")
        self.assertEqual(d["firstDate"], "2026-10-21")
        self.assertEqual(set(d["firstFields"]), set("OHLC"))
        self.assertEqual(d["firstFields"]["C"], {"old": 100.0, "new": 70.0, "relativePct": -30.0})

    def test_endpoint_diagnostic_source_failure_preserves_hold(self):
        symbol = "AAPL"
        prior = [row("2026-10-20"), row("2026-10-21"), row("2026-10-22")]
        self.seed(symbol, prior)
        job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive)]),
                     net=Mock(spec=bu.Network), now=NOW, sleep=lambda _: None, log=lambda _: None)
        initial = frame(prior[1:])
        complete = frame([prior[0], row("2026-10-21", 70), prior[2]])
        with patch.object(job, "fetch_chart", return_value=complete), patch.object(
            ka, "frame_rows", side_effect=[ka.frame_rows(initial), RuntimeError("diagnostic source unavailable")]
        ) as read_rows:
            with self.assertRaises(bu.AdjustmentHold) as error:
                job.adjustment_source(symbol, initial)
        self.assertIs(read_rows.call_args.args[0], complete)
        self.assertEqual(error.exception.reason, "inconsistent-history")
        self.assertEqual(str(error.exception), "Daily history endpoints disagree or are stale")
        self.assertIsNone(error.exception.diagnostic)

    def test_bounded_missing_dates_zero_and_unknown_denominators(self):
        rows = [row(f"2026-09-{i:02}", volume=0) for i in range(1, 15)]
        old = {r[0]: r for r in rows}
        d = diag.compare(old, {}, "archive/source", "incomplete-history")
        self.assertEqual((d["differentDays"], d["missingDays"], d["lastDate"]), (14, 14, "2026-09-14"))
        self.assertEqual(d["missingDates"], sorted(old)[:10])
        self.assertEqual(d["firstFields"], {})
        day = rows[0][0]
        for old_vol in ("0", ""):
            with self.subTest(old_vol=old_vol):
                a, b = (*rows[0][:-1], old_vol), (*rows[0][:-1], "10")
                d = diag.compare({day: a}, {day: b}, "archive/source", "inconsistent-history")
                self.assertEqual(d["firstFields"]["V"],
                                 {"old": 0 if old_vol else None, "new": 10, "relativePct": None})

    def test_tainted_cache_exports_only_safe_fields_or_omits_malformed_detail(self):
        day = "2026-10-21"
        d = diag.compare({day: row(day)}, {day: row(day, volume=99)}, "archive/source", "inconsistent-history")
        base = {"archiveAdjustmentBlocked": True, "archiveAdjustmentBlockReason": "inconsistent-history"}
        def export(value):
            return audit.snapshot({"version": 1, "symbols": {"TEST": {**base, diag.KEY: value}}})[0]
        extra = deepcopy(d)
        extra["credential"] = extra["firstFields"]["V"]["credential"] = "NEVER-EXPOSE"
        extra["firstFields"]["V"]["relativePct"] = "NEVER-EXPOSE"
        self.assertEqual(export(extra)["holdDiagnostic"], d)
        for bad in (dict(d, firstDate="NEVER-EXPOSE"), dict(d, missingDates=["NEVER-EXPOSE"]*11),
                    dict(d, firstFields={"V": {"old": float("inf"), "new": 100}}),
                    dict(d, firstFields={"V": {"old": 100, "new": 10**90}}), dict(d, differentDays=True)):
            self.assertNotIn("holdDiagnostic", export(bad))

    def test_due_listing_stats_reconcile_and_sample_is_sorted_bounded(self):
        job = bu.Run(bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                                    "--markets","US"]), net=Mock(spec=bu.Network), now=NOW, log=lambda _: None)
        off = [f"OUT{n}" for n in range(12)]
        for s in ["BFLR", *reversed(off)]:
            job.entry(s).update(archiveAdjustmentBlocked=True, retryAfter=job.today)
        job.listing = {"US": {"BFLR": {}}}
        self.assertEqual(job.plan(), [("BFLR","full","adjusted")])
        m = job.adjustment_telemetry
        s = m.summary()
        self.assertEqual((s["dueByToday"],s["dueNotQueued"],s["dueNotInListing"],s["dueListedNotQueued"]),
                         (13,12,12,0))
        self.assertEqual(s["dueNotInListingSamples"], sorted(off)[:10])
        # Exercise residual/alert counter independently of planner admission.
        m.queued.clear()
        self.assertEqual(m.summary()["dueListedNotQueued"], 1)
