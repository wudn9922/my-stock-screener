-- Atlas 台股日內行情：只建立全站共用的富果請求額度，不建立或設定帳號授權。
-- 可重跑；未安裝時即時來源不可用，market-chart 沿用 Yahoo。
begin;

-- One bounded, non-user-specific history shared by all Edge isolates, symbols and periods.
create schema if not exists atlas_private;
grant usage on schema atlas_private to service_role;
create table if not exists atlas_private.atlas_fugle_quota (
  singleton boolean primary key check (singleton),
  claims timestamptz[] not null default '{}' check (cardinality(claims) <= 47)
);
alter table atlas_private.atlas_fugle_quota enable row level security;
revoke all on table atlas_private.atlas_fugle_quota from public, anon, authenticated, service_role;
grant select, update (claims) on table atlas_private.atlas_fugle_quota to service_role;
insert into atlas_private.atlas_fugle_quota(singleton) values (true)
  on conflict (singleton) do nothing;

-- Request a slot immediately before the upstream fetch. Do not refund failures.
-- Lock before sampling the wall clock; a minute boundary never creates a second burst.
create or replace function public.atlas_claim_fugle_request()
returns boolean language plpgsql volatile security invoker set search_path = '' as $$
declare
  recent timestamptz[];
  claimed_at timestamptz;
begin
  select q.claims into recent from atlas_private.atlas_fugle_quota q where q.singleton for update;
  if not found then return false; end if;
  claimed_at := clock_timestamp();
  select coalesce(array_agg(t), '{}'::timestamptz[]) into recent
    from unnest(recent) t where t > claimed_at - interval '60 seconds';
  if cardinality(recent) >= 47 then return false; end if;
  update atlas_private.atlas_fugle_quota set claims = array_append(recent, claimed_at) where singleton;
  return found;
end;
$$;
revoke all on function public.atlas_claim_fugle_request() from public, anon, authenticated;
grant execute on function public.atlas_claim_fugle_request() to service_role;
notify pgrst, 'reload schema';
commit;
