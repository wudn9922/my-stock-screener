do $$
declare suffix text;
begin
  assert (select schedule from cron.job where jobid=1)='5,15,25,35,45,55 12 * * *';
  assert (select active from cron.job where jobid=1) is false, 'migration does not enable an inactive job';
  assert (select schedule from cron.job where jobid=2)='* * * * *';
  select command into suffix from cron.job where jobid=1;
  assert (length(suffix)-length(replace(suffix,'atlas-event-digest-detail-retention','')))
    =length('atlas-event-digest-detail-retention'), 'idempotent';
  assert suffix like '-- push.eventDigest.run X-Atlas-Event-Digest%';
  -- Execute only the controlled retention portion, never the delivery command.
  execute substring(suffix from 'delete from cron[.]job_run_details.*;') ;
  assert (select count(*) from cron.job_run_details where jobid=1)=2, 'recent and unfinished metadata survives';
  assert (select count(*) from cron.job_run_details where jobid=2)=1;
end $$;
