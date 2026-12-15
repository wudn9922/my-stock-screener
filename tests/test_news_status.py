"""Screenshot freshness follows capture timestamps, not the newest push or the other paper."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

import _test_paths  # noqa: F401
from build_data_status import build


class NewsStatusTest(unittest.TestCase):
    def test_retained_snapshot_and_recovery(self):
        now = datetime(2026, 12, 12, 11, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            news = root / "docs/news"
            news.mkdir(parents=True)
            (root / "docs/report").mkdir()
            row = {"snapshot": (now - timedelta(hours=36)).isoformat(), "sentAt": now.isoformat(),
                   "file": "docs/news/barrons-20261212-123456abcdef.jpg", "failStreak": 0}
            wsj = {**row, "file": "docs/news/wsj-20261212-123456abcdef.jpg"}
            for entry in (row, wsj):
                (root / entry["file"]).write_bytes(b"fixture")

            def read():
                (news / "state.json").write_text(json.dumps({"version": 1, "sources": {"Barron's": row, "WSJ": wsj}}))
                history = []
                result = build(tmp, now, history=history)
                sources = {s["id"]: s for s in result["sources"]}
                self.assertEqual(sources["news-shot-wsj"]["status"], "ok")
                status = sources["news-shot-barrons"]
                event = next(e for e in history if e["id"] == "news-shot-barrons")
                self.assertEqual(event["status"], status["status"])
                return status

            self.assertEqual(read()["status"], "ok")
            row.update(snapshot=(now - timedelta(hours=36, seconds=1)).isoformat())
            self.assertEqual(read()["status"], "stale")
            row.update(failStreak=3, failureCode="connection-reset", snapshot=(now - timedelta(hours=3)).isoformat())
            retained = read()
            self.assertEqual(retained["status"], "stale")
            self.assertIn("連續 3 次截圖失敗（連線重設）", retained["reason"])
            row.update(lastFailure=(now - timedelta(minutes=10)).isoformat())
            self.assertIn("最後嘗試 2026-12-12 18:50（台北）", read()["reason"])
            row.update(failureCode="archive-no-new")
            self.assertIn("沒有比上次更新的公開存檔", read()["reason"])
            row.update(failureCode="private-url")
            self.assertNotIn("private-url", read()["reason"])
            row.update(failStreak=0)
            self.assertEqual(read()["status"], "ok")
            row.update(snapshot=(now + timedelta(minutes=1)).isoformat())
            self.assertEqual(read()["status"], "missing")
            row.pop("snapshot")
            self.assertEqual(read()["status"], "ok")
            (root / row["file"]).unlink()
            self.assertEqual(read()["status"], "missing")
            row.clear()
            row.update(failStreak=1, failureCode="timeout")
            self.assertIn("逾時", read()["reason"])
