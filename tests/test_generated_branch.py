"""Real git integration tests: isolated bare origin, no network or production writes."""
import importlib.util
import ast
import hashlib
from contextlib import redirect_stdout
import io
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generated_branch", REPO / "scripts/generated_branch.py")
gb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gb)


# Recent (inside the main journal's retention), in the "Z" form Python 3.10 must parse.
JOURNAL_LOGGED_AT = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT09:00:00Z")

class GeneratedStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.before = Path.cwd()
        self.addCleanup(os.chdir, self.before)
        self.origin = Path(self.temp.name) / "origin.git"
        self.work = Path(self.temp.name) / "work"
        self.git("init", "--bare", str(self.origin))
        self.git("init", "-b", "main", str(self.work))
        os.chdir(self.work)
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("remote", "add", "origin", str(self.origin))
        (self.work / ".github").mkdir()
        self.config = self.work / ".github/generated-paths.json"
        self.config.write_bytes((REPO / ".github/generated-paths.json").read_bytes())
        self.files = {
            "code.py": b"keep code\n",
            "docs/report/kline-corrections.json": b'{"version":1,"quarantined":[],"events":[]}',
            "docs/index.html": b"daily\x00html\n",
            "docs/wsj.png": b"image\x00\x01",
            "docs/atlas/index.html": b"atlas\n",
            "docs/atlas/assets/old.js": b"old bundle",
            "docs/report/latest.json": b'{"latest":1}',
            "docs/report/universe.json": b'{"universe":1}',
            "docs/report/breakouts-archive/2026-09-01.json": b'{"asOf":"2026-09-01"}',
            "docs/report/series/index.json": b'{"series":1}',
            "docs/report/rates.json": b'{"rates":1}',
            "docs/report/growth.json": b'{"growth":1}',
            "docs/report/research/volume.json": b'{"volume":1}',
            "docs/report/research/sec/US.json": b'{"sec":1}',
            "data/AAPL.csv": b"Date,Close\n2026-10-20,1\n",
            "docs/report/financials/index.json": b'{"history":1}',
            "docs/report/financials/AAPL.json": b'{"eps":1}',
            "docs/report/fundamentals/us-market-snapshot.json": b'{"frozen":1}',
            "docs/report/q4-8k/answer-set.json": b'{"ref":"95184ade"}',
            "docs/report/q4-eps-acceptance-ledger.json": b'{"accepted":1}',
            "docs/handoff/review.md": b"keep review",
            "docs/unknown.json": b"conservative default",
        }
        for p, body in self.files.items():
            self.write(p, body)
        self.git("add", ".")
        self.git("commit", "-m", "main history")
        self.base = self.git("rev-parse", "HEAD")
        self.git("push", "origin", "HEAD:main")
        self.store = gb.Storage(self.config)
        self.seed = self.store.seed("HEAD")
        self.git("push", "origin", self.seed + ":refs/heads/generated")
        self.store.restore()

    @staticmethod
    def git(*args):
        return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL).decode().strip()

    @staticmethod
    def write(path, body):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def remote(self, branch):
        return self.store.fetch(branch)

    def body(self, ref, path):
        return subprocess.check_output(["git", "show", f"{ref}:{path}"])

    def test_atlas_build_replacing_site_never_erases_research_monthly_fx(self):
        path = "docs/atlas/fx/usd-monthly.json"
        body = b'{"version":1,"currencies":{}}'
        self.write(path, body)
        self.store.publish("research")
        self.store.restore()
        Path(path).unlink()  # The frontend build replaces docs/atlas with its bundle.
        self.write("docs/atlas/index.html", b"new frontend build")
        self.store.publish("atlas")
        tip = self.remote("generated")
        self.assertEqual(self.body(tip, path), body)
        self.assertEqual(self.body(tip, "docs/atlas/index.html"), b"new frontend build")
        site = Path(self.temp.name) / "site"
        self.store.assemble(self.base, tip, site)
        self.assertEqual((site / "atlas/fx/usd-monthly.json").read_bytes(), body)
        self.assertEqual(self.remote("main"), self.base)

    def test_status_and_pages_keep_event_bytes_when_only_its_source_fails(self):
        events = "docs/report/upcoming-events.json"
        status = "docs/report/data-status.json"
        receipt = "docs/report/upcoming-events-status.json"
        self.write(events, b'{"generatedAt":"2026-12-15T10:44:00Z","events":[]}\n')
        self.write(status, b'{"generatedAt":"2026-12-15T10:44:00Z"}')
        self.store.publish("status")
        self.store.restore()
        before = self.remote("generated")
        self.write(receipt, b'{"status":"kept","artifactGeneratedAt":"2026-12-15T10:44:00Z"}')
        self.write(status, b'{"generatedAt":"2026-12-16T11:56:33Z"}')
        self.store.publish("status")
        latest = self.remote("generated")
        self.assertEqual(self.body(latest, events), self.body(before, events))
        self.assertNotEqual(self.body(latest, status), self.body(before, status))
        dest = Path(self.temp.name) / "site"
        self.store.assemble(self.base, latest, dest)
        for path in (events, receipt, status):
            self.assertEqual((dest / path.removeprefix("docs/")).read_bytes(), self.body(latest, path))

    def test_older_run_publishes_after_main_adds_a_generated_file_but_never_beside_unknown_paths(self):
        new, status, older = "docs/report/just-added.json", "docs/report/data-status.json", self.config.read_bytes()
        config = json.loads(older)
        config["owners"]["status"].append(new)
        self.config.write_text(json.dumps(config))
        self.git("add", ".github/generated-paths.json")
        self.git("commit", "-m", "add a generated file")
        self.git("push", "origin", "HEAD:main")
        self.write(new, b'{"added":1}')
        gb.Storage(self.config).publish("status")

        # This run checked out main before that merge.
        self.config.write_bytes(older)
        store = gb.Storage(self.config)
        self.assertFalse(store.moved(new))
        self.write(status, b'{"inventory":"from the older run"}')
        store.publish("status")
        head = self.remote("generated")
        self.assertEqual(self.body(head, status), b'{"inventory":"from the older run"}')
        self.assertEqual(self.body(head, new), b'{"added":1}')

        entries = store.entries(head)
        with self.assertRaisesRegex(ValueError, r"Records/code.*\['code.py'\]"):
            store.validate({**entries, "code.py": entries[new]})
        with patch.object(store, "fetch", side_effect=subprocess.CalledProcessError(128, "git")):
            with self.assertRaisesRegex(ValueError, "just-added"):  # main unreadable: stay strict
                store.validate(entries)

    def test_status_publication_leaves_both_excluded_digest_files_at_their_existing_blobs(self):
        status = "docs/report/data-status.json"
        digest = "docs/report/stock-digest.json"
        state = ".cache/stock-digest-state.json"
        self.write(digest, b'{"oldDigest":true}')
        self.write(state, b'{"oldState":true}')
        self.store.publish("status")
        self.store.restore()

        self.write(status, b'{"inventory":"new"}')
        self.write(digest, b'broke during rollback')
        Path(state).unlink()  # A failed rollback can also leave a file missing.
        self.store.publish("status", exclude_paths=[digest, state])
        published = self.remote("generated")
        self.assertEqual(self.body(published, status), b'{"inventory":"new"}')
        self.assertEqual(self.body(published, digest), b'{"oldDigest":true}')
        self.assertEqual(self.body(published, state), b'{"oldState":true}')
        with self.assertRaises(ValueError):
            self.store.publish("status", exclude_paths=["docs/report/*.json"])
        with self.assertRaises(ValueError):
            self.store.publish("status", exclude_paths=["docs/report/latest.json"])

    def test_market_extras_partial_plans_only_verified_quote_and_coverage_blobs(self):
        report = "docs/report/"
        ipo = report + "ipo-watch.json"
        quote = report + "extended-quotes/AAPL.json"
        status = report + "extended-quotes-status.json"
        unrelated = report + "extended-quotes/MSFT.json"
        self.write(ipo, b'{"version":1,"companies":[],"generatedAt":"previous"}\n')
        self.write(unrelated, b'{"version":1,"symbol":"MSFT","checkedAt":"previous"}\n')
        self.store.publish("marketExtras")  # Only the fixture's local bare origin.
        self.store.restore()
        before = self.remote("generated")

        # The provider suite checks the live collector with an injected timeout.
        # Here use its qualified output shape without importing any HTTP package.
        self.write(quote, json.dumps({
            'version': 1, 'symbol': 'AAPL', 'checkedAt': '2026-11-04T02:00:00+00:00',
            'pre': {'status': 'unavailable'},
            'post': {'status': 'ok', 'price': 123.45, 'asOf': '2026-11-04T00:59:53+00:00',
                     'attemptedAt': '2026-11-04T02:00:00+00:00'},
        }).encode())
        self.write(status, json.dumps({
            'version': 1, 'generatedAt': '2026-11-04T02:00:00+00:00', 'delivery': 'partial',
            'ipo': {'state': 'retained', 'failureType': 'ReadTimeout'},
            'quotes': {'state': 'verified', 'verifiedSlots': 1},
        }).encode())
        self.assertEqual(Path(ipo).read_bytes(), self.body(before, ipo))
        self.assertEqual(Path(unrelated).read_bytes(), self.body(before, unrelated))
        self.write(ipo, b"failed rollback would still be excluded by the publisher")
        with patch.object(self.store, "publish_one") as publish:
            self.store.publish("marketExtras", exclude_paths=[ipo])
            publish.assert_called_once()
            branch, base, patterns, _ = publish.call_args.args
            self.assertEqual((branch, base), ("generated", before))
            self.assertNotIn(ipo, patterns)
            delta, _ = self.store.changed(before, patterns)
            self.assertEqual(set(delta), {quote, status})
            self.assertTrue(all(delta.values()))
        self.assertEqual(self.remote("generated"), before)  # The partial publication was only planned.

    def test_seed_orphan_all_outputs_no_records_and_byte_identical_pages(self):
        self.assertEqual(self.git("rev-list", "--count", self.seed), "1")
        seed_paths = self.store.entries(self.seed)
        self.assertNotIn(gb.RELAY, seed_paths)
        for path in self.files:
            self.assertEqual(path in seed_paths, self.store.moved(path), path)
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / "a", Path(t) / "b"
            self.store.assemble(self.base, None, a)
            self.store.assemble(self.base, self.seed, b)
            self.assertEqual(gb.digest_tree(a), gb.digest_tree(b))

    def assembled_report(self, chips, revenue):
        chips_path, revenue_path = "docs/report/tw-chips.json", "docs/report/tw-monthly-revenue.json"
        self.write(chips_path, chips)
        self.write(revenue_path, revenue)
        self.store.publish("chips")
        self.store.publish("fundamentals")
        tip = self.remote("generated")
        site = Path(self.temp.name) / "site"
        with redirect_stdout(io.StringIO()) as output:
            self.store.assemble(self.base, tip, site)
        # The full files stay as published and the copies never reach the storage branch.
        self.assertEqual((site / "report/tw-chips.json").read_bytes(), chips)
        self.assertEqual((site / "report/tw-monthly-revenue.json").read_bytes(), revenue)
        self.assertFalse([p for p in self.store.entries(tip) if "/tw-chips/" in p or "/tw-monthly-revenue/" in p])
        return site / "report", output.getvalue()

    def test_assembly_splits_full_market_stock_files_without_changing_values(self):
        chips = {"generatedAt": "2026-10-08", "sources": {"twse": {"label": "證交所"}}, "axes": {"holders": ["2026-10-08"]},
                 "stocks": {"2330.TW": {"pct": 73.01}, "1130.TW": {"pct": 0.1}, "2317.TW": {"pct": 1e-7}, "00679B.TWO": {"n": 2**53 - 1}}}
        revenue = {"asOf": "2026-10", "coverage": {"month": "2026-10"}, "items": {"6488.TWO": {"yoy3": None}, "bad": 1}}
        report, output = self.assembled_report(*(json.dumps(d).encode() for d in (chips, revenue)))
        for name, field, document in (("tw-chips", "stocks", chips), ("tw-monthly-revenue", "items", revenue)):
            merged = {}
            for path in (report / name).iterdir():
                part = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual({**part, field: None}, {**document, field: None})
                self.assertEqual({symbol[2:4] + ".json" for symbol in part[field]}, {path.name})
                merged.update(part[field])
            self.assertEqual(merged, {k: v for k, v in document[field].items() if k != "bad"})
        self.assertEqual({p.name for p in (report / "tw-chips").iterdir()}, {"30.json", "17.json", "67.json"})
        files = sum(p.is_file() for p in report.parent.rglob("*"))
        self.assertIn(f"Pages: {files} files,", output)

    def test_unreadable_stock_file_still_deploys_and_only_loses_its_slices(self):
        for broken in (b"{", b"[]", b'{"stocks":[]}', b'{"stocks":{"2330.TW":{"pct":NaN}}}'):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as folder:
                report = Path(folder)
                (report / "tw-chips.json").write_bytes(broken)
                (report / "tw-monthly-revenue.json").write_bytes(b'{"items":{"2330.TW":{}}}')
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(gb.write_stock_slices(report), 1)
                self.assertIn("::warning::No per-stock slices for tw-chips.json", output.getvalue())
                self.assertFalse((report / "tw-chips").exists())
                self.assertTrue((report / "tw-monthly-revenue/30.json").exists())

    def test_foreign_ranking_is_assembled_from_the_chip_file_and_optional(self):
        axis = [f"2026-10-{day:02d}" for day in range(1, 8)]
        chips = {"axes": {"foreign": {"twse": axis, "tpex": axis}}, "stocks": {
            "2330.TW": {"foreign": {"series": [70, 70.5, None, 70.4, 71, 71.2, 71.5]}},
            "2317.TW": {"foreign": {"series": [40, 41, 42, 43, 44, 45, None]}}, "1101.TW": {"foreign": None}}}
        # 1101 bought 1 point a day, and was handed 7 more in a share swap on 10/04.
        chips["stocks"]["1101.TW"] = {"foreign": {"series": [10, 11, 12, 20, 21, 22, 23]},
                                      "largeHolders": [{"date": axis[0], "totalShares": 1000}]}
        from scripts.research_store import MarketStore
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder, "institutions")
            store.put("1101.TW", {"rows": [{"date": day, "foreignExDealer": {"net": 10}} for day in axis]})
            self.write("docs/report/research/institutions.json", json.dumps({"storage": store.save()}).encode())
            for market in ("TW", "TWO"):
                self.write(f"docs/report/research/institutions/{market}.json",
                           (Path(folder) / f"institutions/{market}.json").read_bytes())
        self.write("docs/report/tw-chips.json", json.dumps(chips).encode())
        self.store.publish("chips")
        self.store.publish("research")
        out = Path(self.temp.name) / "ranking-site"
        with redirect_stdout(io.StringIO()):
            self.store.assemble(self.seed, self.remote("generated"), out)
        ranking = json.loads((out / "report/tw-foreign-ranking.json").read_bytes())
        self.assertEqual(ranking["days"]["twse"], {"asOf": axis[-1], "from": [axis[1], None, None]})
        self.assertEqual(ranking["stocks"], {"2330.TW": {
            "pct": 71.5, "changes": [[1.0, 3, 1], None, None], "buying": None, "trend": [70, 70.4, 71.5]}, "1101.TW": {
            "pct": 23, "changes": [[5.0, 5, 0], None, None], "buying": None, "trend": [10, 20, 23]}})

        from rankings import write_rankings
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(write_rankings(Path(folder)), 0)
            self.assertEqual(output.getvalue(), "")
            for broken in (b"{", b"[]", b'{"axes":{},"stocks":{}}'):
                (Path(folder) / "tw-chips.json").write_bytes(broken)
                self.assertEqual(write_rankings(Path(folder)), 0)
            self.assertEqual(output.getvalue().count("::warning::No foreign ranking"), 3)
            self.assertFalse((Path(folder) / "tw-foreign-ranking.json").exists())

    def test_legacy_relay_is_optional_but_cannot_be_replaced_or_reintroduced(self):
        entries = self.store.entries(self.seed)
        legacy = gb.git("hash-object", "-w", "--stdin", data=gb.RELAY_BODY).decode().strip()
        self.store.validate({**entries, gb.RELAY: ("100644", legacy)})
        with self.assertRaisesRegex(ValueError, "Changed legacy Pages relay"):
            self.store.validate({**entries, gb.RELAY: entries["docs/atlas/index.html"]})
        self.write("docs/report/data-status.json", b'{"status":"ok"}')
        self.store.publish("status")
        self.assertNotIn(gb.RELAY, self.store.entries(self.remote("generated")))

    def test_conservative_pe_reserves_before_reports_and_assembles_partial_results(self):
        budget = "docs/report/conservative-pe-budget.json"
        report = "docs/report/conservative-pe/AAPL.json"
        budget_bytes = b'{"day":"2026-11-28","used":2,"providers":{},"windows":{},"attempted":{}}'
        self.write(budget, budget_bytes)
        self.write("docs/internal-private.txt", b"unrelated local file")
        self.store.publish("conservativePeAiBudget")
        budget_tip = self.remote("generated")
        self.assertEqual(self.body(budget_tip, budget), budget_bytes)
        self.assertNotIn(report, self.store.entries(budget_tip))

        self.write(report, b'{"version":1,"symbol":"AAPL"}')
        # Multiple budget commits in the same restore must not conflict with our own prior commit
        # or accidentally publish/discard the pending report.
        budget_bytes = b'{"day":"2026-11-28","used":2,"providers":{"gemini-flash":1},"windows":{},"attempted":{}}'
        self.write(budget, budget_bytes)
        self.store.publish("conservativePeAiBudget")
        self.assertNotIn(report, self.store.entries(self.remote("generated")))
        self.assertEqual(self.body(self.remote("generated"), budget), budget_bytes)
        self.store.publish("conservativePeAi")
        tip = self.remote("generated")
        self.assertEqual(self.body(tip, budget), budget_bytes)
        self.assertEqual(self.remote("main"), self.base)
        self.assertNotIn("docs/internal-private.txt", self.store.entries(tip))
        assembled = Path(self.temp.name) / "site"
        self.store.assemble(self.base, tip, assembled)
        self.assertEqual((assembled / "report/conservative-pe/AAPL.json").read_bytes(), self.body(tip, report))
        self.assertEqual((assembled / "report/conservative-pe-budget.json").read_bytes(), budget_bytes)
        self.assertFalse((assembled / "internal-private.txt").exists())

    def test_world_candle_records_stay_on_main_and_report_is_overwritten_on_generated(self):
        self.write("data/world/CMD-WTI.csv", b"Date,Open,High,Low,Close,Volume\n2026-10-21,1,3,0,2,100\n")
        self.write("docs/report/research/world-assets.json", b'{"version":1}')
        self.store.publish("research")
        main, generated = self.remote("main"), self.remote("generated")
        self.assertIn("data/world/CMD-WTI.csv", self.store.entries(main))
        self.assertNotIn("data/world/CMD-WTI.csv", self.store.entries(generated))
        self.assertEqual(self.body(generated, "docs/report/research/world-assets.json"), b'{"version":1}')

    def test_warning_forward_log_concurrent_append_is_durable_and_union_is_lossless(self):
        import market_warnings_log as log
        blank = {field: "" for field in log.FIELDS}
        a = {**blank, "asOf": "2026-11-04", "market": "tw"}
        b = {**blank, "asOf": "2026-11-05", "market": "tw"}
        remote = self.store.entries(self.base)
        remote[log.PATH] = ("100644", gb.git("hash-object", "-w", "--stdin", data=log.encode([a], True)).decode().strip())
        tip = self.store.commit(self.store.tree(remote), "Concurrent observation", self.base)
        self.git("push", "origin", tip + ":refs/heads/main")
        self.write(log.PATH, log.encode([a, b], True))
        self.write("docs/report/market-warnings.json", b'{"version":1}')
        self.store.publish("universe")
        main = self.remote("main")
        self.assertEqual(log.read_rows(self.body(main, log.PATH)), [a, b])
        self.assertNotIn(log.PATH, self.store.entries(self.remote("generated")))
        self.assertEqual(self.body(self.remote("generated"), "docs/report/market-warnings.json"), b'{"version":1}')
        self.assertEqual(self.body(self.base, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.store.publish("universe")
        self.assertEqual(log.read_rows(self.body(self.remote("main"), log.PATH)), [a, b])

    def test_warning_log_rewrite_and_delete_are_rejected_before_publish(self):
        import market_warnings_log as log
        row = {field: "" for field in log.FIELDS}
        row.update(asOf="2026-11-04", market="tw")
        self.write(log.PATH, log.encode([row], True))
        self.store.publish("universe")
        baseline = self.remote("main")
        self.write(log.PATH, log.encode([{**row, "warning_level": "3"}], True))
        with self.assertRaisesRegex(ValueError, "append-only"):
            self.store.publish_one("main", baseline, [log.PATH], "Forbidden rewrite")
        Path(log.PATH).unlink()
        with self.assertRaisesRegex(ValueError, "append-only"):
            self.store.publish_one("main", baseline, [log.PATH], "Forbidden delete")
        self.assertEqual(self.remote("main"), baseline)

    def test_publish_only_owned_changes_preserves_main_index_and_records(self):
        self.write("docs/report/latest.json", b"new latest")
        self.write("docs/report/trending-stocks.json", b'{"symbols":["NVDA","AAPL"]}')
        self.write("docs/report/financials/AAPL.json", b"must not leak")
        self.write("docs/report/research/sec/US.json", b"other owner's edit")
        self.git("add", "code.py")
        index_before = self.git("write-tree")
        self.store.publish("daily")
        tip = self.remote("generated")
        self.assertEqual(self.body(tip, "docs/report/latest.json"), b"new latest")
        self.assertEqual(self.body(tip, "docs/report/trending-stocks.json"), b'{"symbols":["NVDA","AAPL"]}')
        self.assertEqual(self.body(tip, "docs/report/research/sec/US.json"), self.files["docs/report/research/sec/US.json"])
        self.assertEqual(self.remote("main"), self.base)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git("write-tree"), index_before)
        with tempfile.TemporaryDirectory() as directory:
            self.store.assemble(self.base, tip, Path(directory) / "site")
            self.assertEqual((Path(directory) / "site/report/trending-stocks.json").read_bytes(), b'{"symbols":["NVDA","AAPL"]}')

    def test_older_data_date_never_replaces_newer_published_output(self):
        self.write("docs/report/themes-tw.json", b'{"asOf":"2026-12-04","themes":["new"]}')
        self.store.publish("themes")
        newer = self.remote("generated")
        self.assertEqual(self.body(newer, "docs/report/themes-tw.json"), b'{"asOf":"2026-12-04","themes":["new"]}')
        self.store.state.write_text(json.dumps({"generated": newer, "main": self.base}))
        # A later rerun read yesterday's session from a lagging upstream.
        self.write("docs/report/themes-tw.json", b'{"asOf":"2026-12-03","themes":["old"]}')
        self.write("docs/report/latest.json", b'{"reportDate":"2026-12-05"}')
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertFalse(self.store.publish_one("generated", newer, ["docs/report/themes-tw.json"], "rerun"))
        self.assertIn("::warning::Kept published docs/report/themes-tw.json: asOf 2026-12-03 is older", output.getvalue())
        self.assertEqual(self.body(self.remote("generated"), "docs/report/themes-tw.json"),
                         b'{"asOf":"2026-12-04","themes":["new"]}')
        # Same-day refreshes and newer sessions still publish; undated files are unaffected.
        self.write("docs/report/themes-tw.json", b'{"asOf":"2026-12-04","themes":["refreshed"]}')
        self.store.publish_one("generated", newer, ["docs/report/themes-tw.json"], "same day")
        self.assertEqual(self.body(self.remote("generated"), "docs/report/themes-tw.json"),
                         b'{"asOf":"2026-12-04","themes":["refreshed"]}')
        undated = self.store.entries(newer)["docs/report/rates.json"][1]
        self.assertIsNone(gb.date_regression(undated, undated))

    def test_status_owner_preserves_concurrent_daily_and_all_permanent_records(self):
        # Status began at the seed; daily publishes after its read snapshot.
        self.write("docs/report/latest.json", b'{"reportDate":"2026-10-28"}')
        self.store.publish("daily")
        self.write("data/AAPL.csv", b"unrelated local edit must not be published")
        self.write("docs/report/financials/AAPL.json", b"unrelated financial edit")
        self.write("docs/report/data-status.json", b'{"version":1,"sources":[]}')
        status_log = "docs/report/data-status-history.jsonl"
        self.write(status_log, b'{"observedAt":"2026-10-28T00:00:00Z"}\n')
        self.write("docs/report/industry-rotation.json", b'{"version":1,"markets":{}}')
        history = "docs/report/screener-history/TW-2026-10-28.json"
        self.write(history, b'{"version":1,"dataDate":"2026-10-28"}')
        self.write("docs/report/screener-history/index.json", b'{"version":1}')
        self.store.publish("status")
        generated = self.remote("generated")
        self.assertEqual(self.remote("main"), self.base)
        self.assertEqual(self.body(generated, "docs/report/latest.json"), b'{"reportDate":"2026-10-28"}')
        self.assertEqual(self.body(generated, history), b'{"version":1,"dataDate":"2026-10-28"}')
        self.assertEqual(self.body(generated, status_log), b'{"observedAt":"2026-10-28T00:00:00Z"}\n')
        self.assertNotIn("data/AAPL.csv", self.store.entries(generated))
        self.assertEqual(self.body(self.base, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.assertEqual(self.body(self.base, "docs/report/financials/AAPL.json"), self.files["docs/report/financials/AAPL.json"])
        # Snapshots are derived outputs: pruning an old date publishes a deletion.
        self.store.restore()
        self.assertTrue(Path(status_log).is_file())
        self.write(status_log, b'{"observedAt":"2026-11-27T00:00:00Z"}\n')
        Path(history).unlink()
        self.store.publish("status")
        self.assertNotIn(history, self.store.entries(self.remote("generated")))
        self.assertEqual(self.body(self.remote("generated"), status_log), b'{"observedAt":"2026-11-27T00:00:00Z"}\n')

    def test_status_rollout_marker_and_v2_shard_are_restored_and_append_only(self):
        marker = "docs/report/signal-ledger-meta/ambush-v2.json"
        shard = "docs/report/signal-ledger/US-2026-12-01-ambush-v2.json"
        records = {marker: b'{"US":"2026-12-01","TW":"2026-12-02"}', shard: b'{"rows":[]}'}
        for path, payload in records.items():
            self.write(path, payload)
        self.store.publish("status")
        stored = self.remote("generated")
        self.assertEqual(self.remote("main"), self.base)
        for path, payload in records.items():
            self.assertEqual(self.git("show", stored + ":" + path).encode(), payload)
            Path(path).unlink()
        self.store.restore()
        for path, payload in records.items():
            self.assertEqual(Path(path).read_bytes(), payload)
            Path(path).write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, "append-only"):
                self.store.publish("status")
            Path(path).write_bytes(payload)
        self.assertEqual(self.remote("generated"), stored)

    def test_pr2_removes_only_outputs_and_new_csv_stays_on_main(self):
        # Simulate PR2: remove only moved paths from main, keep all old history.
        for path in self.store.entries(self.base):
            if self.store.moved(path):
                self.git("rm", "--", path)
        self.git("commit", "-m", "PR2 remove current generated copies")
        self.git("push", "origin", "HEAD:main")
        self.store.restore()
        Path("docs/atlas/assets/old.js").unlink()
        self.write("docs/atlas/assets/new.js", b"new bundle")
        self.store.publish("atlas")
        self.write("data/NEW.csv", b"Date,Close\n2026-10-22,2")
        self.store.publish("daily")
        generated = self.remote("generated")
        self.assertNotIn("docs/atlas/assets/old.js", self.store.entries(generated))
        self.assertIn("docs/atlas/assets/new.js", self.store.entries(generated))
        self.assertNotIn("data/NEW.csv", self.store.entries(generated))
        main = self.remote("main")
        self.assertEqual(self.body(main, "data/NEW.csv"), b"Date,Close\n2026-10-22,2")
        self.assertEqual(self.body(main, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.assertEqual(self.body(self.base, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        with tempfile.TemporaryDirectory() as t:
            target = Path(t) / "site"
            self.store.assemble("HEAD", generated, target)
            self.assertEqual((target / "report/financials/AAPL.json").read_bytes(), b'{"eps":1}')
            self.assertEqual((target / "index.html").read_bytes(), self.files["docs/index.html"])

    def test_daily_preserves_main_csvs_during_restore_and_publishes_k_line_history(self):
        new = self.files["data/AAPL.csv"] + b"2026-10-22,2\n"
        self.write("data/AAPL.csv", new)
        self.store.restore()
        self.assertEqual(Path("data/AAPL.csv").read_bytes(), new)
        self.store.publish("daily")
        main = self.remote("main")
        self.assertEqual(self.body(main, "data/AAPL.csv"), new)
        self.assertEqual(self.body(self.base, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.assertEqual(self.git("merge-base", self.base, main), self.base)
        self.assertNotIn("data/AAPL.csv", self.store.entries(self.remote("generated")))

    def test_daily_refuses_to_publish_csv_deletions(self):
        Path("data/AAPL.csv").unlink()
        with self.assertRaisesRegex(ValueError, "Refusing to delete owner-retained K-line"):
            self.store.publish("daily")
        self.assertEqual(self.remote("main"), self.base)

    def test_legacy_main_publisher_keeps_committing_csvs_with_switch_off(self):
        function = next(n for n in ast.parse((REPO / "git_publish.py").read_text(encoding="utf-8-sig")).body
                        if isinstance(n, ast.FunctionDef) and n.name == "push_report_to_github")

        def run_git_command(command):
            # Use the isolated repo identity, without touching the user's global config.
            if command[:2] == ["git", "config"]:
                return 0
            return subprocess.run(command, capture_output=True).returncode

        namespace = {"os": os, "subprocess": subprocess, "run_git_command": run_git_command}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "git_publish.py", "exec"), namespace)
        self.git("branch", "--set-upstream-to=origin/main", "main")
        self.write("data/AAPL.csv", b"updated retained K-line")
        with patch.dict(os.environ, {"GENERATED_BRANCH_MODE": ""}):
            self.assertTrue(namespace["push_report_to_github"]())
        main = self.remote("main")
        self.assertEqual(self.body(main, "data/AAPL.csv"), b"updated retained K-line")
        self.assertEqual(self.body(self.base, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.assertEqual(self.remote("generated"), self.seed)

    def test_legacy_universe_workflow_commits_archives_with_switch_off(self):
        import market_warnings_log as log
        self.write("scripts/market_warnings_log.py", (REPO / "scripts/market_warnings_log.py").read_bytes())
        row = {field: "" for field in log.FIELDS}
        row.update(asOf="2026-10-22", market="tw")
        forward = log.encode([row], True)
        self.write(log.PATH, forward)
        snapshot = "docs/report/breakouts-archive/2026-10-22.json"
        self.write(snapshot, b"immutable full-market snapshot")
        self.write("docs/report/breakouts.json", b"current full-market snapshot")
        self.git("branch", "--set-upstream-to=origin/main", "main")
        workflow = (REPO / ".github/workflows/universe-full.yml").read_text()
        block = workflow.split("      - name: Commit and Push changes\n", 1)[1]
        script = textwrap.dedent(block.split("        run: |\n", 1)[1])
        with patch.dict(os.environ, {"GENERATED_BRANCH_MODE": ""}):
            subprocess.run(["bash", "-e", "-c", script], check=True, capture_output=True)
        self.assertEqual(self.body(self.remote("main"), snapshot), b"immutable full-market snapshot")
        self.assertEqual(self.body(self.remote("main"), log.PATH), forward)
        self.assertEqual(self.remote("generated"), self.seed)

    def test_universe_publish_without_breakout_changes_preserves_all_three_outputs(self):
        files = {
            'docs/report/breakouts.json': b'{"asOf":"2026-10-22","markets":{}}',
            'docs/report/breakouts-history.json': b'{"version":1,"snapshots":[]}',
            'docs/report/breakouts-archive/2026-10-22.json': b'{"asOf":"2026-10-22"}',
        }
        for path, content in files.items():
            self.write(path, content)
        self.store.publish('universe')
        tip = self.remote('generated')
        self.write('docs/report/breadth.json', b'{"market":"updated without breakouts"}')
        self.store.publish('universe')
        newer = self.remote('generated')
        self.assertNotEqual(tip, newer)
        for path, content in files.items():
            self.assertEqual(self.body(newer, path), content)
        self.store.publish('universe')
        self.assertEqual(self.remote('generated'), newer)

    def test_legacy_universe_commit_with_no_changes_succeeds(self):
        import textwrap
        self.write('scripts/market_warnings_log.py', (REPO / 'scripts/market_warnings_log.py').read_bytes())
        self.git('branch', '--set-upstream-to=origin/main', 'main')
        old = self.remote('main')
        workflow = (REPO / '.github/workflows/universe-full.yml').read_text()
        block = workflow.split('      - name: Commit and Push changes\n', 1)[1]
        command = textwrap.dedent(block.split('        run: |\n', 1)[1])
        with patch.dict(os.environ, {'GENERATED_BRANCH_MODE': ''}):
            subprocess.run(['bash', '-e', '-c', command], check=True, capture_output=True)
        self.assertEqual(self.remote('main'), old)

    def test_archive_snapshots_are_append_only_and_survive_daily_squash(self):
        old = "docs/report/breakouts-archive/2026-09-01.json"
        new = "docs/report/breakouts-archive/2026-10-22.json"
        self.write(new, b"new immutable snapshot")
        self.store.publish("universe")
        self.store.squash()
        tip = self.remote("generated")
        self.assertEqual(self.body(tip, old), self.files[old])
        self.assertEqual(self.body(tip, new), b"new immutable snapshot")
        for content in (b"rewritten old snapshot", None):
            with self.subTest(content=content):
                if content is None:
                    Path(old).unlink()
                else:
                    self.write(old, content)
                with self.assertRaisesRegex(ValueError, "append-only"):
                    self.store.publish("universe")
                self.assertEqual(self.remote("generated"), tip)

    def test_restore_refuses_to_remove_or_rewrite_local_archives(self):
        old = "docs/report/breakouts-archive/2026-09-01.json"
        mtime = Path(old).stat().st_mtime_ns
        self.store.restore()
        self.assertEqual(Path(old).stat().st_mtime_ns, mtime)
        self.write(old, b"different archive bytes")
        with self.assertRaisesRegex(ValueError, "Refusing to delete or rewrite an archived"):
            self.store.restore()
        self.assertEqual(Path(old).read_bytes(), b"different archive bytes")
        self.write(old, self.files[old])
        new = "docs/report/breakouts-archive/2026-10-22.json"
        self.write(new, b"not on generated yet")
        with self.assertRaisesRegex(ValueError, "Refusing to delete or rewrite an archived"):
            self.store.restore()
        self.assertTrue(Path(new).is_file())

    def test_financials_split_to_main_and_generated(self):
        self.write("docs/report/financials/AAPL.json", b"new permanent eps")
        self.write("docs/report/growth.json", b"new derived growth")
        self.store.publish("financials")
        main = self.remote("main")
        generated = self.remote("generated")
        self.assertEqual(self.body(main, "docs/report/financials/AAPL.json"), b"new permanent eps")
        self.assertEqual(self.body(main, "docs/report/growth.json"), self.files["docs/report/growth.json"])
        self.assertEqual(self.body(generated, "docs/report/growth.json"), b"new derived growth")
        self.assertNotIn("docs/report/financials/AAPL.json", self.store.entries(generated))
        self.assertEqual(self.git("merge-base", self.base, main), self.base)

    def test_fetch_rebase_retry_keeps_other_owner_after_push_race(self):
        self.write("docs/report/latest.json", b"daily update")
        original_run = subprocess.run
        raced = False

        def race(command, **kwargs):
            nonlocal raced
            if command[:3] == ["git", "push", "origin"] and not raced:
                raced = True
                entries = self.store.entries(self.seed)
                sha = gb.git(
                    "hash-object", "-w", "--stdin", data=b"concurrent research").decode().strip()
                entries["docs/report/research/volume.json"] = ("100644", sha)
                concurrent = self.store.commit(self.store.tree(entries), "other owner", self.seed)
                original_run(["git", "push", "origin", concurrent + ":refs/heads/generated"], check=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return original_run(command, **kwargs)

        with patch.object(gb.subprocess, "run", side_effect=race), patch.object(gb.time, "sleep"):
            self.store.publish("daily")
        self.assertTrue(raced)
        tip = self.remote("generated")
        self.assertEqual(self.body(tip, "docs/report/latest.json"), b"daily update")
        self.assertEqual(self.body(tip, "docs/report/research/volume.json"), b"concurrent research")

    @staticmethod
    def journal_event(identity):
        return dict(id=identity, loggedAt=JOURNAL_LOGGED_AT, symbol=identity,
                    date="2026-10-23", status="corrected", reason="test correction")

    def journal(self, *identities):
        return dict(version=1, quarantined=[], events=[self.journal_event(i) for i in identities])

    def concurrent_main(self, changes):
        head = self.remote("main")
        entries = self.store.entries(head)
        for path, body in changes.items():
            sha = gb.git("hash-object", "-w", "--stdin", data=body).decode().strip()
            entries[path] = ("100644", sha)
        commit = self.store.commit(self.store.tree(entries), "concurrent records", head)
        self.git("push", "origin", commit + ":refs/heads/main")
        return commit

    def test_concurrent_journal_unions_events_and_publishes_daily_csv_and_outputs(self):
        journal = "docs/report/kline-corrections.json"
        self.write(journal, json.dumps(self.journal("SHARED", "DAILY")).encode())
        self.write("data/AAPL.csv", b"daily retained K-lines")
        self.write("docs/report/latest.json", b"daily generated output")
        self.concurrent_main({journal: json.dumps(self.journal("SHARED", "UNIVERSE")).encode()})
        before_head = self.git("rev-parse", "HEAD")
        before_index = gb.git("write-tree")
        self.store.publish("daily")
        merged = json.loads(self.body(self.remote("main"), journal))
        self.assertEqual(sorted(e["id"] for e in merged["events"]), ["DAILY", "SHARED", "UNIVERSE"])
        self.assertEqual(self.body(self.remote("main"), "data/AAPL.csv"), b"daily retained K-lines")
        self.assertEqual(self.body(self.remote("generated"), "docs/report/latest.json"), b"daily generated output")
        self.assertEqual(self.git("rev-parse", "HEAD"), before_head)
        self.assertEqual(gb.git("write-tree"), before_index)
        self.store.publish("daily")  # A rerun must neither lose nor duplicate events.
        self.assertEqual(json.loads(self.body(self.remote("main"), journal)), merged)

    def test_concurrent_split_journals_verify_projection_and_prune_superseded_parts(self):
        prefix = "docs/report/"
        local = self.journal("SHARED", "LOCAL")
        remote = self.journal("SHARED", "REMOTE")
        for logical in (local, remote):
            row = logical["events"][-1]
            row["status"] = "quarantined"
            logical["quarantined"] = [dict(symbol=row["symbol"], date=row["date"], reason=row["reason"])]
        family = gb.journals.pack(local, force=True)
        for name, body in family.items():
            self.write(prefix + name, body)
        old = gb.journals.pack(remote, force=True)
        self.concurrent_main({prefix + name: body for name, body in old.items()})
        self.store.publish("daily")
        tip = self.remote("main")
        merged, split = gb.git_journal(self.store.entries(tip))
        self.assertTrue(split)
        self.assertEqual(sorted(e["id"] for e in merged["events"]), ["LOCAL", "REMOTE", "SHARED"])
        self.assertEqual({q["symbol"] for q in merged["quarantined"]}, {"LOCAL", "REMOTE"})
        shard_paths = {prefix + n for n in old if gb.journals.shard_path(n)}
        self.assertTrue(shard_paths)
        self.assertFalse(shard_paths.intersection(self.store.entries(tip)))
        self.store.publish("daily")
        again, _ = gb.git_journal(self.store.entries(self.remote("main")))
        self.assertEqual(again, merged)

    def test_journal_unions_repeated_push_races_with_bounded_retries(self):
        journal = "docs/report/kline-corrections.json"
        self.write(journal, json.dumps(self.journal("LOCAL")).encode())
        original_run = subprocess.run
        pushes = []

        def racing(command, **kwargs):
            if command[:3] == ["git", "push", "origin"] and command[-1].endswith(":refs/heads/main"):
                pushes.append(command)
                if len(pushes) <= 2:
                    # Use the original runner for this independent writer to avoid
                    # intercepting its push recursively.
                    with patch.object(gb.subprocess, "run", original_run):
                        self.concurrent_main({journal: json.dumps(self.journal("REMOTE1", *(["REMOTE2"] if len(pushes) == 2 else []))).encode()})
            return original_run(command, **kwargs)

        with patch.object(gb.subprocess, "run", side_effect=racing), patch.object(gb.time, "sleep"):
            self.assertTrue(self.store.publish_one("main", self.base, [journal], "daily journal"))
        self.assertEqual(len(pushes), 3)
        self.assertEqual(sorted(e["id"] for e in json.loads(self.body(self.remote("main"), journal))["events"]),
                         ["LOCAL", "REMOTE1", "REMOTE2"])
        self.assertFalse(any("force" in arg for command in pushes for arg in command))

    def test_journal_retry_exhaustion_is_bounded_and_never_force_pushes(self):
        journal = "docs/report/kline-corrections.json"
        self.write(journal, json.dumps(self.journal("LOCAL")).encode())
        original_run = subprocess.run
        attempts = []

        def racing(command, **kwargs):
            if command[:3] == ["git", "push", "origin"] and command[-1].endswith(":refs/heads/main"):
                attempts.append(command)
                with patch.object(gb.subprocess, "run", original_run):
                    self.concurrent_main({journal: json.dumps(self.journal(*(f"REMOTE{i}" for i in range(len(attempts))))).encode()})
            return original_run(command, **kwargs)

        with patch.object(gb.subprocess, "run", side_effect=racing), patch.object(gb.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "five fetch/rebase retries"):
                self.store.publish_one("main", self.base, [journal], "daily journal")
        self.assertEqual(len(attempts), 5)
        self.assertFalse(any("force" in arg for command in attempts for arg in command))
        self.assertEqual(len(json.loads(self.body(self.remote("main"), journal))["events"]), 5)

    def test_invalid_remote_journal_does_not_publish_local_records(self):
        journal = "docs/report/kline-corrections.json"
        self.write(journal, json.dumps(self.journal("LOCAL")).encode())
        self.write("data/AAPL.csv", b"unpublished local record")
        head = self.concurrent_main({journal: b'{"version":2,"events":[],"quarantined":[]}'})
        with self.assertRaisesRegex(ValueError, "Invalid K-line correction log"):
            self.store.publish("daily")
        self.assertEqual(self.remote("main"), head)
        self.assertEqual(self.body(head, "data/AAPL.csv"), self.files["data/AAPL.csv"])

    def test_concurrent_nonjournal_record_still_fails_without_publishing_any_outputs(self):
        journal = "docs/report/kline-corrections.json"
        self.write(journal, json.dumps(self.journal("LOCAL")).encode())
        self.write("data/AAPL.csv", b"stale local CSV")
        self.write("docs/report/latest.json", b"unpublished daily")
        head = self.concurrent_main({journal: json.dumps(self.journal("REMOTE")).encode(),
                                     "data/AAPL.csv": b"concurrent CSV"})
        generated = self.remote("generated")
        with self.assertRaisesRegex(ValueError, "Concurrent same-path.*data/AAPL.csv"):
            self.store.publish("daily")
        self.assertEqual(self.remote("main"), head)
        self.assertEqual(self.remote("generated"), generated)
        self.assertEqual(json.loads(self.body(head, journal)), self.journal("REMOTE"))

    @staticmethod
    def universe(fields, **markets):
        return dict(version=1, generatedAt="2026-10-27T09:00:00+00:00", reportDate="2026-10-26",
                    fields=fields, markets=markets)

    def concurrent_generated(self, changes):
        head = self.remote("generated")
        entries = self.store.entries(head)
        for path, body in changes.items():
            entries[path] = ("100644", gb.git("hash-object", "-w", "--stdin", data=body).decode().strip())
        commit = self.store.commit(self.store.tree(entries), "concurrent universe", head)
        self.git("push", "origin", commit + ":refs/heads/generated")
        return commit

    def test_concurrent_universe_merges_per_market_and_publishes_daily_outputs(self):
        path = "docs/report/universe.json"
        # Daily: its own TW scan (newer, not full) and the restored, older full US market.
        daily = self.universe(["symbol", "close"],
                              TW=dict(asOf="2026-10-27", scope="daily", rows=[["2330.TW", 1]]),
                              US=dict(asOf="2026-10-23", scope="full", rows=[["OLD", 2]]))
        # The full-market job published meanwhile: full TW and newer full US with profile columns.
        full = self.universe(["symbol", "close", "sector"],
                             TW=dict(asOf="2026-10-26", scope="full", rows=[["2330.TW", 3, "半導體"]]),
                             US=dict(asOf="2026-10-26", scope="full", rows=[["NVDA", 4, "Tech"]]))
        full["generatedAt"] = "2026-10-27T09:28:00+00:00"
        self.write(path, json.dumps(daily).encode())
        self.write("docs/report/latest.json", b"daily generated output")
        self.concurrent_generated({path: json.dumps(full).encode()})
        self.store.publish("daily")
        tip = self.remote("generated")
        merged = json.loads(self.body(tip, path))
        self.assertEqual(merged["fields"], ["symbol", "close", "sector"])
        self.assertEqual(merged["markets"]["TW"], dict(asOf="2026-10-26", scope="full", rows=[["2330.TW", 3, "半導體"]]))
        self.assertEqual(merged["markets"]["US"], dict(asOf="2026-10-26", scope="full", rows=[["NVDA", 4, "Tech"]]))
        self.assertEqual(merged["generatedAt"], "2026-10-27T09:28:00+00:00")
        self.assertEqual(self.body(tip, "docs/report/latest.json"), b"daily generated output")
        self.store.publish("daily")  # A rerun converges without another conflict.
        self.assertEqual(json.loads(self.body(self.remote("generated"), path)), merged)

    def test_universe_merge_keeps_newer_market_and_remaps_rows_by_field_name(self):
        remote = self.universe(["symbol", "close", "sector"],
                               TW=dict(asOf="2026-10-22", scope="full", rows=[["2330.TW", 1, "半導體"]]))
        local = self.universe(["close", "symbol"],
                              TW=dict(asOf="2026-10-26", scope="full", rows=[[5, "2317.TW"]]),
                              US=dict(asOf="2026-10-26", scope="daily", rows=[[6, "AAPL"]]))
        local["reportDate"] = "2026-10-27"
        merged = gb.merge_universe(remote, local)
        self.assertEqual(merged["fields"], ["symbol", "close", "sector"])
        self.assertEqual(merged["markets"]["TW"]["rows"], [["2317.TW", 5, None]])
        self.assertEqual(merged["markets"]["US"]["rows"], [["AAPL", 6, None]])
        self.assertEqual(merged["reportDate"], "2026-10-27")
        same_day = self.universe(["symbol"], TW=dict(asOf="2026-10-22", scope="full", rows=[["LOCAL"]]))
        self.assertEqual(gb.merge_universe(remote, same_day)["markets"]["TW"]["rows"], [["2330.TW", 1, "半導體"]])
        for invalid in ({"universe": 1}, dict(version=1, fields=["symbol"], markets={"TW": {"rows": None}})):
            with self.assertRaisesRegex(ValueError, "Invalid universe.json"):
                gb.merge_universe(invalid, local)

    def test_invalid_concurrent_universe_publishes_no_generated_outputs(self):
        path = "docs/report/universe.json"
        self.write(path, json.dumps(self.universe(["symbol"], TW=dict(asOf="2026-10-27", rows=[["A"]]))).encode())
        self.write("docs/report/latest.json", b"unpublished daily")
        head = self.concurrent_generated({path: b'{"universe":2}'})
        with self.assertRaisesRegex(ValueError, "Invalid universe.json"):
            self.store.publish("daily")
        self.assertEqual(self.remote("generated"), head)

    def test_other_generated_conflicts_still_fail_closed(self):
        self.write("docs/report/latest.json", b"local daily")
        head = self.concurrent_generated({"docs/report/latest.json": b"concurrent daily"})
        with self.assertRaisesRegex(ValueError, "Concurrent same-path.*latest.json"):
            self.store.publish("daily")
        self.assertEqual(self.remote("generated"), head)

    def test_concurrent_breadth_calibration_does_not_publish_mixed_rule_bundle(self):
        cal = "docs/report/breadth-us-calibration.json"
        history = "docs/report/breadth-us-history.csv"
        signals = "docs/report/breadth-signals.json"
        paths = (cal, history, signals)
        for path in paths:
            self.write(path, b"previous validated version")
        self.store.publish("universe")
        self.store.restore()
        for path in paths:
            self.write(path, b"candidate automatic calibration")
        competing = self.concurrent_generated({cal: b"another published calibration"})
        with self.assertRaisesRegex(ValueError, "Concurrent same-path.*breadth-us-calibration"):
            self.store.publish("universe")
        self.assertEqual(self.remote("generated"), competing)
        self.assertEqual(self.body(competing, history), b"previous validated version")
        self.assertEqual(self.body(competing, signals), b"previous validated version")
        self.store.restore()
        for path in paths:
            self.write(path, b"fresh complete bundle")
        self.store.publish("universe")
        published = self.remote("generated")
        self.assertEqual(self.git("rev-parse", published + "^"), competing)
        self.assertEqual([self.body(published, path) for path in paths], [b"fresh complete bundle"] * 3)

    def test_breadth_rollout_pins_its_actual_source_and_publishes_only_the_bundle(self):
        inputs, outputs = gb.BREADTH_INPUTS, gb.BREADTH_BUNDLE
        for path in (*inputs, *outputs):
            self.write(path, b"previous verified")
        self.store.publish("universe")
        self.store.restore()
        for path in outputs:
            self.write(path, b"auto rollout")
        self.write("docs/report/market-warnings.json", b"out of rollout scope")
        competing = self.concurrent_generated({inputs[0]: b"later upstream source"})
        with self.assertRaisesRegex(ValueError, "Breadth input or calibration bundle changed"):
            self.store.publish_breadth_rollout()
        self.assertEqual(self.remote("generated"), competing)
        self.assertEqual([self.body(competing, path) for path in outputs], [b"previous verified"] * 3)
        self.store.restore()
        for path in outputs:
            self.write(path, b"fresh rollout")
        self.write("docs/report/market-warnings.json", b"out of rollout scope")
        self.store.publish_breadth_rollout()
        final = self.remote("generated")
        self.assertEqual([self.body(final, path) for path in outputs], [b"fresh rollout"] * 3)
        self.assertNotIn("docs/report/market-warnings.json", self.store.entries(final))

    def exercise_breadth_daily_pair(self, branch):
        calibration, history, signals = gb.BREADTH_BUNDLE
        rule = "test-v1"
        cal_stamp, old_stamp, now = "2026-12-14T03:19:00Z", "2026-12-15T03:19:00Z", "2026-12-16T03:19:00Z"
        old_values = {
            calibration: json.dumps({"generatedAt": cal_stamp, "liquidityRule": rule}).encode(),
            history: b"date,pct20\n2026-12-14,50\n",
            signals: json.dumps({"generatedAt": old_stamp, "markets": {"us": {"asOf": "2026-12-15"}}}).encode(),
        }
        for path, body in old_values.items():
            self.write(path, body)
        if branch == "generated":
            self.store.publish("universe")
            self.store.restore()
            base = self.remote("generated")
        else:
            self.git("add", *old_values)
            self.git("commit", "-m", "bootstrap complete breadth pair")
            self.git("push", "origin", "HEAD:main")
            base = self.remote("main")
        opts = {} if branch == "generated" else {"main_base": base}
        stage = Path(self.temp.name) / "pair"
        new_history = old_values[history] + b"2026-12-15,55\n"
        self.write(stage / Path(history).name, new_history)
        with self.assertRaisesRegex(ValueError, "Incomplete staged"):
            self.store.publish_breadth_daily(stage, **opts)
        self.assertEqual(self.remote(branch), base)

        out = stage / Path(signals).name
        def render(stamp, day, history_bytes):
            receipt = {"liquidityRule": rule, "generatedAt": cal_stamp,
                       "historySha256": hashlib.sha256(history_bytes).hexdigest()}
            return json.dumps({"generatedAt": stamp, "markets": {"us": {"asOf": day, "calibration": receipt}}}).encode()

        self.write(out, render(now, "2026-12-14", new_history))
        with self.assertRaisesRegex(ValueError, "calibration or history receipt"):
            self.store.publish_breadth_daily(stage, **opts)
        stale = old_values[history]
        self.write(stage / Path(history).name, stale)
        self.write(out, render(now, "2026-12-14", stale))
        with self.assertRaisesRegex(ValueError, "partial breadth"):
            self.store.publish_breadth_daily(stage, **opts)
        self.assertEqual(self.remote(branch), base)

        self.write(stage / Path(history).name, new_history)
        new_signal = render(now, "2026-12-15", new_history)
        self.write(out, new_signal)
        self.store.publish_breadth_daily(stage, **opts)
        head = self.remote(branch)
        self.assertEqual(self.git("rev-parse", head + "^"), base)
        self.assertEqual(set(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", head).splitlines()),
                         {history, signals})
        self.assertEqual(self.body(head, history), new_history)
        self.assertEqual(self.body(head, signals), new_signal)
        self.assertEqual(self.body(head, calibration), old_values[calibration])
        with self.assertRaisesRegex(ValueError, "calibration bundle changed"):
            self.store.publish_breadth_daily(stage, **opts)
        self.assertEqual(self.remote(branch), head)

    def test_daily_breadth_pair_is_atomic_on_generated(self):
        self.exercise_breadth_daily_pair("generated")

    def test_daily_breadth_pair_is_atomic_in_legacy_main_mode(self):
        self.exercise_breadth_daily_pair("main")

    def test_storage_helper_and_journal_union_need_only_the_standard_library(self):
        # q4-8k runs a copy of main's helper beside its copied dependency.
        folder = Path(self.temp.name) / "standalone"
        folder.mkdir()
        for name in ("generated_branch.py", "kline_journal.py"):
            (folder / name).write_bytes((REPO / "scripts" / name).read_bytes())
        subprocess.run([sys.executable, "-I", "-S", str(folder / "generated_branch.py"), "--help"],
                       check=True, stdout=subprocess.DEVNULL)

    def test_same_path_conflict_refuses_to_overwrite(self):
        self.write("docs/report/latest.json", b"first run")
        self.store.publish("daily")
        self.write("docs/report/latest.json", b"stale run different result")
        with self.assertRaisesRegex(ValueError, "Concurrent same-path"):
            self.store.publish("daily")

    def test_squash_tree_unchanged_main_history_untouched_and_producer_rebases(self):
        self.write("docs/report/research/volume.json", b"before squash")
        self.store.publish("research")
        old = self.remote("generated")
        self.store.squash()
        tip = self.remote("generated")
        self.assertEqual(self.git("rev-list", "--count", tip), "1")
        self.assertEqual(self.store.entries(old), self.store.entries(tip))
        self.assertEqual(self.remote("main"), self.base)
        self.write("docs/report/latest.json", b"after squash")
        self.store.publish("daily")
        self.assertEqual(self.body(self.remote("generated"), "docs/report/research/volume.json"), b"before squash")

    def test_squash_retries_lease_without_losing_a_racing_update(self):
        original_run = subprocess.run
        raced = False

        def race(command, **kwargs):
            nonlocal raced
            if command[:2] == ["git", "push"] and any("--force-with-lease=" in a for a in command) and not raced:
                raced = True
                entries = self.store.entries(self.seed)
                sha = gb.git("hash-object", "-w", "--stdin", data=b"won race").decode().strip()
                entries["docs/report/latest.json"] = ("100644", sha)
                concurrent = self.store.commit(self.store.tree(entries), "racing writer", self.seed)
                original_run(["git", "push", "origin", concurrent + ":refs/heads/generated"],
                             check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return original_run(command, **kwargs)

        with patch.object(gb.subprocess, "run", side_effect=race), patch.object(gb.time, "sleep"):
            self.store.squash()
        tip = self.remote("generated")
        self.assertTrue(raced)
        self.assertEqual(self.git("rev-list", "--count", tip), "1")
        self.assertEqual(self.body(tip, "docs/report/latest.json"), b"won race")
        self.assertEqual(self.remote("main"), self.base)

    def test_rollback_creates_review_branch_with_latest_outputs_no_production_write(self):
        self.write("docs/report/latest.json", b"latest rollback payload")
        self.store.publish("daily")
        generated_before = self.remote("generated")
        commit = self.store.rollback_branch("rollback/generated-test")
        self.assertEqual(self.body(commit, "docs/report/latest.json"), b"latest rollback payload")
        self.assertEqual(self.body(commit, "docs/report/financials/AAPL.json"), self.files["docs/report/financials/AAPL.json"])
        self.assertEqual(self.body(commit, "data/AAPL.csv"), self.files["data/AAPL.csv"])
        self.assertNotIn(gb.RELAY, self.store.entries(commit))
        self.assertEqual(self.git("merge-base", commit, self.base), self.base)
        self.assertEqual(self.remote("main"), self.base)
        self.assertEqual(self.remote("generated"), generated_before)

    def test_seed_create_only_push_cannot_replace_existing_generated(self):
        with patch("sys.argv", ["generated_branch.py", "--config", str(self.config), "seed", "--push"]):
            with self.assertRaises(subprocess.CalledProcessError):
                gb.main()
        self.assertEqual(self.remote("generated"), self.seed)
        self.assertEqual(self.remote("main"), self.base)

    def test_unsafe_generated_tree_refused_before_restore_or_deploy(self):
        entries = self.store.entries(self.seed)
        entries["docs/report/financials/AAPL.json"] = self.store.entries(self.base)["docs/report/financials/AAPL.json"]
        bad = self.store.commit(self.store.tree(entries), "unsafe snapshot", self.seed)
        with self.assertRaisesRegex(ValueError, "Records/code"):
            self.store.restore(bad)
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaisesRegex(ValueError, "Records/code"):
                self.store.assemble(self.base, bad, Path(t) / "bad")

    def test_switch_unset_is_noop(self):
        for command in ("restore", "squash", "publish"):
            args = ["generated_branch.py", "--config", str(self.config), command]
            if command == "publish":
                args.append("daily")
            with patch.dict(os.environ, {"GENERATED_BRANCH_MODE": ""}), patch("sys.argv", args):
                gb.main()
        self.assertEqual(self.remote("generated"), self.seed)
        self.assertEqual(self.remote("main"), self.base)


def owner_patterns_overlap(left, right):
    """Check the intersection of this config's literal/*/** pattern subset."""
    from functools import lru_cache

    # Storage.matches() allows a wildcard to cross '/' only when the pattern
    # uses **. Other patterns require the literal number of components.
    left_cross, right_cross = "**" in left, "**" in right
    left, right = left.replace("**", "*"), right.replace("**", "*")

    @lru_cache(None)
    def visit(i, j):
        if i == len(left) and j == len(right):
            return True
        l = left[i] if i < len(left) else None
        r = right[j] if j < len(right) else None
        if l == "*" and visit(i + 1, j):
            return True
        if r == "*" and visit(i, j + 1):
            return True
        if l is None or r is None:
            return False
        if l == r == "*":
            return False  # Both may match empty (above); consuming together never advances either.
        if l == "*":
            return (r != "/" or left_cross) and visit(i, j + 1)
        if r == "*":
            return (l != "/" or right_cross) and visit(i + 1, j)
        return l == r and visit(i + 1, j + 1)

    return visit(0, 0)


def shared_owner_violations(config):
    """Audit ownership as configuration, never as permission to merge a write."""
    from itertools import combinations
    from collections import defaultdict
    import re

    errors = []
    actual = {}
    shared = config.get("shared_paths", {})
    for section in ("owners", "records"):
        by_path = defaultdict(set)
        for owner, paths in config[section].items():
            for path in paths:
                if not re.fullmatch(r"[A-Za-z0-9_.+/*-]+", path) or "***" in path:
                    errors.append(f"{section}: unsupported route pattern {path}")
                by_path[path].add(owner)
        for path, other in combinations(sorted(by_path), 2):
            if len(by_path[path] | by_path[other]) > 1 and owner_patterns_overlap(path, other):
                errors.append(f"{section}: intersecting routes {path} and {other} across producers")
        for path, writers in by_path.items():
            if len(writers) < 2:
                continue
            # Reflect existing Storage conflict handling; this table is an
            # audit record, not an input to publish(), and cannot relax it.
            policy = "merge-per-market" if section == "owners" and path == gb.UNIVERSE else (
                "merge-journal" if section == "records" and path in gb.UNION_JOURNALS else "reject")
            actual.setdefault(section, {})[path] = {"writers": sorted(writers), "conflict": policy}
        declared = shared.get(section, {})
        expected = actual.get(section, {})
        for path in sorted(declared.keys() | expected.keys()):
            if declared.get(path) != expected.get(path):
                errors.append(f"{section}: {path}: expected audited writers and strategy {expected.get(path)}")
    return errors


class InventoryTests(unittest.TestCase):
    def test_shared_generated_and_durable_writers_are_explicit(self):
        config = json.loads((REPO / ".github/generated-paths.json").read_text())
        self.assertEqual(shared_owner_violations(config), [])
        self.assertEqual(len(config["shared_paths"]["owners"]), 11)
        self.assertEqual(len(config["shared_paths"]["records"]), 4)

    def test_new_or_stale_declarations_do_not_authorize_overlap(self):
        config = json.loads((REPO / ".github/generated-paths.json").read_text())
        config["owners"]["calendar"].append("docs/report/universe.json")
        config["owners"]["calendar"].append("docs/report/warrants/test.json")
        config["owners"]["calendar"].append("docs/report/*-status.json")
        config["shared_paths"]["owners"]["docs/index.html"]["conflict"] = "merge-per-market"
        config["shared_paths"]["owners"]["docs/report/unknown.json"] = {"writers": ["daily", "atlas"], "conflict": "reject"}
        errors = "\n".join(shared_owner_violations(config))
        for path in ("universe.json", "warrants/test.json", "*-status.json", "docs/index.html", "unknown.json"):
            self.assertIn(path, errors)
        self.assertIn("intersecting routes", errors)

    def test_route_intersection_handles_subtrees_and_filename_suffixes(self):
        self.assertTrue(owner_patterns_overlap("docs/report/*-status.json", "docs/report/data-*.json"))
        self.assertTrue(owner_patterns_overlap("docs/report/financials/**", "docs/report/financials/sub/*.json"))
        self.assertFalse(owner_patterns_overlap("data/*.csv", "data/world/*.csv"))
        self.assertFalse(owner_patterns_overlap("docs/report/rates.json", "docs/report/rates-history.json"))

    def test_main_tracks_only_frozen_pngs_and_ignore_rules_protect_records(self):
        import csv
        config = json.loads((REPO / ".github/generated-paths.json").read_text())
        owners = [p for paths in config["owners"].values() for p in paths]
        frozen = {"docs/wsj.png", "docs/barrons.png"}
        tracked = set(subprocess.check_output(
            ["git", "ls-files", "-z"], cwd=REPO).decode().split("\0")) - {""}
        self.assertEqual({p for p in tracked if gb.matches(p, owners)}, frozen)
        with (REPO / "operations/generated-path-inventory.tsv").open() as f:
            records = {r["path"] for r in csv.DictReader(f, delimiter="\t")
                       if r["classification"] == "record"}
        self.assertLessEqual(records, tracked)
        records.update(p for p in tracked if p.startswith(("data/", "tests/fixtures/", "atlas/tests/fixtures/")))
        records.update(p.replace("**", "future/record.json").replace("*", "future")
                       for paths in config["records"].values() for p in paths)
        records.update({"data/world/FUTURE.csv", "docs/report/fundamentals/q4-8k-state.json"})
        outputs = {p.replace("**", "future/output.json").replace("*", "future") for p in owners} - frozen
        candidates = sorted(records | outputs | frozen)
        result = subprocess.run(["git", "check-ignore", "--no-index", "--stdin", "-z"],
                                cwd=REPO, input=("\0".join(candidates) + "\0").encode(),
                                capture_output=True, check=False)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        ignored = set(result.stdout.decode().split("\0")) - {""}
        self.assertLessEqual(outputs, ignored)
        self.assertFalse(ignored & (records | frozen), ignored & (records | frozen))

    def test_all_inventory_classifications_agree_with_allowlist(self):
        import csv
        store = gb.Storage(REPO / ".github/generated-paths.json")
        with (REPO / "operations/generated-path-inventory.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(len(rows), len({r["path"] for r in rows}))
        for row in rows:
            expected = "regenerated" if store.moved(row["path"]) else "record"
            self.assertEqual(row["classification"], expected, row["path"])
            self.assertTrue(row["reason"])
            if row["path"].startswith("data/"):
                self.assertEqual(row["reason"], "owner-retained K-line history")
        baseline = json.loads((REPO / "operations/generated-baseline.json").read_text())
        self.assertEqual(len(rows), baseline["inventory_files"])
        self.assertEqual(sum(r["classification"] == "regenerated" for r in rows), baseline["regenerated_files"])
        self.assertEqual(sum(r["classification"] == "record" for r in rows), baseline["record_files"])

    def test_main_embedded_publisher_cannot_push_when_switch_is_enabled(self):
        # Execute the actual publisher without importing main's network clients.
        import ast
        tree = ast.parse((REPO / "git_publish.py").read_text(encoding="utf-8-sig"))
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "push_report_to_github")
        sentinel = RuntimeError("legacy git path reached")
        namespace = {"os": os, "run_git_command": lambda *a: (_ for _ in ()).throw(sentinel)}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "git_publish.py", "exec"), namespace)
        with patch.dict(os.environ, {"GENERATED_BRANCH_MODE": "1"}):
            self.assertTrue(namespace["push_report_to_github"]())
        with patch.dict(os.environ, {"GENERATED_BRANCH_MODE": ""}):
            with self.assertRaisesRegex(RuntimeError, "legacy git path"):
                namespace["push_report_to_github"]()


if __name__ == "__main__":
    unittest.main()
