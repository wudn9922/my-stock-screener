"""Read-only production-data watchdog. Notification delivery is a separate action.

Only session dates and producer status are inspected. Never changes prices,
archive contents, calculated metrics or the normal daily report delivery.
"""
import argparse
import csv
import io
import copy
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

if __package__:
    from . import research_freshness as research
    from . import scheduled_workflow_guard, workflow_delivery_status, workflow_incidents
else:
    import research_freshness as research
    import scheduled_workflow_guard
    import workflow_delivery_status
    import workflow_incidents

try:
    from scripts import jsonio
except ModuleNotFoundError as error:  # Direct invocation: python scripts/<name>.py
    if error.name != "scripts":
        raise
    import jsonio


DATASETS = {
    'archive': ('kline-archive', 'manifest.json', ('TW', 'US')),
    'warnings': (None, 'docs/report/market-warnings.json', ('TW', 'US')),
    'breadth-signals': (None, 'docs/report/breadth-signals.json', ('US',)),
    'breakouts': (None, 'docs/report/breakouts.json', ('TW', 'US')),
    'universe': (None, 'docs/report/universe.json', ('TW', 'US')),
}
LABELS = {'archive': 'K 線封存', 'warnings': '多頭末期警示', 'breadth-signals': '寬度訊號',
          'breakouts': '全市場進場成功率', 'universe': '全市場選股'}


def iso_day(value):
    try:
        if not isinstance(value, str) or re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) is None:
            return None
        return date.fromisoformat(value)
    except ValueError:
        return None


def completed_sessions(calendar, market, now):
    if not isinstance(calendar, dict) or calendar.get('version') != 1:
        raise ValueError('交易日曆無法讀取')
    today = now.astimezone(ZoneInfo('Asia/Taipei' if market == 'TW' else 'America/New_York')).date()
    start, end = iso_day(calendar.get('validFrom')), iso_day(calendar.get('validTo'))
    if not start or not end or not start <= today <= end:
        raise ValueError('交易日曆未涵蓋今天')
    markets = calendar.get('markets', {})
    row = markets.get(market) if isinstance(markets, dict) else None
    sessions = row.get('sessions') if isinstance(row, dict) else None
    if not isinstance(sessions, dict):
        raise ValueError('交易日曆缺少市場')
    result = []
    for day, row in sessions.items():
        parsed = iso_day(day)
        close = row.get('close') if isinstance(row, dict) else None
        if parsed is None or type(close) is not int or not start <= parsed <= end:
            raise ValueError('交易日曆格式不完整')
        if close <= now.timestamp():
            result.append(parsed)
    if not result:
        raise ValueError('交易日曆缺少已收盤交易日')
    return sorted(result)


def evaluate(calendar, sources, now):
    """Issues plus checked keys, so an unavailable source cannot falsely recover."""
    issues, checked = {}, set()
    for market in ('TW', 'US'):
        calendar_key = f'calendar/{market}'
        checked.add(calendar_key)
        try:
            sessions = completed_sessions(calendar, market, now)
        except ValueError as error:
            issues[calendar_key] = f'{market}：{error}'
            continue
        expected = sessions[-1]
        for source, (_, _, markets) in DATASETS.items():
            if market not in markets:
                continue
            key = f'{source}/{market}'
            checked.add(key)
            payload = sources.get(source)
            if not isinstance(payload, dict):
                issues[key] = f'{LABELS[source]} {market}：來源無法讀取'
                continue
            markets = payload.get('markets')
            row = markets.get(market if source == 'universe' else market.lower()) if isinstance(markets, dict) else None
            if not isinstance(row, dict):
                issues[key] = f'{LABELS[source]} {market}：缺少市場資料'
                continue
            observed = iso_day(row.get('lastDate' if source == 'archive' else 'asOf'))
            status = row.get('update', {}).get('status') if isinstance(row.get('update'), dict) else None
            if source == 'warnings' and status == 'unavailable':
                issues[key] = f'{LABELS[source]} {market}：本次未更新（{status}），資料日 {observed or "未知"}'
                continue
            if observed is None:
                issues[key] = f'{LABELS[source]} {market}：缺少有效資料日'
                continue
            # The 30-day left edge can undercount a long outage, but >=2 known
            # closed sessions still proves the requested >1-session threshold.
            lag = sum(session > observed for session in sessions)
            # A retained file that already covers the latest closed session is
            # current: a later rerun failing to refetch the same day is not stale.
            if source == 'warnings' and status == 'retained' and lag >= 1:
                issues[key] = f'{LABELS[source]} {market}：本次未更新（retained），資料日 {observed}，應至 {expected}'
                continue
            if observed > expected:
                issues[key] = f'{LABELS[source]} {market}：資料日晚於最近已收盤交易日 {expected}'
            elif source == 'breakouts':
                # Weekly Saturday producer: tolerate six completed sessions;
                # seven or more means the weekly result missed its catch-up window.
                if lag > 6:
                    issues[key] = f'{LABELS[source]} {market}：資料日 {observed}，應至 {expected}，至少落後 {lag} 個交易日（每週更新一次）'
            elif lag > 1:
                issues[key] = f'{LABELS[source]} {market}：資料日 {observed}，應至 {expected}，至少落後 {lag} 個交易日'
    return issues, checked


def producer_coverage_issues(calendar, read, now):
    """Observe producer evidence without changing gates or publishing new data.

    A retained snapshot has its old numerator, not the failed attempt's
    numerator. Treat those as distinct rather than reporting an old pass.
    """
    issues, checked = {}, set()
    for source, label in (('breadth', '全市場寬度'), ('warnings', '多頭末期警示'), ('breakouts', '全市場進場成功率')):
        doc = read.get(source)
        markets = doc.get('markets') if isinstance(doc, dict) else None
        for market in ('TW', 'US'):
            key = f'coverage/{source}/{market}'
            row = markets.get(market.lower()) if isinstance(markets, dict) else None
            if not isinstance(row, dict) or row.get('scope') != 'full':
                continue  # Unknown/old schema is never evidence of recovery.
            observed = iso_day(row.get('asOf'))
            update = row.get('update')
            mode = update.get('status') if isinstance(update, dict) else None
            if mode in {'retained', 'unavailable'}:
                checked.add(key)
                action = '覆蓋不足，沿用' if mode == 'retained' else '本次無法更新，最後資料日'
                issues[key] = f'{label} {market}：{action} {observed or "未知"}'
                continue
            if source == 'breadth':
                segment = (row.get('segments') or {}).get('all') if isinstance(row.get('segments'), dict) else None
                valid = segment.get('count') if isinstance(segment, dict) else None
            else:
                valid = row.get('evaluated')
            listed = row.get('universeCount')
            if type(valid) is not int or type(listed) is not int or not 0 <= valid <= listed or listed < 1:
                continue
            checked.add(key)
            if valid * 10 < listed * 9:  # Same exact 90% floor as producers; never change the denominator.
                issues[key] = f'{label} {market}：有效日線 {valid:,}/{listed:,}，未達 90%'
                continue
            if observed is None:
                issues[key] = f'{label} {market}：缺少有效資料日'
                continue
            try:
                dates = completed_sessions(calendar, market, now)
            except ValueError:
                checked.discard(key)
                continue
            if observed > dates[-1]:
                issues[key] = f'{label} {market}：資料日超過最近已收盤交易日'
            elif source == 'breadth' and sum(day > observed for day in dates) > 1:
                issues[key] = f'{label} {market}：資料日 {observed}，應至 {dates[-1]}'
    return issues, checked


UPCOMING_EVENTS = 'upcoming-events'
UPCOMING_ALERT_NAMES = {
    'TW:notice': '上市注意股', 'TW:disposal': '上市處置股',
    'TWO:notice': '櫃買注意股', 'TWO:disposal': '櫃買處置股',
}
UPCOMING_NOTICE_KEYS = frozenset({UPCOMING_EVENTS, *(f'{UPCOMING_EVENTS}/{source}' for source in UPCOMING_ALERT_NAMES)})
RETAINED_ALERT_SESSION_GRACE = 3


def upcoming_events_receipt_issue(payload, receipt, now, calendar=None):
    """Observe each official source without confusing grace with a recovery."""
    key = UPCOMING_EVENTS
    if not (isinstance(payload, dict) and payload.get('version') == 1 and isinstance(payload.get('events'), list)):
        return {key: '即將到來事件：資料尚未取得'}, {key}
    try:
        built = scheduled_workflow_guard.parse_timestamp(payload['generatedAt'])
    except (ValueError, TypeError, KeyError):
        return {key: '即將到來事件：資料時間無法確認'}, {key}
    if now - built > timedelta(hours=36) or built > now:
        return {key: '即將到來事件：公開資料時間已過期或無法確認'}, {key}
    updates = payload.get('alertSourceUpdates', {})

    def unknown_receipt():
        # Historically complete payloads can lack a sidecar. But a claim
        # about retained/omitted inputs cannot qualify without that proof.
        if updates != {}:
            return {key: '即將到來事件：缺少可核對的官方來源回執'}, {key}
        return {}, set()

    if not isinstance(receipt, dict) or receipt.get('version') != 1:
        return unknown_receipt()
    try:
        checked_at = scheduled_workflow_guard.parse_timestamp(receipt['checkedAt'])
    except (ValueError, TypeError, KeyError):
        return unknown_receipt()
    if not built <= checked_at <= now:
        return unknown_receipt()
    mode = receipt.get('status')
    if not isinstance(mode, str):
        return unknown_receipt()
    if mode in {'kept', 'refused'}:
        action = '沿用舊資料' if mode == 'kept' else '本次未發布'
        return {key: f'即將到來事件：來源驗證未通過，{action}'}, {key}
    if mode not in {'updated', 'partial'}:
        return unknown_receipt()
    if receipt.get('artifactGeneratedAt') != payload['generatedAt']:
        # Independently fetched files may straddle two atomic publications.
        # Mismatched bytes cannot back a grace period or prove recovery.
        return {key: '即將到來事件：來源狀態與已發布快照無法核對'}, {key}
    if not isinstance(updates, dict) or not updates.keys() <= UPCOMING_ALERT_NAMES.keys():
        return {key: '即將到來事件：無法驗證官方來源狀態'}, {key}
    if (mode == 'partial' and (receipt.get('reason') != 'tpex-notice' or 'TWO:notice' not in updates
                               or receipt.get('sourceUpdate') != updates['TWO:notice'])
            or mode == 'updated' and 'TWO:notice' in updates):
        return {key: '即將到來事件：櫃買注意股歷史無法驗證'}, {key}

    issues, checked = {}, {key} if mode == 'updated' and not updates else set()
    for source, label in UPCOMING_ALERT_NAMES.items():
        source_key = f'{key}/{source}'
        if source not in updates:
            # This publication passed the existing official source checks. An
            # older artifact with no matching receipt never takes this path.
            checked.add(source_key)
            continue
        update = updates[source]
        through = iso_day(update.get('through')) if isinstance(update, dict) else None
        if (not isinstance(update, dict) or update.get('status') != 'retained'
                or through is None or through > built.astimezone(ZoneInfo('Asia/Taipei')).date()):
            issues[source_key] = f'即將到來事件 · {label}：缺少可驗證的來源快照，本次不列為已更新'
            checked.add(source_key)
            continue
        try:
            sessions = completed_sessions(calendar, 'TW', now)
            lag = sum(day > through for day in sessions)
            if through < iso_day(calendar['validFrom']) and lag <= RETAINED_ALERT_SESSION_GRACE:
                raise ValueError('交易日曆不含來源資料日')
        except ValueError:
            issues[source_key] = f'即將到來事件 · {label}：沿用至 {through}，但無法核對交易日曆'
            checked.add(source_key)
            continue
        if lag > RETAINED_ALERT_SESSION_GRACE:
            issues[source_key] = f'即將到來事件 · {label}：歷史沿用至 {through}，至少落後 {lag} 個已收盤交易日'
            checked.add(source_key)
        # Verified short retention is intentionally unchecked: it must neither
        # send an alarm nor close a previous incident on this source.
    return issues, checked


WARRANT_WORKFLOW = 'warrant-data.yml'
WARRANT_RUN_LIMIT = 12
WARRANT_JOB_LIMIT = 30
# Bound the total Actions jobs requests; a partial scan cannot replace verified health.
WARRANT_ATTEMPT_SCAN_LIMIT = 36


def _complete_warrant_listing(payload, key, limit):
    rows, total = payload[key], payload.get('total_count')
    if not isinstance(rows, list) or type(total) is not int or not 0 <= total <= limit or len(rows) != total:
        raise ValueError('Incomplete warrant Actions evidence')
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError('Invalid warrant Actions evidence')
    return rows


def _warrant_steps(job):
    steps = job['steps']
    if not isinstance(steps, list) or not all(isinstance(step, dict) and isinstance(step.get('name'), str) for step in steps):
        raise ValueError('Invalid warrant step metadata')
    return steps


def _warrant_step_at(steps, name, created, updated):
    steps = [step for step in steps if step.get('name') == name]
    if len(steps) != 1 or steps[0].get('status') != 'completed' or steps[0].get('conclusion') != 'success':
        return None
    completed = scheduled_workflow_guard.parse_timestamp(steps[0]['completed_at'])
    return completed if created <= completed <= updated else None


def _warrant_outcome(jobs, run_id, attempt, external, slot, created, updated):
    # The caller reads the attempt-specific endpoint. If a field is present,
    # it must agree too; never combine a publish, receipt or opt-in across jobs
    # belonging to different runs/attempts.
    if any(type(job.get('run_id')) is not int or job['run_id'] != run_id
           or type(job.get('run_attempt', attempt)) is not int or job.get('run_attempt', attempt) != attempt
           for job in jobs):
        raise ValueError('Warrant job identity mismatch')
    completed = [job for job in jobs if job.get('status') == 'completed' and job.get('conclusion') == 'success']
    refresh = [job for job in completed if job.get('name') == 'refresh']
    if len(refresh) != 1:
        return None

    opted_in_at = None
    if external:
        lookup = [job for job in completed if job.get('name') == 'delivery-slot / lookup']
        if len(lookup) != 1:
            return None
        opted_in_at = _warrant_step_at(_warrant_steps(lookup[0]), scheduled_workflow_guard.EXTERNAL_OPT_IN, created, updated)
        if opted_in_at is None:
            return None

    steps = _warrant_steps(refresh[0])
    publish_step = scheduled_workflow_guard.WARRANT_PUBLISH_STEP
    published = _warrant_step_at(steps, publish_step, created, updated)
    held = _warrant_step_at(steps, scheduled_workflow_guard.WARRANT_HELD_STEP, created, updated)
    receipt = _warrant_step_at(steps, f'{scheduled_workflow_guard.RECEIPT} {slot.isoformat()}', created, updated)
    if published and receipt and not held and (opted_in_at or created) <= published <= receipt:
        return receipt, 'published'
    has_successful_receipt = any(step['name'].startswith(scheduled_workflow_guard.RECEIPT)
                                 and step.get('conclusion') == 'success' for step in steps)
    if held and not published and not has_successful_receipt and (opted_in_at or created) <= held and any(
            step.get('name') == publish_step and step.get('status') == 'completed'
            and step.get('conclusion') == 'skipped' for step in steps):
        return held, 'held'
    return None


def warrant_publication_issue(fetch, now):
    """Only exact, same-attempt evidence can change warrant catalogue health."""
    key = 'producer/warrants'
    since = (now - timedelta(days=3)).astimezone(timezone.utc).replace(microsecond=0)
    clock = scheduled_workflow_guard.clock_for(WARRANT_WORKFLOW)
    query = urllib.parse.urlencode({'branch': 'main', 'status': 'completed', 'created': '>=' + since.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                    'per_page': WARRANT_RUN_LIMIT})
    outcomes, seen = [], set()
    requests = 0
    try:
        inventory = fetch(f'actions/workflows/{WARRANT_WORKFLOW}/runs?{query}')
        for run in _complete_warrant_listing(inventory, 'workflow_runs', WARRANT_RUN_LIMIT):
            if run.get('head_branch') != 'main' or run.get('status') != 'completed':
                raise ValueError('Unexpected warrant run')
            event = run.get('event')
            if event not in {'schedule', 'workflow_dispatch'}:
                continue
            run_id, attempt = run.get('id'), run.get('run_attempt')
            if (type(run_id) is not int or run_id <= 0 or run_id in seen
                    or type(attempt) is not int or attempt < 1):
                raise ValueError('Invalid warrant run identity')
            seen.add(run_id)
            created = scheduled_workflow_guard.parse_timestamp(run['created_at'])
            updated = scheduled_workflow_guard.parse_timestamp(run['updated_at'])
            if not since <= created <= updated <= now:
                raise ValueError('Warrant run outside inventory window')
            external = event == 'workflow_dispatch'
            slot = scheduled_workflow_guard.dispatch_slot(clock, created) if external else clock.containing_slot(created)
            # A rerun with no effective publication or hold doesn't erase the
            # latest affirmative evidence for this run/slot. As in published_run,
            # read attempts newest first and stop at the first proven outcome.
            for number in range(attempt, 0, -1):
                requests += 1
                if requests > WARRANT_ATTEMPT_SCAN_LIMIT:
                    raise ValueError('Warrant attempt scan limit exceeded')
                path = f'actions/runs/{run_id}/attempts/{number}/jobs?per_page={WARRANT_JOB_LIMIT}'
                jobs = _complete_warrant_listing(fetch(path), 'jobs', WARRANT_JOB_LIMIT)
                if result := _warrant_outcome(jobs, run_id, number, external, slot, created, updated):
                    at, outcome = result
                    outcomes.append((slot, at, run_id, outcome))
                    break
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError):
        return {}, set()  # Unknown or truncated evidence cannot clear or invent a hold.
    if not outcomes:
        return {}, set()
    if max(outcomes)[-1] == 'held':
        return {key: '權證資料：官方來源暫時無法取得，本次保留舊主檔'}, {key}
    return {}, {key}


PUBLISHED_ARTIFACTS = {
    'financials-index': ('財報歷史索引', 'docs/report/financials/index.json', {1}, 'items', timedelta(days=7)),
    'ma-index': ('建議均線索引', 'docs/report/ma-selector/index.json', {2, 3, 4, 5, 6}, None, timedelta(days=35)),
    'pe-stress': ('保守本益比壓力測試快照', 'docs/report/conservative-pe-stress.json', {1}, 'rows', timedelta(days=4)),
}


def artifact_age_issues(samples, now):
    """Only published index age, not proof of complete financial or AI coverage."""
    issues, checked, partial = {}, set(), {'pe-ai-coverage'}
    for label, (name, _, versions, required, limit) in PUBLISHED_ARTIFACTS.items():
        key = f'artifact/{label}'
        payload = samples.get(label)
        try:
            if not isinstance(payload, dict) or payload.get('version') not in versions:
                raise ValueError('unobserved version')
            if required and (not isinstance(payload.get(required), (dict, list)) or not payload[required]):
                raise ValueError('missing inventory')
            stamp = scheduled_workflow_guard.parse_timestamp(payload['generatedAt'])
            if stamp > now:
                raise ValueError('future publication')
        except (ValueError, TypeError, KeyError):
            partial.add(label)
            continue  # Unobserved data cannot recover a previous problem.
        checked.add(key)
        if now - stamp > limit:
            stamp_day = stamp.astimezone(ZoneInfo('Asia/Taipei')).date()
            issues[key] = f'{name}：公開索引最後更新 {stamp_day}，超過 {limit.days} 天'
    return issues, checked, partial


def research_issues(calendar, world, radar, now):
    """Never infer freshness from the enclosing publication timestamp."""
    issues, checked = {}, set()
    series = world.get("series") if isinstance(world, dict) else None
    series = series if isinstance(series, dict) else {}
    # Completed UTC days (weekdays for FX/futures), bounded like the stock watchdog.
    cutoff = (now.astimezone(timezone.utc) - timedelta(hours=research.PUBLISH_HOURS)).date()
    days = [cutoff - timedelta(days=n) for n in range(1, 32)]
    weekdays = [day for day in days if day.weekday() < 5]

    def inspect(key, label, row, sessions, delay):
        observed = iso_day(row.get("asOf")) if isinstance(row, dict) else None
        if not observed or row.get("status") != "ok":
            issues[key] = f"{label}：未更新或來源無法讀取，資料日 {observed or '未知'}"
        elif not sessions:
            return  # Broken calendar: don't send a false recovery.
        elif observed > now.astimezone(timezone.utc).date():
            issues[key] = f"{label}：資料日在未來"
        elif sum(day > observed for day in sessions) > delay:
            issues[key] = f"{label}：資料日 {observed}，應至 {max(sessions)}"
        checked.add(key)

    for key, label in research.ASSET_NAMES.items():
        inspect("world/" + key, label, series.get(key), days if key == "btcusdt" else weekdays, research.ASSET_LAG)
    try:
        sessions = completed_sessions(calendar, "US", now)
    except ValueError:
        sessions = []
    inspect("sec-radar", "SEC 雷達", radar, sessions, research.RADAR_LAG)
    return issues, checked


def twii_volume_issue(calendar, raw_csv, now):
    """Latest *completed* TW session only; absence cannot imply recovery."""
    key = "volume/^TWII"
    if not isinstance(raw_csv, str):
        return {}, set()
    try:
        sessions = completed_sessions(calendar, "TW", now)
        expected = sessions[-1].isoformat()
        reader = csv.DictReader(io.StringIO(raw_csv))
        if reader.fieldnames != ["Date", "Open", "High", "Low", "Close", "Volume"]:
            return {}, set()
        rows = list(reader)
        if not rows or rows[-1]["Date"] != expected:
            return {}, set()  # Delayed/unavailable archive cannot imply recovery.
        by_date = {r["Date"]: r["Volume"] for r in rows}
        # The most recently closed day gets one FULL trading-session grace.
        # Still-zero volume on a previous session is a confirmed backlog.
        aged = sorted(day for day, value in by_date.items()
                     if "2026-11-05" <= day < expected and value == "0")
        if aged:
            return {key: f"^TWII {aged[0]} 成交量隔一個交易日仍為 0（封存尚未補回）"}, {key}
        value = by_date.get(expected)
        if value is None or not re.fullmatch(r"\d+", value):
            return {}, set()
        # Fresh same-session zero: intentionally no failure; prior stale
        # problems can recover if all older inspected sessions are positive.
        return {}, {key}
    except (ValueError, KeyError, csv.Error):
        return {}, set()


def daily_report_issue(runs, now):
    """Keep the existing six-hour report-day window and Sunday-Friday policy."""
    target = (now.astimezone(ZoneInfo('Asia/Taipei')) - timedelta(hours=6)).date()
    key = 'daily-report'
    if target.weekday() == 5:  # no scheduled Saturday daily report
        return {}, set()
    if runs is None:
        return {key: f'{target} 每日報告：無法查詢執行狀態'}, {key}
    # A successful dispatch from another branch cannot recover production.
    runs = [run for run in runs if run.get('head_branch') == 'main']
    if any(run.get('conclusion') == 'success' for run in runs):
        return {}, {key}
    detail = '仍在執行，尚未完成' if any(run.get('status') != 'completed' for run in runs) else '沒有成功的執行' if runs else '完全沒有執行'
    return {key: f'{target} 每日報告：{detail}'}, {key}


DELIVERY_ISSUE = 'external-delivery'


def cross_check_issues(status, previous):
    """
    {key: summary} for figures that suddenly contradict each other in more stocks (statement_crosscheck.py). Told once
    per rise: a key an earlier notice holds is left out, and the end of a rise is no recovery worth a message.
    """
    document = status.get('statementCrossCheck') if isinstance(status, dict) else None
    problems = previous.get('problems') if isinstance(previous, dict) else None
    known = problems if isinstance(problems, dict) else {}
    result = {}
    for item in (document.get('checks') or []) if isinstance(document, dict) else []:
        alert = item.get('alert') if isinstance(item, dict) else None
        if not isinstance(alert, dict) or not iso_day(alert.get('since')):
            continue
        key = f"statement-check:{item.get('id')}:{alert['since']}"
        if key not in known:
            result[key] = f"{item.get('label')}：從 {alert.get('from')} 檔變成 {item.get('off')} 檔，請看網站「資料狀態」的數字核對"
    return result


def external_delivery_issue(observations):
    missing = []
    for filename, result in observations.items():
        if filename not in workflow_delivery_status.EXTERNALLY_EXPECTED or result.get('status') != 'missing':
            continue
        label = scheduled_workflow_guard.SCHEDULES[filename][0]
        slots = [scheduled_workflow_guard.parse_timestamp(slot).astimezone(ZoneInfo('Asia/Taipei'))
                 .strftime('%m/%d %H:%M') for slot in result['missingSlots']]
        missing.append(f'{label}（{"、".join(slots)}）')
    return f'外部觸發未抵達：{"、".join(missing)}' if missing else None


def plan(previous, issues, checked, now):
    """Prepare only; commit this state after a channel accepted the notice."""
    today = now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
    state = copy.deepcopy(previous) if isinstance(previous, dict) and previous.get('version') == 1 else {'version': 1, 'problems': {}}
    if not isinstance(state.get('problems'), dict):
        state['problems'] = {}
    problems = state['problems']
    # A damaged cache must not prevent the next health check or invent recovery.
    for key in list(problems):
        if not isinstance(problems[key], dict):
            del problems[key]
    events = []
    for key, summary in issues.items():
        row = problems.setdefault(key, {})
        if row.get('failureDate') != today:
            events.append({'kind': 'failure', 'key': key, 'summary': summary})
            row['failureDate'] = today
        row.update(active=True, summary=summary)
    for key in checked - set(issues):
        row = problems.get(key)
        if row and row.get('active'):
            if key != DELIVERY_ISSUE and row.get('recoveryDate') != today:
                events.append({'kind': 'recovered', 'key': key, 'summary': f'已恢復：{row.get("summary", key)}'})
                row['recoveryDate'] = today
            row['active'] = False
    return state, events


def upcoming_event_notice_codes(events):
    return {f"{event['kind']}:{event['key']}" for event in events if event['key'] in UPCOMING_NOTICE_KEYS}


def deduplicate_upcoming_event_notices(previous, proposed, events, now, fetch, *, run_id=0, run_attempt=1):
    """Use the existing serialized watchdog's delivery receipts after a cache miss."""
    wanted = upcoming_event_notice_codes(events)
    if not wanted:
        return events, ''
    today = now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
    prefix = f'{workflow_delivery_status.UPCOMING_NOTICE} {today} '
    names, complete = workflow_delivery_status.watchdog_notice_receipts(
        fetch, today, run_id=run_id, run_attempt=run_attempt)
    accepted = {code for name in names if name.startswith(prefix) for code in name[len(prefix):].split(',')} & wanted
    if not complete and wanted - accepted:
        # Unknown API history is not delivery. Don't claim a fresh accepted
        # state or guess which events would be duplicates; leave them pending.
        print('::warning::Upcoming-event notice receipts could not be fully verified; pending follow-up.')
    remaining = []
    for event in events:
        key = event['key']
        if key not in UPCOMING_NOTICE_KEYS:
            remaining.append(event)
        elif f"{event['kind']}:{key}" in accepted:
            continue  # Accepted before the original cache save could commit.
        elif complete:
            remaining.append(event)
        else:
            prior = previous.get('problems') if isinstance(previous, dict) and previous.get('version') == 1 else None
            if isinstance(prior, dict) and isinstance(prior.get(key), dict):
                proposed['problems'][key] = copy.deepcopy(prior[key])
            else:
                proposed['problems'].pop(key, None)
    codes = upcoming_event_notice_codes(remaining)
    return remaining, f'{today} {",".join(sorted(codes))}' if codes else ''


def read_json(path, fallback=None):
    return jsonio.read_json(path, fallback)


def github_json(repo, ref, path, token, opener=urllib.request.urlopen):
    url = f'https://api.github.com/repos/{repo}/contents/{path}?ref={urllib.parse.quote(ref, safe="")}'
    request = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}',
                                    'Accept': 'application/vnd.github.raw+json', 'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with opener(request, timeout=25) as response:
            body = response.read(32 * 1024 * 1024 + 1)
        if len(body) > 32 * 1024 * 1024:
            return None
        return json.loads(body)
    except Exception:
        # No raw URLs, headers, content or exception messages enter diagnostics.
        return None


def github_text(repo, ref, path, token, opener=urllib.request.urlopen):
    """Bounded read of a dedicated archive CSV. API outage must not mark recovery."""
    safe_path = urllib.parse.quote(path, safe="/")
    url = f'https://api.github.com/repos/{repo}/contents/{safe_path}?ref={urllib.parse.quote(ref, safe="")}'
    request = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}',
                'Accept': 'application/vnd.github.raw+json', 'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with opener(request, timeout=25) as response:
            body = response.read(1024 * 1024 + 1)
        return body.decode("utf-8") if len(body) <= 1024 * 1024 else None
    except Exception:
        return None


def github_daily_runs(repo, token, now, opener=urllib.request.urlopen):
    target = (now.astimezone(ZoneInfo('Asia/Taipei')) - timedelta(hours=6)).date()
    start = datetime.combine(target, datetime.min.time(), ZoneInfo('Asia/Taipei')).astimezone(timezone.utc)
    query = urllib.parse.urlencode({'branch': 'main', 'per_page': 100,
                                    'created': f'{start.isoformat()}..{(start+timedelta(days=1)).isoformat()}'})
    try:
        request = urllib.request.Request(f'https://api.github.com/repos/{repo}/actions/workflows/schedule.yml/runs?{query}',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'})
        with opener(request, timeout=25) as response:
            return json.loads(response.read(2 * 1024 * 1024))['workflow_runs']
    except Exception:
        return None


def write_json(path, payload):
    jsonio.write_json_atomic(path, payload, sort_keys=True, newline=True, allow_nan=True, mode=0o666)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, default=Path('.cache/system-data-watchdog'))
    parser.add_argument('--now')
    parser.add_argument('--commit', action='store_true')
    args = parser.parse_args(argv)
    if args.commit:
        proposed = read_json(args.state_dir / 'proposed.json')
        if proposed is None:
            raise ValueError('Missing prepared notification state')
        write_json(args.state_dir / 'state.json', proposed)
        return 0
    now = datetime.fromisoformat(args.now.replace('Z', '+00:00')) if args.now else datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Timezone-aware clock required')
    repo, token = os.environ.get('GITHUB_REPOSITORY', ''), os.environ.get('GH_TOKEN', '')
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo) or not token:
        raise ValueError('GitHub metadata access is not configured')
    ref = 'generated' if os.environ.get('GENERATED_BRANCH_MODE') == '1' else 'main'
    calendar = github_json(repo, ref, 'docs/report/market-calendar.json', token)
    sources = {name: github_json(repo, branch or ref, path, token) for name, (branch, path, _) in DATASETS.items()}
    issues, checked = evaluate(calendar, sources, now)
    sources['breadth'] = github_json(repo, ref, 'docs/report/breadth.json', token)
    coverage_errors, coverage_checked = producer_coverage_issues(calendar, sources, now)
    issues.update(coverage_errors)
    checked.update(coverage_checked)
    event_issues, event_checked = upcoming_events_receipt_issue(
        github_json(repo, ref, 'docs/report/upcoming-events.json', token),
        github_json(repo, ref, 'docs/report/upcoming-events-status.json', token), now, calendar,
    )
    issues.update(event_issues)
    checked.update(event_checked)
    source_reports = {}
    for key, (_, path, _, _, _) in PUBLISHED_ARTIFACTS.items():
        source_reports[key] = github_json(repo, ref, path, token)
        if source_reports[key] is None and key == 'financials-index' and ref == 'generated':
            # The currently published financials index still belongs to main.
            source_reports[key] = github_json(repo, 'main', path, token)
    artifact_errors, artifact_checked, artifact_partial = artifact_age_issues(source_reports, now)
    issues.update(artifact_errors)
    checked.update(artifact_checked)
    world = github_json(repo, ref, "docs/report/" + research.WORLD_PATH, token)
    radar = github_json(repo, ref, "docs/report/" + research.RADAR_PATH, token)
    research_errors, research_checked = research_issues(calendar, world, radar, now)
    issues.update(research_errors)
    checked.update(research_checked)
    try:
        expected_tw = completed_sessions(calendar, "TW", now)[-1]
        twii_csv = github_text(repo, "kline-archive", f"tw/^TWII/{expected_tw.year}.csv", token)
        volume_issues, volume_checked = twii_volume_issue(calendar, twii_csv, now)
        issues.update(volume_issues)
        checked.update(volume_checked)
    except ValueError:
        pass  # A broken calendar is already reported; never falsely resolve volume.
    report_issues, report_checked = daily_report_issue(github_daily_runs(repo, token, now), now)
    issues.update(report_issues)
    checked.update(report_checked)
    previous = read_json(args.state_dir / 'state.json')
    issues.update(cross_check_issues(github_json(repo, ref, 'docs/report/data-status.json', token), previous))
    today = now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
    fetch = scheduled_workflow_guard.github_request(repo, token)
    warrant_issues, warrant_checked = warrant_publication_issue(fetch, now)
    issues.update(warrant_issues)
    checked.update(warrant_checked)
    incident_errors, incident_checked = workflow_incidents.check(fetch, repo, now)
    issues.update(incident_errors)
    checked.update(incident_checked)
    observations = workflow_delivery_status.observe_expected(fetch, now)
    delivery_issue = external_delivery_issue(observations)
    if delivery_issue:
        problems = previous.get('problems') if isinstance(previous, dict) else None
        cached = problems.get(DELIVERY_ISSUE) if isinstance(problems, dict) else None
        if isinstance(cached, dict) and cached.get('failureDate') == today:
            issues[DELIVERY_ISSUE] = delivery_issue
        else:
            sent = workflow_delivery_status.notice_already_accepted(
                fetch, today, run_id=int(os.environ.get('GITHUB_RUN_ID', '0')),
                run_attempt=int(os.environ.get('GITHUB_RUN_ATTEMPT', '1')))
            if sent is False:
                issues[DELIVERY_ISSUE] = delivery_issue
    elif all(result.get('status') == 'ok' for result in observations.values()):
        checked.add(DELIVERY_ISSUE)
    proposed, events = plan(previous, issues, checked, now)
    events, upcoming_receipt = deduplicate_upcoming_event_notices(
        previous, proposed, events, now, fetch, run_id=int(os.environ.get('GITHUB_RUN_ID', '0')),
        run_attempt=int(os.environ.get('GITHUB_RUN_ATTEMPT', '1')))
    write_json(args.state_dir / 'proposed.json', proposed)
    write_json(args.state_dir / 'events.json', events)
    summaries = '\n'.join(('⚠️ ' if e['kind'] == 'failure' else '✅ ') + e['summary'] for e in events)
    title = 'Atlas 資料未更新／已恢復' if any(e['kind'] == 'failure' for e in events) else 'Atlas 資料已恢復'
    outputs = {'has_events': str(bool(events)).lower(), 'state_changed': str(proposed != previous).lower(),
               'title': title, 'summary': summaries,
               'delivery_notice_day': today if any(e['key'] == DELIVERY_ISSUE for e in events) else '',
               'upcoming_notice_receipt': upcoming_receipt}
    if os.environ.get('GITHUB_OUTPUT'):
        with Path(os.environ['GITHUB_OUTPUT']).open('a') as stream:
            for key, value in outputs.items():
                delimiter = 'NOTICE_' + os.urandom(12).hex()
                stream.write(f'{key}<<{delimiter}\n{value}\n{delimiter}\n')
    print(f'Data watchdog: {len(issues)} active problems; {len(events)} new notices; raw sources omitted.')
    if artifact_partial:
        print('Published artifact checks partial: ' + ', '.join(sorted(artifact_partial)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
