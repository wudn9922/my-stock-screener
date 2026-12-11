"""Reproduce real dated archive swings; all refetch payloads below are explicit mocks."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

import kline_integrity as ki
from scripts import market_sessions as sessions, repair_tw_archive_segments as repair
from scripts import tw_archive_segment_limits as limits
from scripts.official_tw_quotes import OfficialClient, ordinary_tpex_limit_rows, ordinary_twse_rows, url_candidates
from test_kline_archive import _ArchiveCase, ka, row

FIXTURE = Path(__file__).parent / "fixtures/kline-daily-tw-transient-witness.json"


class FixtureSource:
    """Mimic the accepted exact-date OfficialClient response, not a Yahoo adjustment."""
    def __init__(self, rows, *, persists=False, offline=False):
        self.data = defaultdict(dict)
        self.records = {}
        self.collection_times = {}
        self.requests = []
        self.offline = offline
        for symbol, parts in rows.items():
            for day, *values in parts:
                values = [Decimal(v) for v in values]
                if not values[-1]:
                    continue
                scale = Decimal(1)
                if symbol == "7780.TW" and (day < "2026-01-02" or "2026-01-07" < day <= "2026-01-09"):
                    # Neighbors were restated in archive; mock independent old-basis official closes.
                    scale = Decimal(10)
                elif symbol == "1752.TW" and day == "2025-01-10" and not persists:
                    scale = Decimal(".01")
                elif symbol == "00673R.TW" and day in {"2025-10-13", "2025-10-14"}:
                    scale = Decimal(".25")
                self.data[day][symbol] = (day, *(v * scale for v in values[:4]), values[-1] / scale)

    def get(self, market, day):
        self.requests.append((market, day))
        if self.offline:
            raise OSError("Mock transport unavailable")
        self.records[f"{market}-{day}"] = {"url": f"https://www.twse.com.tw/exchangeReport/MI_INDEX?date={day.replace('-', '')}"}
        self.collection_times[f"{market}-{day}"] = day + "T06:30:00+00:00"
        return self.data[day], {}, False


class TransientSegmentsTests(_ArchiveCase):
    def setUp(self):
        super().setUp()
        self.fixture = json.loads(FIXTURE.read_text())["bars"]
        for symbol, rows in self.fixture.items():
            self.seed(symbol, rows=rows)
        self.as_of = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.start, self.end = date(2025, 1, 2), date(2026, 1, 14)

    def run_case(self, source, **kwargs):
        return repair.run(self.archive, self.start, self.end, source, now=self.as_of,
                          log=lambda _: None, **kwargs)

    def legacy_item(self, source, symbol, first, last, scale):
        rows = []
        for old in ka.symbol_rows(self.archive, symbol):
            day = old[0]
            if first <= day <= last:
                values, _, _ = source.get("twse", day)
                raw = values[symbol]
                new = ka.normalize([day, *(v * scale for v in raw[1:5]), raw[5] / scale])
                rows.append(dict(
                    date=day, old=list(old), new=list(new), segmentVersion=1, runStart=first, runEnd=last,
                    sourceUrl=source.records[f"twse-{day}"]["url"], fetchedAt=self.as_of.isoformat(),
                ))
        return dict(symbol=symbol, rows=rows, status="corrected")

    def test_known_patterns_stay_pending_without_bounds_but_v1_receipts_still_verify(self):
        base = self.checkpoint()
        source = FixtureSource(self.fixture)
        summary, plans = self.run_case(source, write=True)
        self.assertEqual(summary["repairedSegments"], 0)
        self.assertEqual(summary["quarantinedSegments"], 0)
        self.assertTrue(any(item["reason"] == "unproven-ordinary-price-limits" for item in plans))
        self.assertTrue(any(item["reason"] == "nontrading-row-in-excursion" for item in plans))
        self.assertGreater(len(source.requests), 0)  # Ordinary stocks still require dated evidence.
        self.assertEqual(len(source.requests), len(set(source.requests)))
        existing = [
            self.legacy_item(source, "1752.TW", "2025-01-10", "2025-01-10", Decimal(1)),
            self.legacy_item(source, "7780.TW", "2026-01-02", "2026-01-07", Decimal(".1")),
            self.legacy_item(source, "00673R.TW", "2025-10-13", "2025-10-14", Decimal(1)),
        ]
        repair.apply(self.archive, existing, self.as_of)
        reports = {sym: {x[0]: x[4] for x in ka.symbol_rows(self.archive, sym)} for sym in self.fixture}
        self.assertEqual(reports["1752.TW"]["2025-01-10"], "42.1500")
        self.assertEqual(reports["7780.TW"]["2026-01-06"], "18.1500")
        self.assertEqual(reports["00673R.TW"]["2025-10-22"], "28.4400")  # true resumption, untouched
        self.assertEqual(reports["00673R.TW"]["2025-10-13"], "6.9800")
        self.assertEqual(reports["00673R.TW"]["2025-10-20"], "28.0800")  # zero-volume remains for separate repair
        self.assertEqual(self.run_case(source, write=True)[0]["repairedSegments"], 0)
        ka.verify(self.archive, base)

    def listed_proof(self, persists=False):
        source = FixtureSource(self.fixture, persists=persists)
        source.ordinary_rules = {}
        previous = {}
        for day, symbols in sorted(source.data.items()):
            for symbol, native in symbols.items():
                close = native[4]
                source.ordinary_rules.setdefault(day, {})[symbol] = (str(close - previous.get(symbol, close)), None)
                previous[symbol] = close
        def dated(market, day):
            source.requests.append((market, day))
            source.records[f"{market}-{day}"] = {"url": url_candidates(market, day)[0], "sha256": "b" * 64}
            source.collection_times[f"{market}-{day}"] = day + "T06:30:00+00:00"
            return source.data[day], {}, False
        source.get = dated
        return source

    def test_established_listed_1752_recovers_and_reuses_factor_reports(self):
        self.start, self.end = date(2025, 1, 2), date(2025, 1, 14)
        base = self.checkpoint()
        source = self.listed_proof()
        summary, plans = self.run_case(source, write=True)
        self.assertEqual(summary["repairedSegments"], 1)
        self.assertEqual(next(r for r in ka.symbol_rows(self.archive, "1752.TW") if r[0] == "2025-01-10")[4], "42.1500")
        self.assertEqual(len(source.requests), len(set(source.requests)))
        self.assertEqual(plans[0]["rows"][0]["ordinaryProof"]["sessions"], ["2025-01-09", "2025-01-10", "2025-01-13"])
        with patch.object(sessions, "verified_closures", side_effect=ValueError("unavailable")):
            ka.verify(self.archive, base)

    def test_ineligible_etfs_cannot_consume_common_stock_request_budget(self):
        # Use the real 1752 excursion with synthetic ticker aliases; the exchange
        # publishes the whole market in one response per date.
        source = self.listed_proof()
        rows = ka.symbol_rows(self.archive, "1752.TW")
        calendar = sessions.exchange_sessions("tw", "2025-01-01", "2025-01-15")
        for day in source.data:
            if "1752.TW" in source.data[day]:
                for symbol in ("2330.TW", "9921.TW", "9904.TW"):
                    source.data[day][symbol] = source.data[day]["1752.TW"]
                    source.ordinary_rules[day][symbol] = source.ordinary_rules[day]["1752.TW"]
        official = repair.Official(source, 5)
        def plan(symbol):
            return repair.plan_symbol(symbol, rows, calendar, official, {},
                                      date(2025, 1, 2), date(2025, 1, 14))[0]
        for symbol in ("0050.TW", "0052.TW", "00673R.TW", "9105.TW", "9201.TW", "9999.TW"):
            self.assertEqual(plan(symbol)["status"], "pending")
        self.assertEqual((source.requests, official.left), ([], 5))
        for symbol in ("2330.TW", "1752.TW", "9921.TW", "9904.TW"):
            with self.subTest(symbol=symbol):
                result = plan(symbol)
                self.assertEqual(result["status"], "corrected")
                entries = [dict(r, fetchedAt=self.as_of.isoformat()) for r in result["rows"]]
                self.assertEqual(ka._validate_scale_changes(symbol, rows, entries)["2025-01-10"][4], "42.1500")

    def test_established_dates_require_the_last_five_positive_baseline_rows(self):
        self.start, self.end = date(2025, 1, 2), date(2025, 1, 14)
        _, plans = self.run_case(self.listed_proof())
        entries = [dict(r, fetchedAt=self.as_of.isoformat()) for r in plans[0]["rows"]]
        rows = ka.symbol_rows(self.archive, "1752.TW")
        dates = entries[0]["ordinaryProof"]["establishedOn"]
        for bad in ("absent", "zero-volume", "different-last-five"):
            with self.subTest(bad=bad):
                edits, baseline = deepcopy(entries), list(rows)
                if bad == "absent":
                    edits[0]["ordinaryProof"]["establishedOn"][0] = "2000-01-01"
                elif bad == "zero-volume":
                    baseline = [(*r[:5], "0") if r[0] == dates[0] else r for r in baseline]
                else:
                    older = row("1999-12-31", 10)
                    baseline.insert(0, older)
                    edits[0]["ordinaryProof"]["establishedOn"][0] = older[0]
                with self.assertRaisesRegex(ValueError, "positive-volume baseline"):
                    ka._validate_scale_changes("1752.TW", baseline, edits)

    def test_quarantine_requires_right_anchor_after_afterhours_close(self):
        self.start, self.end = date(2025, 1, 2), date(2025, 1, 14)
        _, plans = self.run_case(self.listed_proof(persists=True))
        self.assertEqual(plans[0]["rightAnchor"], "2025-01-13")
        self.assertEqual(plans[0]["sourceFetchedAt"], "2025-01-13T06:30:00+00:00")
        with self.assertRaisesRegex(ValueError, "precedes market close"):
            repair.apply(self.archive, plans, datetime.fromisoformat("2025-01-13T14:29:59+08:00"))
        self.assertFalse(ki.quarantined_dates("1752.TW", self.archive / ka.LOG))
        repair.apply(self.archive, plans, datetime.fromisoformat("2025-01-13T14:30:00+08:00"))
        self.assertEqual(ki.quarantined_dates("1752.TW", self.archive / ka.LOG), {"2025-01-10"})

    def test_cache_before_cutoff_cannot_authorize_repair_or_quarantine_after_cutoff(self):
        self.start, self.end = date(2025, 1, 2), date(2025, 1, 14)
        before = ka.symbol_rows(self.archive, "1752.TW")
        for persists in (False, True):
            for stamp in (None, "2025-01-13T14:29:59+08:00"):
                with self.subTest(persists=persists, stamp=stamp):
                    source = self.listed_proof(persists=persists)
                    dated = source.get

                    def cached(market, day, dated=dated, source=source, stamp=stamp):
                        result = dated(market, day)
                        if day == "2025-01-13":
                            source.collection_times[f"{market}-{day}"] = stamp
                        return result

                    source.get = cached
                    _, plans = self.run_case(source, write=True)
                    item = next(item for item in plans if item["symbol"] == "1752.TW")
                    self.assertEqual(item["status"], "pending")
                    self.assertEqual(item["reason"], "unverified-official-collection-time")
                    self.assertEqual(ka.symbol_rows(self.archive, "1752.TW"), before)
                    self.assertFalse(ki.quarantined_dates("1752.TW", self.archive / ka.LOG))

    def test_confirmed_1752_wrong_scale_is_quarantined_then_released(self):
        self.start, self.end = date(2025, 1, 2), date(2025, 1, 14)
        summary, _ = self.run_case(self.listed_proof(persists=True), write=True)
        self.assertEqual(summary["quarantinedSegments"], 1)
        self.assertEqual(ki.quarantined_dates("1752.TW", self.archive / ka.LOG), {"2025-01-10"})
        self.assertEqual(self.run_case(self.listed_proof(), write=True)[0]["repairedSegments"], 1)
        self.assertFalse(ki.quarantined_dates("1752.TW", self.archive / ka.LOG))

    def test_missing_calendar_blocks_issuance_not_replay(self):
        with patch.object(Path, "read_text", side_effect=OSError("missing")), self.assertRaisesRegex(ValueError, "calendar unavailable"):
            self.run_case(self.listed_proof(), write=True)

    def test_unknown_official_path_never_quarantines_and_v1_hold_release_replays(self):
        symbol = "1752.TW"
        baseline = ka.symbol_rows(self.archive, symbol)
        self.start, self.end = date(2025, 1, 2), date(2025, 2, 11)
        for source in [FixtureSource(self.fixture, offline=True), FixtureSource(self.fixture, persists=True)]:
            summary, _ = self.run_case(source, write=True)
            self.assertEqual(summary["quarantinedSegments"], 0)
            self.assertEqual(ka.symbol_rows(self.archive, symbol), baseline)
        legacy = self.legacy_item(FixtureSource(self.fixture), symbol, "2025-01-10", "2025-01-10", Decimal(1))
        journal = self.archive / ka.LOG
        event = dict(symbol=symbol, date="2025-01-10", status="quarantined", reason=ki.TRANSIENT_SCALE_HOLD,
                     sourceUrl=legacy["rows"][0]["sourceUrl"], fetchedAt=self.as_of.isoformat(), id="e" * 64,
                     loggedAt=self.as_of.isoformat(), old={}, new={})
        ka.add_events(self.archive, [event])
        shared = self.root / "shared-corrections.json"
        ka.merge_main_log(self.archive, shared)
        self.assertEqual(ki.quarantined_dates(symbol, shared), {"2025-01-10"})
        repair.apply(self.archive, [legacy], datetime(2026, 12, 5, tzinfo=timezone.utc))
        ka.merge_main_log(self.archive, shared)
        self.assertEqual(ki.quarantined_dates(symbol, journal), set())
        self.assertEqual(ki.quarantined_dates(symbol, shared), set())

    def test_sparse_recorded_rows_do_not_turn_a_long_excursion_into_ten_sessions(self):
        rows = [row("2025-01-02", 17), row("2025-01-03", 66), row("2025-03-10", 18)]
        self.assertEqual(list(ki.transient_scale_bounds([v[4] for v in rows])), [(1, 1)])
        cal = sessions.exchange_sessions("tw", "2025-01-01", "2025-03-15")
        source = FixtureSource({})
        plan = repair.plan_symbol("1752.TW", rows, cal, repair.Official(source, 40), {},
                                  date(2025, 1, 1), date(2025, 3, 15))
        self.assertEqual(plan, [])
        self.assertEqual(source.requests, [])

    def test_unresolved_touching_hypothesis_blocks_both_neighbors(self):
        cal = sorted(d for d in sessions.exchange_sessions("tw", "2025-01-01", "2025-02-28") if d >= "2025-01-06")
        # The fixture covers only the first eleven dates of the longer calendar.
        rows = [row(d, c) for d, c in zip(cal, [10, 10, 10, 100, 10, 100, 10, 10, 10, 10, 10], strict=False)]

        source = TpexSource(cal[:len(rows)], [1000] * len(rows), symbol="5234.TWO")
        scales = iter([Decimal(".01"), None, Decimal(".01")])
        with patch.object(repair, "factor", side_effect=lambda *_: next(scales)):
            plans = repair.plan_symbol("5234.TWO", rows, set(cal), repair.Official(source, 40), {},
                                       date(2025, 1, 1), date(2025, 2, 28))
        self.assertEqual([(p["status"], p["reason"]) for p in plans], [
            ("pending", "ambiguous-transient-segments"), ("pending", "unproven-neighbor-basis"),
            ("pending", "ambiguous-transient-segments")])

    def test_failed_official_report_spends_budget_once(self):
        class Broken:
            records = {}
            calls = 0

            def get(self, market, day):
                Broken.calls += 1
                raise ValueError("Invalid official payload")

        official = repair.Official(Broken(), 5)
        for _ in range(2):
            with self.assertRaises(ValueError):
                official.row("1752.TW", "2025-01-10")
        self.assertEqual((Broken.calls, official.left), (1, 4))

    def test_archive_journal_keeps_aged_audits_and_reads_next_year(self):
        old = {"symbol": "2330.TW", "date": "2024-06-03", "status": "corrected", "old": None, "new": None,
               "sourceUrl": None, "fetchedAt": None, "reason": "scale-outlier-corrected",
               "id": "a" * 64, "loggedAt": "2025-01-01T00:00:00+00:00"}
        ka.add_events(self.archive, [old])
        self.start, self.end = date(2025, 1, 2), date(2025, 2, 11)
        self.assertEqual(self.run_case(FixtureSource(self.fixture, persists=True), write=True)[0]["quarantinedSegments"], 0)
        self.assertIn(old["id"], {e["id"] for e in ki.read_log(self.archive / ka.LOG)["events"]})
        loaded = []
        original = repair.archive.symbol_rows
        with patch.object(repair.archive, "symbol_rows", side_effect=lambda root, symbol, years=None: loaded.append(years) or original(root, symbol, years)):
            repair.run(self.archive, date(2025, 12, 1), date(2025, 12, 31), FixtureSource({}), log=lambda _: None)
        self.assertIn("2026", loaded[0])

    def test_release_lifts_only_its_own_hold_in_both_writers(self):
        path = self.root / "journal.json"
        ki.log_event("1752.TW", "2025-01-10", "quarantined", reason="invalid-OHLC", log_path=path)
        ki.log_event("1752.TW", "2025-01-10", "corrected", reason=ki.TRANSIENT_SCALE_RELEASE, log_path=path)
        self.assertEqual(ki.quarantined_dates("1752.TW", path), {"2025-01-10"})
        replay = ki.merge_logs({"version": 1, "quarantined": [], "events": []}, ki.read_log(path))
        self.assertEqual([q["date"] for q in replay["quarantined"]], ["2025-01-10"])


class TpexSource:
    def __init__(self, days, closes, symbol="6488.TWO"):
        self.data = {}
        self.records = {}
        self.collection_times = {}
        self.ordinary_rules = {}
        self.requests = []
        # The fake source represents only days with supplied observations.
        for i, (day, close) in enumerate(zip(days, map(Decimal, closes), strict=False)):
            self.data[day] = {symbol: (day, close, close, close, close, Decimal(1000))}
            prior = Decimal(closes[i - 1]) if i else close
            self.ordinary_rules[day] = {symbol: (str(close - prior),
                [str(close), str(close * Decimal("1.10")), str(close * Decimal(".90"))])}

    def get(self, market, day):
        url = url_candidates(market, day)[0]
        self.requests.append((market, day))
        self.records[f"{market}-{day}"] = {"url": url, "sha256": "a" * 64}
        self.collection_times[f"{market}-{day}"] = day + "T06:30:00+00:00"
        return self.data.get(day, {}), {}, False


class OrdinarySegmentEnvelopeTests(_ArchiveCase):
    def setUp(self):
        super().setUp()
        self.days = ["2025-02-03", "2025-02-04", "2025-02-05", "2025-02-06", "2025-02-07", "2025-02-10", "2025-02-11"]
        self.prices = [100, 110, 121, 130, 117, 106, 100]
        self.symbol = "6488.TWO"
        self.calendar = (sessions.exchange_sessions("tw", "2025-01-24", "2025-02-11") -
                         sessions.verified_closures("tw").keys())
        self.rows = [row(day, price) for day, price in zip(self.days, [100, 400, 490, 500, 490, 400, 100], strict=False)
                     if day != "2025-02-05"]  # archive hole; an official observation still proves the link
        self.source = TpexSource(self.days, self.prices)
        self.now = datetime(2026, 12, 5, tzinfo=timezone.utc)

    def plans(self, source=None, calendar=None):
        return repair.plan_symbol(self.symbol, self.rows, self.calendar if calendar is None else calendar,
                                  repair.Official(source or self.source, 40), {},
                                  date(2025, 1, 24), date(2025, 2, 11))

    def test_single_step_boundary_and_inverted_right_side(self):
        self.assertIsNone(limits.interval_reason(Decimal(100), Decimal(110), Decimal(110), 1, 1))
        self.assertEqual(limits.interval_reason(Decimal(100), Decimal(111), Decimal(110), 1, 1),
                         "outside-compounded-price-envelope")
        # R / .90 = 111.111..., not R × 1.10 = 110.
        self.assertIsNone(limits.interval_reason(Decimal(100), Decimal(111), Decimal(100), 2, 1))
        self.assertIsNotNone(limits.interval_reason(Decimal(100), Decimal(112), Decimal(100), 2, 1))
        self.assertIsNotNone(limits.interval_reason(Decimal(100), Decimal(90), Decimal(100), 2, 1))
        self.assertIsNone(limits.interval_reason(Decimal(100), Decimal(130), Decimal(100), 3, 3))

    def test_calendar_counts_sessions_not_holidays_or_archive_rows(self):
        cal = sessions.exchange_sessions("tw", "2025-01-21", "2025-02-05")
        self.assertEqual(limits.session_window(cal, "2025-01-21", "2025-02-05"),
                         ["2025-01-21", "2025-01-22", "2025-02-03", "2025-02-04", "2025-02-05"])

    def test_exact_chain_crosses_weekend_and_hole_and_archive_verify_replays(self):
        self.assertNotIn("2025-01-28", self.calendar)  # Lunar New Year closure
        self.assertNotIn("2025-02-08", self.calendar)
        plans = self.plans()
        self.assertEqual([p["status"] for p in plans], ["corrected"])
        self.assertEqual(len(set(self.source.requests)), len(self.source.requests))
        receipt = plans[0]["rows"][0]["ordinaryProof"]
        self.assertEqual([r["native"][0] for r in receipt["rows"]], self.days)
        self.assertNotIn("2025-02-05", [r["date"] for r in plans[0]["rows"]])
        self.assertIn("2025-02-06", [r["date"] for r in plans[0]["rows"] if r["new"][4] == "130.0000"])
        self.seed(self.symbol, self.rows)
        base = self.checkpoint()
        repair.apply(self.archive, plans, self.now)
        ka.verify(self.archive, base)
        archived = {r[0]: r[4] for r in ka.symbol_rows(self.archive, self.symbol)}
        self.assertEqual(archived["2025-02-06"], "130.0000")
        self.assertNotIn("2025-02-05", archived)

    def test_exceptional_missing_and_unproven_sessions_remain_pending(self):
        for bad in ("ex-right", "reference", "no-limit", "new-listing", "no-trade", "no-meta", "missing-session",
                    "right-reference", "missing-calendar", "anchor-unproven"):
            with self.subTest(bad=bad):
                source, calendar = TpexSource(self.days, self.prices), self.calendar
                day = self.days[2]
                rules = source.ordinary_rules[day][self.symbol]
                if bad == "ex-right":
                    source.ordinary_rules[day][self.symbol] = ("X+11", rules[1])
                elif bad == "reference":
                    source.ordinary_rules[day][self.symbol] = ("11", ["119", "130.90", "107.10"])
                elif bad in ("no-limit", "new-listing"):
                    target = self.days[0] if bad == "new-listing" else day
                    source.ordinary_rules[target][self.symbol] = ("0", ["--"] * 3)
                elif bad == "no-trade":
                    source.data[day][self.symbol] = (day, *([Decimal("121")] * 4), Decimal(0))
                elif bad == "no-meta":
                    source.ordinary_rules[day].clear()
                elif bad == "missing-session":
                    source.data[day].clear()
                elif bad == "right-reference":
                    source.ordinary_rules[self.days[-1]][self.symbol] = ("-8", rules[1])
                elif bad == "missing-calendar":
                    calendar = calendar - {day}
                else:
                    target = self.days[-1]
                    source.data[target][self.symbol] = (target, *([Decimal("99.9")] * 4), Decimal(1000))
                self.assertEqual([item["status"] for item in self.plans(source, calendar)], ["pending"])

    def test_apply_rejects_tampered_basis_bar_date_and_old_25_percent_stays(self):
        entries = [{**item, "fetchedAt": self.now.isoformat()} for item in self.plans()[0]["rows"]]
        for key in ("factor", "session-omitted", "source", "new", "fetchedAt"):
            with self.subTest(key=key):
                edited = deepcopy(entries)
                if key == "factor":
                    edited[0]["ordinaryProof"]["factor"] = "1.001"
                elif key == "session-omitted":
                    del edited[0]["ordinaryProof"]["rows"][2]
                elif key == "source":
                    edited[0]["sourceUrl"] = url_candidates("tpex", self.days[-1])[0]
                elif key == "new":
                    edited[0]["new"] = list(row(edited[0]["date"], 110))
                else:
                    edited[0]["fetchedAt"] = "2024-01-01T00:00:00+00:00"
                with self.assertRaises(ValueError):
                    ka._validate_scale_changes(self.symbol, self.rows, edited)
        legacy = [{**item, "segmentVersion": 1} for item in entries]
        with self.assertRaisesRegex(ValueError, "25pct"):
            ka._validate_scale_changes(self.symbol, self.rows, legacy)

    def test_reused_tpex_payload_proves_bands_and_preserves_special_markers(self):
        doc = json.loads((FIXTURE.parent / "research/tpex_amount.json").read_text())
        self.assertEqual(ordinary_tpex_limit_rows(doc)["6488.TWO"], ("+36.00", ["880.00", "968.00", "792.00"]))
        doc["tables"][0]["data"][0][3] = "X-36.00"
        self.assertIsNone(ordinary_tpex_limit_rows(doc)["6488.TWO"][0])


    def test_extended_identifiers_and_etfs_with_official_ordinary_bands(self):
        for symbol in ("00673R.TWO", "00673R.TW", "00888.TWO"):
            with self.subTest(symbol=symbol):
                source = TpexSource(self.days, self.prices, symbol)
                official = repair.Official(source, 40)
                if symbol.endswith(".TW"):
                    for day in self.days:
                        official.row(symbol, day)  # reused market reports, no ETF-specific requests
                plans = repair.plan_symbol(symbol, self.rows, self.calendar, official, {},
                                           date(2025, 2, 1), date(2025, 2, 11))
                self.assertEqual([p["status"] for p in plans], ["corrected"])
                source.ordinary_rules[self.days[0]][symbol] = ("0", None)
                plans = repair.plan_symbol(symbol, self.rows, self.calendar, official, {},
                                           date(2025, 2, 1), date(2025, 2, 11))
                self.assertEqual([p["status"] for p in plans], ["pending"])

    def test_frozen_receipt_with_missing_calendar_and_after_close_only(self):
        entries = [{**item, "fetchedAt": "2025-02-11T06:30:00+00:00"} for item in self.plans()[0]["rows"]]
        with patch.object(sessions, "exchange_sessions", side_effect=AssertionError("mutable calendar read")):
            ka._validate_scale_changes(self.symbol, self.rows, entries)
            old_v2 = deepcopy(entries)
            del old_v2[0]["ordinaryProof"]["sessions"]
            ka._validate_scale_changes(self.symbol, self.rows, old_v2)
        entries[0]["fetchedAt"] = "2025-02-11T06:29:59+00:00"
        with self.assertRaisesRegex(ValueError, "collection date"):
            ka._validate_scale_changes(self.symbol, self.rows, entries)

    def test_listed_official_change_preserves_not_comparable_marker(self):
        doc = json.loads((FIXTURE.parent / "research/twse_amount.json").read_text())
        self.assertEqual(ordinary_twse_rows(doc)["2330.TW"], ("+15.00", None))
        table = doc["tables"][0]
        table["fields"].extend(["次日 參考價", "次日 漲停價", "次日 跌停價"])
        for values in table["data"]:
            values.extend(["12,000", "13,200", "10,800"])
        table["data"][0][table["fields"].index("漲跌價差")] = "1,234.50"
        self.assertEqual(ordinary_twse_rows(doc)["2330.TW"], ("+1234.50", ["12000", "13200", "10800"]))
        doc["tables"][0]["data"][0][9] = "<p>X</p>"
        self.assertEqual(ordinary_twse_rows(doc)["2330.TW"][0], None)

    def test_official_client_reuses_cached_dated_tpex_payload_for_rule_evidence(self):
        cache = self.root / "offline-tpex"
        cache.mkdir()
        sample = FIXTURE.parent / "research/tpex_amount.json"
        (cache / "tpex-2026-10-21.json").write_bytes(sample.read_bytes())
        client = OfficialClient(cache, offline=True)
        observed, _, _ = client.get("tpex", "2026-10-21")
        self.assertEqual(observed[self.symbol][0], "2026-10-21")
        self.assertEqual(client.ordinary_rules["2026-10-21"][self.symbol][0], "+36.00")
        self.assertRegex(client.records["tpex-2026-10-21"]["sha256"], "^[a-f0-9]{64}$")
        self.assertIsNotNone(client.get("tpex", "2026-10-21"))
