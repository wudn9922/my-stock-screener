"""Publication/storage regression tests; no external data or credentials required."""

import io
import os
import shutil
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from research_io import read, write, semantic
from research_store import MarketStore, decode, encode, migrate
from research_publish import stage, overlay
from build_research import volume
from build_sec_radar import SecHttp, build as sec_build


class StablePublication(unittest.TestCase):
    def test_clocks_ignored_recursively_but_publication_dates_are_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            write(
                path,
                {
                    "generatedAt": "old",
                    "sources": [{"fetchedAt": "old", "publishedAt": "2026-10-21"}],
                },
            )
            original = path.read_bytes(), path.stat().st_mtime_ns
            write(
                path,
                {
                    "generatedAt": "new",
                    "sources": [{"fetchedAt": "new", "publishedAt": "2026-10-21"}],
                },
            )
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)
            write(path, {"sources": [{"publishedAt": "2026-10-22"}]})
            self.assertNotEqual(path.read_bytes(), original[0])

    def test_codec_round_trip_and_stable_shape_ids(self):
        shapes = {}
        value = {
            "空值": None,
            "negative": -123,
            "nested": [[], {}, {"date": "2026-10-21", "shares": 0}],
        }
        packed = encode(value, shapes)
        self.assertEqual(decode(packed, shapes), value)
        encode({"newShape": 10}, shapes)
        self.assertEqual(encode(value, shapes), packed)
        with self.assertRaises(ValueError):
            decode([packed[0]], shapes)

    def test_us_ticker_tw_is_not_confused_with_the_taiwan_market_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "volume/TW.json", {"symbol": "TW", "market": "US", "close": 100}
            )
            migrate(root)
            store = MarketStore(root, "volume")
            self.assertEqual(store.get("TW")["market"], "US")
            self.assertEqual(len(store.records["US"]), 1)
            self.assertEqual(store.records["TW"], {})

    def test_migration_preserves_every_value_and_byte_range_including_unicode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = {
                "symbol": "2330.TW",
                "name": "台積電",
                "generatedAt": "old",
                "rows": [
                    {"net": -1000, "fetchedAt": "old", "publishedAt": "2026-10-21"}
                ],
            }
            write(root / "institutions/2330.TW.json", old)
            write(root / "institutions.json", {"version": 1, "generatedAt": "old"})
            migrate(root)
            self.assertFalse((root / "institutions/2330.TW.json").exists())
            self.assertEqual(
                MarketStore(root, "institutions").get("2330.TW"), semantic(old)
            )
            spec = read(root / "institutions.json")["storage"]["markets"]["TW"]
            start, size, _ = spec["records"]["2330.TW"]
            body = (root / spec["path"]).read_bytes()
            import json

            self.assertEqual(
                decode(json.loads(body[start : start + size]), spec["shapes"]),
                semantic(old),
            )
            self.assertNotIn(b"generatedAt", body)
            self.assertNotIn(b"fetchedAt", body)

    def test_real_volume_builder_rerun_has_no_git_or_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv = root / "TEST.TW.csv"
            csv.write_text(
                "Date,Open,High,Low,Close,Volume\n"
                + "".join(f"2026-09-{i:02},10,12,9,11,{100+i}\n" for i in range(1, 29))
            )
            args = SimpleNamespace(
                out=root / "report",
                cache=root / "cache",
                as_of=date(2026, 10, 22),
                market="all",
            )

            def run():
                with patch(
                    "build_research.universe",
                    return_value={"TW": {"TEST.TW"}, "US": set()},
                ), patch("build_research.market_paths", return_value={"TEST.TW": csv}):
                    volume(args)

            with patch("research_io.stamp", return_value="first-run"):
                run()
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            before = {
                p: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in args.out.rglob("*.json")
            }
            with patch("research_io.stamp", return_value="second-run"), patch(
                "build_research.stamp", return_value="second-run"
            ):
                run()
            self.assertEqual(
                before,
                {
                    p: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in args.out.rglob("*.json")
                },
            )
            subprocess.run(["git", "-C", str(root), "diff", "--exit-code"], check=True)
            self.assertEqual(
                subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(root),
                        "ls-files",
                        "--others",
                        "--exclude-standard",
                    ]
                ),
                b"",
            )

    def test_no_secret_sec_skips_without_requests_or_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "sec-radar.json"
            write(path, {"version": 1, "events": [], "status": "stale"})
            original = path.read_bytes(), path.stat().st_mtime_ns
            output = io.StringIO()
            with patch.dict(os.environ, {}, clear=True), patch(
                "build_sec_radar.SecHttp"
            ) as transport, redirect_stdout(output):
                sec_build(SimpleNamespace(out=root))
                transport.assert_not_called()
            self.assertIn(
                "SEC module skipped: secrets.SEC_USER_AGENT is not set",
                output.getvalue(),
            )
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)

    def test_sec_requires_explicit_agent(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "no fallback"):
                SecHttp({})
        with patch.dict(os.environ, {"SEC_USER_AGENT": "Research test@example.com"}):
            self.assertEqual(SecHttp({}).agent, "Research test@example.com")

    def test_radar_recovers_after_two_bounded_403s_with_an_index_event(self):
        import time
        import urllib.error
        from unittest.mock import Mock
        index = (b"CIK|Company Name|Form Type|Date Filed|File Name\n----\n"
                 b"320193|Apple|8-K|20261211|edgar/data/320193/0000320193-26-000009.txt\n")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SEC_USER_AGENT": "Test test@example.com"}):
            root = Path(tmp)
            write(root / "cache/sec-tickers.json", {"AAPL": "0000320193"})
            write(root / "cache/sec-radar-state.json", {"tickerMapAt": time.time()})
            refusals = [urllib.error.HTTPError("url", 403, "denied", {}, None) for _ in range(2)]
            opener = Mock(side_effect=[*refusals, io.BytesIO(index), io.BytesIO(b"<html>short</html>")])
            delays = []
            http = SecHttp({}, opener=opener, sleeper=delays.append)
            with patch("build_sec_radar.SecHttp", return_value=http), patch("build_sec_radar.universe",
                       return_value={"US": {"AAPL"}}):
                sec_build(SimpleNamespace(out=root, cache=root / "cache", as_of=date(2026, 12, 12),
                                          days=1, budget=840, limit=0, symbols=""))
            self.assertEqual(opener.call_count, 4)  # two retries, index, filing
            self.assertEqual([d for d in delays if d > 1], [300, 360])
            result = read(root / "sec-radar.json")
            self.assertEqual((result["status"], result["asOf"]), ("ok", "2026-12-11"))

    def test_radar_company_index_after_master_stops(self):
        import time
        from unittest.mock import Mock
        from sec_daily_index import company_rows
        index = (b"Company Name                Form Type  CIK       Date Filed  File Name\n"
                 b"-----------------------------------------------------------------------\n"
                 b"APPLE INC                   8-K        320193    20261211    edgar/data/320193/0000320193-26-000009.txt\n")
        for bad in (index.replace(b"320193/", b"320194/"), index.replace(b"20261211", b"20261214"),
                    index.split(b"APPLE")[0], b"<html>denied</html>"):
            with self.assertRaises(ValueError):
                list(company_rows(bad, date(2026, 12, 11)))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SEC_USER_AGENT": "Test test@example.com"}):
            root = Path(tmp)
            write(root / "cache/sec-tickers.json", {"AAPL": "0000320193"})
            write(root / "cache/sec-radar-state.json", {"tickerMapAt": time.time()})
            opener = Mock(side_effect=[io.BytesIO(index), io.BytesIO(b"<html>short</html>")])
            http = SecHttp({}, opener=opener, sleeper=lambda _: None)
            with patch("build_sec_radar.SecHttp", return_value=http), patch("build_sec_radar.universe",
                       return_value={"US": {"AAPL"}}):
                sec_build(SimpleNamespace(out=root, cache=root / "cache", as_of=date(2026, 12, 12),
                                          days=1, budget=840, limit=0, symbols=""))
            self.assertTrue(opener.call_args_list[0].args[0].full_url.endswith("/company.20261211.idx"))
            result = read(root / "sec-radar.json")
            self.assertEqual((result["status"], result["asOf"]), ("ok", "2026-12-11"))
            self.assertIn("2026-12-11", result["indexedDates"])
            self.assertEqual(result["events"][0]["symbol"], "AAPL")

    def test_radar_http_refusal_is_an_actions_warning_not_successful_coverage(self):
        import urllib.error
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SEC_USER_AGENT": "Test test@example.com"}):
            root = Path(tmp)
            write(root / "sec-radar.json", {"version": 1, "events": [], "status": "ok"})
            output = io.StringIO()
            opener = Mock(side_effect=urllib.error.HTTPError("url", 403, "denied", {}, None))
            http = SecHttp({}, opener=opener, sleeper=lambda seconds: None)
            with patch("build_sec_radar.SecHttp", return_value=http), patch("build_sec_radar.universe",
                       return_value={"US": set()}), redirect_stdout(output):
                sec_build(SimpleNamespace(out=root, cache=root / "cache", as_of=date(2026, 12, 12), days=1, budget=5))
            self.assertEqual(opener.call_count, 1)
            self.assertIn("::warning::", output.getvalue())
            self.assertEqual(read(root / "sec-radar.json")["status"], "stale")

    def test_sec_rebuild_preserves_index_receipts_without_archiving_clocks(self):
        from build_sec_radar import event
        import time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = event(
                "AAPL",
                "320193",
                "Apple",
                {
                    "form": "8-K",
                    "accessionNumber": "0000320193-26-000001",
                    "filingDate": "2026-10-21",
                },
                "original-receipt",
            )
            original.update(
                summaryStatus="parsed", summary="Actual document test excerpt"
            )
            store = MarketStore(root, "sec")
            store.put(
                "AAPL", {"symbol": "AAPL", "asOf": "2026-10-21", "events": [original]}
            )
            write(
                root / "sec-radar.json",
                {"version": 1, "storage": store.save(), "events": [original]},
            )
            write(root / "cache/sec-tickers.json", {"AAPL": "0000320193"})
            write(root / "cache/sec-radar-state.json", {"tickerMapAt": time.time()})
            args = SimpleNamespace(
                out=root,
                cache=root / "cache",
                days=90,
                limit=0,
                budget=0,
                symbols="",
                as_of=date(2026, 10, 22),
            )
            with patch.dict(
                os.environ, {"SEC_USER_AGENT": "Research test@example.com"}
            ), patch(
                "build_sec_radar.universe", return_value={"US": {"AAPL"}}
            ), patch.object(
                SecHttp, "get", side_effect=AssertionError("Unexpected request")
            ):
                sec_build(args)
            self.assertEqual(
                read(root / "sec-radar.json")["events"][0]["fetchedAt"],
                "original-receipt",
            )
            self.assertNotIn(
                "fetchedAt", MarketStore(root, "sec").get("AAPL")["events"][0]
            )
            # Re-querying a parsed event must not index a removed per-stock clock.
            args.limit, args.budget, args.days, args.symbols = 1, 100, 1, "AAPL"
            state = read(root / "cache/sec-radar-state.json")
            state["indexedDates"] = ["2026-10-21"]
            write(root / "cache/sec-radar-state.json", state)
            # The date is complete only when the published radar records it as well.
            published = read(root / "sec-radar.json")
            published["indexedDates"] = ["2026-10-21"]
            write(root / "sec-radar.json", published)
            filing = {
                "cik": 320193,
                "name": "Apple",
                "entityType": "operating",
                "filings": {
                    "recent": {
                        "form": ["8-K"],
                        "accessionNumber": [original["accession"]],
                        "filingDate": [original["date"]],
                    }
                },
            }
            with patch.dict(
                os.environ, {"SEC_USER_AGENT": "Research test@example.com"}
            ), patch(
                "build_sec_radar.universe", return_value={"US": {"AAPL"}}
            ), patch.object(
                SecHttp, "json", return_value=filing
            ), patch.object(
                SecHttp, "get", side_effect=AssertionError("Unexpected request")
            ):
                sec_build(args)
            self.assertEqual(
                read(root / "sec-radar.json")["events"][0]["fetchedAt"],
                "original-receipt",
            )
            self.assertEqual(
                read(root / "sec-radar.json")["events"][0]["summary"],
                original["summary"],
            )

    def test_sec_index_dates_and_rows_survive_rejected_publication(self):
        import time
        import build_sec_radar

        index = (
            b"Description: x\nCIK|Company Name|Form Type|Date Filed|File Name\n----\n"
            b"320193|Apple|8-K|20261021|edgar/data/320193/0000320193-26-000009.txt\n"
            b"789019|Microsoft|8-K|20261021|edgar/data/789019/0000789019-26-000005.txt\n"
        )
        filing = {"cik": 320193, "name": "Apple", "entityType": "operating", "filings": {"recent": {
            "form": ["8-K"], "accessionNumber": ["0000320193-26-000009"], "filingDate": ["2026-10-21"],
            "items": ["2.02,9.01"], "primaryDocument": ["a8k.htm"],
            "acceptanceDateTime": ["2026-10-21T16:30:00.000Z"]}}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data" / "AAPL.csv").write_text("x")
            write(root / "cache/sec-tickers.json", {"AAPL": "0000320193", "MSFT": "0000789019"})
            write(root / "cache/sec-radar-state.json", {"tickerMapAt": time.time()})
            gets = []

            def get(self, url):
                gets.append(url)
                return index if "daily-index" in url else b"<html>short</html>"

            def run():
                args = SimpleNamespace(out=root / "out", cache=root / "cache", days=1, limit=5,
                                       budget=1000, symbols="", as_of=date(2026, 10, 22))
                with patch.dict(os.environ, {"SEC_USER_AGENT": "Research test@example.com"}), patch(
                    "build_sec_radar.universe", return_value={"US": {"AAPL", "MSFT"}}
                ), patch.object(SecHttp, "get", get), patch.object(
                    SecHttp, "json", lambda self, url: filing
                ), patch.object(build_sec_radar, "ROOT", root):
                    sec_build(args)
                return {e["id"]: e for e in read(root / "out/sec-radar.json")["events"]}

            events = run()
            apple = events["320193:0000320193-26-000009"]
            # The same filing from the daily index must not replace the richer submissions row.
            self.assertEqual(apple["items"], ["2.02", "9.01"])
            self.assertEqual(apple["acceptedAt"], "2026-10-21T16:30:00.000Z")
            self.assertTrue(apple["sourceUrl"].endswith("/a8k.htm"))
            # Publication rejected: the cache keeps its cursor, the published radar is the old (absent) one.
            shutil.rmtree(root / "out")
            gets.clear()
            events = run()
            self.assertTrue(any("daily-index" in url for url in gets))
            self.assertIn("789019:0000789019-26-000005", events)

    def test_artifact_overlay_unchanged_and_checksum_failure_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, artifacts, dest = root / "data", root / "artifacts", root / "dest"
            store = MarketStore(data, "volume")
            store.put("AAPL", {"symbol": "AAPL", "value": 1})
            write(data / "volume.json", {"version": 1, "storage": store.save()})
            stage(data, artifacts, "volume")
            overlay(artifacts, dest)
            before = {
                p: (p.read_bytes(), p.stat().st_mtime_ns) for p in dest.rglob("*.json")
            }
            overlay(artifacts, dest)
            self.assertEqual(
                before,
                {
                    p: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in dest.rglob("*.json")
                },
            )
            (artifacts / "volume/volume/US.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "checksum"):
                overlay(artifacts, dest)
            self.assertEqual(
                before,
                {
                    p: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in dest.rglob("*.json")
                },
            )

    def test_artifact_rejects_unapproved_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                overlay(root, root / "out")

    def test_schedule_and_permission_boundaries(self):
        import yaml

        wf = yaml.safe_load(
            (
                Path(__file__).resolve().parents[1]
                / ".github/workflows/research-data.yml"
            ).read_text()
        )
        trigger = wf.get("on", wf.get(True))
        self.assertEqual(
            [v["cron"] for v in trigger["schedule"]], ["23 11 * * 1-5", "23 5 * * 2-6", "23 9 * * 2-6", "23 5 * * 0,1"]
        )
        # Execute the read-only plan for each configured window, without running any collector.
        import json
        for schedule in trigger["schedule"]:
            with tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "outputs"
                subprocess.run(["bash", "-eu", "-c", wf["jobs"]["plan"]["steps"][0]["run"]],
                               env={**os.environ, "GITHUB_OUTPUT": str(output), "SCHEDULE": schedule["cron"]},
                               check=True)
                plan = dict(line.split("=", 1) for line in output.read_text().splitlines())
                if schedule["cron"] == "23 5 * * 0,1":
                    self.assertEqual(json.loads(plan["modules"]), ["btc"])
                elif schedule["cron"] == "23 9 * * 2-6":
                    self.assertEqual(json.loads(plan["modules"]), ["sec"])
                else:
                    self.assertIn("world", json.loads(plan["modules"]), schedule["cron"])
                    self.assertNotIn("sec", json.loads(plan["modules"]), schedule["cron"])
        self.assertEqual(wf["permissions"], {"contents": "read"})
        self.assertEqual(
            [
                k
                for k, job in wf["jobs"].items()
                if job.get("permissions", wf["permissions"]).get("contents") == "write"
            ],
            ["publish", "publish-recollection"],
        )
        steps = wf["jobs"]["refresh"]["steps"]
        run = next(
            s
            for s in steps
            if s.get("name") == "Refresh SEC with operator-provided contact only"
        )
        self.assertEqual(run["env"]["SEC_USER_AGENT"], "${{ secrets.SEC_USER_AGENT }}")
        self.assertTrue(any("upload-artifact" in s.get("uses", "") for s in steps))
        self.assertFalse(any("git push" in s.get("run", "") for s in steps))


if __name__ == "__main__":
    unittest.main()


class SecScheduledLaneTest(unittest.TestCase):
    def test_only_intended_daily_after_edgar_index_slot_selects_sec(self):
        import os
        import subprocess
        from tempfile import TemporaryDirectory

        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/research-data.yml").read_text()
        body = workflow[workflow.index('          if [ "$SCHEDULE"'):workflow.index("  institutional:")]
        with TemporaryDirectory() as directory:
            dest = Path(directory) / "output"
            for schedule, expected in (("", False), ("23 5 * * 2-6", False), ("23 11 * * 1-5", False),
                                       ("23 5 * * 0,1", False), ("23 9 * * 2-6", True)):
                dest.write_text("")
                subprocess.run(["bash", "-c", body], check=True,
                               env={**os.environ, "SCHEDULE": schedule, "GITHUB_OUTPUT": str(dest)})
                self.assertEqual('"sec"' in dest.read_text(), expected, schedule)
