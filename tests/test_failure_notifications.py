"""Offline subprocess tests for the actual composite-action entry point."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / '.github/actions/notify-failure'
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
spec = importlib.util.spec_from_file_location('failure_notify', ACTION / 'notify.py')
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)
WEBHOOK = 'https://discord.com/api/webhooks/111/PRIVATE-WEBHOOK-TOKEN'
TOKEN, RECIPIENT = 'PRIVATE-LINE-TOKEN', 'PRIVATE-LINE-RECIPIENT'
RUN = 'https://github.com/wudn9922/my-stock-screener/actions/runs/12345'
CHILD = r'''
import json,os,runpy,sys
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
calls=[];texts=[];agents=[]
class Response:
    status=204
    def __enter__(self): return self
    def __exit__(self,*args): pass
class Fake:
    def open(self,request,timeout):
        url=request.full_url
        kind='discord' if url.startswith('https://discord.com/api/webhooks/') else 'line' if url=='https://api.line.me/v2/bot/message/push' else 'unexpected'
        assert kind!='unexpected','network forbidden'
        calls.append(kind)
        agents.append(request.get_header('User-agent') or '')
        payload=json.loads(request.data)
        texts.append(json.dumps(payload['embeds'] if kind=='discord' else payload['messages'],ensure_ascii=False))
        case=os.environ['OFFLINE_CASE']
        if case=='both-fail' or kind=='discord' and case=='discord-fail':
            raise URLError('PRIVATE-LINE-TOKEN '+url)
        return Response()
sys.path.insert(0,str(Path(sys.argv[1]).parent))
with patch('urllib.request.build_opener',return_value=Fake()):
    try: runpy.run_path(sys.argv[1],run_name='__main__')
    except SystemExit as result: code=result.code
print('OFFLINE_RESULT='+json.dumps({'calls':calls,'texts':texts,'agents':agents,'exit':code}))
'''


class CompositeDeliveryTest(unittest.TestCase):
    def execute(self, case='success', webhook=WEBHOOK, line=True, **updates):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'output'
            env = {**os.environ, 'OFFLINE_CASE': case, 'NOTICE_DISCORD_WEBHOOK': webhook,
                   'NOTICE_LINE_TOKEN': TOKEN if line else '', 'NOTICE_LINE_USER': RECIPIENT if line else '',
                   'NOTICE_GITHUB_TOKEN': '', 'NOTICE_TITLE': 'Atlas 系統失敗',
                   'NOTICE_WORKFLOW': 'Full-Market Universe', 'NOTICE_EVENT': 'schedule',
                   'NOTICE_RUN_URL': RUN, 'NOTICE_NEEDS': '{}',
                   'NOTICE_SUMMARY': f'部分失敗: Build breadth signals {TOKEN} {RECIPIENT} {WEBHOOK}',
                   'GITHUB_OUTPUT': str(output),
                   # A deliberately unusable price-alert webhook must never be selected.
                   'DISCORD_WEBHOOK_URL': 'https://forbidden.invalid/PRICE-CHANNEL', **updates}
            process = subprocess.run([sys.executable, '-c', CHILD, str(ACTION / 'notify.py')],
                                     env=env, text=True, capture_output=True, timeout=20)
            self.assertEqual(process.returncode, 0, process.stderr)
            line_out = next(line for line in process.stdout.splitlines() if line.startswith('OFFLINE_RESULT='))
            result = json.loads(line_out.split('=', 1)[1])
            self.assertEqual(result['exit'], 0)
            raw = process.stdout + process.stderr
            for secret in (WEBHOOK, TOKEN, RECIPIENT, 'PRIVATE-WEBHOOK-TOKEN', 'PRICE-CHANNEL'):
                self.assertNotIn(secret, raw)
            return result, output.read_text(), raw

    def test_discord_success_never_calls_line(self):
        result, output, raw = self.execute()
        self.assertEqual(result['calls'], ['discord'])
        self.assertIn('delivered=true', output)
        self.assertNotIn('::warning::', raw)
        embed = json.loads(result['texts'][0])[0]
        self.assertEqual(embed['fields'][0]['value'], 'Full-Market Universe')
        self.assertEqual(embed['fields'][1]['value'], 'schedule')
        self.assertIn('台北', embed['fields'][-1]['value'])
        self.assertEqual(embed['url'], RUN)

    def test_discord_gets_a_non_default_agent_and_a_trimmed_webhook(self):
        result, output, _ = self.execute(webhook=WEBHOOK + '\n')
        self.assertEqual(result['calls'], ['discord'])
        self.assertTrue(result['agents'][0].startswith('DiscordBot ('))
        self.assertIn('delivered=true', output)

    def test_discord_failure_falls_back_to_line(self):
        result, output, _ = self.execute('discord-fail')
        self.assertEqual(result['calls'], ['discord', 'line'])
        self.assertIn('delivered=true', output)

    def test_both_failed_only_warn_and_exit_zero(self):
        result, output, raw = self.execute('both-fail')
        self.assertEqual(result['calls'], ['discord', 'line'])
        self.assertIn('delivered=false', output)
        self.assertIn('::warning::', raw)

    def test_missing_discord_uses_line_and_missing_both_warns(self):
        result, _, _ = self.execute(webhook='')
        self.assertEqual(result['calls'], ['line'])
        result, output, raw = self.execute(webhook='', line=False)
        self.assertEqual(result['calls'], [])
        self.assertIn('delivered=false', output)
        self.assertIn('::warning::', raw)

    def test_untrusted_webhook_and_secret_bearing_run_link_never_escape(self):
        result, _, raw = self.execute(webhook='https://forbidden.invalid/PRIVATE-WEBHOOK-TOKEN',
                                      NOTICE_RUN_URL=RUN+'?token='+TOKEN)
        self.assertEqual(result['calls'], ['line'])
        self.assertNotIn('?token=', raw)
        self.assertNotIn('forbidden.invalid', raw)

    def test_only_selected_job_results_are_summarized_not_outputs_or_logs(self):
        summary = notify.summaries({'build': {'result': 'failure', 'outputs': {'token': TOKEN,
                                    'notify_summary': 'Build breadth signals'}}, 'healthy': {'result': 'success'}})
        self.assertEqual(summary, ['build: failure', 'build: Build breadth signals'])
        self.assertNotIn(TOKEN, str(summary))

    def test_job_metadata_reads_names_and_conclusions_without_logs_or_private_outputs(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit):
                return json.dumps({'jobs': [
                    {'name': 'build', 'conclusion': 'failure', 'steps': [
                        {'name': 'Build breadth signals', 'conclusion': 'failure'},
                        {'name': 'Healthy step', 'conclusion': 'success'}],
                     'outputs': {'holdings': 'PRIVATE-HOLDINGS-SENTINEL'}},
                    {'name': 'healthy', 'conclusion': 'success', 'steps': []}]}).encode()
        opener = Mock()
        opener.open.return_value = Response()
        self.assertEqual(notify.job_summary(RUN, TOKEN, opener), ['build: Build breadth signals'])
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), 'GET')
        self.assertIn('/actions/runs/12345/jobs?', request.full_url)
        self.assertNotIn('/logs', request.full_url)
        self.assertEqual(request.headers['Authorization'], f'Bearer {TOKEN}')

    def test_composite_executes_the_entry_point_and_uses_only_failure_secret_input(self):
        action = yaml.load((ACTION / 'action.yml').read_text(), Loader=yaml.BaseLoader)
        step = action['runs']['steps'][0]
        self.assertEqual(step['run'], 'python "$GITHUB_ACTION_PATH/notify.py"')
        self.assertEqual(step['continue-on-error'], 'true')
        self.assertEqual(step['env']['NOTICE_DISCORD_WEBHOOK'], '${{ inputs.discord-webhook }}')


class WorkflowCoverageTest(unittest.TestCase):
    REVIEW = {'atlas-review.yml', 'research-review.yml', 'generated-verify.yml', 'kline-archive-review.yml',
              'failure-notice-review.yml', 'sinopac-sync-test.yml',
              'statement-sync-test.yml', 'holdings-principal-review.yml', 'workflow-lint.yml'}
    # The scheduled and upstream guards are read-only reusable jobs; each caller's own
    # notification depends on it, rather than sending a duplicate notification.
    HELPERS = {'notify-failure.yml', 'failure-notice-fallback.yml', 'scheduled-slot-guard.yml',
               'upstream-publication.yml'}

    # These checks never deliver a production report. Do not infer exceptions
    # from workflow_dispatch alone: many production workflows can run manually.
    MANUAL_DIAGNOSTICS = {'conservative-pe-benchmark.yml', 'conservative-pe-hydrogen-compare.yml', 'conservative-pe-aa-preview.yml',
                          'conservative-pe-muse-compare.yml', 'modelscope-catalog-preview.yml'}

    def test_manual_diagnostics_are_dispatch_only_read_only_and_do_not_notify(self):
        for filename in self.MANUAL_DIAGNOSTICS:
            raw = (ROOT / '.github/workflows' / filename).read_text()
            doc = yaml.load(raw, Loader=yaml.BaseLoader)
            self.assertEqual(set(doc['on']), {'workflow_dispatch'}, filename)
            self.assertEqual(doc['permissions'], {'contents': 'read'}, filename)
            self.assertEqual(set(doc['jobs']), {'benchmark'}, filename)
            job = doc['jobs']['benchmark']
            self.assertEqual(job['if'], "github.ref == 'refs/heads/main'")
            self.assertEqual(job.get('permissions', doc['permissions']), {'contents': 'read'})
            self.assertNotIn('uses', job)
            self.assertNotRegex(raw.lower(), r'notify[-_]failure|discord|line_access_token|line_user|api[.]line[.]me')

    def test_modelscope_runs_after_the_daily_ai_or_on_owner_confirmed_dispatch(self):
        def load(filename):
            return yaml.load((ROOT / ".github/workflows" / filename).read_text(), Loader=yaml.BaseLoader)

        wf = load("conservative-pe-modelscope-fill.yml")
        daily = load("conservative-pe-ai.yml")
        self.assertEqual(set(wf["on"]), {"workflow_run", "schedule", "workflow_dispatch"})
        # Gemini first: chained on the daily Gemini/Qwen run's completion on main, whatever its outcome.
        self.assertEqual(wf["on"]["workflow_run"], {"workflows": [daily["name"]], "types": ["completed"],
                                                    "branches": ["main"]})
        # The fallback cron never shares the daily run's times; it also checks no daily run is active.
        self.assertEqual(wf["on"]["schedule"], [{"cron": "7 14 * * *"}])
        self.assertFalse({c["cron"] for c in wf["on"]["schedule"]} & {c["cron"] for c in daily["on"]["schedule"]})
        upstream = wf["jobs"]["upstream"]
        for gate in ("github.event.workflow_run.head_branch == 'main'",
                     "github.event.workflow_run.head_repository.full_name == github.repository",
                     "(github.event.workflow_run.event == 'schedule' || github.event.workflow_run.event == 'workflow_dispatch')",
                     "github.event_name == 'schedule'", "(github.event_name == 'workflow_dispatch' && inputs.delivery)",
                     "vars.GENERATED_BRANCH_MODE == '1'"):
            self.assertIn(gate, upstream["if"])
        self.assertNotIn("workflow_run.conclusion", upstream["if"])  # A failed Gemini run is still followed.
        self.assertEqual(upstream["permissions"], {"contents": "read", "actions": "read"})
        check = upstream["steps"][-1]
        self.assertIn('--workflow "Conservative PE AI" --run-id "$UPSTREAM_RUN" --attempt "$UPSTREAM_ATTEMPT"', check["run"])
        self.assertIn('--workflow "Conservative PE AI" --idle', check["run"])
        self.assertEqual(check["env"]["UPSTREAM_ATTEMPT"], "${{ github.event.workflow_run.run_attempt }}")
        self.assertNotIn("secrets.", str(upstream))
        inputs = wf["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["confirm"]["default"], "false")
        self.assertEqual(inputs["delivery"]["default"], "false")
        self.assertEqual(inputs["replace_lower_score"]["default"], "true")
        self.assertEqual(inputs["replace_stale"]["default"], "true")
        self.assertIn("Deprecated and ignored", inputs["replace_qwen"]["description"])
        # One writer group with the ember and free fills, never cancelling a running fill.
        for other in ("conservative-pe-ember-fill.yml", "conservative-pe-free-fill.yml"):
            self.assertEqual(wf["concurrency"], load(other)["concurrency"], other)
        self.assertEqual(wf["concurrency"], {"group": "conservative-pe-ember-fill", "cancel-in-progress": "false"})
        slot = wf["jobs"]["delivery-slot"]
        self.assertEqual(slot["with"]["file"], "conservative-pe-modelscope-fill.yml")
        self.assertIn("vars.GENERATED_BRANCH_MODE == '1'", slot["if"])
        job = wf["jobs"]["fill"]
        self.assertEqual(job["needs"], ["delivery-slot", "upstream"])
        for gate in ("refs/heads/main", "github.actor == github.repository_owner",
                     "github.triggering_actor == github.repository_owner", "vars.GENERATED_BRANCH_MODE == '1'",
                     "(github.event_name == 'schedule' || github.event_name == 'workflow_run' || "
                     "(github.event_name == 'workflow_dispatch' && inputs.confirm))",
                     "needs.delivery-slot.outputs.skip == 'false'",
                     "(needs.upstream.result == 'success' && needs.upstream.outputs.follow == 'true')",
                     "(github.event_name == 'workflow_dispatch' && needs.upstream.result == 'skipped' && "
                     "needs.delivery-slot.result == 'skipped')",
                     "github.event.workflow_run.actor.login == github.repository_owner",
                     "github.event.workflow_run.triggering_actor.login == github.repository_owner"):
            self.assertIn(gate, job["if"])
        self.assertNotIn("inputs.delivery", job["if"])  # Delivery never stands in for confirm.
        steps = job["steps"]
        self.assertTrue(any(s.get("run") == "python scripts/generated_branch.py restore" for s in steps))
        request = next(s for s in steps if s.get("id") == "fill")
        self.assertEqual(set(request["env"]), {"MODELSCOPE_FILL_CONFIRMED", "MODELSCOPE_API_TOKEN", "MAX_CALLS",
                                               "REPLACE_LOWER_SCORE", "REPLACE_STALE"})
        self.assertEqual(request["env"]["MODELSCOPE_API_TOKEN"], "${{ secrets.MODELSCOPE_API_TOKEN }}")
        automatic = "github.event_name == 'schedule' || github.event_name == 'workflow_run'"
        self.assertEqual(request["env"]["MAX_CALLS"], f"${{{{ ({automatic}) && '10' || inputs.max_calls }}}}")
        self.assertEqual(request["env"]["REPLACE_LOWER_SCORE"], f"${{{{ {automatic} || inputs.replace_lower_score }}}}")
        self.assertEqual(request["env"]["REPLACE_STALE"], f"${{{{ {automatic} || inputs.replace_stale }}}}")
        self.assertIn('if [ "$REPLACE_LOWER_SCORE" = true ]; then flags+=(--replace-lower-score); fi', request["run"])
        self.assertIn('if [ "$REPLACE_STALE" = true ]; then flags+=(--replace-stale); fi', request["run"])
        self.assertNotIn("MODELSCOPE_API_TOKEN", request["run"])
        receipt = steps[-1]
        self.assertTrue(receipt["name"].startswith("Scheduled delivery receipt "))
        self.assertIn("steps.publish_reports.outcome != 'failure'", receipt["if"])
        publisher = next(s for s in steps if "publish conservativePeAi" in s.get("run", ""))
        self.assertIn("steps.fill.outputs.publish_reports == 'true'", publisher["if"])
        self.assertEqual(publisher["id"], "publish_reports")
        self.assertEqual(publisher["run"], "python scripts/generated_branch.py publish conservativePeAi")
        self.assertEqual(job["outputs"]["reports_published"], "${{ steps.publish_reports.outcome == 'success' }}")

    def test_modelscope_pages_follows_successful_report_publish_not_just_workflow_completion(self):
        path = ROOT / ".github/workflows/conservative-pe-modelscope-fill.yml"
        jobs = yaml.load(path.read_text(), Loader=yaml.BaseLoader)["jobs"]
        deploy = jobs["deploy-reports"]
        self.assertEqual(deploy["needs"], ["fill"])
        self.assertIn("!cancelled()", deploy["if"])
        self.assertIn("needs.fill.outputs.reports_published == 'true'", deploy["if"])
        self.assertIn("(github.event_name == 'schedule' || github.event_name == 'workflow_run' || "
                      "(github.event_name == 'workflow_dispatch' && inputs.confirm))", deploy["if"])
        self.assertIn("github.ref == 'refs/heads/main'", deploy["if"])
        for gate in ("github.actor == github.repository_owner",
                     "github.triggering_actor == github.repository_owner", "vars.GENERATED_BRANCH_MODE == '1'"):
            self.assertIn(gate, deploy["if"])
        self.assertNotIn("needs.fill.result", deploy["if"])  # Valid partial outputs can still publish.
        self.assertEqual(deploy["uses"], "./.github/workflows/generated-pages.yml")
        self.assertEqual(deploy["permissions"], {"contents": "read", "pages": "write", "id-token": "write", "actions": "read"})
        self.assertEqual(deploy["with"], {"suppress_failure_notice": "true"})
        pages = yaml.load((ROOT / ".github/workflows/generated-pages.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("workflow_call", pages["on"])
        self.assertNotIn("Conservative PE ModelScope fill", pages["on"]["workflow_run"]["workflows"])

    def test_modelscope_supplies_effective_permissions_for_both_notification_paths(self):
        def read(filename):
            return yaml.load((ROOT / ".github/workflows" / filename).read_text(), Loader=yaml.BaseLoader)

        workflow = read("conservative-pe-modelscope-fill.yml")
        pages = read("generated-pages.yml")
        notifier = read("notify-failure.yml")
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(workflow["jobs"]["fill"]["permissions"], {"contents": "write"})
        # A skipped job is still validated when GitHub expands reusable workflows.
        direct = workflow["jobs"]["notify-system-failure"]
        nested = pages["jobs"]["notify-system-failure"]
        self.assertEqual(direct["uses"], nested["uses"])
        self.assertEqual(direct["uses"], "./.github/workflows/notify-failure.yml")
        required = notifier["jobs"]["notify"].get("permissions", notifier["permissions"])
        self.assertEqual(required, {"contents": "read", "actions": "read"})
        self.assertEqual(direct["permissions"], required)
        self.assertEqual(nested["permissions"], required)
        for scope, access in (pages["permissions"] | required).items():
            self.assertEqual(workflow["jobs"]["deploy-reports"]["permissions"].get(scope), access, scope)

    def test_all_producers_notify_without_altering_review_workflows(self):
        count = 0
        for path in (ROOT / '.github/workflows').glob('*.yml'):
            doc = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
            if path.name in self.REVIEW | self.HELPERS | self.MANUAL_DIAGNOSTICS:
                self.assertNotIn('notify-system-failure', doc.get('jobs', {}), path.name)
                continue
            count += 1
            job = doc['jobs']['notify-system-failure']
            self.assertIn('failure()', job['if'], path.name)
            self.assertIn('cancelled()', job['if'], path.name)
            self.assertEqual(job['uses'], './.github/workflows/notify-failure.yml')
            self.assertEqual(job['secrets']['DISCORD_WEBHOOK_URL1'], '${{ secrets.DISCORD_WEBHOOK_URL1 }}')
            self.assertNotIn('DISCORD_WEBHOOK_URL', job['secrets'])
            self.assertEqual(set(job['needs']), set(doc['jobs']) - {'notify-system-failure'}, path.name)
            for name, producer in doc['jobs'].items():
                if name == 'notify-system-failure':
                    continue
                steps = producer.get('steps', [])

                def retried(step, *, steps=steps):
                    # A tolerated first attempt is fine only when a later, non-tolerated step
                    # retries the same action on its failure, so a second failure still fails the job.
                    return any(later.get('uses') == step.get('uses') and later.get('continue-on-error') != 'true'
                               and f"steps.{step.get('id')}.outcome == 'failure'" in later.get('if', '')
                               for later in steps[steps.index(step) + 1:])

                # External heartbeat is deliberately after collection: Healthchecks.io
                # independently alerts on a missing ping, and its transport must not
                # change the existing Discord/LINE notification flows.
                heartbeat = [s for s in steps if s.get('id') == 'external_heartbeat']
                if heartbeat:
                    self.assertEqual(path.name, 'daily-watchdog.yml')
                    self.assertEqual(name, 'check')
                    receipt = steps[-1]
                    self.assertTrue(receipt['name'].startswith('Scheduled delivery receipt '))
                    self.assertIn("steps.external_heartbeat.outcome == 'success'", receipt['if'])
                    self.assertEqual(receipt['run'], 'echo "Daily watchdog delivery finished"')
                    self.assertEqual(heartbeat, [steps[-2]])  # Final step that can have external effects.
                    self.assertEqual(heartbeat[0]['continue-on-error'], 'true')
                    self.assertEqual(heartbeat[0]['if'], '${{ always() && !cancelled() }}')
                    self.assertEqual(heartbeat[0]['env']['WATCHDOG_FAILED'], "${{ job.status == 'failure' }}")
                partial = [s for s in steps if s.get('continue-on-error') == 'true'
                           and s.get('id') not in ('collect_notification_outcomes', 'external_heartbeat') and not retried(s)]
                if partial:
                    self.assertTrue(all(s.get('id') for s in partial), path.name)
                    self.assertIn('notify_partial', producer['outputs'], path.name)
                    collector = next(s for s in producer['steps'] if s.get('id') == 'collect_notification_outcomes')
                    names = json.loads(collector['env']['NOTIFY_STEP_NAMES'])
                    self.assertTrue({s['id'] for s in partial} <= names.keys(), path.name)
        self.assertGreaterEqual(count, 24)

    def test_normal_daily_line_report_steps_are_preserved(self):
        doc = yaml.load((ROOT / '.github/workflows/schedule.yml').read_text(), Loader=yaml.BaseLoader)
        steps = doc['jobs']['build']['steps']
        for name in ('Run Screener', 'Run Dify Wall Street Report'):
            step = next(s for s in steps if s.get('name') == name)
            self.assertEqual(step['env']['LINE_ACCESS_TOKEN'], '${{ secrets.LINE_ACCESS_TOKEN }}')
        self.assertFalse(any(s.get('name') == 'Notify LINE on failure' for s in steps))

    def test_cancelled_run_fallback_uses_trusted_main_and_skips_reviews_and_sent_receipts(self):
        path = ROOT / '.github/workflows/failure-notice-fallback.yml'
        doc = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        names = set(doc['on']['workflow_run']['workflows'])
        expected = set()
        for path in (ROOT / '.github/workflows').glob('*.yml'):
            if path.name not in self.REVIEW | self.HELPERS | self.MANUAL_DIAGNOSTICS:
                expected.add(yaml.load(path.read_text(), Loader=yaml.BaseLoader)['name'])
        self.assertEqual(names, expected)
        job = doc['jobs']['fallback']
        self.assertIn('head_repository.full_name == github.repository', job['if'])
        self.assertIn("event != 'pull_request'", job['if'])
        checkout = job['steps'][0]
        self.assertEqual(checkout['with']['ref'], 'main')
        self.assertEqual(checkout['with']['persist-credentials'], 'false')
        sender = job['steps'][-1]
        self.assertIn("receipt.outputs.delivered != 'true'", sender['if'])
        self.assertEqual(sender['with']['discord-webhook'], '${{ secrets.DISCORD_WEBHOOK_URL1 }}')
        self.assertEqual(job['continue-on-error'], 'true')

    def test_delivery_receipt_is_uploadable_and_contains_only_run_id(self):
        doc = yaml.load((ROOT / '.github/workflows/notify-failure.yml').read_text(), Loader=yaml.BaseLoader)
        steps = doc['jobs']['notify']['steps']
        marker = next(step for step in steps if 'NOTICE_RUN_ID' in step.get('env', {}))
        upload = next(step for step in steps if 'actions/upload-artifact' in step.get('uses', ''))
        # upload-artifact excludes dotfiles by default; use a visible run-only file.
        self.assertFalse(Path(upload['with']['path']).name.startswith('.'))
        self.assertIn(upload['with']['path'], marker['run'])
        self.assertEqual(marker['env'], {'NOTICE_RUN_ID': '${{ github.run_id }}'})
        self.assertIn("outputs.delivered == 'true'", upload['if'])
        self.assertEqual(upload['with']['retention-days'], '1')

    def test_real_partial_collector_uses_outcome_and_emits_valid_github_outputs(self):
        doc = yaml.load((ROOT / '.github/workflows/universe-full.yml').read_text(), Loader=yaml.BaseLoader)
        job = doc['jobs']['build']
        step = next(s for s in job['steps'] if s.get('id') == 'collect_notification_outcomes')
        names = json.loads(step['env']['NOTIFY_STEP_NAMES'])
        self.assertEqual(names['archive_closure_scan'], 'Build market closure evidence from read-only archive')
        for label in ('Build breadth trading signals', 'Build market closure evidence from read-only archive',
                      'Publish derived closure evidence including the daily cohort'):
            target = next(key for key, value in names.items() if value == label)
            results = {key: {'outcome': 'success', 'conclusion': 'success'} for key in names}
            results[target] = {'outcome': 'failure', 'conclusion': 'success', 'outputs': {'private': TOKEN}}
            with tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / 'output'
                process = subprocess.run(['bash', '-euo', 'pipefail', '-c', step['run']], text=True, capture_output=True,
                    env={**os.environ, 'NOTIFY_STEP_RESULTS': json.dumps(results), 'NOTIFY_STEP_NAMES': json.dumps(names),
                         'GITHUB_OUTPUT': str(output)}, timeout=10)
                self.assertEqual(process.returncode, 0, process.stderr)
                values = dict(line.split('=', 1) for line in output.read_text().splitlines())
                self.assertEqual(values['has_partial'], 'true')
                self.assertEqual(json.loads(values['summary']), [label])
                self.assertNotIn(TOKEN, process.stdout + process.stderr + output.read_text())


if __name__ == '__main__':
    unittest.main()
