import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class PagesFetchRetry(unittest.TestCase):
    def test_atomic_pair_one_attempt_and_bounded_retries(self):
        script = Path(__file__).resolve().parents[1] / "scripts/pages_fetch.sh"
        for failures, waits, expected in ((0, [], 0), (2, [15, 45], 0), (9, [15, 45, 90], 1)):
            with self.subTest(failures=failures), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                fake = root / 'git'
                fake.write_text('#!/bin/sh\necho "$*" >> "$D/calls"\n[ "$1" != fetch ] || '
                                '[ "$(grep -c "^fetch " "$D/calls")" -gt "$F" ]\n')
                nap = root / 'sleep'
                nap.write_text('#!/bin/sh\necho "$1" >> "$D/sleeps"\n')
                fake.chmod(0o755); nap.chmod(0o755)
                result = subprocess.run(['bash', str(script)], env={**os.environ, 'D': temp, 'F': str(failures),
                                         'PATH': temp + ':' + os.environ['PATH']}, check=False)
                self.assertEqual(result.returncode, expected)
                file = root / 'sleeps'
                self.assertEqual(list(map(int, file.read_text().split())) if file.exists() else [], waits)
                calls = (root / 'calls').read_text().splitlines()
                fetches = [c for c in calls if c.startswith('fetch ')]
                self.assertEqual(len(fetches), len(waits) + 1)
                self.assertTrue(all('--atomic' in c and '+refs/heads/main:' in c and '+refs/heads/generated:' in c for c in fetches))
                self.assertEqual(any(c.startswith('rev-parse') for c in calls), not expected)
