-- Applies after account_storage_permissions.sql. The monitor can authorize
-- and fetch one stock's MA states in one request (one scoped, bounded batch).
-- It deliberately never caches the grant or modifies the state/delivery order.
begin;
create or replace function public.atlas_monitor_read_states(
    owner_key text, stock_group text, stock_symbol text
) returns jsonb
language plpgsql security invoker set search_path = pg_catalog,public as $$
declare mode text;
begin
  if owner_key is null or owner_key !~ '^[UE][0-9a-f]{32}$' then
    raise exception using errcode='42501',message='Storage account not authorized';
  end if;
  if stock_group is null or char_length(stock_group) not between 1 and 100
     or stock_symbol is null or stock_symbol !~ '^[A-Z0-9^][A-Z0-9.^=_-]{0,31}$' then
    raise exception using errcode='22023',message='Invalid monitor scope';
  end if;
  -- Match grant/revoke's transaction lock; a committed revoke wins the lookup.
  perform pg_advisory_xact_lock(hashtextextended('atlas-storage-user:' || owner_key,0));
  select a.storage_mode into mode from public.atlas_storage_access a where a.line_user_id=owner_key;
  if coalesce(mode,case when owner_key=public.atlas_storage_owner_id() then 'cloud' else 'none' end) <> 'cloud' then
    raise exception using errcode='42501',message='Storage account not authorized';
  end if;
  return jsonb_build_object('rows',coalesce((
    select jsonb_agg(to_jsonb(candidate) order by candidate.ma_period) from (
      select s.* from public.breakout_alert_state s
      where s.line_user_id=owner_key and s.ticker=stock_symbol and s.group_id::text=stock_group
      order by s.ma_period limit 100
    ) candidate
  ),'[]'::jsonb));
end $$;
revoke all on function public.atlas_monitor_read_states(text,text,text) from public,anon,authenticated;
grant execute on function public.atlas_monitor_read_states(text,text,text) to service_role;
commit;
