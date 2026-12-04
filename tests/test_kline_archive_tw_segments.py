"""Reproduce real dated archive swings; all refetch payloads below are explicit mocks."""
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

import kline_integrity as ki
from scripts import market_sessions as sessions, repair_tw_archive_segments as repair
from test_kline_archive import _ArchiveCase, ka, row

FIXTURE = Path(__file__).parent / "fixtures/kline-daily-tw-transient-witness.json"


class FixtureSource:
    """Mimic the accepted exact-date OfficialClient response, not a Yahoo adjustment."""
    def __init__(self, rows, *, persists=False, offline=False):
        self.data = defaultdict(dict)
        self.records = {}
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

    def test_actual_three_patterns_and_mock_official_refetch(self):
        base = self.checkpoint()
        source = FixtureSource(self.fixture)
        summary, plans = self.run_case(source, write=True)
        repaired = {(x["symbol"], x["runStart"], x["runEnd"]): x for x in plans if x["status"] == "corrected"}
        self.assertEqual(summary["repairedSegments"], 3)
        self.assertIn(("1752.TW", "2025-01-10", "2025-01-10"), repaired)
        self.assertEqual(repaired["7780.TW", "2026-01-02", "2026-01-07"]["factor"], "0.1")
        self.assertIn(("00673R.TW", "2025-10-13", "2025-10-14"), repaired)
        pending = [x for x in plans if x["symbol"] == "00673R.TW" and x["status"] == "pending"]
        self.assertTrue(any(item["reason"] == "nontrading-row-in-excursion" for item in pending))
        self.assertEqual(len(source.requests), len(set(source.requests)))
        reports = {sym: {x[0]: x[4] for x in ka.symbol_rows(self.archive, sym)} for sym in self.fixture}
        self.assertEqual(reports["1752.TW"]["2025-01-10"], "42.1500")
        self.assertEqual(reports["7780.TW"]["2026-01-06"], "18.1500")
        self.assertEqual(reports["00673R.TW"]["2025-10-22"], "28.4400")  # true resumption, untouched
        self.assertEqual(reports["00673R.TW"]["2025-10-13"], "6.9800")
        self.assertEqual(reports["00673R.TW"]["2025-10-20"], "28.0800")  # zero-volume remains for separate repair
        self.assertEqual(self.run_case(source, write=True)[0]["repairedSegments"], 0)
        ka.verify(self.archive, base)

    def test_preserves_raw_on_persistent_bad_refetch_then_restores_quarantine(self):
        baseline = ka.symbol_rows(self.archive, "1752.TW")
        self.start, self.end = date(2025, 1, 2), date(2025, 2, 11)
        unavailable = self.run_case(FixtureSource(self.fixture, offline=True), write=True)[0]
        journal = self.archive / ka.LOG
        self.assertEqual(unavailable["quarantinedSegments"], 0)
        self.assertEqual(ki.quarantined_dates("1752.TW", journal), set())
        self.assertEqual(self.run_case(FixtureSource(self.fixture, persists=True), write=True)[0]["quarantinedSegments"], 1)
        self.assertEqual(ki.quarantined_dates("1752.TW", journal), {"2025-01-10"})
        self.assertEqual(ka.symbol_rows(self.archive, "1752.TW"), baseline)
        shared = self.root / "shared-corrections.json"
        ka.merge_main_log(self.archive, shared)
        self.assertEqual(ki.quarantined_dates("1752.TW", shared), {"2025-01-10"})
        # Log sorting cannot confuse successive approval times.
        expected = datetime(2026, 12, 5, tzinfo=timezone.utc)
        repair.run(self.archive, self.start, self.end, FixtureSource(self.fixture), write=True, now=expected,
                   log=lambda _: None)
        ka.merge_main_log(self.archive, shared)
        self.assertEqual(ki.quarantined_dates("1752.TW", journal), set())
        self.assertEqual(ki.quarantined_dates("1752.TW", shared), set())

    def test_sparse_recorded_rows_do_not_turn_a_long_excursion_into_ten_sessions(self):
        rows = [row("2025-01-02", 17), row("2025-01-03", 66), row("2025-03-10", 18)]
        self.assertEqual(list(ki.transient_scale_bounds([v[4] for v in rows])), [(1, 1)])
        cal = sessions.exchange_sessions("tw", "2025-01-01", "2025-03-15")
        source = FixtureSource({})
        plan = repair.plan_symbol("1752.TW", rows, cal, repair.Official(source, 40), {},
                                  date(2025, 1, 1), date(2025, 3, 15))
        self.assertEqual(plan, [])
        self.assertEqual(source.requests, [])
