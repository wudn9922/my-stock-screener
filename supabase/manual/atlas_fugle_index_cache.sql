-- Install before market-chart. Six service-only slots, no accounts or API credentials.
begin;
create schema if not exists atlas_private;
grant usage on schema atlas_private to service_role;
create table if not exists atlas_private.fugle_index_cache (
  instrument text not null check (instrument in ('IX0001','IX0043')),
  channel text not null check (channel in ('ticker','live','history')),
  primary key (instrument,channel),
  expires timestamptz not null default '-infinity',
  lease uuid,
  receipt jsonb
);
alter table atlas_private.fugle_index_cache enable row level security;
revoke all on atlas_private.fugle_index_cache from public, anon, authenticated, service_role;
grant select, update (expires,lease,receipt) on atlas_private.fugle_index_cache to service_role;
insert into atlas_private.fugle_index_cache (instrument,channel)
select i,c from unnest(array['IX0001','IX0043']) i cross join unnest(array['ticker','live','history']) c
on conflict do nothing;

-- Reserve under the row lock, then release it before any network I/O. No refunds on
-- failure. A late worker may never overwrite a newer lease or a published receipt.
create or replace function public.atlas_fugle_index_cache(
  instrument text, channel text, trading_day date, token uuid default null, payload jsonb default null
) returns jsonb language plpgsql volatile security invoker set search_path = '' as $$
declare
  slot atlas_private.fugle_index_cache%rowtype;
  at_time timestamptz;
  next_day timestamptz;
  abandoned boolean;
begin
  select * into strict slot from atlas_private.fugle_index_cache c
  where c.instrument=$1 and c.channel=$2 for update;
  at_time := clock_timestamp();
  if trading_day is distinct from (at_time at time zone 'Asia/Taipei')::date then return null; end if;
  next_day := (trading_day+1)::timestamp at time zone 'Asia/Taipei';
  -- History reserves ten minutes even on process death. Only the first
  -- twelve seconds allow publication (Edge has an eleven-second budget).
  abandoned := $2='history' and slot.lease is not null
    and at_time >= slot.expires - interval '10 minutes' + interval '12 seconds';
  if token is not null then
    if abandoned or token is distinct from slot.lease or slot.expires <= at_time or payload is null then
      return 'false'::jsonb;
    end if;
    update atlas_private.fugle_index_cache c set lease=null, receipt=payload,
      expires=case when $2 in ('ticker','history') and not (payload ? 'reason') then next_day
                   when $2='history' then at_time+interval '10 minutes'
                   else slot.expires end
    where c.instrument=$1 and c.channel=$2;
    return 'true'::jsonb;
  end if;
  if slot.expires > at_time then
    -- A dead worker never publishes. Stop polling after the 11-second Edge
    -- budget, but keep the reservation until the retry interval has elapsed.
    if abandoned then
      return '{"receipt":{"reason":"timeout"}}'::jsonb;
    end if;
    return jsonb_build_object('receipt', slot.receipt);
  end if;
  slot.lease := gen_random_uuid();
  update atlas_private.fugle_index_cache c set receipt=null, lease=slot.lease,
    expires=case when $2='history' then at_time+interval '10 minutes'
                 else least(at_time+interval '60 seconds',next_day) end
    where c.instrument=$1 and c.channel=$2;
  return jsonb_build_object('lease',slot.lease);
end;
$$;
revoke all on function public.atlas_fugle_index_cache(text,text,date,uuid,jsonb) from public, anon, authenticated;
grant execute on function public.atlas_fugle_index_cache(text,text,date,uuid,jsonb) to service_role;
notify pgrst,'reload schema';
commit;
