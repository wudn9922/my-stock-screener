'use strict';

const WATCHDOG_PATH = '.github/workflows/startup-failure-watchdog.yml';
const LOOKBACK_HOURS = 36;
const RUN_LIMIT = 100;
const KEY_LIMIT = 30;
const SEND_LIMIT = 5;
const HEAD = /^[a-f0-9]{40}$/;
const SILENT_PRODUCER = '.github/workflows/taifex-retail-positioning.yml';
const SAFE_WORKFLOW = /^\.github\/workflows\/[A-Za-z0-9_.-]{1,80}\.ya?ml$/;

function startupRuns(raw, repo) {
  return raw.filter(run =>
    run.status === 'completed' && run.conclusion === 'startup_failure' &&
    run.head_branch === repo.default_branch && run.head_repository?.id === repo.id &&
    !['pull_request', 'pull_request_target'].includes(run.event) &&
    Number.isSafeInteger(run.id) && run.id > 0 &&
    Number.isSafeInteger(run.workflow_id) && run.workflow_id > 0 &&
    typeof run.head_sha === 'string' && HEAD.test(run.head_sha) &&
    typeof run.path === 'string' && SAFE_WORKFLOW.test(run.path))
    .sort((left, right) => right.id - left.id);
}

function identity(run) {
  return `system-startup-notice-${run.workflow_id}-${run.head_sha}`;
}

async function hasReceipt(api, context, repo, name) {
  const {data} = await api.listArtifacts({...context.repo, name, per_page: RUN_LIMIT});
  if (!Array.isArray(data.artifacts) || data.total_count > data.artifacts.length) {
    throw new Error('incomplete-receipt-list');
  }
  for (const item of data.artifacts) {
    if (item.expired || item.name !== name || item.workflow_run?.head_repository_id !== repo.id ||
        item.workflow_run?.repository_id !== repo.id || item.workflow_run?.head_branch !== repo.default_branch) {
      continue;
    }
    const {data: sender} = await api.getWorkflowRun({...context.repo, run_id: item.workflow_run.id});
    if (sender.event === 'schedule' &&
        [WATCHDOG_PATH, `${WATCHDOG_PATH}@refs/heads/${repo.default_branch}`].includes(sender.path) &&
        sender.head_repository?.id === repo.id && sender.head_branch === repo.default_branch) {
      return true;
    }
  }
  return false;
}

async function scan({github, context, core, now = new Date()}) {
  const repo = context.payload.repository;
  const api = github.rest.actions;
  const since = new Date(now.getTime() - LOOKBACK_HOURS * 3600 * 1000).toISOString();
  const result = await api.listWorkflowRunsForRepo({
    ...context.repo, branch: repo.default_branch, status: 'startup_failure', created: `>=${since}`, per_page: RUN_LIMIT,
  });
  if (!Array.isArray(result.data.workflow_runs)) {
    throw new Error('invalid-run-inventory');
  }
  const runs = startupRuns(result.data.workflow_runs, repo);
  const grouped = new Map();
  for (const run of runs) {
    // User-requested silent data refresh: summarize but never notify.
    if (run.path === SILENT_PRODUCER) continue;
    const name = identity(run);
    if (!grouped.has(name)) grouped.set(name, run);
  }

  core.info(`預設分支的啟動失敗：本次看到 ${runs.length} 次，合計 ${grouped.size} 組工作流程與版本；最多檢查 ${KEY_LIMIT} 組。`);
  await core.summary.addHeading('預設分支的工作流程啟動失敗', 2)
    .addTable([[{data: '工作流程', header: true}, {data: '執行編號', header: true}],
      ...runs.map(run => [run.path, String(run.id)])]).write();

  const notices = [];
  let unchecked = 0;
  for (const [receipt, run] of [...grouped].slice(0, KEY_LIMIT)) {
    try {
      if (await hasReceipt(api, context, repo, receipt)) continue;
    } catch {
      unchecked += 1;
      // Do not duplicate an alert if its receipt could not be confirmed.
      continue;
    }
    notices.push({receipt, name: run.path, run_id: run.id});
    if (notices.length === SEND_LIMIT) break;
  }
  if (unchecked) core.warning(`有 ${unchecked} 組啟動失敗無法查證送達回執，這輪不重複送出。`);
  core.setOutput('send', String(notices.length > 0));
  core.setOutput('matrix', JSON.stringify({include: notices}));
  return notices;
}

module.exports = {scan, identity, startupRuns};
