import unittest
from datetime import datetime, timedelta, timezone

from scripts import check_data_freshness, workflow_incidents as w


REPO = 'example/repository'
NOW = datetime(2026, 12, 16, 16, tzinfo=timezone.utc)


def run(number, conclusion, *, file='data-status.yml', event='schedule', branch='main', repo=REPO):
    return {'id': number, 'path': f'.github/workflows/{file}', 'updated_at': NOW.isoformat(),
            'status': 'completed', 'conclusion': conclusion, 'event': event, 'head_branch': branch,
            'name': 'ignore private or untrusted title', 'head_repository': {'full_name': repo}}


class WorkflowIncidentTest(unittest.TestCase):
    def test_groups_same_workflow_failure_once_and_does_not_use_cancelled_or_preview_recovery(self):
        rows = [run(1,'started'), run(2,'startup_failure'), run(3,'failure'), run(4,'cancelled'),
                run(5,'success',event='workflow_dispatch'), run(6,'success',branch='other'),
                run(7,'success',repo='other/fork'), run(8,'startup_failure',file='conservative-pe-ai.yml')]
        issues, checked = w.workflow_health(rows, REPO, NOW)
        key = 'workflow/data-status.yml'
        self.assertEqual(checked, {key})
        self.assertIn('已觀測 2 次', issues[key])
        self.assertNotIn('private', str(issues))
        state, events = check_data_freshness.plan(None, issues, checked, NOW)
        self.assertEqual([e['kind'] for e in events], ['failure'])
        state, events = check_data_freshness.plan(state, issues, checked, NOW+timedelta(minutes=2))
        self.assertEqual(events, [])
        rows.append(run(9,'success'))
        issues, checked = w.workflow_health(rows, REPO, NOW)
        state, events = check_data_freshness.plan(state, issues, checked, NOW+timedelta(minutes=5))
        self.assertEqual([e['kind'] for e in events], ['recovered'])
        _, events = check_data_freshness.plan(state, issues, checked, NOW+timedelta(minutes=7))
        self.assertEqual(events, [])

    def test_main_syntax_failure_survives_without_jobs_and_absence_does_not_resolve_it(self):
        rows = [run(1,'startup_failure'), run(2,'cancelled')]
        self.assertIn('工作流程語法', w.workflow_health(rows,REPO,NOW)[0]['workflow/data-status.yml'])
        self.assertEqual(w.check(lambda _path: {'total_count': 401, 'workflow_runs': rows},REPO,NOW), ({}, set()))
        self.assertEqual(w.workflow_health([rows[1]], REPO, NOW), ({}, set()))

    def test_completes_bounded_pages_and_rejects_mid_scan_rotation(self):
        first, second = [run(1, 'startup_failure')], [run(2, 'success',file='tw-chips.yml')]
        responses = iter([{'total_count': 2, 'workflow_runs': first}, {'total_count': 2, 'workflow_runs': second}])
        errors, checked = w.check(lambda path: next(responses),REPO,NOW)
        self.assertIn('workflow/data-status.yml', errors)
        self.assertIn('workflow/tw-chips.yml', checked)
        responses = iter([{'total_count': 2, 'workflow_runs': first}, {'total_count': 2, 'workflow_runs': first}])
        self.assertEqual(w.check(lambda path: next(responses),REPO,NOW), ({}, set()))
