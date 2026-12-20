-- Owner rollout: after atlas_holdings.sql + atlas_mexc_holdings.sql and before user-settings.
-- No credentials or raw exchange replies are stored here. Closed positions outlive a disconnected
-- API key but not account deletion. Only the authenticated Edge handler can call the RPC.
begin;
create table atlas_private.mexc_position_history (
  line_user_id text not null, account_id uuid not null, position_id text not null check(position_id ~ '^[1-9][0-9]{0,23}$'),
  symbol text not null check(symbol ~ '^[A-Z0-9]{1,20}_USDT$'), side text not null check(side in ('long','short')),
  leverage integer not null check(leverage>0), contracts numeric(38,18) not null check(contracts>0),
  entry_price numeric(38,18) not null check(entry_price>0), exit_price numeric(38,18) not null check(exit_price>0),
  realized numeric(38,18) not null, fees numeric(38,18), funding numeric(38,18),
  opened_at timestamptz not null, updated_at timestamptz not null, closed_at timestamptz,
  detail_after timestamptz not null default '-infinity', order_page integer not null default 1, order_offset integer not null default 0,
  fill_offset integer not null default 0, order_window_end bigint,
  partial boolean not null, check(updated_at>=opened_at and (closed_at is null or (not partial and closed_at between opened_at and updated_at))),
  primary key(line_user_id,account_id,position_id),
  foreign key(line_user_id,account_id) references public.atlas_holding_accounts(line_user_id,id) on delete cascade
);
-- Position PnL is cumulative. Individual closing fills retain their own immutable exchange IDs.
create table atlas_private.mexc_close_deals (
  line_user_id text not null, account_id uuid not null, deal_id text not null check(deal_id ~ '^[1-9][0-9]{0,23}$'),
  position_id text not null,order_id text not null check(order_id ~ '^[1-9][0-9]{0,23}$'),
  contracts numeric(38,18) not null check(contracts>0),price numeric(38,18) not null check(price>0),
  fee_usdt numeric(38,18),profit_usdt numeric(38,18),filled_at timestamptz not null,
  primary key(line_user_id,account_id,deal_id),
  foreign key(line_user_id,account_id,position_id) references atlas_private.mexc_position_history(line_user_id,account_id,position_id) on delete cascade
);
create index mexc_close_deals_position_idx on atlas_private.mexc_close_deals(line_user_id,account_id,position_id);
create index mexc_history_closed_idx on atlas_private.mexc_position_history
  (line_user_id,account_id,(coalesce(closed_at,updated_at)) desc,position_id desc) where not partial;
create table atlas_private.mexc_history_sync (
  line_user_id text not null, account_id uuid not null,
  next_allowed_at timestamptz not null, request_id uuid, expires_at timestamptz,
  scan_end timestamptz not null, scan_page integer not null default 1 check(scan_page>=1),
  through_at timestamptz, synced_at timestamptz, open_covered boolean not null default false,
  primary key(line_user_id,account_id),
  foreign key(line_user_id,account_id) references atlas_private.atlas_mexc_connections(line_user_id,account_id) on delete cascade
);
alter table atlas_private.mexc_position_history enable row level security;
alter table atlas_private.mexc_close_deals enable row level security;
alter table atlas_private.mexc_history_sync enable row level security;
revoke all on atlas_private.mexc_position_history,atlas_private.mexc_close_deals,atlas_private.mexc_history_sync from public,anon,authenticated;
grant select,insert,update,delete on atlas_private.mexc_position_history,atlas_private.mexc_close_deals,atlas_private.mexc_history_sync to service_role;

create function atlas_private.mexc_history_row(h atlas_private.mexc_position_history)
returns jsonb language sql stable security invoker set search_path='' as $$
  select jsonb_build_object('id',h.position_id,'symbol',h.symbol,'side',h.side,'leverage',h.leverage::text,
          'quantity',trim_scale(h.contracts)::text,'entryPrice',trim_scale(h.entry_price)::text,'exitPrice',trim_scale(h.exit_price)::text,
          'realized',trim_scale(h.realized)::text,'fees',trim_scale(h.fees)::text,'funding',trim_scale(h.funding)::text,
          'openedAt',h.opened_at,'closedAt',h.closed_at,'updatedAt',h.updated_at,'partial',h.partial);
$$;
revoke all on function atlas_private.mexc_history_row(atlas_private.mexc_position_history) from public,anon,authenticated;
grant execute on function atlas_private.mexc_history_row(atlas_private.mexc_position_history) to service_role;

create or replace function public.atlas_mexc_history_action(operation text, owner_id text, payload jsonb)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare
  acct uuid; req uuid; cred jsonb; p jsonb; cur atlas_private.mexc_history_sync%rowtype;
  pending jsonb; week_start date;
  pag integer; t timestamptz := clock_timestamp(); records jsonb; seen bigint; contributing bigint; earned text; latest_day text; has_more boolean;
begin
  if owner_id is null or owner_id !~ '^[UE][0-9a-f]{32}$' or operation is null or operation not in('list','claim','finish')
    or jsonb_typeof(payload) is distinct from 'object' or octet_length(payload::text)>512000 then return jsonb_build_object('status','invalid'); end if;
  acct := (payload->>'accountId')::uuid;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-storage-user:'||owner_id,0));
  if coalesce((select a.storage_mode from public.atlas_storage_access a where a.line_user_id=owner_id),
    case when owner_id=public.atlas_storage_owner_id() then 'cloud' else 'none' end) <> 'cloud'
    then return jsonb_build_object('status','missing'); end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-holdings:'||owner_id,0));
  if not exists(select from public.atlas_holding_accounts a where a.line_user_id=owner_id and a.id=acct
    and a.definition @> '{"broker":"mexc","kind":"crypto-exchange","currency":"USDT"}') then return jsonb_build_object('status','missing'); end if;
  select * into cur from atlas_private.mexc_history_sync where line_user_id=owner_id and account_id=acct for update;
  if operation='list' then
    pag := coalesce((payload->>'page')::integer,0); week_start:=(payload->>'week')::date;
    if week_start is not null and (extract(isodow from week_start)<>1 or week_start::text<>payload->>'week') then return jsonb_build_object('status','invalid'); end if;
    if pag not between 0 and 100000 then return jsonb_build_object('status','invalid'); end if;
    select coalesce(jsonb_agg(v order by dt desc, pid desc) filter(where n<=20),'[]'::jsonb),count(*) into records,seen
      from (select row_number() over(order by dt desc,pid desc) n,t.* from (
        select h.position_id pid,coalesce(h.closed_at,h.updated_at) dt,
        atlas_private.mexc_history_row(h) v
        from atlas_private.mexc_position_history h where h.line_user_id=owner_id and h.account_id=acct and not h.partial
        and (week_start is null or (h.closed_at >= (week_start::timestamp at time zone 'Asia/Taipei')
          and h.closed_at < ((week_start+7)::timestamp at time zone 'Asia/Taipei')))
        order by dt desc,pid desc offset (pag*20) limit 21) t) sub;
  else
    select c.credential into cred from atlas_private.atlas_mexc_connections c where c.line_user_id=owner_id and c.account_id=acct;
    req := (payload->>'requestId')::uuid;
    if cred is null or req is null then return jsonb_build_object('status','missing'); end if;
    if operation='claim' then
      if cur.next_allowed_at>t then return jsonb_build_object('status','rate_limited','retryAfter',ceil(extract(epoch from cur.next_allowed_at-t))); end if;
      insert into atlas_private.mexc_history_sync as s(line_user_id,account_id,request_id,next_allowed_at,expires_at,scan_end)
        values(owner_id,acct,req,t+interval '5 minutes',t+interval '30 seconds',t)
        on conflict(line_user_id,account_id) do update set request_id=excluded.request_id,next_allowed_at=excluded.next_allowed_at,
          expires_at=excluded.expires_at,scan_end=case when s.scan_page=1 then excluded.scan_end else s.scan_end end
        returning * into cur;
      select jsonb_build_object('row',atlas_private.mexc_history_row(h),'page',h.order_page,'offset',h.order_offset,'fillOffset',h.fill_offset,'windowEnd',h.order_window_end)
        into pending from atlas_private.mexc_position_history h
        where h.line_user_id=owner_id and h.account_id=acct and h.detail_after<=t and
         ((not h.partial and h.closed_at is null) or h.funding is null or
          (select coalesce(sum(d.contracts),0) from atlas_private.mexc_close_deals d
           where d.line_user_id=h.line_user_id and d.account_id=h.account_id and d.position_id=h.position_id) < h.contracts)
        order by h.detail_after,h.updated_at desc,h.position_id limit 1;
      return jsonb_build_object('status','ok','credential',cred,'pending',pending,'page',cur.scan_page,
        'end',floor(extract(epoch from cur.scan_end)*1000)::bigint);
    end if;
    if cur.request_id is distinct from req or cur.expires_at<=t or cred is distinct from payload->'credential'
      then return jsonb_build_object('status','conflict'); end if;
    if jsonb_typeof(payload->'rows') is distinct from 'array' or jsonb_array_length(payload->'rows')>241
      or jsonb_typeof(payload->'deals') is distinct from 'array' or jsonb_array_length(payload->'deals')>1000
      or jsonb_typeof(payload->'openCovered') is distinct from 'boolean' or jsonb_typeof(payload->'more') is distinct from 'boolean' then return jsonb_build_object('status','invalid'); end if;
    has_more := (payload->>'more')::boolean;
    for p in select value from jsonb_array_elements(payload->'rows') loop
      insert into atlas_private.mexc_position_history as h
        (line_user_id,account_id,position_id,symbol,side,leverage,contracts,entry_price,exit_price,realized,fees,funding,opened_at,updated_at,closed_at,partial)
        values(owner_id,acct,p->>'id',p->>'symbol',p->>'side',(p->>'leverage')::int,(p->>'quantity')::numeric,
         (p->>'entryPrice')::numeric,(p->>'exitPrice')::numeric,(p->>'realized')::numeric,(p->>'fees')::numeric,(p->>'funding')::numeric,
         (p->>'openedAt')::timestamptz,(p->>'updatedAt')::timestamptz,(p->>'closedAt')::timestamptz,(p->>'partial')::boolean)
        on conflict(line_user_id,account_id,position_id) do update set
          leverage=excluded.leverage,contracts=excluded.contracts,entry_price=excluded.entry_price,exit_price=excluded.exit_price,
          realized=excluded.realized,
          detail_after=case when h.contracts<>excluded.contracts then '-infinity'::timestamptz else h.detail_after end,
          order_page=case when h.contracts<>excluded.contracts then 1 else h.order_page end,
          order_offset=case when h.contracts<>excluded.contracts then 0 else h.order_offset end,
          fill_offset=case when h.contracts<>excluded.contracts then 0 else h.fill_offset end,
          order_window_end=case when h.contracts<>excluded.contracts then null else h.order_window_end end,
          fees=coalesce(excluded.fees,h.fees),funding=coalesce(excluded.funding,h.funding),
          closed_at=coalesce(excluded.closed_at,h.closed_at),updated_at=excluded.updated_at,partial=excluded.partial
        where h.symbol=excluded.symbol and h.side=excluded.side and h.opened_at=excluded.opened_at
          and excluded.updated_at>=h.updated_at and (h.partial or not excluded.partial);
    end loop;
    for p in select value from jsonb_array_elements(payload->'deals') loop
      insert into atlas_private.mexc_close_deals(line_user_id,account_id,deal_id,position_id,order_id,contracts,price,fee_usdt,profit_usdt,filled_at)
        values(owner_id,acct,p->>'id',p->>'positionId',p->>'orderId',(p->>'qty')::numeric,(p->>'price')::numeric,
          (p->>'fee')::numeric,(p->>'profit')::numeric,(p->>'at')::timestamptz)
        on conflict(line_user_id,account_id,deal_id) do nothing;
    end loop;
    -- A verified exact fill sum can span several requests. Keep the exchange's latest
    -- update separate until every closed contract is matched to a unique closing fill.
    update atlas_private.mexc_position_history h set closed_at=d.last_fill from (
      select f.position_id,sum(f.contracts) qty,max(f.filled_at) last_fill from atlas_private.mexc_close_deals f
      where f.line_user_id=owner_id and f.account_id=acct
        and f.position_id in (select x->>'positionId' from jsonb_array_elements(payload->'deals') x)
      group by f.position_id) d where h.line_user_id=owner_id and h.account_id=acct and h.position_id=d.position_id
      and not h.partial and h.contracts=d.qty and d.last_fill between h.opened_at and h.updated_at;
    p:=payload->'detailProgress';
    if jsonb_typeof(p)='object' then
      update atlas_private.mexc_position_history set
        detail_after=t+case when (p->>'again')::boolean then interval '5 minutes' else interval '1 day' end,
        order_page=greatest(1,(p->>'page')::integer),order_offset=greatest(0,(p->>'offset')::integer),
        fill_offset=greatest(0,(p->>'fillOffset')::integer),order_window_end=(p->>'windowEnd')::bigint
        where line_user_id=owner_id and account_id=acct and position_id=p->>'id';
    end if;
    update atlas_private.mexc_history_sync set request_id=null,expires_at=null,synced_at=t,
      open_covered=(payload->>'openCovered')::boolean,
      through_at=case when has_more then through_at else scan_end end,
      scan_page=case when has_more then scan_page+1 else 1 end
      where line_user_id=owner_id and account_id=acct returning * into cur;
  end if;
  select count(*),trim_scale(coalesce(sum(h.realized),0))::text, ((max(h.closed_at) at time zone 'Asia/Taipei')::date)::text
    into contributing,earned,latest_day from atlas_private.mexc_position_history h where h.line_user_id=owner_id and h.account_id=acct;
  return jsonb_build_object('status','ok','rows',coalesce(records,'[]'::jsonb),'more',coalesce(seen,0)>20,
    'realized',case when contributing>0 or (cur.through_at is not null and cur.scan_page=1 and cur.open_covered) then earned else null end,
    'complete',cur.through_at is not null and cur.scan_page=1 and cur.open_covered,'syncedAt',cur.synced_at,'latestClosedDay',latest_day);
exception when invalid_text_representation or numeric_value_out_of_range or foreign_key_violation or not_null_violation or check_violation or datetime_field_overflow then
  -- A PL/pgSQL exception handler rolls back the entire block, never a partial page.
  return jsonb_build_object('status','invalid');
end;
$$;
revoke all on function public.atlas_mexc_history_action(text,text,jsonb) from public,anon,authenticated;
grant execute on function public.atlas_mexc_history_action(text,text,jsonb) to service_role;
commit;
