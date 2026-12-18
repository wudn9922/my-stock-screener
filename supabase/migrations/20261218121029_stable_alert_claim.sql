-- Requires the reviewed storage-policy and private-schema migrations. Apply this
-- before deploying the stable Cloud Run monitor and user-settings handler.
begin;

create table if not exists atlas_private.stable_alert_claims (
  line_user_id text not null check (line_user_id ~ '^[UE][0-9a-f]{32}$'),
  event_id uuid not null,
  channel_scope text not null check (channel_scope in ('monitor','edge')),
  attempt_id uuid not null,
  session_start_at timestamptz not null,
  primary key (line_user_id, event_id, channel_scope)
);

alter table atlas_private.stable_alert_claims enable row level security;
revoke all on atlas_private.stable_alert_claims from public, anon, authenticated, service_role;
grant select, insert, delete on atlas_private.stable_alert_claims to service_role;
create index if not exists stable_alert_claims_retention
  on atlas_private.stable_alert_claims (line_user_id, session_start_at, event_id, channel_scope);

create or replace function public.atlas_stable_alert_claim(
  account text, event uuid, scope text, session_start timestamptz, attempt uuid, operation text
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
  stamp timestamptz := pg_catalog.clock_timestamp();
begin
  if account is null or account !~ '^[UE][0-9a-f]{32}$'
     or event is null or attempt is null
     or scope is null or scope not in ('monitor','edge')
     or operation is null or operation not in ('claim','release')
     or session_start is null or session_start > stamp
     or session_start < stamp - interval '72 hours' then
    return false;
  end if;

  -- The same lock and mode rule as other cloud-storage writes. A revocation
  -- must not race a successful admission. No notification preferences are read.
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-storage-user:' || account, 0));
  if coalesce(
       (select a.storage_mode from public.atlas_storage_access a where a.line_user_id = account),
       case when account = public.atlas_storage_owner_id() then 'cloud' else 'none' end
     ) <> 'cloud' then
    return false;
  end if;

  if operation = 'release' then
    delete from atlas_private.stable_alert_claims c
      where c.line_user_id = account and c.event_id = event and c.channel_scope = scope
        and c.attempt_id = attempt and c.session_start_at = session_start;
    return found;
  end if;

  -- No lease expiry within the admitted 72-hour delivery horizon. A later
  -- active event prunes at most 128 expired receipts for the same owner.
  delete from atlas_private.stable_alert_claims c using (
    select r.event_id, r.channel_scope from atlas_private.stable_alert_claims r
    where r.line_user_id = account and r.session_start_at < stamp - interval '168 hours'
    order by r.session_start_at, r.event_id, r.channel_scope limit 128
  ) expired
  where c.line_user_id = account and c.event_id = expired.event_id and c.channel_scope = expired.channel_scope;

  insert into atlas_private.stable_alert_claims (line_user_id,event_id,channel_scope,attempt_id,session_start_at)
    values (account,event,scope,attempt,session_start)
    on conflict (line_user_id, event_id, channel_scope) do nothing;
  return found;
end $$;

revoke all on function public.atlas_stable_alert_claim(text,uuid,text,timestamptz,uuid,text)
  from public, anon, authenticated, service_role;
grant execute on function public.atlas_stable_alert_claim(text,uuid,text,timestamptz,uuid,text) to service_role;
commit;
