from datetime import datetime, timezone
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.us_archive_staleness import inspect, recent_scan_members


class StaleArchive(TestCase):
    def test_after_actual_close_excludes_holiday_three_not_overdue_and_reasons_have_evidence(self):
        with TemporaryDirectory() as tmp:
            ix = Path(tmp) / "index/us"
            ix.mkdir(parents=True)
            roster = ["AES", "CEG", "TECH", "EXC", "NONE"]
            for s, day in (("AES", "20"), ("CEG", "20"), ("TECH", "23"), ("EXC", "20")):
                (ix / (s+".json")).write_text(json.dumps(dict(symbol=s, market="us", lastDate="2026-11-"+day)))
            data = {"events":[dict(symbol="AES", date="2026-11-23", status="rejected",
                                   reason="nonpositive-or-nonfinite-price; alpaca:no-bar"),
                              dict(symbol="CEG", date="2026-11-19", status="rejected",
                                   reason="nonpositive-or-nonfinite-price")]}
            def run(hour):
                return inspect(tmp, roster, {"EXC": {"archiveAdjustmentBlocked":True}}, data,
                               datetime(2026,11,27,hour,tzinfo=timezone.utc))
            self.assertEqual(run(17), ([], ["NONE"]))  # Black Friday US session still open.
            stale, unknown = run(18)
            self.assertEqual(unknown, ["NONE"])
            self.assertEqual(stale, [
                ("AES", "2026-11-20", 4, False, "invalid-price-and-no-alpaca-bar"),
                ("CEG", "2026-11-20", 4, False, "unknown"),
                ("EXC", "2026-11-20", 4, False, "archive-adjustment-blocked")])

    def test_recent_daily_scan_keeps_off_listed_stock_visible(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'signal-ledger'
            folder.mkdir()
            def shard(day, rows):
                (folder / f'US-{day}-daily-scan-v1.json').write_text(json.dumps({
                    'version': 1, 'market': 'US', 'signalType':'daily-scan-v1',
                    'triggerDate':day, 'rows':rows}))
            shard('2026-12-01', [['CEG', 245]])
            shard('2026-10-01', [['OLD', 10]])
            shard('2026-12-07', [['FUTURE', 15]])
            now = datetime(2026,12,4,23,tzinfo=timezone.utc)
            symbols, found, total = recent_scan_members(root, now)
            self.assertEqual((symbols,found,total), ({'CEG'},1,21))
            (root/'index/us').mkdir(parents=True)
            for s, day in [('CEG','2026-11-20'),('STZ','2026-12-04')]:
                (root/'index/us'/f'{s}.json').write_text(json.dumps(dict(symbol=s, market='us', lastDate=day)))
            self.assertEqual(inspect(root, {'STZ'}, {}, {}, now, symbols),
                             ([('CEG','2026-11-20',9,False,'outside-current-list')], []))
