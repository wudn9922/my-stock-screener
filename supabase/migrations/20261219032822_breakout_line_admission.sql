-- Apply after the existing account-links and alert-settings SQL, before
-- deploying the new Edge handler and enabling its monitored-owner setting.
begin;

alter table public.atlas_account_links
  add column if not exists breakout_line_generation uuid not null default gen_random_uuid();

create or replace function public.atlas_rotate_breakout_line_generation()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  new.breakout_line_generation := pg_catalog.gen_random_uuid();
  return new;
end $$;
revoke all on function public.atlas_rotate_breakout_line_generation() from public, anon, authenticated, service_role;

drop trigger if exists atlas_rotate_breakout_line_generation on public.atlas_account_links;
create trigger atlas_rotate_breakout_line_generation
  before update of line_user_id on public.atlas_account_links for each row
  when (old.line_user_id is distinct from new.line_user_id)
  execute function public.atlas_rotate_breakout_line_generation();

-- Single statement/snapshot: once this check admits a send, an external
-- request already in progress cannot be recalled by a later unlink/opt-out.
create or replace function public.atlas_breakout_line_admit(
  owner_key text, line_recipient text, link_generation uuid, event_session_start timestamptz
) returns boolean language sql stable security invoker set search_path = '' as $$
  select coalesce(
    owner_key ~ '^[UE][0-9a-f]{32}$'
    and line_recipient ~ '^U[0-9a-f]{32}$'
    and coalesce(
      (select a.storage_mode from public.atlas_storage_access a where a.line_user_id = owner_key),
      case when owner_key = public.atlas_storage_owner_id() then 'cloud' else 'none' end
    ) = 'cloud'
    and exists (
      select from public.atlas_alert_settings s
      where s.line_user_id = owner_key
        and s.settings ->> 'breakoutLine' = 'v2:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
          pg_catalog.format('["atlas-breakout-line-consent-v2","%s","%s",%s]', owner_key, line_recipient,
            coalesce(pg_catalog.to_json(link_generation::text)::text, 'null')), 'UTF8')), 'hex')
    )
    and case when left(owner_key, 1) = 'U' then
      owner_key = line_recipient and link_generation is null
    else exists (
      select from public.atlas_account_links a
      where a.account_key = owner_key and a.line_user_id = line_recipient
        and a.breakout_line_generation = link_generation
        and (event_session_start is null or a.updated_at < event_session_start)
    ) end, false);
$$;

revoke all on function public.atlas_breakout_line_admit(text,text,uuid,timestamptz)
  from public, anon, authenticated, service_role;
grant execute on function public.atlas_breakout_line_admit(text,text,uuid,timestamptz) to service_role;
notify pgrst, 'reload schema';
commit;
