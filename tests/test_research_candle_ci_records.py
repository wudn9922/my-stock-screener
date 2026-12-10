"""Test the PR reader's world record pairing offline, using only a temporary Git remote."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RESOLVER = Path(__file__).resolve().parents[1] / "atlas/tests/fixtures/world-records/resolve.py"


class WorldCandleCiRecords(unittest.TestCase):
    def test_checkout_published_generation_and_raced_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, pr = root / "repo", root / "pr"

            def git(cwd, *args):
                return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.PIPE)

            git(root, "init", "-b", "main", str(repo))
            git(repo, "config", "user.email", "test@example.invalid")
            git(repo, "config", "user.name", "fixture")
            paths = ["CMD-OIL.csv", "FX-AB.csv"]
            repo_records = repo / "data/world"
            repo_records.mkdir(parents=True)

            def commit(name, bodies):
                for file, body in zip(paths, bodies, strict=False):
                    (repo_records / file).write_bytes(body)
                git(repo, "add", "data/world")
                git(repo, "commit", "-m", name)

            commit("pr records", [b"old-cmd", b"old-fx"])
            git(root, "clone", "--depth=1", repo.as_uri(), str(pr))
            research = pr / "docs/report/research"
            research.mkdir(parents=True)

            def pair(dest, cmd, fx, valid=True):
                index = {"version": 1, "series": {p: {"symbol": Path(p).stem,
                         "csvSha256": hashlib.sha256(body).hexdigest() if valid else "bad"}
                         for p, body in zip(paths, [cmd, fx], strict=False)}}
                (research / "world-assets.json").write_text(json.dumps(index))
                return subprocess.run([sys.executable, str(RESOLVER), str(root / dest)],
                                      cwd=pr, capture_output=True, text=True)

            self.assertEqual(pair("same", b"old-cmd", b"old-fx").returncode, 0)
            self.assertFalse((root / "same").exists())
            commit("paired records", [b"new-cmd", b"new-fx"])
            self.assertEqual(pair("first", b"new-cmd", b"new-fx").returncode, 0)
            self.assertEqual((root / "first" / paths[0]).read_bytes(), b"new-cmd")
            commit("next records", [b"next-cmd", b"next-fx"])
            self.assertEqual(pair("raced", b"new-cmd", b"new-fx").returncode, 0)
            self.assertEqual((root / "raced" / paths[1]).read_bytes(), b"new-fx")
            # Each digest exists in main, but never together in a single record bundle.
            mixed = pair("mixed", b"new-cmd", b"next-fx")
            self.assertNotEqual(mixed.returncode, 0)
            self.assertIn("No retained world record bundle matching", mixed.stderr)
            self.assertFalse((root / "mixed").exists())
            malformed = pair("malformed", b"x", b"x", valid=False)
            self.assertNotEqual(malformed.returncode, 0)
            self.assertIn("Missing or ambiguous world record digest", malformed.stderr)
            self.assertFalse((root / "malformed").exists())
            self.assertEqual((pr / "data/world" / paths[0]).read_bytes(), b"old-cmd")
