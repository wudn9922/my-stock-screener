from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import kline_journal as journal


class JournalShards(unittest.TestCase):
    def test_migrates_every_existing_audit_and_active_hold_and_splits_large_month(self):
        rows = [{'id':str(n), 'loggedAt':f'2026-{(n%2)+1:02d}-01T01:23:45Z', 'symbol':'MOCK',
                 'date':'2020-01-15', 'status':'corrected', 'reason':'x' * 90} for n in range(100)]
        logical = {'version':1, 'quarantined':[{'symbol':'Y', 'date':'2026-12-12'}], 'events':rows}
        with tempfile.TemporaryDirectory() as tmp, patch.object(journal, 'SHARD_TARGET', 900):
            root = Path(tmp)
            index = root / journal.HEAD
            index.write_text(journal.dump_journal(logical))
            self.assertEqual(journal.read_path(index), logical)
            journal.write_path(index, logical, force=True)
            shards = sorted((root / journal.PARTS).iterdir())
            self.assertGreater(len(shards), 2)
            self.assertLess(index.stat().st_size, 20_000_000)
            new = journal.read_path(index)
            self.assertEqual(new['quarantined'], logical['quarantined'])
            self.assertEqual(sorted(new['events'], key=lambda x: int(x['id'])), rows)
            self.assertNotIn(b'loggedAt', (root / journal.PROJECTION).read_bytes())
            first = index.read_bytes()
            journal.write_path(index, new, force=True)
            self.assertEqual(index.read_bytes(), first)
            shards[0].write_bytes(b'invalid')
            with self.assertRaisesRegex(ValueError, 'digest'):
                journal.read_path(index)
            (root / journal.PROJECTION).write_bytes(b'[]')
            with self.assertRaisesRegex(ValueError, 'projection'):
                journal.read_path(index)
