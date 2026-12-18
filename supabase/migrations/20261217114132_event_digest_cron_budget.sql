-- Apply to the existing job only; do not read secret values or submit a request.
-- Taipei 20:05, :15, :25, :35, :45 and :55 (UTC 12h).
-- Six opportunities match atlas_start_event_digest_scan's six attempts per day.
begin;
do $$
declare existing_id bigint; existing_command text;
begin
  if to_regclass('cron.job') is null then return; end if;
  if current_setting('cron.timezone', true) not in ('UTC','GMT')
    or current_setting('cron.timezone', true) is null then
    raise exception 'Cron must already use UTC/GMT; no global setting is changed';
  end if;
  select jobid, command into existing_id, existing_command from cron.job
    where jobname='atlas-event-digest-taipei' and username=current_user;
  if existing_id is null then return; end if;
  -- Recognize the repo-owned command. Don't overwrite a customized named job.
  if position('push.eventDigest.run' in existing_command)=0
    or position('X-Atlas-Event-Digest' in existing_command)=0 then
    raise exception 'Unexpected event digest command; inspect the job before overlaying retention';
  end if;
  if position('atlas-event-digest-detail-retention' in existing_command)=0 then
    existing_command := existing_command || format($retention$
      -- atlas-event-digest-detail-retention
      delete from cron.job_run_details where jobid=%s and end_time < statement_timestamp()-interval '30 days';
    $retention$, existing_id);
  end if;
  perform cron.alter_job(existing_id, schedule := '5,15,25,35,45,55 12 * * *', command := existing_command);
end $$;
commit;
