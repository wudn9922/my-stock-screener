"""Offline, exchange-calendar-shaped fixtures. No production workflows or APIs."""
import copy
from datetime import datetime, timedelta
from http.client import IncompleteRead
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import yaml

from scripts import check_data_freshness as health

ROOT = Path(__file__).resolve().parents[1]


def clock(value='2026-11-06T01:30:00+00:00'):
    return datetime.fromisoformat(value)


def calendar():
    result = {'version': 1, 'validFrom': '2026-10-01', 'validTo': '2027-11-30', 'markets': {}}
    for market, suffix in [('TW', 'T05:30:00+00:00'), ('US', 'T21:00:00+00:00')]:
        result['markets'][market] = {'sessions': {day: {'close': int(clock(day+suffix).timestamp())}
            for day in ['2026-11-02','2026-11-03','2026-11-04','2026-11-05','2026-11-06','2026-11-09']}}
    return result


def sources(day='2026-11-05'):
    return {name: {'markets': {market if name == 'universe' else market.lower():
            {'lastDate' if name == 'archive' else 'asOf': day}
            for market in markets}}
            for name, (_, _, markets) in health.DATASETS.items()}


class ProducerHealthTest(unittest.TestCase):
    def test_full_coverage_floor_retention_and_missing_data_do_not_claim_recovery(self):
        data = {'breadth': {'markets': {
            'tw': {'scope': 'full', 'asOf': '2026-11-05', 'universeCount': 100, 'segments': {'all': {'count': 90}}},
            'us': {'scope': 'full', 'asOf': '2026-11-05', 'universeCount': 100, 'segments': {'all': {'count': 89}}},
        }}}
        issues, checked = health.producer_coverage_issues(calendar(), data, clock())
        self.assertEqual(checked, {'coverage/breadth/TW', 'coverage/breadth/US'})
        self.assertEqual(set(issues), {'coverage/breadth/US'})
        self.assertIn('89/100', issues['coverage/breadth/US'])
        row = data['breadth']['markets']['us']
        row['segments']['all']['count'] = 92  # This is the prior successful file.
        row['update'] = {'status': 'retained', 'reason': 'fixture not safe to echo'}
        issues, _ = health.producer_coverage_issues(calendar(), data, clock())
        self.assertIn('沿用 2026-11-05', issues['coverage/breadth/US'])
        self.assertNotIn('92', str(issues))
        self.assertNotIn('fixture', str(issues))
        row['scope'] = 'partial'
        self.assertNotIn('coverage/breadth/US', health.producer_coverage_issues(calendar(), data, clock())[1])

    def test_failed_event_producer_does_not_call_retained_data_current(self):
        old = {'version': 1, 'generatedAt': '2026-11-05T10:00:00Z', 'events': []}
        receipt = {'version': 1, 'status': 'kept', 'checkedAt': '2026-11-06T01:00:00Z'}
        issue, checked = health.upcoming_events_receipt_issue(old, receipt, clock())
        self.assertEqual(checked, {'upcoming-events'})
        self.assertIn('沿用舊資料', issue['upcoming-events'])
        self.assertEqual(health.upcoming_events_receipt_issue(old, None, clock()), ({}, set()))
        receipt.update(status='updated', artifactGeneratedAt=old['generatedAt'])
        self.assertEqual(health.upcoming_events_receipt_issue(old, receipt, clock()), ({}, health.UPCOMING_NOTICE_KEYS))


def events_snapshot(now, updates=None):
    artifact = {'version': 1, 'generatedAt': now.isoformat(), 'events': []}
    receipt = {'version': 1, 'checkedAt': now.isoformat(), 'artifactGeneratedAt': artifact['generatedAt'],
               'status': 'updated'}
    if updates is not None:
        artifact['alertSourceUpdates'] = updates
        if 'TWO:notice' in updates:
            receipt.update(status='partial', reason='tpex-notice', sourceUpdate=copy.deepcopy(updates['TWO:notice']))
    return artifact, receipt


class UpcomingEventSourceHealthTest(unittest.TestCase):
    notice = 'upcoming-events/TWO:notice'
    disposal = 'upcoming-events/TWO:disposal'

    def observe(self, now, updates, sessions=None):
        artifact, receipt = events_snapshot(now, updates)
        return health.upcoming_events_receipt_issue(artifact, receipt, now,
                                                     calendar() if sessions is None else sessions)

    def test_confirmed_current_production_pattern_is_quiet_and_keeps_the_snapshot(self):
        now = clock('2026-12-17T15:25:08Z')
        cal = calendar()
        cal['markets']['TW']['sessions']['2026-12-17'] = {'close': int(clock('2026-12-17T05:30Z').timestamp())}
        updates = {'TWO:notice': {'status': 'retained', 'through': '2026-12-17'}}
        artifact, receipt = events_snapshot(now, updates)
        self.assertEqual(receipt['status'], 'partial')
        before = copy.deepcopy((artifact, receipt))
        issues, checked = health.upcoming_events_receipt_issue(artifact, receipt, now, cal)
        self.assertEqual(issues, {})
        self.assertNotIn(self.notice, checked)
        self.assertIn(self.disposal, checked)
        self.assertNotIn(health.UPCOMING_EVENTS, checked)
        self.assertEqual(health.plan(None, issues, checked, now)[1], [])
        self.assertEqual(before, (artifact, receipt))

    def test_counts_completed_sessions_not_calendar_days_or_successful_runs(self):
        original = {'TWO:notice': {'status': 'retained', 'through': '2026-11-02'}}
        # Four scheduled days since Monday but Friday has not closed yet.
        preclose = clock('2026-11-06T05:29:59Z')
        issues, checked = self.observe(preclose, original)
        self.assertEqual(issues, {})
        self.assertNotIn(self.notice, checked)
        close = clock('2026-11-06T05:30:00Z')
        issues, checked = self.observe(close, original)  # No intermediate runs needed.
        self.assertIn('4 個已收盤交易日', issues[self.notice])
        self.assertIn(self.notice, checked)
        weekend = clock('2026-11-08T00:00:00Z')
        cal = calendar()
        del cal['markets']['TW']['sessions']['2026-11-04']  # Exchange holiday.
        self.assertEqual(self.observe(weekend, original, cal)[0], {})
        self.assertIn('4 個已收盤交易日', self.observe(weekend, original)[0][self.notice])

    def test_missing_expired_or_conflicting_proof_never_recovers(self):
        now = clock()
        for update in ({'status': 'unavailable'}, {'status': 'retained', 'through': '2026-11-07'},
                       {'status': 'retained', 'through': None}, {'status': 'retained', 'through': '2026-1-01'}):
            with self.subTest(update=update):
                issues, checked = self.observe(now, {'TWO:notice': update})
                self.assertIn('缺少可驗證', issues[self.notice])
                self.assertIn(self.notice, checked)
        issues, checked = self.observe(now, {'TWO:notice': {'status': 'retained', 'through': '2026-11-05'}}, {})
        self.assertIn('無法核對交易日曆', issues[self.notice])
        self.assertIn(self.notice, checked)
        artifact, receipt = events_snapshot(now, {'TWO:notice': {'status': 'retained', 'through': '2026-11-05'}})
        receipt['sourceUpdate']['through'] = '2026-11-04'
        issues, checked = health.upcoming_events_receipt_issue(artifact, receipt, now, calendar())
        self.assertIn(health.UPCOMING_EVENTS, issues)
        self.assertNotIn(self.notice, checked)
        self.assertNotIn(self.disposal, checked)
        receipt['artifactGeneratedAt'] = '2026-11-06T00:00:00Z'
        self.assertIn('無法核對', health.upcoming_events_receipt_issue(artifact, receipt, now, calendar())[0][health.UPCOMING_EVENTS])
        old = dict(artifact, generatedAt='2026-11-03T10:00:00Z')
        for payload in (None, old):
            issues, checked = health.upcoming_events_receipt_issue(payload, receipt, now, calendar())
            self.assertEqual(set(issues), {health.UPCOMING_EVENTS})
            self.assertNotIn(self.notice, checked)
        # Partial content without a valid matching receipt is not grace or recovery.
        for sidecar in (None, dict(receipt, checkedAt='2026-11-09T00:00:00Z'), dict(receipt, status='unknown')):
            issues, checked = health.upcoming_events_receipt_issue(artifact, sidecar, now, calendar())
            self.assertIn('缺少可核對', issues[health.UPCOMING_EVENTS])
            self.assertNotIn(self.notice, checked)

    def test_source_isolation_same_local_day_and_no_false_recovery_after_interruption(self):
        morning = clock('2026-11-06T07:50:00Z')
        status = {'TWO:notice': {'status': 'unavailable'}, 'TWO:disposal': {'status': 'retained', 'through': '2026-11-02'}}
        issues, checked = self.observe(morning, status)
        self.assertEqual(set(issues), {self.notice, self.disposal})
        previous, events = health.plan(None, issues, checked, morning)
        self.assertEqual({e['key'] for e in events}, {self.notice, self.disposal})
        later = clock('2026-11-06T15:59:59Z')
        state, events = health.plan(previous, *self.observe(later, status), later)
        self.assertEqual(events, [])
        # Taipei midnight, still November 6 UTC. Only the genuinely overdue
        # source may repeat. Returning to verified grace is NOT a recovery.
        next_day = clock('2026-11-06T16:00:00Z')
        status['TWO:notice'] = {'status': 'retained', 'through': '2026-11-06'}
        state, events = health.plan(state, *self.observe(next_day, status), next_day)
        self.assertEqual([(e['kind'], e['key']) for e in events], [('failure', self.disposal)])
        self.assertTrue(state['problems'][self.notice]['active'])
        before = state
        stopped, jobs = health.upcoming_events_receipt_issue(None, None, next_day)
        state, events = health.plan(state, stopped, jobs, next_day)
        self.assertTrue(state['problems'][self.notice]['active'])
        self.assertNotIn('recovered', [e['kind'] for e in events])
        self.assertTrue(before['problems'][self.disposal]['active'])
        del status['TWO:notice']  # The producer now verified a fresh notice source.
        state, events = health.plan(state, *self.observe(next_day, status), next_day)
        self.assertEqual([(e['kind'], e['key']) for e in events], [('recovered', self.notice)])
        self.assertTrue(state['problems'][self.disposal]['active'])
        self.assertEqual(health.plan(state, *self.observe(next_day, status), next_day)[1], [])

    def test_receipt_avoids_cached_state_loss_duplicates_and_does_not_suppress_unrelated_failures(self):
        now = clock('2026-11-06T16:02:00Z')
        alerts = {self.notice: 'notice issue', self.disposal: 'disposal issue', 'archive/TW': 'archive issue'}
        proposed, events = health.plan(None, alerts, set(), now)
        original = copy.deepcopy(proposed)
        prior = 'Upcoming events notice accepted 2026-11-07 failure:upcoming-events/TWO:notice'
        other_day = 'Upcoming events notice accepted 2026-11-06 failure:upcoming-events/TWO:disposal'
        with patch.object(health.workflow_delivery_status, 'watchdog_notice_receipts',
                          return_value=({prior, other_day}, True)) as scan:
            remaining, marker = health.deduplicate_upcoming_event_notices(None, proposed, events, now, lambda _: None,
                                                                         run_id=7, run_attempt=2)
            scan.assert_called_once_with(unittest.mock.ANY, '2026-11-07', run_id=7, run_attempt=2)
        self.assertEqual(set(e['key'] for e in remaining), {self.disposal, 'archive/TW'})
        self.assertEqual(marker, '2026-11-07 failure:upcoming-events/TWO:disposal')
        self.assertEqual(proposed, original)
        with patch.object(health.workflow_delivery_status, 'watchdog_notice_receipts', return_value=({prior}, False)):
            remaining, marker = health.deduplicate_upcoming_event_notices(None, proposed, events, now, lambda _: None)
        self.assertEqual([e['key'] for e in remaining], ['archive/TW'])
        self.assertEqual(marker, '')
        self.assertIn(self.notice, proposed['problems'])  # Known accepted despite incomplete history.
        self.assertNotIn(self.disposal, proposed['problems'])  # Unknown delivery stays pending.

        historical = {'version': 1, 'problems': {self.notice: {'active': True, 'summary': 'prior'}}}
        proposed, events = health.plan(historical, {}, {self.notice}, now)
        with patch.object(health.workflow_delivery_status, 'watchdog_notice_receipts', return_value=({prior}, True)):
            remaining, marker = health.deduplicate_upcoming_event_notices(historical, proposed, events, now, lambda _: None)
        self.assertEqual([e['kind'] for e in remaining], ['recovered'])
        self.assertEqual(marker, '2026-11-07 recovered:upcoming-events/TWO:notice')
        self.assertFalse(proposed['problems'][self.notice]['active'])
        with patch.object(health.workflow_delivery_status, 'watchdog_notice_receipts', return_value=(set(), False)):
            remaining, marker = health.deduplicate_upcoming_event_notices(historical, proposed, events, now, lambda _: None)
        self.assertEqual((remaining, marker), ([], ''))
        self.assertTrue(proposed['problems'][self.notice]['active'])


class WarrantProducerHealthTest(unittest.TestCase):
    NOW = clock('2026-11-06T14:00:00Z')
    KEY = 'producer/warrants'
    HELD = 'Warrant catalogue held (official source unavailable)'
    PUBLISH = 'Publish the warrant-owned files'
    OLD_SLOT = '2026-11-05T12:24:00+00:00'
    NEW_SLOT = '2026-11-06T12:24:00+00:00'

    @staticmethod
    def run_row(run_id, day, *, event='schedule', attempt=1, created='12:25:00'):
        return dict(id=run_id, head_branch='main', status='completed', conclusion='success',
                    run_attempt=attempt, event=event,
                    created_at=f'{day}T{created}Z', updated_at=f'{day}T13:00:00Z')

    @staticmethod
    def step(name, created, at='12:55:00', conclusion='success'):
        return dict(name=name, status='completed', conclusion=conclusion,
                    completed_at=f'{created["created_at"][:10]}T{at}Z')

    @staticmethod
    def job(row, steps, *, name='refresh'):
        return dict(name=name, status='completed', conclusion='success',
                    run_id=row['id'], run_attempt=row['run_attempt'], steps=steps)

    def lookup(self, row):
        return self.job(row, [self.step('External scheduled delivery opt-in', row, '12:24:05')],
                        name='delivery-slot / lookup')

    def held_jobs(self, row):
        return [self.job(row, [self.step(self.HELD, row), self.step(self.PUBLISH, row, conclusion='skipped')])]

    def published_jobs(self, row, slot=NEW_SLOT, *, publish=PUBLISH, receipt='success'):
        return [self.job(row, [self.step(publish, row, '12:56:00'),
                self.step('Scheduled delivery receipt ' + slot, row, '12:57:00', receipt)])]

    def fixture(self, runs, by_attempt, *, total_count=None):
        calls = []

        def fetch(path):
            calls.append(path)
            if path.startswith('actions/workflows/warrant-data.yml/runs?'):
                query = parse_qs(urlsplit(path).query)
                self.assertEqual(query['branch'], ['main'])
                self.assertEqual(query['status'], ['completed'])
                self.assertTrue(query['created'][0].startswith('>='))
                return {'total_count': len(runs) if total_count is None else total_count, 'workflow_runs': runs}
            for (run_id, attempt), jobs in by_attempt.items():
                if path == f'actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=30':
                    return jobs if isinstance(jobs, dict) else {'total_count': len(jobs), 'jobs': jobs}
            self.fail(f'Unexpected metadata request: {path}')

        return fetch, calls

    def assert_held(self, fetch):
        issues, checked = health.warrant_publication_issue(fetch, self.NOW)
        self.assertEqual(checked, {self.KEY})
        self.assertIn('保留舊主檔', issues[self.KEY])

    def test_hold_and_publish_labels_match_real_warrant_refresh_steps(self):
        source = ROOT / '.github/workflows/warrant-data.yml'
        steps = yaml.safe_load(source.read_text(encoding='utf-8'))['jobs']['refresh']['steps']
        names = [step.get('name') for step in steps]
        guard = health.scheduled_workflow_guard
        receipt = 'Scheduled delivery receipt ${{ needs.delivery-slot.outputs.slot }}'
        self.assertEqual(guard.WARRANT_HELD_STEP, self.HELD)
        self.assertEqual(guard.WARRANT_PUBLISH_STEP, self.PUBLISH)
        for label in (guard.WARRANT_HELD_STEP, guard.WARRANT_PUBLISH_STEP, receipt):
            self.assertEqual(names.count(label), 1, label)
        held, published, delivered = (names.index(label) for label in (self.HELD, self.PUBLISH, receipt))
        self.assertLess(held, published)
        self.assertLess(published, delivered)
        self.assertEqual(steps[held]['if'], "steps.build_warrants.outputs.retained == 'true'")
        self.assertEqual(steps[published]['if'], "steps.build_warrants.outputs.retained != 'true'")
        self.assertEqual(steps[delivered]['if'],
                         "needs.delivery-slot.outputs.slot != '' && steps.publish_warrants.outcome == 'success'")

    def test_new_official_publish_and_receipt_clear_old_hold(self):
        older, newer = self.run_row(16, '2026-11-05'), self.run_row(19, '2026-11-06')
        fetch, _ = self.fixture([older, newer], {(16, 1): self.held_jobs(older), (19, 1): self.published_jobs(newer)})
        self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, {self.KEY}))

    def test_recovery_rejects_legacy_publish_label_and_missing_or_skipped_receipt(self):
        older, newer = self.run_row(16, '2026-11-05'), self.run_row(19, '2026-11-06')
        for jobs in (self.published_jobs(newer, publish='Publish warrant-owned files'),
                     [self.job(newer, [self.step(self.PUBLISH, newer)])],
                     self.published_jobs(newer, receipt='skipped')):
            with self.subTest(jobs=jobs):
                fetch, _ = self.fixture([newer, older], {(16, 1): self.held_jobs(older), (19, 1): jobs})
                self.assert_held(fetch)

    def test_receipt_cannot_be_borrowed_from_another_job_in_the_same_attempt(self):
        older, newer = self.run_row(16, '2026-11-05'), self.run_row(19, '2026-11-06')
        refresh = [self.job(newer, [self.step(self.PUBLISH, newer)])]
        other = self.job(newer, [self.step('Scheduled delivery receipt ' + self.NEW_SLOT, newer)], name='verify')
        fetch, _ = self.fixture([newer, older], {(16, 1): self.held_jobs(older), (19, 1): [*refresh, other]})
        self.assert_held(fetch)

    def test_manual_preview_cannot_clear_hold_without_formal_opt_in_in_same_attempt(self):
        older = self.run_row(16, '2026-11-05')
        manual = self.run_row(19, '2026-11-06', event='workflow_dispatch', created='12:22:00')
        jobs = self.published_jobs(manual)
        fetch, _ = self.fixture([manual, older], {(16, 1): self.held_jobs(older), (19, 1): jobs})
        self.assert_held(fetch)
        fetch, _ = self.fixture([manual, older], {(16, 1): self.held_jobs(older),
                                                 (19, 1): [self.lookup(manual), *jobs]})
        self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, {self.KEY}))

    def test_newer_noop_attempt_does_not_erase_an_earlier_recovery_in_the_same_run(self):
        older = self.run_row(16, '2026-11-05')
        newer = self.run_row(19, '2026-11-06', attempt=3)
        middle = {**newer, 'run_attempt': 2}
        saved = {**newer, 'run_attempt': 1}
        for noop in ([], self.published_jobs(newer, receipt='skipped')):
            with self.subTest(noop=noop):
                fetch, calls = self.fixture([newer, older], {
                    (16, 1): self.held_jobs(older), (19, 3): noop,
                    (19, 2): self.published_jobs(middle),
                    (19, 1): self.held_jobs(saved),
                })
                self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, {self.KEY}))
                self.assertEqual([line for line in calls if '/runs/19/' in line], [
                    'actions/runs/19/attempts/3/jobs?per_page=30',
                    'actions/runs/19/attempts/2/jobs?per_page=30',
                ])

    def test_newest_proven_hold_supersedes_same_run_publication(self):
        newest = self.run_row(19, '2026-11-06', attempt=2)
        earlier = {**newest, 'run_attempt': 1}
        fetch, calls = self.fixture([newest], {
            (19, 2): self.held_jobs(newest), (19, 1): self.published_jobs(earlier),
        })
        self.assert_held(fetch)
        self.assertNotIn('actions/runs/19/attempts/1/jobs?per_page=30', calls)

    def test_mixed_attempt_or_damaged_metadata_does_not_fall_back_to_old_recovery(self):
        newest = self.run_row(19, '2026-11-06', attempt=2)
        earlier = {**newest, 'run_attempt': 1}
        for corrupt in (self.published_jobs(earlier), {'total_count': 1, 'jobs': []}):
            with self.subTest(corrupt=corrupt):
                fetch, calls = self.fixture([newest], {
                    (19, 2): corrupt, (19, 1): self.published_jobs(earlier),
                })
                self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, set()))
                self.assertNotIn('actions/runs/19/attempts/1/jobs?per_page=30', calls)

    def test_attempt_scan_is_bounded_and_incomplete_scan_is_unknown(self):
        newest = self.run_row(19, '2026-11-06', attempt=3)
        earlier = {**newest, 'run_attempt': 1}
        fetch, calls = self.fixture([newest], {
            (19, 3): [], (19, 2): [], (19, 1): self.published_jobs(earlier),
        })
        with patch.object(health, 'WARRANT_ATTEMPT_SCAN_LIMIT', 2):
            self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, set()))
        self.assertNotIn('actions/runs/19/attempts/1/jobs?per_page=30', calls)

    def test_replayed_slot_and_out_of_order_receipt_cannot_clear_hold(self):
        older, newer = self.run_row(16, '2026-11-05'), self.run_row(19, '2026-11-06')
        reversed_steps = self.published_jobs(newer)
        reversed_steps[0]['steps'][1]['completed_at'] = '2026-11-06T12:50:00Z'
        for jobs in (self.published_jobs(newer, self.OLD_SLOT), reversed_steps):
            fetch, _ = self.fixture([newer, older], {(16, 1): self.held_jobs(older), (19, 1): jobs})
            self.assert_held(fetch)

    def test_retry_of_older_slot_cannot_hide_the_later_hold(self):
        old_retry = self.run_row(16, '2026-11-05', attempt=3)
        old_retry['updated_at'] = '2026-11-06T13:05:00Z'
        old_jobs = self.published_jobs(old_retry, self.OLD_SLOT)
        old_jobs[0]['steps'][0]['completed_at'] = '2026-11-06T13:01:00Z'
        old_jobs[0]['steps'][1]['completed_at'] = '2026-11-06T13:03:00Z'
        new_hold = self.run_row(19, '2026-11-06')
        fetch, _ = self.fixture([old_retry, new_hold], {(16, 3): old_jobs, (19, 1): self.held_jobs(new_hold)})
        self.assert_held(fetch)

    def test_truncated_or_incomplete_api_metadata_never_predicts_recovery(self):
        older, newer = self.run_row(16, '2026-11-05'), self.run_row(19, '2026-11-06')
        good, held = self.published_jobs(newer), self.held_jobs(older)
        def interrupted_response(_path):
            raise IncompleteRead(b'{}', 80)

        for fetch in (
            interrupted_response,
            self.fixture([newer, older], {(16, 1): held, (19, 1): good}, total_count=3)[0],
            self.fixture([newer, older], {(16, 1): held, (19, 1): {'total_count': 2, 'jobs': good}})[0],
            self.fixture([newer, older], {(16, 1): held, (19, 1): {'jobs': good}})[0],
        ):
            self.assertEqual(health.warrant_publication_issue(fetch, self.NOW), ({}, set()))


class PublishedArtifactHealthTest(unittest.TestCase):
    def test_partial_coverage_and_stale_published_indices_are_distinct(self):
        samples = {
            'financials-index': {'version': 1, 'generatedAt': '2026-11-01T00:00:00Z', 'items': ['fixture']},
            'ma-index': {'version': 3, 'generatedAt': '2026-10-01T00:00:00Z'},
            'pe-stress': {'version': 1, 'generatedAt': '2026-11-04T00:00:00Z', 'rows': {}},
        }
        errors, checked, partial = health.artifact_age_issues(samples, clock())
        self.assertEqual(checked, {'artifact/financials-index', 'artifact/ma-index'})
        self.assertEqual(set(errors), {'artifact/ma-index'})
        self.assertEqual(partial, {'pe-ai-coverage', 'pe-stress'})
        self.assertNotIn('fixture', str(errors))


class SourceDateTest(unittest.TestCase):
    def test_current_data_and_one_session_lag_are_healthy(self):
        issues, checked = health.evaluate(calendar(), sources(), clock())
        self.assertEqual(issues, {})
        self.assertEqual(len(checked), 11)  # two calendars plus nine market datasets
        self.assertEqual(health.evaluate(calendar(), sources('2026-11-04'), clock())[0], {})

    def test_three_completed_session_lag_alerts_each_market_source(self):
        issues, _ = health.evaluate(calendar(), sources('2026-11-03'), clock('2026-11-06T08:00:00+00:00'))
        self.assertEqual(len(issues), 7)
        self.assertNotIn('breakouts/TW', issues)
        self.assertNotIn('breakouts/US', issues)
        self.assertIn('3 個交易日', issues['archive/TW'])
        self.assertIn('2 個交易日', issues['archive/US'])

    def test_weekly_breakouts_allow_five_sessions_but_alert_after_six(self):
        cal = calendar()
        for market, suffix in [('TW', 'T05:30:00+00:00'), ('US', 'T21:00:00+00:00')]:
            sessions = cal['markets'][market]['sessions']
            day = datetime(2026, 11, 10)
            while day.date() <= datetime(2026, 11, 20).date():
                if day.weekday() < 5:
                    key = day.date().isoformat()
                    sessions[key] = {'close': int(clock(key + suffix).timestamp())}
                day += timedelta(days=1)
        now = clock('2026-11-20T23:00:00+00:00')
        data = sources('2026-11-20')
        data['breakouts']['markets']['tw']['asOf'] = '2026-11-13'
        data['breakouts']['markets']['us']['asOf'] = '2026-11-13'
        issues, _ = health.evaluate(cal, data, now)
        self.assertNotIn('breakouts/TW', issues)
        self.assertNotIn('breakouts/US', issues)
        data['breakouts']['markets']['tw']['asOf'] = '2026-11-09'
        data['breakouts']['markets']['us']['asOf'] = '2026-11-09'
        issues, _ = health.evaluate(cal, data, now)
        self.assertEqual(set(issues), {'breakouts/TW', 'breakouts/US'})
        self.assertIn('每週更新一次', issues['breakouts/TW'])

    def test_warning_unavailable_always_alerts_but_current_retained_does_not(self):
        data = sources()
        data['warnings']['markets']['us']['update'] = {'status': 'unavailable', 'reason': 'must not copy arbitrary source text'}
        issues, _ = health.evaluate(calendar(), data, clock())
        self.assertEqual(set(issues), {'warnings/US'})
        self.assertIn('unavailable', issues['warnings/US'])
        self.assertNotIn('arbitrary', str(issues))
        # Retained data that already covers the latest closed session is current.
        data = sources()
        data['warnings']['markets']['us']['update'] = {'status': 'retained', 'reason': 'must not copy arbitrary source text'}
        self.assertEqual(health.evaluate(calendar(), data, clock())[0], {})
        # Retained data one session behind alerts, stricter than the normal one-session grace.
        data = sources('2026-11-04')
        data['warnings']['markets']['us']['update'] = {'status': 'retained', 'reason': 'must not copy arbitrary source text'}
        issues, _ = health.evaluate(calendar(), data, clock())
        self.assertEqual(set(issues), {'warnings/US'})
        self.assertIn('retained', issues['warnings/US'])
        self.assertNotIn('arbitrary', str(issues))
        data['warnings']['markets']['us'].pop('asOf')
        issues, _ = health.evaluate(calendar(), data, clock())
        self.assertIn('缺少有效資料日', issues['warnings/US'])

    def test_weekends_holidays_and_new_york_early_close_use_published_timestamps(self):
        cal = calendar()
        cal['markets']['US']['sessions'] = {
            '2026-11-25': {'close': int(clock('2026-11-25T21:00:00+00:00').timestamp())},
            '2026-11-27': {'close': int(clock('2026-11-27T18:00:00+00:00').timestamp())},
            '2026-11-30': {'close': int(clock('2026-11-30T21:00:00+00:00').timestamp())},
        }
        self.assertEqual(str(health.completed_sessions(cal, 'US', clock('2026-11-27T17:59:59+00:00'))[-1]), '2026-11-25')
        self.assertEqual(str(health.completed_sessions(cal, 'US', clock('2026-11-27T18:00:00+00:00'))[-1]), '2026-11-27')
        self.assertEqual(str(health.completed_sessions(cal, 'US', clock('2026-11-29T12:00:00+00:00'))[-1]), '2026-11-27')
        self.assertEqual(str(health.completed_sessions(cal, 'US', clock('2026-11-30T19:00:00+00:00'))[-1]), '2026-11-27')

    def test_intraday_today_is_not_the_expected_closed_session(self):
        self.assertEqual(str(health.completed_sessions(calendar(), 'TW', clock())[-1]), '2026-11-05')
        self.assertEqual(str(health.completed_sessions(calendar(), 'TW', clock('2026-11-06T05:30:00+00:00'))[-1]), '2026-11-06')

    def test_missing_sources_dates_and_expired_calendar_fail_as_observable_issues(self):
        data = sources(); data['archive'] = None
        issues, _ = health.evaluate(calendar(), data, clock())
        self.assertEqual(set(issues), {'archive/TW','archive/US'})
        data = sources(); data['universe']['markets']['TW']['asOf'] = 'PRIVATE-MALFORMED-DATE'
        issues, _ = health.evaluate(calendar(), data, clock())
        self.assertEqual(set(issues), {'universe/TW'})
        self.assertNotIn('PRIVATE', str(issues))
        cal = calendar(); cal['validTo'] = '2026-11-04'
        issues, checked = health.evaluate(cal, sources(), clock())
        self.assertEqual(set(issues), {'calendar/TW','calendar/US'})
        self.assertEqual(checked, set(issues))



class TWIIVolumeWatchdogTest(unittest.TestCase):
    def test_latest_zero_gets_one_trading_day_grace_then_notifies_and_recovers(self):
        zero = ("Date,Open,High,Low,Close,Volume\n"
                "2026-11-04,1.0000,2.0000,1.0000,2.0000,4161800\n"
                "2026-11-05,1.0000,2.0000,1.0000,2.0000,0\n")
        issues, checked = health.twii_volume_issue(calendar(), zero, clock())
        self.assertEqual(issues, {})  # 11/05 only just closed
        self.assertEqual(checked, {"volume/^TWII"})
        # 11/06 has completed; even though its volume is positive, 11/05
        # still being zero proves the previous day was not recovered.
        next_day = zero + "2026-11-06,1.0000,2.0000,1.0000,2.0000,6000000\n"
        issues, checked = health.twii_volume_issue(
            calendar(), next_day, clock("2026-11-06T08:00:00+00:00"))
        self.assertEqual(set(issues), {"volume/^TWII"})
        self.assertIn("2026-11-05", issues["volume/^TWII"])
        state, events = health.plan(None, issues, checked, clock("2026-11-06T08:00:00+00:00"))
        self.assertEqual([e["kind"] for e in events], ["failure"])
        positive = next_day.replace("2.0000,0\n", "2.0000,4239400\n")
        issues, checked = health.twii_volume_issue(
            calendar(), positive, clock("2026-11-06T08:00:00+00:00"))
        self.assertEqual(issues, {})
        self.assertEqual(checked, {"volume/^TWII"})
        _, events = health.plan(state, issues, checked, clock("2026-11-06T08:00:00+00:00"))
        self.assertEqual([e["kind"] for e in events], ["recovered"])

    def test_weekend_does_not_count_as_extra_session(self):
        first = ("Date,Open,High,Low,Close,Volume\n"
                 "2026-11-05,1,2,1,2,4000000\n"
                 "2026-11-06,1,2,1,2,0\n")
        friday = clock("2026-11-06T08:00:00+00:00")
        self.assertEqual(health.twii_volume_issue(calendar(), first, friday)[0], {})
        self.assertEqual(health.twii_volume_issue(
            calendar(), first, clock("2026-11-08T08:00:00+00:00"))[0], {})
        monday = first + "2026-11-09,1,2,1,2,0\n"
        issues, _ = health.twii_volume_issue(
            calendar(), monday, clock("2026-11-09T08:00:00+00:00"))
        self.assertIn("2026-11-06", issues["volume/^TWII"])

    def test_older_unrepaired_zero_does_not_silently_recover_after_ten_days(self):
        older = ("Date,Open,High,Low,Close,Volume\n"
                 "2026-11-05,1,2,1,2,0\n"
                 "2026-11-06,1,2,1,2,6000000\n"
                 "2026-11-09,1,2,1,2,7000000\n")
        issues, checked = health.twii_volume_issue(
            calendar(), older, clock("2026-11-09T08:00:00+00:00"))
        self.assertIn("2026-11-05", issues["volume/^TWII"])
        self.assertEqual(checked, {"volume/^TWII"})

    def test_old_session_or_unavailable_archive_never_signals_false_recovery(self):
        prior = ("Date,Open,High,Low,Close,Volume\n"
                 "2026-11-04,1.0000,2.0000,1.0000,2.0000,0\n")
        for data in (prior, None, "<html>invalid</html>"):
            self.assertEqual(health.twii_volume_issue(calendar(), data, clock()), ({}, set()))
        self.assertEqual(health.twii_volume_issue(
            calendar(), prior, clock("2026-11-06T08:00:00+00:00")), ({}, set()))


class DedupeRecoveryTest(unittest.TestCase):
    def test_same_problem_only_once_per_taipei_day_then_notifies_next_day(self):
        issues={'archive/TW':'封存台股落後'}
        state, events = health.plan(None, issues, set(issues), clock())
        self.assertEqual(len(events), 1)
        same, events = health.plan(state, issues, set(issues), clock('2026-11-06T14:00:00+00:00'))
        self.assertEqual(events, [])
        _, events = health.plan(same, issues, set(issues), clock('2026-11-06T17:00:00+00:00'))
        self.assertEqual(len(events), 1)  # next Taipei day, not next UTC day

    def test_recovery_notifies_once_and_keeps_other_unchecked_problems(self):
        old, _ = health.plan(None, {'archive/TW':'台股落後','archive/US':'美股落後'}, {'archive/TW','archive/US'}, clock())
        state, events = health.plan(old, {}, {'archive/TW'}, clock())
        self.assertEqual([e['kind'] for e in events], ['recovered'])
        self.assertIn('已恢復', events[0]['summary'])
        self.assertTrue(state['problems']['archive/US']['active'])
        self.assertFalse(state['problems']['archive/TW']['active'])
        self.assertEqual(health.plan(state, {}, {'archive/TW'}, clock())[1], [])

    def test_calendar_failure_does_not_falsely_recover_a_stale_source(self):
        old, _ = health.plan(None, {'archive/TW':'台股落後'}, {'archive/TW'}, clock())
        issues, checked = health.evaluate(None, sources(), clock())
        state, events = health.plan(old, issues, checked, clock())
        self.assertTrue(state['problems']['archive/TW']['active'])
        self.assertFalse(any(e['kind'] == 'recovered' for e in events))

    def test_plan_does_not_commit_before_delivery_and_failed_delivery_can_retry(self):
        previous={'version':1,'problems':{}}
        before=copy.deepcopy(previous)
        proposed, first=health.plan(previous, {'warnings/US':'未更新'}, {'warnings/US'}, clock())
        self.assertEqual(previous,before)
        self.assertNotEqual(proposed,previous)
        self.assertEqual(health.plan(previous, {'warnings/US':'未更新'}, {'warnings/US'}, clock())[1],first)

    def test_damaged_cache_does_not_block_check_or_report_false_recovery(self):
        for problems in (None, ['wrong shape'], {'archive/TW': 'wrong shape'}):
            state, events = health.plan({'version': 1, 'problems': problems},
                                       {'archive/TW': '台股落後'}, {'archive/TW'}, clock())
            self.assertEqual([event['kind'] for event in events], ['failure'])
            self.assertTrue(state['problems']['archive/TW']['active'])

    def test_daily_report_keeps_success_running_missing_and_saturday_rules(self):
        now=clock('2026-11-08T17:23:00+00:00') # Taipei Monday, checks Sunday
        self.assertFalse(health.daily_report_issue([{'head_branch':'main','conclusion':'success'}],now)[0])
        self.assertIn('仍在執行',health.daily_report_issue([{'head_branch':'main','status':'in_progress'}],now)[0]['daily-report'])
        self.assertIn('完全沒有執行',health.daily_report_issue([],now)[0]['daily-report'])
        self.assertEqual(health.daily_report_issue([],clock('2026-11-07T17:23:00+00:00')),({},set()))

    def test_daily_report_queries_main_and_only_recovers_for_main(self):
        now = clock('2026-11-08T17:23:00+00:00')  # Taipei Monday, checks Sunday
        failed = {'head_branch': 'main', 'status': 'completed', 'conclusion': 'failure'}
        others = [dict(failed, head_branch=branch, conclusion='success') for branch in ('feature', None)]
        others.append({'head_branch': 'feature', 'status': 'in_progress'})

        def open_runs(request, timeout):
            query = parse_qs(urlsplit(request.full_url).query)
            self.assertEqual(query['branch'], ['main'])
            self.assertEqual(query['created'], ['2026-11-07T16:00:00+00:00..2026-11-08T16:00:00+00:00'])
            return io.BytesIO(json.dumps({'workflow_runs': [failed, *others]}).encode())

        runs = health.github_daily_runs('example/repository', 'fixture', now, opener=open_runs)
        issues, checked = health.daily_report_issue(runs, now)
        self.assertIn('沒有成功的執行', issues['daily-report'])
        state, events = health.plan(None, issues, checked, now)
        self.assertEqual([event['kind'] for event in events], ['failure'])
        issues, checked = health.daily_report_issue(others, now)
        self.assertIn('完全沒有執行', issues['daily-report'])
        state, events = health.plan(state, issues, checked, now)
        self.assertEqual(events, [])
        self.assertTrue(state['problems']['daily-report']['active'])
        issues, checked = health.daily_report_issue([*others, dict(failed, conclusion='success')], now)
        self.assertEqual([event['kind'] for event in health.plan(state, issues, checked, now)[1]], ['recovered'])

    def test_watchdog_checks_every_research_asset_and_radar(self):
        at = clock("2026-11-06T09:33:00Z")
        current = {"asOf": "2026-11-05", "status": "ok"}
        series = dict.fromkeys(health.research.ASSET_NAMES, current)
        series["usdtwd"] = dict(current, status="stale")
        series["btcusdt"] = dict(current, asOf="2026-11-02")
        issues, checked = health.research_issues(calendar(), {"series": series}, dict(current, status="stale"), at)
        self.assertEqual(set(issues), {"world/usdtwd", "world/btcusdt", "sec-radar"})
        self.assertEqual(len(checked), 13)
        self.assertNotIn("sec-radar", health.research_issues(None, None, current, at)[1])

    def test_cli_prepares_without_persisting_until_explicit_delivery_commit(self):
        data = sources('2026-11-02')
        by_path = {path: data[name] for name, (_, path, _) in health.DATASETS.items()}
        by_path['docs/report/market-calendar.json'] = calendar()
        by_path['docs/report/data-status.json'] = None
        by_path['docs/report/breadth.json'] = None  # Older fixture does not expose typed coverage.
        by_path['docs/report/upcoming-events.json'] = {'version': 1, 'events': [], 'generatedAt': '2026-11-05T10:00:00Z'}
        by_path['docs/report/upcoming-events-status.json'] = {'version': 1, 'status': 'updated',
            'checkedAt': '2026-11-05T10:00:00Z', 'artifactGeneratedAt': '2026-11-05T10:00:00Z'}
        by_path['docs/report/financials/index.json'] = {'version': 1, 'generatedAt': '2026-11-05T10:00:00Z', 'items': ['fixture']}
        by_path['docs/report/ma-selector/index.json'] = {'version': 3, 'generatedAt': '2026-11-05T10:00:00Z'}
        by_path['docs/report/conservative-pe-stress.json'] = {'version': 1, 'generatedAt': '2026-11-05T10:00:00Z', 'rows': {'MOCK': {}}}
        current = {"status": "ok", "asOf": "2026-11-05"}
        by_path['docs/report/research/world-assets.json'] = {'series': dict.fromkeys(health.research.ASSET_NAMES, current)}
        by_path['docs/report/research/sec-radar.json'] = current
        fetched = []
        def fetch(repo, ref, path, token):
            self.assertEqual(repo, 'example/repository')
            self.assertEqual(ref, 'kline-archive' if path == 'manifest.json' else 'generated')
            fetched.append(path)
            return by_path[path]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ['--state-dir', str(root), '--now', '2026-11-06T01:30:00Z']
            env = {'GITHUB_REPOSITORY': 'example/repository', 'GH_TOKEN': 'PRIVATE-TEST-TOKEN',
                   'GENERATED_BRANCH_MODE': '1', 'GITHUB_OUTPUT': str(root / 'output')}
            with patch.dict(os.environ, env), patch.object(health, 'github_json', side_effect=fetch), \
                 patch.object(health, 'github_text', return_value=None), \
                 patch.object(health, 'github_daily_runs', return_value=[{'head_branch': 'main', 'conclusion': 'success'}]), \
                 patch.object(health.workflow_incidents, 'check', return_value=({}, set())), \
                 patch.object(health, 'warrant_publication_issue', return_value=({}, set())), \
                 patch.object(health.workflow_delivery_status, 'observe_expected', return_value={}):
                self.assertEqual(health.main(args), 0)
                first = health.read_json(root / 'events.json')
                self.assertEqual(len(first), 7)
                self.assertFalse((root / 'state.json').exists())
                self.assertEqual(health.main(args), 0)
                self.assertEqual(health.read_json(root / 'events.json'), first)
                self.assertEqual(health.main(args + ['--commit']), 0)
                self.assertTrue((root / 'state.json').exists())
                self.assertEqual(health.main(args), 0)
                self.assertEqual(health.read_json(root / 'events.json'), [])
            self.assertEqual(set(fetched), set(by_path))
            for path in root.iterdir():
                self.assertNotIn('PRIVATE-TEST-TOKEN', path.read_text())


class ExternalDeliveryNoticeTest(unittest.TestCase):
    def test_cli_never_notifies_if_readonly_notice_history_is_unavailable_or_already_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ['--state-dir', str(root), '--now', '2026-11-06T01:30:00Z']
            observations = {'schedule.yml': {'status': 'missing', 'missingSlots': ['2026-11-05T08:47:00Z']}}
            env = {'GITHUB_REPOSITORY': 'example/repo', 'GH_TOKEN': 'private-fixture',
                   'GITHUB_RUN_ID': '999', 'GITHUB_RUN_ATTEMPT': '2'}
            modules = health.workflow_delivery_status
            with patch.dict(os.environ, env, clear=True), patch.object(health, 'github_json', return_value=None), \
                 patch.object(health, 'github_daily_runs', return_value=[{'head_branch': 'main', 'conclusion': 'success'}]), \
                 patch.object(health.workflow_incidents, 'check', return_value=({}, set())), \
                 patch.object(health, 'warrant_publication_issue', return_value=({}, set())), \
                 patch.object(modules, 'observe_expected', return_value=observations), \
                 patch.object(health.scheduled_workflow_guard, 'github_request', return_value=lambda _: None), \
                 patch.object(modules, 'notice_already_accepted') as notified:
                for existing in (None, True, False):
                    notified.return_value = existing
                    self.assertEqual(health.main(args), 0)
                    events = health.read_json(root / 'events.json')
                    self.assertEqual(any(event['key'] == health.DELIVERY_ISSUE for event in events), existing is False)
                notified.assert_called_with(unittest.mock.ANY, '2026-11-06', run_id=999, run_attempt=2)

    def test_combines_only_configured_external_misses_once_per_taipei_day(self):
        slot = '2026-12-04T17:23:00+00:00'
        observed = {
            'schedule.yml': {'status': 'missing', 'missingSlots': [slot]},
            'fundamentals.yml': {'status': 'missing', 'missingSlots': [slot]},
            'market-calendar.yml': {'status': 'missing', 'missingSlots': [slot]},  # GitHub-only
            'universe-full.yml': {'status': 'unknown', 'missingSlots': []},
        }
        summary = health.external_delivery_issue(observed)
        self.assertIn('每日報告（12/05 01:23）', summary)
        self.assertIn('官方財報（12/05 01:23）', summary)
        self.assertNotIn('市場行事曆', summary)
        self.assertNotIn('全市場', summary)
        issues = {health.DELIVERY_ISSUE: summary}
        first, events = health.plan(None, issues, set(), clock('2026-12-04T17:30:00+00:00'))
        self.assertEqual(len(events), 1)
        later, events = health.plan(first, {health.DELIVERY_ISSUE: 'another miss'}, set(),
                                    clock('2026-12-05T15:50:00+00:00'))
        self.assertEqual(events, [])
        recovered, events = health.plan(later, {}, {health.DELIVERY_ISSUE}, clock('2026-12-05T15:55:00+00:00'))
        self.assertFalse(recovered['problems'][health.DELIVERY_ISSUE]['active'])
        self.assertEqual(events, [])  # No second update/recovery message that day.
        _, events = health.plan(recovered, issues, set(), clock('2026-12-05T16:05:00+00:00'))
        self.assertEqual(len(events), 1)


class ExternalHeartbeatTest(unittest.TestCase):
    def test_delivery_requires_a_real_health_check_and_completed_side_effects(self):
        import yaml

        with (ROOT / '.github/workflows/daily-watchdog.yml').open() as source:
            workflow = yaml.load(source, Loader=yaml.BaseLoader)
        jobs = workflow['jobs']
        self.assertIn("github.event_name == 'schedule'", jobs['delivery-slot']['if'])
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.delivery", jobs['delivery-slot']['if'])
        self.assertEqual(jobs['delivery-slot']['with']['file'], 'daily-watchdog.yml')
        self.assertEqual(jobs['check']['needs'], 'delivery-slot')
        self.assertIn("needs.delivery-slot.result == 'skipped' ||", jobs['check']['if'])
        self.assertIn("needs.delivery-slot.outputs.skip == 'false'", jobs['check']['if'])
        receipt = jobs['check']['steps'][-1]
        self.assertEqual(receipt['name'], "Scheduled delivery receipt ${{ needs.delivery-slot.outputs.slot }}")
        self.assertIn("needs.delivery-slot.outputs.slot != ''", receipt['if'])
        for critical in ('health', 'health_cache_restore', 'external_heartbeat'):
            self.assertIn(f"steps.{critical}.outcome == 'success'", receipt['if'])
        self.assertIn("steps.health.outputs.has_events == 'false' ||", receipt['if'])
        self.assertIn("steps.health_notice.outcome == 'success' && steps.health_notice.outputs.delivered == 'true'", receipt['if'])
        self.assertIn("steps.health.outputs.state_changed == 'false' ||", receipt['if'])
        self.assertIn("steps.commit_health_state.outcome == 'success' && steps.health_cache_save.outcome == 'success'", receipt['if'])
        self.assertNotIn('continue-on-error', receipt)

    def test_heartbeat_structure_and_offline_shell(self):
        import subprocess
        import yaml

        workflow = yaml.safe_load((ROOT / '.github/workflows/daily-watchdog.yml').read_text())
        steps = workflow['jobs']['check']['steps']
        step = next(step for step in steps if step.get('id') == 'external_heartbeat')
        self.assertEqual(step['name'], 'Ping external watchdog heartbeat')
        self.assertTrue(step['continue-on-error'])
        self.assertEqual(step['if'], '${{ always() && !cancelled() }}')
        self.assertEqual(step['env']['WATCHDOG_FAILED'],
                         "${{ job.status == 'failure' || steps.collect_notification_outcomes.outputs.has_partial == 'true' }}")
        self.assertEqual(step['env']['HEALTHCHECK_PING_URL'], '${{ secrets.HEALTHCHECK_PING_URL }}')
        self.assertNotIn('secrets.', step['run'])
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / 'curl'
            fake.write_text('#!/bin/sh' + chr(10) +
                            'printf "%s\n" "$@" > "$CAPTURE"' + chr(10) +
                            'printf "%s" "${FAKE_STATUS:-204}"' + chr(10) +
                            'echo script-private-fixture >&2' + chr(10) +
                            'exit "${FAKE_EXIT:-0}"' + chr(10))
            fake.chmod(0o755)
            capture = Path(folder) / 'args'
            env = dict(os.environ, PATH=folder + os.pathsep + os.environ['PATH'], CAPTURE=str(capture))
            for url, failed, expected in (
                ('', 'false', None),
                ('https://example.invalid/heartbeat', 'false', 'https://example.invalid/heartbeat'),
                ('https://example.invalid/heartbeat/', 'true', 'https://example.invalid/heartbeat/fail'),
            ):
                capture.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-c', step['run']],
                    env=dict(env, HEALTHCHECK_PING_URL=url, WATCHDOG_FAILED=failed),
                    capture_output=True, text=True, check=True)
                if expected is None:
                    self.assertFalse(capture.exists())
                    self.assertEqual(result.stdout.count('::notice::'), 1)
                else:
                    self.assertEqual(capture.read_text().splitlines(), [
                        '--fail', '--silent', '--max-time', '10', '--retry', '3',
                        '--output', '/dev/null', '--write-out', '%{http_code}', '--', expected])
                    self.assertNotIn(url, result.stdout + result.stderr)
            failed = subprocess.run(['bash', '-e', '-c', step['run']],
                env=dict(env, HEALTHCHECK_PING_URL='https://example.invalid/offline-only',
                         WATCHDOG_FAILED='true', FAKE_STATUS='503', FAKE_EXIT='22'),
                capture_output=True, text=True)
            self.assertEqual(failed.returncode, 1)
            self.assertIn('HTTP 503', failed.stdout)
            for marker in ('script-private-fixture', 'offline-only'):
                self.assertNotIn(marker, failed.stdout + failed.stderr)


if __name__ == '__main__':
    unittest.main()
