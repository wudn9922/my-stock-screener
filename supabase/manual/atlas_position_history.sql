-- Manual: rerun atlas_statement_sync.sql (book evidence), then this migration, then deploy user-settings.
-- Only cloud accounts; no reconstruction of past inventories, no notification or external service.
begin;
create schema if not exists atlas_private;
-- Empty on deployment. No pre-existing user's investments are copied or opted in.
create table if not exists atlas_private.position_history_capture (
  owner_id text not null, account_id uuid not null, enabled_at timestamptz not null default clock_timestamp(),
  primary key(owner_id,account_id), foreign key(owner_id,account_id)
    references public.atlas_holding_accounts(line_user_id,id) on delete cascade
);
alter table atlas_private.position_history_capture enable row level security;
revoke all on atlas_private.position_history_capture from public,anon,authenticated;
grant select,insert,delete on atlas_private.position_history_capture to service_role;
create table if not exists atlas_private.position_history_heads (
  owner_id text not null, account_id uuid not null, book jsonb not null,
  primary key(owner_id,account_id),
  foreign key(owner_id,account_id) references atlas_private.position_history_capture(owner_id,account_id) on delete cascade
);
create table if not exists atlas_private.position_history (
  owner_id text not null, account_id uuid not null, symbol text not null, revision bigint not null,
  observed_at timestamptz not null, currency text not null, quantity numeric(36,18) not null,
  average_cost numeric(36,18), baseline boolean not null,
  primary key(owner_id,account_id,symbol,revision),
  foreign key(owner_id,account_id) references atlas_private.position_history_capture(owner_id,account_id) on delete cascade
);
create index if not exists atlas_position_history_week on atlas_private.position_history(owner_id,observed_at,account_id);
create index if not exists atlas_position_history_trade_week on public.atlas_statement_trades(line_user_id,trade_date,account_id);
alter table atlas_private.position_history enable row level security;
alter table atlas_private.position_history_heads enable row level security;
revoke all on atlas_private.position_history,atlas_private.position_history_heads from public,anon,authenticated;
grant usage on schema atlas_private to service_role;
grant select,insert,update,delete on atlas_private.position_history_heads to service_role;
grant select,insert on atlas_private.position_history to service_role;

-- Check the current storage grant, including during installation when old accounts
-- may still exist after the owner switched to device-only storage.
create or replace function atlas_private.position_history_cloud(owner_key text) returns boolean
language sql stable security invoker set search_path='' as $$
  select coalesce((select storage_mode='cloud' from public.atlas_storage_access where line_user_id=owner_key),
    owner_key=public.atlas_storage_owner_id(),false)
$$;
revoke all on function atlas_private.position_history_cloud(text) from public,anon,authenticated;
grant execute on function atlas_private.position_history_cloud(text) to service_role;

-- One call after a *completed* revision. replaceAccount deletes/reinserts its whole book;
-- observing the individual row operations would fabricate exits and re-entries.
create or replace function atlas_private.record_position_book(owner_key text, account_key uuid, rev bigint, ccy text)
returns void language plpgsql security invoker set search_path='' as $$
declare old_book jsonb; new_book jsonb; stamp timestamptz := clock_timestamp();
begin
  if not atlas_private.position_history_cloud(owner_key) or not exists (
    select 1 from atlas_private.position_history_capture where owner_id=owner_key and account_id=account_key
  ) then return; end if;
  select book into old_book from atlas_private.position_history_heads where owner_id=owner_key and account_id=account_key;
  select coalesce(jsonb_object_agg(h.symbol, jsonb_build_array(h.quantity,h.average_cost,h.cost_currency)),'{}'::jsonb)
    into new_book from public.atlas_holdings h where h.line_user_id=owner_key and h.account_id=account_key;
  if old_book is not distinct from new_book then return; end if;
  insert into atlas_private.position_history(owner_id,account_id,symbol,revision,observed_at,currency,quantity,average_cost,baseline)
    select owner_key,account_key,coalesce(n.key,o.key),rev,stamp,coalesce(n.value->>2,o.value->>2,ccy),coalesce((n.value->>0)::numeric,0),
      (n.value->>1)::numeric,old_book is null
    from jsonb_each(new_book) n full join jsonb_each(coalesce(old_book,'{}')) o on o.key=n.key
    where n.value is distinct from o.value;
  insert into atlas_private.position_history_heads values(owner_key,account_key,new_book)
    on conflict(owner_id,account_id) do update set book=excluded.book;
end $$;
create or replace function atlas_private.record_position_revision() returns trigger
language plpgsql security invoker set search_path='' as $$
begin
  perform atlas_private.record_position_book(new.line_user_id,new.id,new.revision,new.definition->>'currency');
  return new;
end $$;
revoke all on function atlas_private.record_position_book(text,uuid,bigint,text),
  atlas_private.record_position_revision() from public,anon,authenticated;
grant execute on function atlas_private.record_position_book(text,uuid,bigint,text),
  atlas_private.record_position_revision() to service_role;
drop trigger if exists atlas_record_position_revision on public.atlas_holding_accounts;
create trigger atlas_record_position_revision after update of revision on public.atlas_holding_accounts
for each row when (new.revision <> old.revision) execute function atlas_private.record_position_revision();
-- Also triggered when deleting a holdings account. Preserve the original broker receipt.
create or replace function atlas_private.erase_position_evidence() returns trigger language plpgsql security invoker set search_path='' as $$
begin
  update public.atlas_statement_trades set book_before=null,book_after=null
    where line_user_id=old.owner_id and account_id=old.account_id and book_before is not null;
  return old;
end $$;
revoke all on function atlas_private.erase_position_evidence() from public,anon,authenticated;
grant execute on function atlas_private.erase_position_evidence() to service_role;
drop trigger if exists atlas_erase_position_evidence on atlas_private.position_history_capture;
create trigger atlas_erase_position_evidence after delete on atlas_private.position_history_capture
  for each row execute function atlas_private.erase_position_evidence();

-- Explicit per-account consent. Disabling erases these snapshots, never broker trades.
create or replace function public.atlas_position_history_capture(actor text, account_key uuid, enabled boolean)
returns boolean language plpgsql security invoker set search_path='' as $$
declare a public.atlas_holding_accounts%rowtype;
begin
  perform pg_advisory_xact_lock(hashtextextended('atlas-holdings:'||actor,0));
  if enabled is null or not atlas_private.position_history_cloud(actor) then return false; end if;
  select * into a from public.atlas_holding_accounts where line_user_id=actor and id=account_key for update;
  if not found then return false; end if;
  if enabled then
    insert into atlas_private.position_history_capture(owner_id,account_id) values(actor,account_key) on conflict do nothing;
    perform atlas_private.record_position_book(actor,account_key,a.revision,a.definition->>'currency');
  else
    delete from atlas_private.position_history_capture where owner_id=actor and account_id=account_key;
  end if;
  return true;
end $$;
revoke all on function public.atlas_position_history_capture(text,uuid,boolean) from public,anon,authenticated;
grant execute on function public.atlas_position_history_capture(text,uuid,boolean) to service_role;

-- Invoked only through authenticated, cloud-granted user-settings. actor comes from the verified session.
-- Rows are paginated (100/page), not expired; no PDFs, mail IDs, credentials or other owners' accounts.
create or replace function public.atlas_position_history_week(actor text, monday date, account_key uuid, after_key text)
returns jsonb language sql stable security invoker set search_path='' as $$
with bounds as (
  select monday::timestamp at time zone 'Asia/Taipei' as lo,(monday+7)::timestamp at time zone 'Asia/Taipei' as hi
  where extract(isodow from monday)=1 and atlas_private.position_history_cloud(actor)
), accounts as (
  select a.id from public.atlas_holding_accounts a where a.line_user_id=actor and (account_key is null or a.id=account_key)
), observations as (
  select h.*, (h.observed_at at time zone 'Asia/Taipei')::date as day from atlas_private.position_history h
  join accounts a on a.id=h.account_id cross join bounds b
  where h.owner_id=actor and h.observed_at>=b.lo and h.observed_at<b.hi
), open_positions as (
  select distinct on (h.account_id,h.symbol) h.* from atlas_private.position_history h
  join accounts a on a.id=h.account_id cross join bounds b where h.owner_id=actor and h.observed_at<b.hi
  order by h.account_id,h.symbol,h.revision desc
), trades as (
  select t.*,count(*) filter (where t.side='buy') over(partition by t.account_id,t.symbol,t.trade_date) as same_day_buys,
    count(*) over(partition by t.account_id,t.symbol,t.trade_date) as same_day_trades
  from public.atlas_statement_trades t join accounts a on a.id=t.account_id cross join bounds
  where t.line_user_id=actor and t.trade_date>=monday and t.trade_date<monday+7
), entries as (
  select h.day::text||'|1|'||h.account_id||'|'||h.symbol||'|'||lpad(h.revision::text,20,'0') as key,
    jsonb_build_object('kind','observation','accountId',h.account_id,'day',h.day,'at',h.observed_at,'symbol',h.symbol,
      'quantity',h.quantity::text,'averageCost',h.average_cost::text,'currency',h.currency,'baseline',h.baseline) as row from observations h
  union all select (h.observed_at at time zone 'Asia/Taipei')::date::text||'|0|'||h.account_id||'|'||h.symbol,
    jsonb_build_object('kind','open','accountId',h.account_id,'day',(h.observed_at at time zone 'Asia/Taipei')::date,
      'symbol',h.symbol,'quantity',h.quantity::text,'averageCost',h.average_cost::text,'currency',h.currency)
    from open_positions h where h.quantity>0
  union all select t.trade_date::text||'|2|'||t.account_id||'|'||t.symbol||'|'||md5(t.broker||':'||t.market||':'||t.trade_key),
    jsonb_build_object('kind','trade','accountId',t.account_id,'day',t.trade_date,'symbol',t.symbol,
      'side',t.side,'quantity',t.quantity::text,'currency',t.currency,'amount',t.amount::text,
      'outcome',case
        when t.disposition='skipped' then 'skipped'
        when t.disposition is distinct from 'applied' then 'unknown'
        -- Historical sale without application balances: two nonempty, actually applied,
        -- consecutive daily broker inventories must bracket the day's sole sale exactly.
        -- Do not interpolate weekends, trust an empty report, or guess the order of fills.
        when t.book_before is null and t.side='sell' and t.same_day_trades=1 and exists (
          select 1 from public.atlas_statement_snapshots p join public.atlas_statement_snapshots e
          on (e.line_user_id,e.account_id,e.broker,e.market)=(p.line_user_id,p.account_id,p.broker,p.market)
          where (p.line_user_id,p.account_id,p.broker,p.market)=(actor,t.account_id,t.broker,t.market)
          and p.report_date=t.trade_date-1 and e.report_date=t.trade_date
          and not exists (select 1 from public.atlas_statement_trades pending where pending.line_user_id=actor
            and pending.broker=t.broker and pending.market=t.market and pending.trade_date=t.trade_date
            and pending.symbol=t.symbol and pending.applied_at is null)
          and p.applied_at is not null and e.applied_at is not null and p.disposition='applied' and e.disposition='applied' and e.positions<>'{}'::jsonb
          and case when p.positions->>t.symbol ~ '^[0-9]+(\.[0-9]+)?$' then (p.positions->>t.symbol)::numeric end=t.quantity
          and (not e.positions ? t.symbol or e.positions->>t.symbol ~ '^0(\.0+)?$')) then 'closed-inventory'
        when t.side='buy' then 'buy'
        when t.book_before is null then 'unknown'
        when t.same_day_buys>0 then 'unknown'
        when t.book_before=t.quantity and t.book_after=0 and not exists (
          select 1 from public.atlas_statement_snapshots s where s.line_user_id=actor and s.account_id=t.account_id
          and s.market=t.market and s.broker=t.broker and s.report_date=t.trade_date and s.disposition='applied'
          and s.positions ? t.symbol and coalesce(s.positions->>t.symbol,'') !~ '^0(\.0+)?$') then 'closed'
        when t.book_after>0 then 'partial' else 'unknown' end) from trades t
), batch as (
  select key,row from entries where after_key is null or key collate "C" < after_key collate "C" order by key collate "C" desc limit 101
), page as (
  select * from batch order by key collate "C" desc limit 100
)
select jsonb_build_object('tracking',coalesce((select jsonb_agg(c.account_id order by c.account_id)
  from atlas_private.position_history_capture c join accounts a on a.id=c.account_id cross join bounds where c.owner_id=actor),'[]'::jsonb),
  'rows',coalesce((select jsonb_agg(row||jsonb_build_object('key',key) order by key collate "C" desc) from page),'[]'::jsonb),
  'next',case when (select count(*) from batch)>100 then (select min(key collate "C") from page) end)
$$;
revoke all on function public.atlas_position_history_week(text,date,uuid,text) from public,anon,authenticated;
grant execute on function public.atlas_position_history_week(text,date,uuid,text) to service_role;
notify pgrst, 'reload schema';
commit;
