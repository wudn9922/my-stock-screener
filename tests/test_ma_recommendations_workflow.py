"""Offline execution checks for the MA workflow's trial and publishing modes."""
import ast
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/ma-recommendations.yml").read_text(encoding="utf-8")
DOC = yaml.load(WORKFLOW, Loader=yaml.BaseLoader)
STEPS = {step["name"]: step for step in DOC["jobs"]["build"]["steps"]}
STUB = textwrap.dedent("""\
    import json, sys
    from pathlib import Path
    args = sys.argv[1:]
    Path('args.txt').write_text(repr(args))
    output = Path(args[args.index('--out') + 1])
    output.mkdir(parents=True, exist_ok=True)
    index = dict(requested=2, updated=2, symbols=['AAPL', 'MSFT'], failed=[], referenceAsof='2026-11-01')
    (output / 'index.json').write_text(json.dumps(index))
""")


class MaRecommendationsWorkflowTests(unittest.TestCase):
    def test_schedule_and_trial_publish_conditions(self):
        self.assertEqual(DOC["on"]["schedule"][0]["cron"], "17 7 2 * *")
        self.assertIn("台灣時間約 15:17（UTC 07:17）", WORKFLOW)
        self.assertEqual(DOC["env"]["MA_TRIAL"],
                         "${{ github.event_name == 'workflow_dispatch' && github.event.inputs.limit != '' }}")
        self.assertEqual(STEPS["Restore generated inputs"]["if"],
                         "env.MA_TRIAL != 'true' && vars.GENERATED_BRANCH_MODE == '1'")
        self.assertEqual(STEPS["Restore trial ticker input"]["if"],
                         "env.MA_TRIAL == 'true' && vars.GENERATED_BRANCH_MODE == '1'")
        self.assertIn("git show FETCH_HEAD:docs/report/universe.json > .cache/ma-universe.json",
                      STEPS["Restore trial ticker input"]["run"])
        self.assertEqual(STEPS["Publish owned outputs to generated"]["if"],
                         "env.MA_TRIAL != 'true' && vars.GENERATED_BRANCH_MODE == '1' "
                         "&& steps.generated_restore.outcome == 'success'")
        self.assertEqual(STEPS["Commit and Push changes"]["if"],
                         "env.MA_TRIAL != 'true' && vars.GENERATED_BRANCH_MODE != '1'")

    def test_backup_requires_a_real_monthly_publication_receipt(self):
        self.assertEqual([c["cron"] for c in DOC["on"]["schedule"]], ["17 7 2 * *", "17 7 3 * *"])
        self.assertIn("試跑", DOC["run-name"])
        jobs = DOC["jobs"]
        self.assertNotIn("due", jobs)
        guard = jobs["delivery-slot"]
        self.assertEqual(guard["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(guard["with"], {
            "file": "ma-recommendations.yml",
            "compatible-inputs": "${{ inputs.limit == '' && (inputs.ma_selector_ref || 'main') == 'main' && (inputs.shard || 'auto') == 'auto' && (inputs.max_missing || '1500') == '1500' }}",
        })
        for nonstandard in ("limit == ''", "|| 'main') == 'main'",
                            "|| 'auto') == 'auto'", "|| '1500') == '1500'"):
            self.assertIn(nonstandard, guard["with"]["compatible-inputs"])
        self.assertEqual(jobs["build"]["needs"], "delivery-slot")
        self.assertIn("needs.delivery-slot.result == 'skipped' ||", jobs["build"]["if"])
        self.assertIn("needs.delivery-slot.result == 'success'", jobs["build"]["if"])
        self.assertIn("needs.delivery-slot.outputs.skip == 'false'", jobs["build"]["if"])
        self.assertEqual(jobs["notify-system-failure"]["needs"], ["delivery-slot", "build"])

        steps = list(STEPS.values())
        receipt = steps[-1]
        self.assertEqual(receipt["name"], "Scheduled delivery receipt ${{ needs.delivery-slot.outputs.slot }}")
        self.assertIn("needs.delivery-slot.outputs.slot != ''", receipt["if"])
        self.assertIn("env.MA_TRIAL != 'true'", receipt["if"])
        self.assertIn("(steps.publish_generated.outcome == 'success' || steps.publish_legacy.outcome == 'success')",
                      receipt["if"])
        self.assertEqual(steps[-3]["id"], "publish_generated")
        self.assertEqual(steps[-2]["id"], "publish_legacy")

    def test_auto_shard_keeps_the_month_of_the_delivery_slot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            checkout = root / "_ma-selector/scripts"
            checkout.mkdir(parents=True)
            (checkout / "build_recommendations.py").write_text(STUB + "\n# --shard\n")
            # Claim February as the automatic slot while simulating a later job date.
            fake_date = root / "date"
            fake_date.write_text("#!/bin/sh\nprintf '04\n'\n")
            fake_date.chmod(0o755)
            for slot, expected in (("2026-02-01T00:00:00+00:00", "1/3"), ("", "0/3")):
                with self.subTest(slot=slot):
                    result = subprocess.run(
                        ["bash", "-e", "-o", "pipefail", "-c", STEPS["Build recommendations"]["run"]],
                        cwd=root, capture_output=True, text=True,
                        env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "LIMIT": "", "PRUNE": "1",
                             "SHARD_INPUT": "auto", "MAX_MISSING": "1500", "MA_TRIAL": "false",
                             "DELIVERY_SLOT": slot, "GITHUB_STEP_SUMMARY": str(root / "summary.md")},
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    args = ast.literal_eval((root / "args.txt").read_text())
                    self.assertEqual(args[args.index("--shard") + 1], expected)

    def test_trial_and_formal_commands_with_current_and_legacy_checkout(self):
        for modern, limit, prune in ((True, "2", "1"), (True, "2", "0"), (True, "", "1"),
                                     (True, "", "0"), (False, "2", "1"), (False, "", "0")):
            with self.subTest(modern=modern, limit=limit, prune=prune), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                production = root / "docs/report/ma-selector"
                production.mkdir(parents=True)
                before = {"index.json": b"existing production index", "OLD.json": b"existing recommendation"}
                for name, body in before.items():
                    (production / name).write_bytes(body)
                checkout = root / "_ma-selector/scripts"
                checkout.mkdir(parents=True)
                (checkout / "build_recommendations.py").write_text(STUB + ("\n# --shard\n" if modern else ""))
                summary = root / "summary.md"
                result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", STEPS["Build recommendations"]["run"]],
                                        cwd=root, capture_output=True, text=True,
                                        env={**os.environ, "LIMIT": limit, "PRUNE": prune, "SHARD_INPUT": "1",
                                             "MAX_MISSING": "1500", "MA_TRIAL": "true" if limit else "false",
                                             "GITHUB_STEP_SUMMARY": str(summary)})
                self.assertEqual(result.returncode, 0, result.stderr)
                args = ast.literal_eval((root / "args.txt").read_text())
                self.assertEqual(args[args.index("--out") + 1], ".cache/ma-trial" if limit else "docs/report/ma-selector")
                self.assertEqual("--no-prune" in args, bool(limit) or (modern and prune != "1"))
                self.assertEqual("--limit" in args, bool(limit))
                self.assertIn("--tickers-file" if modern else "--from-dir", args)
                self.assertEqual("試跑，未發布" in summary.read_text(), bool(limit))
                self.assertIn("要求 2 檔、更新 2 檔、可用 2 檔", summary.read_text())
                if limit:
                    self.assertEqual(args[args.index("--limit") + 1], limit)
                    self.assertEqual({p.name: p.read_bytes() for p in production.iterdir()}, before)
