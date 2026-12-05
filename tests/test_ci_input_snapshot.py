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

    def public_main_after_base(self):
        later = self.root / "later"
        git(self.root, "clone", str(self.remote), str(later))
        git(later, "config", "user.name", "Offline Test")
        git(later, "config", "user.email", "test@example.invalid")
        write(later, "data/world/CMD-WTI.csv", b"later paired main\n")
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
            "docs/report/research/unrelated.py": b"excluded non-data\n",
        }
        if archive:
            files["docs/report/signal-ledger/US-2026-12-04-daily-scan-v1.json"] = b"stable\n"
        with in_directory(self.pr):
            store = Storage()
            entries = {path: ("100644", snapshot.git("hash-object", "-w", "--stdin", data=raw).decode().strip())
                       for path, raw in files.items()}
            sha = store.commit(store.tree(entries), "public test data")
        git(self.pr, "push", "--force", "origin", f"{sha}:refs/heads/generated")
        return sha

    def capture(self):
        artifacts = self.root / "artifacts"
        with in_directory(self.pr):
            snapshot.capture(self.base, artifacts)
        return artifacts

    def restore(self, artifacts, world=True, research=False, work=None):
        work = work or self.pr
        with in_directory(work):
            parts = ["shared", "world"] if world else ["shared"]
            snap, world = [artifacts / f"{name}.zip" for name in parts], work / ".local-world"
            snapshot.restore(self.base, snap, world if len(parts) == 2 else None, include_research=research)
            snapshot.overlay(self.base)

    def test_one_envelope_replays_after_forced_squash_without_generated_objects(self):
        self.change_pr()
        world_main = self.public_main_after_base()
        pinned = self.generated(world=b"later paired main\n")
        artifacts = self.capture()
        self.restore(artifacts, research=True)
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
        self.restore(artifacts, work=replay)
        self.assertEqual((replay / "docs/report/latest.json").read_bytes(), b"exact generated\n")
        self.assertEqual((replay / "docs/report/fundamentals/tw.json").read_bytes(), b"PR financial overlay\n")
        self.assertTrue((replay / snapshot.WORLD_INDEX).is_file())
        self.assertFalse((replay / "docs/report/research/volume/tw.jsonl").exists())
        with self.assertRaisesRegex(ValueError, "Pinned generated commit .* unavailable"):
            self.restore(artifacts, research=True, work=replay)
        self.assertEqual((replay / ".local-world/CMD-WTI.csv").read_bytes(), b"later paired main\n")
        self.assertFalse((replay / "docs/report/market-closures.json").exists())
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
            self.assertNotIn("docs/report/research/unrelated.py", combined)
            self.assertNotIn("docs/report/research/volume/tw.jsonl", shared.namelist())

    def test_compact_projection_and_intentional_world_pr_do_not_use_public_replacement(self):
        self.change_pr(world=True)
        self.generated(world=b"would not match needlessly\n")
        artifacts = self.capture()
        self.restore(artifacts, world=False)
        self.assertEqual((self.pr / "docs/report/latest.json").read_bytes(), b"exact generated\n")
        self.assertFalse((self.pr / "docs/report/research/volume/tw.jsonl").exists())
        self.assertFalse((self.pr / ".local-world").exists())
        self.assertEqual((self.pr / "data/world/CMD-WTI.csv").read_bytes(), b"PR intentionally modified records\n")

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

                def transform(members):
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
