-- Mock cron catalog and metadata: a job is never scheduled or invoked here.
create schema cron;
set cron.timezone='UTC';
create table cron.job(jobid bigint primary key, jobname text, username name, schedule text, command text, active boolean);
create table cron.job_run_details(jobid bigint, end_time timestamptz);
create function cron.alter_job(id bigint, schedule text, command text) returns void language sql
as $$ update cron.job set schedule=$2, command=$3 where jobid=$1 $$;
insert into cron.job values
  (1,'atlas-event-digest-taipei',current_user,'5-59 12 * * *','-- push.eventDigest.run X-Atlas-Event-Digest',false),
  (2,'some-other-job',current_user,'* * * * *','select 1;',true);
insert into cron.job_run_details values
  (1,statement_timestamp()-interval '31 days'),(1,statement_timestamp()-interval '1 day'),(1,null),
  (2,statement_timestamp()-interval '100 days');
