"""The optional AI key copy must not leak values, touch other secrets or block the function deployment."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/supabase-functions.yml"
STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" > "$RECORD/args"
while [ $# -gt 0 ]; do [ "$1" = --env-file ] && { cat "$2" > "$RECORD/env"; stat -c %a "$2" > "$RECORD/mode"; }; shift; done
echo "stub output with $(cat "$RECORD/env")"
exit "${STUB_EXIT:-0}"
"""


class SupabaseAiKeysTest(unittest.TestCase):
    def setUp(self):
        document = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        self.steps = document["jobs"]["deploy-market-chart"]["steps"]
        self.names = [step.get("name") for step in self.steps]
        self.step = self.steps[self.names.index("Copy AI keys for the trade review")]

    def run_step(self, **env):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("bin", "record", "tmp"):
            (folder / name).mkdir()
        stub = folder / "bin/supabase"
        stub.write_text(STUB)
        stub.chmod(0o755)
        result = subprocess.run(["bash", "-e", "-c", self.step["run"]], text=True, capture_output=True, env={
            "PATH": f"{folder / 'bin'}:{os.environ['PATH']}", "RECORD": str(folder / "record"), "RUNNER_TEMP": str(folder / "tmp"),
            "SUPABASE_PROJECT_REF": "ref", "GEMINI_API_KEY": "", "GROQ_API_KEY": "", **env})
        self.assertEqual(list((folder / "tmp").iterdir()), [], "the key file is always removed")
        record = {path.name: path.read_text() for path in (folder / "record").iterdir()}
        return result, record

    def test_runs_before_the_deployment_and_cannot_block_it(self):
        self.assertLess(self.names.index(self.step["name"]), self.names.index("Deploy user-settings"))
        # The script itself turns a failed or hanging copy into a warning, so no partial-failure report is needed.
        self.assertNotIn("continue-on-error", self.step)
        self.assertIn("timeout 120 supabase secrets set", self.step["run"])
        self.assertIn("steps.token.outputs.available == 'true'", self.step["if"])
        self.assertEqual(set(self.step["env"]), {"GEMINI_API_KEY", "GROQ_API_KEY"})

    def test_copies_both_keys_through_a_private_file_only(self):
        result, record = self.run_step(GEMINI_API_KEY="gem-Value_1", GROQ_API_KEY="gsk_Value2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(record["env"], "GEMINI_API_KEY=gem-Value_1\nGROQ_API_KEY=gsk_Value2\n")
        self.assertEqual(record["mode"].strip(), "600")
        # Without --yes the CLI refuses to change a hosted project and copies nothing.
        self.assertIn("--yes", record["args"].split())
        for text in (record["args"], result.stdout, result.stderr):
            self.assertNotIn("Value", text)

    def test_skips_missing_and_malformed_keys(self):
        self.assertEqual(self.run_step()[1], {})
        result, record = self.run_step(GEMINI_API_KEY="bad\nOTHER_SECRET=x", GROQ_API_KEY="gsk_ok")
        self.assertEqual(record["env"], "GROQ_API_KEY=gsk_ok\n")
        self.assertNotIn("OTHER_SECRET", result.stdout + result.stderr)

    def test_a_failed_copy_only_warns(self):
        result, _ = self.run_step(GROQ_API_KEY="gsk_Value", STUB_EXIT="1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("::warning::", result.stdout)
        # The reason is shown, with the key itself blanked out.
        self.assertIn("stub output with GROQ_API_KEY=***", result.stdout)
        self.assertNotIn("Value", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
