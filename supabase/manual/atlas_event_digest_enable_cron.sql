-- Enable Supabase Cron / pg_net first. Verify SHOW cron.timezone is UTC or GMT.
-- Before executing, use Vault Dashboard to add atlas_event_digest_trigger_secret,
-- matching the purpose-only Edge secret, and atlas_event_digest_project_url,
-- the HTTPS project URL (no suffix or path). Do not put their values in SQL history.
do $$
begin
  if current_setting('cron.timezone', true) is distinct from 'GMT'
    and current_setting('cron.timezone', true) is distinct from 'UTC' then
    raise exception 'Cron must already use UTC/GMT; no global setting is changed';
  end if;
  if (select count(*) from vault.decrypted_secrets where name = 'atlas_event_digest_trigger_secret'
       and length(decrypted_secret) >= 32) <> 1
    or (select count(*) from vault.decrypted_secrets where name = 'atlas_event_digest_project_url'
       and decrypted_secret ~ '^https://[a-z0-9]+[.]supabase[.]co$') <> 1 then
    raise exception 'Set both validated Vault entries first';
  end if;
end $$;

-- Six retry opportunities from 20:05 to 20:55 Taipei. Already-scanned accounts
-- are ignored and complete slots do not fetch the public report again. One
-- reserved digest per account/channel/date; these ticks are not extra digests.
-- The same named job updates the schedule instead of creating a duplicate.
select cron.schedule('atlas-event-digest-taipei', '5,15,25,35,45,55 12 * * *', $job$
  select net.http_post(
    url := (select decrypted_secret from vault.decrypted_secrets
            where name = 'atlas_event_digest_project_url') || '/functions/v1/user-settings',
    headers := jsonb_build_object('Content-Type', 'application/json', 'X-Atlas-Event-Digest',
      (select decrypted_secret from vault.decrypted_secrets
       where name = 'atlas_event_digest_trigger_secret')),
    body := '{"action":"push.eventDigest.run"}'::jsonb,
    timeout_milliseconds := 90000
  );
  -- atlas-event-digest-detail-retention
  delete from cron.job_run_details
    where jobid=(select jobid from cron.job where jobname='atlas-event-digest-taipei' and username=current_user)
      and end_time < statement_timestamp()-interval '30 days';
$job$);
