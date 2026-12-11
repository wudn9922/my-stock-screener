"""Offline Git and artifact contracts; no public workflow or provider calls."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ci_input_snapshot as snapshot
from generated_branch import CONFIG, RELAY, RELAY_BODY, Storage


@contextmanager
def in_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args], stderr=subprocess.PIPE).decode().strip()


def write(root, path, body):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(body)


class InputSnapshotTest(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.remote = self.root / "remote.git"
        self.remote.mkdir()
        git(self.remote, "init", "--bare", "--initial-branch=main")
        self.pr = self.root / "pr"
        self.pr.mkdir()
        git(self.pr, "init", "--initial-branch=main")
        git(self.pr, "config", "user.name", "Offline Test")
        git(self.pr, "config", "user.email", "test@example.invalid")
        git(self.pr, "remote", "add", "origin", str(self.remote))
        write(self.pr, ".github/generated-paths.json", CONFIG.read_bytes())
        write(self.pr, "data/world/CMD-WTI.csv", b"pr records\n")
        write(self.pr, "docs/report/latest.json", b"precutover stale\n")
        write(self.pr, "docs/report/market-closures.json", b"deleted on generated\n")
        write(self.pr, "docs/report/fundamentals/tw.json", b"durable baseline\n")
        for name in ("docs/report/series/stale.json", "docs/report/screener-history/stale.json",
                     "docs/report/conservative-pe/stale.json", "docs/report/warrants/stale.json",
                     "docs/report/extended-quotes/stale.json", "docs/report/ma-selector/stale.json",
                     "docs/atlas/stale.js", "docs/report/research/stale.txt"):
            write(self.pr, name, b"stale generated entry\n")
        write(self.pr, "docs/report/financials/untouched.json", b"durable main records\n")
        git(self.pr, "add", ".")
        git(self.pr, "commit", "-m", "immutable PR base")
        self.base = git(self.pr, "rev-parse", "HEAD")
        git(self.pr, "push", "origin", "main")

    def change_pr(self, world=False):
        if world:
            write(self.pr, "data/world/CMD-WTI.csv", b"PR intentionally modified records\n")
        write(self.pr, "docs/report/fundamentals/tw.json", b"PR financial overlay\n")
        git(self.pr, "add", ".")
        git(self.pr, "commit", "-m", "PR changes a fixture")

    def public_main_after_base(self, world=b"later paired main\n"):
        later = self.root / "later"
        git(self.root, "clone", str(self.remote), str(later))
        git(later, "config", "user.name", "Offline Test")
        git(later, "config", "user.email", "test@example.invalid")
        write(later, "data/world/CMD-WTI.csv", world)
        git(later, "add", "data/world")
        git(later, "commit", "-m", "main publishes new paired records")
        git(later, "push", "origin", "main")
        return git(later, "rev-parse", "HEAD")

    def generated(self, world=b"pr records\n", latest=b"exact generated\n", archive=False):
        world_hash = hashlib.sha256(world).hexdigest()
        files = {
            RELAY: RELAY_BODY,
            "docs/report/latest.json": latest,
            "docs/report/research/world-assets.json": json.dumps({
                "version": 1, "series": {"crude": {"symbol": "CMD-WTI", "csvSha256": world_hash}},
            }).encode(),
            "docs/report/research/volume/tw.jsonl": b"keep complete research bytes\n",
            "docs/report/fundamentals/tw.json": b"exact generated fundamentals\n",
            "docs/report/conservative-pe-budget.json": b"excluded budget totals\n",
            "docs/atlas/index.html": b"excluded production code\n",
            "docs/news/example.jpg": b"excluded screenshot\n",
            "docs/report/research/format.txt": b"old reader restores even non-JSON sources\n",
            "docs/report/research/candles/GC=F.json": b"commodity fixture filename with equal sign\n",
            "docs/report/series/actual.json": b"series\n",
            "docs/report/screener-history/actual.json": b"screener history\n",
            "docs/report/conservative-pe/actual.json": b"conservative PE\n",
            "docs/report/warrants/actual.json": b"warrants\n",
            "docs/report/extended-quotes/actual.json": b"extended quotes\n",
            "docs/report/ma-selector/actual.json": b"MA selector\n",
            "docs/atlas/startup.js": b"deployed executable byte test\n",
            "docs/index.html": b"generated public index\n",
            "docs/news/state.json": b"news state\n",
            ".cache/stock-digest-state.json": b"state\n",
        }
        if archive:
            files["docs/report/signal-ledger/US-2026-12-04-daily-scan-v1.json"] = b"stable\n"
            files["docs/report/signal-ledger/US-2026-12-03-daily-scan-v1.json"] = b"growing ledger " * 8192
            files["docs/report/breakouts-archive/2026-12-04.json"] = b"growing archive " * 8192
        with in_directory(self.pr):
            store = Storage()
            entries = {path: ("100755" if path.endswith("startup.js") else "100644",
                              snapshot.git("hash-object", "-w", "--stdin", data=raw).decode().strip())
                       for path, raw in files.items()}
            sha = store.commit(store.tree(entries), "public test data")
        git(self.pr, "push", "--force", "origin", f"{sha}:refs/heads/generated")
        return sha

    def capture(self):
        artifacts = self.root / "artifacts"
        with in_directory(self.pr):
            snapshot.capture(self.base, artifacts)
        return artifacts

    def restore(self, artifacts, world=True, fixtures_only=False, work=None, overlay=True):
        work = work or self.pr
        with in_directory(work):
            parts = ["shared", "world"] if world else ["shared"]
            snap, world = [artifacts / f"{name}.zip" for name in parts], work / ".local-world"
            snapshot.restore(self.base, snap, world if len(parts) == 2 else None, fixtures_only=fixtures_only)
            if overlay and not fixtures_only:
                snapshot.overlay(self.base)

    def test_one_envelope_replays_after_forced_squash_without_generated_objects(self):
        self.change_pr()
        world_main = self.public_main_after_base()
        pinned = self.generated(world=b"later paired main\n")
        artifacts = self.capture()
        self.restore(artifacts)
        self.assertEqual((self.pr / "docs/report/research/volume/tw.jsonl").read_bytes(), b"keep complete research bytes\n")
        self.generated(latest=b"moved generated after snapshot\n", world=b"later paired main\n")
        git(self.remote, "reflog", "expire", "--expire=now", "--all")
        git(self.remote, "gc", "--prune=now")
        with self.assertRaises(subprocess.CalledProcessError):
            git(self.remote, "cat-file", "-t", pinned)

        # Fresh isolated copy of only the PR, with no ability to fetch the old ref
        # or silently use the newer one. All replay uses immutable artifact bytes.
        replay = self.root / "replay"
        git(self.root, "clone", "-b", "main", "--single-branch", str(self.pr), str(replay))
        git(replay, "remote", "remove", "origin")
        with self.assertRaises(subprocess.CalledProcessError):
            git(replay, "cat-file", "-t", pinned)
        self.restore(artifacts, fixtures_only=True, work=replay)
        self.assertEqual((replay / "docs/report/latest.json").read_bytes(), b"exact generated\n")
        self.assertEqual((replay / "docs/report/fundamentals/tw.json").read_bytes(), b"PR financial overlay\n")
        self.assertTrue((replay / snapshot.WORLD_INDEX).is_file())
        self.assertFalse((replay / "docs/report/research/volume/tw.jsonl").exists())
        with self.assertRaisesRegex(ValueError, "Pinned generated commit .* unavailable"):
            self.restore(artifacts, world=False, work=replay)
        self.assertEqual((replay / ".local-world/CMD-WTI.csv").read_bytes(), b"later paired main\n")
        # Offline replay intentionally cannot claim stale-file or full restore parity.
        self.assertTrue((replay / "docs/report/market-closures.json").exists())
        with zipfile.ZipFile(artifacts / "shared.zip") as shared, zipfile.ZipFile(artifacts / "world.zip") as full:
            shared_record, full_record = [json.loads(z.read(snapshot.MANIFEST))["provenance"] for z in (shared, full)]
            self.assertEqual(shared_record, full_record)
            self.assertEqual(full_record["generated"], pinned)
            self.assertEqual(full_record["worldRecords"], world_main)
            self.assertEqual(full_record["main"], world_main)
            combined = shared.namelist() + full.namelist()
            self.assertNotIn("docs/report/conservative-pe-budget.json", combined)
            self.assertNotIn("docs/atlas/index.html", combined)
            self.assertNotIn("docs/news/example.jpg", combined)
            self.assertNotIn("docs/report/research/format.txt", combined)
            self.assertIn("docs/report/research/candles/GC=F.json", combined)
            self.assertNotIn("docs/report/research/volume/tw.jsonl", shared.namelist())

    def test_shared_only_consumer_restores_full_tree_but_keeps_intentional_world_pr(self):
        self.change_pr(world=True)
        self.generated(world=b"would not match needlessly\n")
        artifacts = self.capture()
        self.restore(artifacts, world=False)
        self.assertEqual((self.pr / "docs/report/latest.json").read_bytes(), b"exact generated\n")
        self.assertEqual((self.pr / "docs/report/research/volume/tw.jsonl").read_bytes(), b"keep complete research bytes\n")
        self.assertFalse((self.pr / ".local-world").exists())
        self.assertEqual((self.pr / "data/world/CMD-WTI.csv").read_bytes(), b"PR intentionally modified records\n")

    def test_full_restore_matches_legacy_modes_deletes_and_unbounded_histories(self):
        pinned = self.generated(archive=True)
        with patch.dict(snapshot.LIMITS, shared=1024):
            artifacts = self.capture()
        baseline = self.root / "legacy"
        git(self.root, "clone", "-b", "main", "--single-branch", str(self.pr), str(baseline))
        git(baseline, "remote", "set-url", "origin", str(self.remote))
        git(baseline, "fetch", "origin", pinned)
        with in_directory(baseline):
            legacy = Storage()
            legacy.restore(pinned)
            expected_state = legacy.state.read_bytes()
        self.restore(artifacts, world=False, overlay=False)
        def output_tree(root):
            return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mode & 0o777)
                    for directory in ("docs", ".cache") for p in (root / directory).rglob("*") if p.is_file()}
        actual_tree = output_tree(self.pr)
        self.assertEqual(actual_tree, output_tree(baseline))
        self.assertEqual((self.pr / ".git/generated-state.json").read_bytes(), expected_state)
        self.assertFalse(any(name.endswith(("stale.json", "stale.js", "stale.txt")) for name in actual_tree))
        self.assertEqual(actual_tree["docs/atlas/startup.js"][1], 0o755)
        self.assertIn("docs/report/financials/untouched.json", actual_tree)
        with zipfile.ZipFile(artifacts / "shared.zip") as shared, zipfile.ZipFile(artifacts / "world.zip") as world:
            self.assertFalse(any("signal-ledger/" in name or "breakouts-archive/" in name
                                 for name in shared.namelist() + world.namelist()))

    def test_world_provenance_uses_main_history_even_when_pr_checkout_already_matches(self):
        self.change_pr()
        pr_head = git(self.pr, "rev-parse", "HEAD")
        newer_main = self.public_main_after_base()
        self.generated()
        artifacts = self.capture()
        with zipfile.ZipFile(artifacts / "world.zip") as bundle:
            record = json.loads(bundle.read(snapshot.MANIFEST))["provenance"]
            self.assertEqual(record["main"], newer_main)
            self.assertEqual(record["worldRecords"], self.base)
            self.assertNotEqual(record["worldRecords"], pr_head)
            self.assertNotIn("world-records/CMD-WTI.csv", bundle.namelist())

    def test_matching_pr_base_survives_more_than_eight_world_versions(self):
        self.change_pr()
        self.public_main_after_base()
        later = self.root / "later"
        for n in range(10):
            write(later, "data/world/CMD-WTI.csv", f"intermediate {n}".encode())
            git(later, "commit", "-am", f"new world records {n}")
        git(later, "push", "origin", "main")
        self.generated()
        with zipfile.ZipFile(self.capture() / "world.zip") as bundle:
            record = json.loads(bundle.read(snapshot.MANIFEST))["provenance"]
            self.assertEqual(record["worldRecords"], self.base)
            self.assertNotEqual(record["worldRecords"], record["head"])
            self.assertNotIn("world-records/CMD-WTI.csv", bundle.namelist())

    def test_world_csv_growth_does_not_consume_compact_fixture_budgets(self):
        world = os.urandom(32 * 1024)
        self.public_main_after_base(world)
        self.generated(world=world)
        with patch.dict(snapshot.LIMITS, world=1024), patch.dict(snapshot.PACKED_LIMITS, world=4096):
            artifacts = self.capture()
            with zipfile.ZipFile(artifacts / "world.zip") as bundle:
                info = bundle.getinfo("world-records/CMD-WTI.csv")
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(info.file_size, len(world))
            self.restore(artifacts)
            self.assertEqual((self.pr / ".local-world/CMD-WTI.csv").read_bytes(), world)
            # Caps still apply to the other fixtures when CSVs are present.
            with patch.dict(snapshot.LIMITS, world=1), in_directory(self.pr):
                with self.assertRaisesRegex(ValueError, "byte budget"):
                    snapshot.unpack(artifacts / "world.zip", self.root / "too-large", Storage(),
                                    self.base, self.base)

    def test_required_checks_reject_skipped_or_failed_prerequisites(self):
        workflows = ROOT / ".github/workflows"
        load = lambda filename: yaml.load((workflows / filename).read_bytes(), Loader=yaml.BaseLoader)["jobs"]
        research = load("research-review.yml")
        atlas = load("atlas-review.yml")
        self.assertEqual(research["verify"]["name"], "python (generated)")
        for job, mapping, extra in (
            (research["verify"], dict(SNAPSHOT="input-snapshot", RECORDS="python-records-only",
                                     PYTHON="python", LINT="lint"), {"MODE": "1"}),
            (atlas["verify"], dict(CORE="verify-core", SITE="site-regressions", REPORT="full-market-report"), {}),
        ):
            self.assertEqual(job["if"], "${{ always() }}")
            self.assertEqual(set(job["needs"]), set(mapping.values()))
            step = job["steps"][0]
            for env, need in mapping.items():
                self.assertEqual(step["env"][env], "${{ needs." + need + ".result }}")
            success = dict.fromkeys(mapping, "success")
            def run(step=step, extra=extra, success=success, **overrides):
                return subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]],
                                      env={**os.environ, **extra, **success, **overrides},
                                      capture_output=True).returncode
            self.assertEqual(run(), 0)
            for key in mapping:
                for bad in ("skipped", "failure", "cancelled"):
                    with self.subTest(need=mapping[key], result=bad):
                        self.assertNotEqual(run(**{key: bad}), 0)
            if "MODE" in extra:
                self.assertEqual(run(MODE="0", SNAPSHOT="skipped"), 0)
                self.assertNotEqual(run(SNAPSHOT="failure", PYTHON="skipped"), 0)

    def test_paths_and_missing_artifact_are_explicit(self):
        self.assertTrue(snapshot.safe_path("docs/report/research/candles/GC=F.json"))
        for name in ("../../outside", "/absolute", "C:/absolute", "data\\old", "file\x00.json", "data/fi\tle"):
            self.assertFalse(snapshot.safe_path(name), name)
        with in_directory(self.pr), self.assertRaisesRegex(ValueError, "Re-run all jobs"):
            snapshot.restore(self.base, [self.root / "expired.zip"], None)
        self.assertEqual((self.pr / "docs/report/latest.json").read_bytes(), b"precutover stale\n")

    def test_workflow_blocks_keep_records_only_independent_and_explain_expiry(self):
        workflows = ROOT / ".github/workflows"
        research = yaml.load((workflows / "research-review.yml").read_bytes(), Loader=yaml.BaseLoader)["jobs"]
        records = research["python-records-only"]
        self.assertNotIn("needs", records)
        self.assertEqual(records["name"], "python (records-only)")
        self.assertTrue(any("unittest discover" in step.get("run", "") for step in records["steps"]))
        self.assertEqual(research["python"]["needs"], "input-snapshot")
        atlas = yaml.load((workflows / "atlas-review.yml").read_bytes(), Loader=yaml.BaseLoader)["jobs"]
        for job in (research["python"], atlas["verify-core"], atlas["site-regressions"], atlas["full-market-report"]):
            self.assertEqual(job["needs"], "input-snapshot")
            steps = job["steps"]
            self.assertTrue(any("Re-run all jobs" in step.get("run", "") and "failure()" in step.get("if", "") for step in steps))
            self.assertTrue(any("ci_input_snapshot.py restore" in step.get("run", "") and
                                "--fixtures-only" not in step.get("run", "") for step in steps))
        archive = yaml.load((workflows / "kline-archive-review.yml").read_bytes(), Loader=yaml.BaseLoader)
        self.assertTrue({"scripts/generated_branch.py", ".github/generated-paths.json"} <=
                        set(archive["on"]["pull_request"]["paths"]))
        action = yaml.load((ROOT / ".github/actions/ci-input-snapshot/action.yml").read_bytes(), Loader=yaml.BaseLoader)
        steps = action["runs"]["steps"]
        self.assertIn("actions/setup-python@", steps[0]["uses"])
        self.assertEqual(steps[0]["with"]["python-version"], "3.12")
        self.assertIn("ci_input_snapshot.py capture", steps[1]["run"])
        self.assertEqual([int(step["with"]["retention-days"]) for step in action["runs"]["steps"]
                          if "upload-artifact@" in step.get("uses", "")], [7, 7])

    @staticmethod
    def mutate(artifact, transform):
        temporary = artifact.with_suffix(".tmp")
        with zipfile.ZipFile(artifact) as original, zipfile.ZipFile(temporary, "w") as changed:
            members = {name: original.read(name) for name in original.namelist()}
            for name, body in transform(members).items():
                changed.writestr(name, body)
        temporary.replace(artifact)

    def test_checksum_pin_size_and_path_contracts_fail_before_restore(self):
        self.generated()
        artifacts = self.capture()
        original = artifacts / "shared.zip"
        for reason, name, mutate in (
            ("digest mismatch", "docs/report/latest.json", lambda body: b"x" * len(body)),
            ("do not share", snapshot.MANIFEST,
             lambda body: body.replace(
                 json.loads(body)["provenance"]["generated"].encode(), b"a" * 40)),
            ("Unexpected snapshot member", snapshot.MANIFEST,
             lambda body: body.replace(b"docs/report/latest.json", b"../../outside")),
        ):
            with self.subTest(reason=reason):
                changed = self.root / "changed.zip"
                shutil.copyfile(original, changed)

                def transform(members, name=name, mutate=mutate, reason=reason):
                    members[name] = mutate(members[name])
                    if reason == "Unexpected snapshot member":
                        members["../../outside"] = members.pop("docs/report/latest.json")
                    return members

                self.mutate(changed, transform)
                with in_directory(self.pr), self.assertRaisesRegex(ValueError, reason):
                    snapshot.restore(self.base, [changed, artifacts / "world.zip"], self.root / "world")
                self.assertEqual((self.pr / "docs/report/latest.json").read_bytes(), b"precutover stale\n")
        with in_directory(self.pr), patch.dict(snapshot.LIMITS, shared=1), self.assertRaisesRegex(ValueError, "byte budget"):
            snapshot.restore(self.base, [original], None)
        with in_directory(self.pr), patch.dict(snapshot.PACKED_LIMITS, shared=10), self.assertRaisesRegex(ValueError, "packed artifact limit"):
            snapshot.restore(self.base, [original], None)

    def test_append_only_and_symlink_destinations_fail_closed(self):
        self.generated(archive=True)
        artifacts = self.capture()
        ledger = "docs/report/signal-ledger/US-2026-12-04-daily-scan-v1.json"
        write(self.pr, ledger, b"modified unexpectedly\n")
        with self.assertRaisesRegex(ValueError, "archived snapshot"):
            self.restore(artifacts)
        (self.pr / ledger).unlink()
        latest = self.pr / "docs/report/latest.json"
        latest.unlink()
        secret = self.root / "outside"
        secret.write_bytes(b"must remain untouched")
        latest.symlink_to(secret)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.restore(artifacts)
        self.assertEqual(secret.read_bytes(), b"must remain untouched")

    def test_archive_ref_is_exact_or_explicitly_absent(self):
        with in_directory(self.pr):
            self.assertIsNone(snapshot.select_refs(("archive",))["archive"])
        git(self.pr, "push", "origin", f"{self.base}:refs/heads/kline-archive")
        with in_directory(self.pr):
            self.assertEqual(snapshot.select_refs(("archive",))["archive"], self.base)


if __name__ == "__main__":
    unittest.main()
