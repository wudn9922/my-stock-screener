"""Offline execution checks for the MA workflow's trial and publishing modes."""
import ast
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

from scripts.build_instrument_ma import build
from scripts.stage_ma_recommendations import stage

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/ma-recommendations.yml").read_text(encoding="utf-8")
DOC = yaml.load(WORKFLOW, Loader=yaml.BaseLoader)
STEPS = {step["name"]: step for step in DOC["jobs"]["build"]["steps"]}
PUBLISH = {step["name"]: step for step in DOC["jobs"]["publish"]["steps"]}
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
        self.assertEqual(PUBLISH["Publish owned outputs to generated"]["if"],
                         "vars.GENERATED_BRANCH_MODE == '1' "
                         "&& steps.generated_restore.outcome == 'success'")
        self.assertEqual(PUBLISH["Commit and Push changes"]["if"],
                         "vars.GENERATED_BRANCH_MODE != '1'")

    def test_backup_requires_a_real_monthly_publication_receipt(self):
        self.assertEqual([c["cron"] for c in DOC["on"]["schedule"]], ["17 7 2 * *", "17 7 3 * *"])
        self.assertIn("試跑", DOC["run-name"])
        jobs = DOC["jobs"]
        self.assertNotIn("due", jobs)
        guard = jobs["delivery-slot"]
        self.assertEqual(guard["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(guard["with"], {
            "file": "ma-recommendations.yml",
            "compatible-inputs": "${{ inputs.limit == '' && (inputs.shard || 'auto') == 'auto' && (inputs.max_missing || '1500') == '1500' }}",
        })
        for nonstandard in ("limit == ''",
                            "|| 'auto') == 'auto'", "|| '1500') == '1500'"):
            self.assertIn(nonstandard, guard["with"]["compatible-inputs"])
        self.assertEqual(jobs["build"]["needs"], "delivery-slot")
        self.assertIn("needs.delivery-slot.result == 'skipped' ||", jobs["build"]["if"])
        self.assertIn("needs.delivery-slot.result == 'success'", jobs["build"]["if"])
        self.assertIn("needs.delivery-slot.outputs.skip == 'false'", jobs["build"]["if"])
        self.assertEqual(jobs["notify-system-failure"]["needs"], ["delivery-slot", "build", "publish"])

        steps = list(PUBLISH.values())
        receipt = steps[-1]
        self.assertEqual(receipt["name"], "Scheduled delivery receipt ${{ needs.delivery-slot.outputs.slot }}")
        self.assertIn("needs.delivery-slot.outputs.slot != ''", receipt["if"])
        self.assertIn("env.MA_TRIAL != 'true'", receipt["if"])
        self.assertIn("(steps.publish_generated.outcome == 'success' || steps.publish_legacy.outcome == 'success')",
                      receipt["if"])
        self.assertEqual(steps[-3]["id"], "publish_generated")
        self.assertEqual(steps[-2]["id"], "publish_legacy")

    def test_only_isolated_publisher_can_push_and_consumes_one_artifact(self):
        jobs = DOC["jobs"]
        self.assertEqual(DOC["permissions"], {"contents": "read"})
        self.assertEqual(jobs["build"]["permissions"], {"contents": "read"})
        self.assertEqual(jobs["publish"]["permissions"], {"contents": "write"})
        self.assertIn("github.ref == 'refs/heads/main'", jobs["publish"]["if"])
        self.assertIn("needs.build.outputs.bundle != ''", jobs["publish"]["if"])
        self.assertIn("needs.build.result == 'success'", jobs["publish"]["if"])
        self.assertIn("(inputs.limit || '') == ''", jobs["publish"]["if"])
        checkout = STEPS["Checkout ma-selector"]["with"]
        self.assertEqual(checkout["repository"], "wudn9922/ma-selector")
        self.assertEqual(checkout["ref"], "7216e669f73fef72b68cc35dd52a2c0b8bcc05b5")
        for step in [STEPS["Checkout main"], STEPS["Checkout ma-selector"], PUBLISH["Checkout trusted Atlas publisher"]]:
            self.assertEqual(step["with"]["persist-credentials"], "false")
        self.assertNotIn("ma_selector_ref", DOC["on"]["workflow_dispatch"]["inputs"])
        self.assertNotIn("_ma-selector", repr(PUBLISH))
        self.assertNotIn("github.token", repr(STEPS))
        upload = STEPS["Upload recommendation JSON for the isolated publisher"]
        self.assertEqual(upload["if"], "env.MA_TRIAL != 'true'")
        self.assertEqual(upload["with"]["path"], "docs/report/ma-selector/*.json")
        self.assertIn("steps.upload_ma.outputs.artifact-id", jobs["build"]["outputs"]["bundle"])
        self.assertIn("needs.build.outputs.bundle", PUBLISH["Download data only (no builder code)"]["with"]["artifact-ids"])
        self.assertEqual({name for name, step in PUBLISH.items() if "ATLAS_MA_PUSH_TOKEN" in step.get("env", {})},
                         {"Publish owned outputs to generated", "Commit and Push changes"})

    def test_publisher_masks_the_derived_header_before_configuring_git(self):
        token = "OFFLINE_MASK_FIXTURE_NOT_A_CREDENTIAL"
        encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        source = ROOT / ".github/scripts/atlas-ma-push-auth.sh"
        result = subprocess.run(
            ["bash", "-ex", "-o", "pipefail", "-c", textwrap.dedent("""
                . "$1"
                test -z "${ATLAS_MA_PUSH_TOKEN+x}"
                test "$GIT_CONFIG_COUNT" = 1
                test "$GIT_CONFIG_KEY_0" = http.https://github.com/.extraheader
                test "$GIT_CONFIG_VALUE_0" = "AUTHORIZATION: basic $2"
                printf 'configured\n'
            """), "test", str(source), encoded],
            env={"PATH": os.environ["PATH"], "ATLAS_MA_PUSH_TOKEN": token},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.splitlines() == [f"::add-mask::{encoded}", "configured"],
                        "Only the encoded value's special masking command may precede setup completion")
        self.assertTrue(token not in result.stdout and token not in result.stderr and encoded not in result.stderr,
                        "Raw or transformed credentials must not be echoed or traced")
        script = source.read_text(encoding="utf-8")
        self.assertLess(script.index("printf '::add-mask::"), script.index("export GIT_CONFIG_VALUE_0"))

    def test_publisher_rejects_a_missing_token_without_writing_a_mask(self):
        result = subprocess.run(
            ["bash", "-ex", "-o", "pipefail", "-c", '. "$1"', "test",
             str(ROOT / ".github/scripts/atlas-ma-push-auth.sh")],
            env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_staging_accepts_only_validated_owned_json_and_explicit_pruning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifact, target = root / "artifact", root / "owner"
            artifact.mkdir()
            target.mkdir()
            (target / "OLD.json").write_text("{}")
            neighbor = root / "other.json"
            neighbor.write_text("{}")
            for name, text in {"index.json": '{"symbols":[{"ticker":"AAPL"}]}', "AAPL.json": "{}"}.items():
                (artifact / name).write_text(text)
            (artifact / "unexpected.txt").write_text("not an output")
            with self.assertRaisesRegex(ValueError, "Unexpected recommendation artifact member"):
                stage(artifact, target)
            self.assertEqual({path.name for path in target.iterdir()}, {"OLD.json"})
            (artifact / "unexpected.txt").unlink()
            (artifact / "OLD.json").write_text("{}")  # inherited no-prune output
            stage(artifact, target)
            self.assertEqual({path.name for path in target.iterdir()}, {"AAPL.json", "OLD.json", "index.json"})
            (artifact / "OLD.json").unlink()
            stage(artifact, target)
            self.assertEqual({path.name for path in target.iterdir()}, {"AAPL.json", "index.json"})
            self.assertTrue(neighbor.is_file())

    def test_index_and_commodity_files_are_staged_but_kept_out_of_the_stock_index(self):
        names = [step["name"] for step in DOC["jobs"]["build"]["steps"]]
        order = [names.index(name) for name in ("Build index and commodity recommendations", "Build recommendations",
                                                "Add index and commodity recommendations",
                                                "Upload recommendation JSON for the isolated publisher")]
        self.assertEqual(order, sorted(order))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            previous, out = root / "docs/report/ma-selector", root / ".cache/ma-instruments"
            previous.mkdir(parents=True)
            (previous / "GC=F.json").write_text('{"old":true}')
            results = {"^TWII": ("^TWII", {"ticker": "^TWII"}, None, None), "GC=F": ("GC=F", None, "HTTPError", None),
                       "ETH-USD": ("ETH-USD", None, None, 120)}
            self.assertEqual(build(results.get, results, previous, out), (["^TWII"], ["GC=F"], ["ETH-USD"]))
            (previous / "index.json").write_text('{"symbols":[{"ticker":"AAPL"}]}')
            (previous / "AAPL.json").write_text("{}")
            (previous / "GC=F.json").unlink()  # the stock build removes files outside its list
            subprocess.run(["bash", "-e", "-o", "pipefail", "-c", STEPS["Add index and commodity recommendations"]["run"]],
                           cwd=root, check=True, env={**os.environ, "MA_TRIAL": "false", "GITHUB_STEP_SUMMARY": str(root / "s.md")})
            target = root / "owner"
            stage(previous, target)
            self.assertEqual({path.name for path in target.iterdir()}, {"index.json", "AAPL.json", "^TWII.json", "GC=F.json"})
            self.assertEqual((target / "GC=F.json").read_text(), '{"old":true}')

    def test_invalid_index_does_not_replace_existing_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifact, target = root / "artifact", root / "owner"
            artifact.mkdir()
            target.mkdir()
            previous = target / "AAPL.json"
            previous.write_text('{"old":true}')
            (artifact / "index.json").write_text('{"symbols":[{"ticker":"MSFT"}]}')
            (artifact / "AAPL.json").write_text('{"new":true}')
            with self.assertRaisesRegex(ValueError, "missing or invalid symbol"):
                stage(artifact, target)
            self.assertEqual(previous.read_text(), '{"old":true}')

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
