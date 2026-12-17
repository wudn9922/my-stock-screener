from datetime import datetime, timezone
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.us_archive_staleness import inspect, recent_scan_members, report


class StaleArchive(TestCase):
    def test_after_actual_close_excludes_holiday_three_not_overdue_and_reasons_have_evidence(
        self,
    ):
        with TemporaryDirectory() as tmp:
            ix = Path(tmp) / "index/us"
            ix.mkdir(parents=True)
            roster = ["AES", "CEG", "TECH", "EXC", "NONE"]
            for s, day in (("AES", "20"), ("CEG", "20"), ("TECH", "23"), ("EXC", "20")):
                (ix / (s + ".json")).write_text(
                    json.dumps(dict(symbol=s, market="us", lastDate="2026-11-" + day))
                )
            data = {
                "events": [
                    dict(
                        symbol="AES",
                        date="2026-11-23",
                        status="rejected",
                        reason="nonpositive-or-nonfinite-price; alpaca:no-bar",
                    ),
                    dict(
                        symbol="CEG",
                        date="2026-11-19",
                        status="rejected",
                        reason="nonpositive-or-nonfinite-price",
                    ),
                ]
            }

            data["events"].extend(
                [
                    {
                        "symbol": "CEG",
                        "date": "2026-11-23",
                        "status": "rejected",
                        "reason": "nonpositive-or-nonfinite-price",
                    },
                    {"symbol": "CEG", "date": "2026-11-23", "status": "corrected", "reason": "official repair"},
                ]
            )

            def run(hour, minute=0):
                return inspect(
                    tmp,
                    roster,
                    {"EXC": {"archiveAdjustmentBlocked": True}},
                    data,
                    datetime(2026, 11, 27, hour, minute, tzinfo=timezone.utc),
                )

            self.assertEqual(run(17), ([], ["NONE"]))  # Black Friday US session still open.
            self.assertEqual(run(18, 29), ([], ["NONE"]))  # Half-day close + settlement margin.
            stale, unknown = run(18, 30)
            self.assertEqual(unknown, ["NONE"])
            self.assertEqual(
                stale,
                [
                    (
                        "AES",
                        "2026-11-20",
                        4,
                        False,
                        "nonpositive-or-nonfinite-price; alpaca:no-bar",
                    ),
                    ("CEG", "2026-11-20", 4, False, "unknown"),
                    ("EXC", "2026-11-20", 4, False, "archive-adjustment-blocked"),
                ],
            )

    def test_recent_daily_scan_keeps_off_listed_stock_visible(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "signal-ledger"
            folder.mkdir()

            def shard(day, rows):
                (folder / f"US-{day}-daily-scan-v1.json").write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "market": "US",
                            "signalType": "daily-scan-v1",
                            "triggerDate": day,
                            "rows": rows,
                        }
                    )
                )

            shard("2026-12-01", [["CEG", 245]])
            shard("2026-10-01", [["OLD", 10]])
            shard("2026-12-07", [["FUTURE", 15]])
            now = datetime(2026, 12, 4, 23, tzinfo=timezone.utc)
            symbols, found, total = recent_scan_members(root, now)
            self.assertEqual((symbols, found, total), ({"CEG"}, 1, 21))
            (root / "index/us").mkdir(parents=True)
            for s, day in [("CEG", "2026-11-20"), ("STZ", "2026-12-04")]:
                (root / "index/us" / f"{s}.json").write_text(
                    json.dumps(dict(symbol=s, market="us", lastDate=day))
                )
            self.assertEqual(
                inspect(root, {"STZ"}, {}, {}, now, symbols),
                ([("CEG", "2026-11-20", 9, False, "unknown")], []),
            )

    def test_new_daily_scan_keeps_recent_members_without_counting_both_versions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "signal-ledger"
            folder.mkdir()
            stamp = "2026-12-01"
            for version in ("v2", "v1"):
                kind = f"daily-scan-{version}"
                (folder / f"US-{stamp}-{kind}.json").write_text(json.dumps({
                    "version": 1, "market": "US", "signalType": kind, "triggerDate": stamp, "rows": [["ABC", 9]],
                }))
                now = datetime(2026, 12, 4, 23, tzinfo=timezone.utc)
                if version == "v2":
                    self.assertEqual(recent_scan_members(root, now), ({"ABC"}, 1, 21))
                else:
                    with self.assertRaisesRegex(ValueError, "two scan versions"):
                        recent_scan_members(root, now)

    def test_report_is_read_only_discloses_known_hold_and_does_not_print_private_error(
        self,
    ):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "index/us"
            path.mkdir(parents=True)
            for symbol in ("GOOD", "BAD"):
                (path / f"{symbol}.json").write_text(
                    json.dumps({"symbol": symbol, "market": "us", "lastDate": "2026-11-20"})
                )
            before = {p.name: p.read_bytes() for p in path.iterdir()}
            logs = []
            now = datetime(2026, 11, 27, 19, tzinfo=timezone.utc)
            entries = {
                s: {
                    "archiveAdjustmentBlocked": True,
                    "archiveAdjustmentBlockReason": code,
                }
                for s, code in [
                    ("GOOD", "inconsistent-history"),
                    ("BAD", "private-error-detail"),
                ]
            }
            observation, recovery = {}, {}
            self.assertEqual(report(tmp, set(entries), entries, {}, now, logs.append, tmp,
                                    observation=observation, recovery=recovery), 2)
            self.assertEqual(observation, {
                "version": 1, "observedAt": now.isoformat(), "count": 2, "signalOnly": 0, "unknownIndex": 0,
                "scanSessions": 0, "reasonCounts": {"inconsistent-history": 1, "archive-adjustment-blocked": 1},
                "sourceRevision": {"reasonCounts": {}, "cooldown": 0, "due": 0, "legacyEligible": 0},
            })
            self.assertEqual(recovery, {"GOOD": "2026-11-20", "BAD": "2026-11-20"})
            self.assertIn(
                "symbol=GOOD lastDate=2026-11-20 sessions=4 reason=inconsistent-history",
                "\n".join(logs),
            )
            self.assertIn(
                "symbol=BAD lastDate=2026-11-20 sessions=4 reason=archive-adjustment-blocked",
                "\n".join(logs),
            )
            self.assertNotIn("private-error-detail", "\n".join(logs))
            self.assertEqual(before, {p.name: p.read_bytes() for p in path.iterdir()})
