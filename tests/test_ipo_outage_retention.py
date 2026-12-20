from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import requests
from scripts import build_market_extras as module


class IpoOutage(unittest.TestCase):
    def test_transient_retries_bounded_only_on_ipo(self):
        call = Mock(side_effect=[requests.ReadTimeout(), requests.ConnectionError(), 'ok'])
        sleep = Mock()
        self.assertEqual(module.fetch_ipo('unused', request=call, sleep=sleep), 'ok')
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [1, 3])
        call = Mock(side_effect=requests.ReadTimeout())
        with self.assertRaises(requests.ReadTimeout):
            module.fetch_ipo('unused', request=call, sleep=Mock())
        self.assertEqual(call.call_count, 3)
        call = Mock(side_effect=ValueError())
        with self.assertRaises(ValueError):
            module.fetch_ipo('unused', request=call, sleep=Mock())
        self.assertEqual(call.call_count, 1)

    def test_retained_ipo_without_any_quote_never_creates_trade_or_refreshes_age(self):
        now = datetime(2026, 12, 19, 6, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            dest.mkdir(parents=True)
            ipo = dest / 'ipo-watch.json'
            saved = json.dumps({'version': 1, 'generatedAt': '2026-12-17T10:00:00Z', 'companies': []})
            ipo.write_text(saved)
            for first in (True, False):
                out = StringIO()
                with redirect_stdout(out):
                    self.assertEqual(module.collect(root, Mock(side_effect=requests.ReadTimeout()), now, limit=1,
                                                    budget=0), module.PARTIAL)
                self.assertEqual('::warning::Market extras partial' in out.getvalue(), first)
                self.assertEqual(ipo.read_text(), saved)
                status = json.loads((dest / 'extended-quotes-status.json').read_text())
                self.assertEqual(status['ipo']['state'], 'retained')
                self.assertEqual(status['quotes']['verifiedSlots'], 0)
                self.assertFalse((dest / 'extended-quotes').exists())

    def test_first_hard_outage_is_persisted_without_faking_old_prices_and_subsequent_attempts_are_quiet(self):
        now = datetime(2026, 12, 19, 6, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            dest.mkdir(parents=True)
            prior = {'generatedAt': '2026-12-15T05:00:00Z', 'counts': {'stale': 43}}
            status = dest / 'extended-quotes-status.json'
            status.write_text(json.dumps(prior))
            signals = []
            def mark(path, previous, ipo):
                signals.append(module.record_missing_outage(path, previous, ipo))
            for _ in range(2):
                self.assertEqual(module.collect(root, Mock(side_effect=requests.ReadTimeout()), now,
                                                limit=1, budget=0, record_missing=mark), module.FAILED)
            self.assertEqual(signals, [True, False])
            snapshot = json.loads(status.read_text())
            self.assertEqual(snapshot['generatedAt'], prior['generatedAt'])
            self.assertEqual(snapshot['counts'], prior['counts'])
            self.assertEqual(snapshot['ipo']['state'], 'missing')
            self.assertFalse((dest / 'ipo-watch.json').exists())
            self.assertFalse((dest / 'extended-quotes').exists())
            calendar = {'data': {key: {'rows': []} for key in ('filed', 'upcoming', 'priced')}}
            for first in (True, False):
                out = StringIO()
                with redirect_stdout(out):
                    self.assertEqual(module.collect(root, lambda _: calendar, now, limit=1, budget=0), module.COMPLETE)
                self.assertEqual('::notice::IPO calendar resumed' in out.getvalue(), first)
