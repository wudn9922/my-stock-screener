"""A push that changes the statement SQL must say it was not applied, and never block the deployment."""
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SQL = "supabase/manual/atlas_statement_sync.sql"


class StatementSyncSqlWarningTest(unittest.TestCase):
    def setUp(self):
        document = yaml.load((ROOT / ".github/workflows/supabase-functions.yml").read_text(encoding="utf-8"),
                             Loader=yaml.BaseLoader)
        steps = {step.get("name"): step for step in document["jobs"]["deploy-market-chart"]["steps"]}
        self.step = steps["Warn when statement sync SQL still needs applying"]
        self.apply = steps["Apply statement sync SQL"]
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.origin = self.folder / "origin"
        (self.origin / SQL).parent.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                              cwd=self.origin, check=True, text=True, capture_output=True).stdout.strip()

    def commit(self, path, text):
        (self.origin / path).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def run_step(self, before):
        clone = self.folder / "clone"
        subprocess.run(["git", "clone", "-q", "--depth=1", self.origin.as_uri(), str(clone)], check=True)
        result = subprocess.run(["bash", "-e", "-c", self.step["run"]], cwd=clone, text=True, capture_output=True,
                                env={"PATH": "/usr/bin:/bin:/usr/local/bin", "BEFORE": before})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_only_pushes_warn_and_only_an_explicit_dispatch_applies(self):
        self.assertIn("github.event_name == 'push'", self.step["if"])
        self.assertIn("inputs.apply_statement_sync_sql == true", self.apply["if"])
        self.assertIn("github.event_name == 'workflow_dispatch'", self.apply["if"])

    def test_change_anywhere_in_the_push_warns(self):
        before = self.commit(SQL, "select 1;")
        self.commit(SQL, "select 2;")
        self.commit("other.txt", "later commit in the same push")
        output = self.run_step(before)
        self.assertIn("::warning::" + SQL + " 有變更但尚未套用", output)
        self.assertIn("apply_statement_sync_sql", output)

    def test_unchanged_sql_is_silent(self):
        before = self.commit(SQL, "select 1;")
        self.commit("other.txt", "function change")
        self.assertEqual(self.run_step(before), "")

    def test_unknown_previous_commit_warns_without_failing(self):
        self.commit(SQL, "select 1;")
        self.assertIn("::warning::無法確認", self.run_step("0" * 40))


if __name__ == "__main__":
    unittest.main()
