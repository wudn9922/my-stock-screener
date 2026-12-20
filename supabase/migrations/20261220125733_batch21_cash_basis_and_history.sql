-- Owner-run after atlas_holdings, atlas_statement_sync, atlas_position_history and atlas_mexc_holdings.
-- SQL first, then user-settings, then UI. No credentials, requests or notifications.
begin;
create or replace function public.atlas_initialize_broker_cash(actor text,account_key uuid,
  cash_value text,receipt_key uuid,expected_revision bigint) returns jsonb
language plpgsql security invoker set search_path='' as $$
declare a public.atlas_holding_accounts%rowtype; lots jsonb; cost numeric; stamp text; delta numeric;
  adjustments jsonb; updated jsonb; result jsonb; prior_receipt jsonb;
begin
  if not atlas_private.position_history_cloud(actor) or cash_value is null or receipt_key is null
     or cash_value !~ '^-?(0|[1-9][0-9]{0,14})(\.[0-9]{1,18})?$' then
    return jsonb_build_object('status','invalid'); end if;
  perform pg_advisory_xact_lock(hashtextextended('atlas-holdings:'||actor,0));
  select * into a from public.atlas_holding_accounts where line_user_id=actor and id=account_key for update;
  if not found or not(a.definition?'principal') or not exists(
    select 1 from public.atlas_statement_links l where l.line_user_id=actor and l.account_id=a.id
    and ((l.market='US' and a.definition->>'kind'='us-broker') or (l.market='TW' and a.definition->>'kind'='tw-broker'))
  ) then return jsonb_build_object('status','invalid'); end if;
  adjustments:=coalesce(a.definition->'cashAdjustments','[]');
  select i into prior_receipt from jsonb_array_elements(adjustments) i where i->>'id'=receipt_key::text
    and i->>'opening'='true' and i->>'at'=a.definition->>'principalSetAt';
  if found then
    select coalesce(sum((lot->>1)::numeric*(lot->>2)::numeric),0) into cost
      from jsonb_array_elements(a.definition->'principalOpening') lot;
    if (prior_receipt->>'openingCash')::numeric is distinct from cash_value::numeric or (prior_receipt->>'amount')::numeric <> round(cash_value::numeric-((a.definition->>'principal')::numeric-cost),18)
      then return jsonb_build_object('status','conflict'); end if;
    return public.atlas_holdings_action('list',actor,'{}',null);
  end if;
  if a.revision is distinct from expected_revision or a.definition ?& array['principalSetAt','principalOpening']
    or exists(select 1 from jsonb_array_elements(adjustments) i where i->>'id'=receipt_key::text) then
    return jsonb_build_object('status','conflict'); end if;
  select coalesce(jsonb_agg(jsonb_build_array(symbol,trim_scale(quantity)::text,trim_scale(average_cost)::text)
    order by symbol),'[]'),coalesce(sum(quantity*average_cost),0)
    into lots,cost from public.atlas_holdings where line_user_id=actor and account_id=account_key;
  delta:=round(cash_value::numeric - ((a.definition->>'principal')::numeric-cost),18);
  if jsonb_array_length(lots)>60 or jsonb_array_length(adjustments)>=20 or abs(delta)>=1e15
    then return jsonb_build_object('status','limit'); end if;
  stamp:=to_char(clock_timestamp() at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"');
  updated:=a.definition||jsonb_build_object('principalSetAt',stamp,'principalOpening',lots,
    'cashAdjustments',adjustments||jsonb_build_array(jsonb_build_object('id',receipt_key::text,'amount',trim_scale(delta)::text,
      'note','券商起始現金','at',stamp,'opening',true,'openingCash',trim_scale(cash_value::numeric)::text)));
  if octet_length(updated::text)>4096 then return jsonb_build_object('status','limit'); end if;
  update public.atlas_holding_accounts set definition=updated,revision=revision+1,updated_at=clock_timestamp()
    where line_user_id=actor and id=account_key;
  result:=public.atlas_holdings_action('list',actor,'{}',null);
  return result;
end $$;
revoke all on function public.atlas_initialize_broker_cash(text,uuid,text,uuid,bigint) from public, anon, authenticated;
grant execute on function public.atlas_initialize_broker_cash(text,uuid,text,uuid,bigint) to service_role;

-- For date-only statements imported on the same day as the confirmed broker balance,
-- application time does not prove execution time. Preserve the owner's explicit answer,
-- tied to that exact cutoff and private original broker receipt, not a guessed order.
alter table public.atlas_statement_trades add column if not exists opening_cash_cutoff timestamptz;
alter table public.atlas_statement_trades add column if not exists opening_cash_included boolean;

create or replace function public.atlas_broker_cash_boundary(actor text,account_key uuid,trade_ref text,
  expected_revision bigint,basis_stamp text,included boolean) returns jsonb
language plpgsql security invoker set search_path='' as $$
declare a public.atlas_holding_accounts%rowtype; t public.atlas_statement_trades%rowtype; stamp timestamptz;
begin
  if not atlas_private.position_history_cloud(actor) or included is null or trade_ref is null
    or length(trade_ref)>100 then return jsonb_build_object('status','invalid'); end if;
  perform pg_advisory_xact_lock(hashtextextended('atlas-holdings:'||actor,0));
  select * into a from public.atlas_holding_accounts where line_user_id=actor and id=account_key for update;
  if not found or not(a.definition ?& array['principal','principalSetAt','principalOpening'])
    or a.definition->>'principalSetAt' is distinct from basis_stamp then return jsonb_build_object('status','conflict'); end if;
  stamp:=(a.definition->>'principalSetAt')::timestamptz;
  select st.* into t from public.atlas_statement_trades st join public.atlas_statement_links l
    using(line_user_id,account_id,broker,market) where st.line_user_id=actor and st.account_id=account_key
    and (st.broker||':'||st.market||':'||st.trade_key)=trade_ref and st.applied_at>stamp
    and (st.disposition='applied' or (st.disposition is null and st.book_before is not null
      and st.book_after=st.book_before+(case when st.side='buy' then st.quantity else -st.quantity end)))
    and st.trade_date=(stamp at time zone (case when st.market='TW' then 'Asia/Taipei' else 'America/New_York' end))::date
    for update of st;
  if not found then return jsonb_build_object('status','invalid'); end if;
  if t.opening_cash_cutoff=stamp then
    if t.opening_cash_included is distinct from included then return jsonb_build_object('status','conflict'); end if;
    return public.atlas_holdings_action('list',actor,'{}',null);
  end if;
  if a.revision is distinct from expected_revision then return jsonb_build_object('status','conflict'); end if;
  update public.atlas_statement_trades set opening_cash_cutoff=stamp,opening_cash_included=included
    where line_user_id=actor and account_id=account_key and broker=t.broker and market=t.market and trade_key=t.trade_key;
  update public.atlas_holding_accounts set revision=revision+1,updated_at=clock_timestamp()
    where line_user_id=actor and id=account_key;
  return public.atlas_holdings_action('list',actor,'{}',null);
end $$;
revoke all on function public.atlas_broker_cash_boundary(text,uuid,text,bigint,text,boolean) from public,anon,authenticated;
grant execute on function public.atlas_broker_cash_boundary(text,uuid,text,bigint,text,boolean) to service_role;

-- An absent capture row used to mean both "never enabled" and "disabled".
-- Retain explicit off across reconnects while keeping historical erasure behaviour.
create table if not exists atlas_private.position_history_optout (
  owner_id text not null,account_id uuid not null,primary key(owner_id,account_id),
  foreign key(owner_id,account_id) references public.atlas_holding_accounts(line_user_id,id) on delete cascade
);
alter table atlas_private.position_history_optout enable row level security;
revoke all on atlas_private.position_history_optout from public,anon,authenticated;
grant select,insert,delete on atlas_private.position_history_optout to service_role;
create or replace function public.atlas_position_history_capture(actor text,account_key uuid,enabled boolean)
returns boolean language plpgsql security invoker set search_path='' as $$
declare a public.atlas_holding_accounts%rowtype;
begin
  perform pg_advisory_xact_lock(hashtextextended('atlas-holdings:'||actor,0));
  if enabled is null or not atlas_private.position_history_cloud(actor) then return false; end if;
  select * into a from public.atlas_holding_accounts where line_user_id=actor and id=account_key for update;
  if not found then return false; end if;
  if enabled then
    delete from atlas_private.position_history_optout where owner_id=actor and account_id=account_key;
    insert into atlas_private.position_history_capture(owner_id,account_id) values(actor,account_key) on conflict do nothing;
    perform atlas_private.record_position_book(actor,account_key,a.revision,a.definition->>'currency');
  else
    insert into atlas_private.position_history_optout values(actor,account_key) on conflict do nothing;
    delete from atlas_private.position_history_capture where owner_id=actor and account_id=account_key;
  end if;
  return true;
end $$;
create or replace function atlas_private.default_position_history(actor text,account_key uuid)
returns void language plpgsql security invoker set search_path='' as $$
begin
  perform pg_advisory_xact_lock(hashtextextended('atlas-holdings:'||actor,0));
  if not exists(select 1 from atlas_private.position_history_optout where owner_id=actor and account_id=account_key)
    and not exists(select 1 from atlas_private.position_history_capture where owner_id=actor and account_id=account_key)
  then perform public.atlas_position_history_capture(actor,account_key,true); end if;
end $$;
create or replace function atlas_private.history_link_inserted() returns trigger
language plpgsql security invoker set search_path='' as $$
begin
  perform atlas_private.default_position_history(new.line_user_id,new.account_id);
  return new;
end $$;
revoke all on function atlas_private.default_position_history(text,uuid),atlas_private.history_link_inserted() from public,anon,authenticated;
grant execute on function atlas_private.default_position_history(text,uuid),atlas_private.history_link_inserted() to service_role;
drop trigger if exists atlas_history_on_link on public.atlas_statement_links;
create trigger atlas_history_on_link after insert on public.atlas_statement_links for each row execute function atlas_private.history_link_inserted();
drop trigger if exists atlas_history_on_link on atlas_private.atlas_mexc_connections;
create trigger atlas_history_on_link after insert on atlas_private.atlas_mexc_connections for each row execute function atlas_private.history_link_inserted();
-- The requesting owner confirmed the existing linked accounts never enabled capture.
-- For *other* already linked owners the legacy absence is ambiguous: don't override a possible opt-out.
do $$ declare link record; begin
  for link in select line_user_id,account_id from public.atlas_statement_links where line_user_id=public.atlas_storage_owner_id()
    union select line_user_id,account_id from atlas_private.atlas_mexc_connections where line_user_id=public.atlas_storage_owner_id()
  loop perform atlas_private.default_position_history(link.line_user_id,link.account_id); end loop;
end $$;

create or replace function public.atlas_history_settings(actor text,account_key uuid) returns jsonb
language sql stable security invoker set search_path='' as $$
select jsonb_build_object('tracking', coalesce((select jsonb_agg(account_id order by account_id)
  from atlas_private.position_history_capture where owner_id=actor and atlas_private.position_history_cloud(actor)
    and (account_key is null or account_id=account_key)),'[]'::jsonb))
$$;
create or replace function public.atlas_history_latest(actor text,account_key uuid) returns jsonb
language sql stable security invoker set search_path='' as $$
with owned as (select id from public.atlas_holding_accounts where line_user_id=actor and atlas_private.position_history_cloud(actor)
  and (account_key is null or id=account_key)), days as (
 select max(trade_date) d from public.atlas_statement_trades join owned on id=account_id where line_user_id=actor
 union all select (max(observed_at) at time zone 'Asia/Taipei')::date from atlas_private.position_history join owned on id=account_id where owner_id=actor)
select jsonb_build_object('day',max(d)) from days
$$;

-- Use statement execution price for the two averages, fee-inclusive debit and net credit for P&L.
-- Pool each trading date, not a hash-based ordering of same-day trades. A missing initial lot
-- is *not* purchased at zero cost. Keep orphan sales visible and mark their closure unconfirmed.
create or replace function public.atlas_history_closed(actor text,account_key uuid,after_key text) returns jsonb
language sql stable security invoker set search_path='' as $$
with owned as (
  select id from public.atlas_holding_accounts where line_user_id=actor and id=account_key
  and atlas_private.position_history_cloud(actor) and definition->>'kind' in ('us-broker','tw-broker')
), fills as (
  select t.symbol,t.currency,t.trade_date,t.side,t.price,t.quantity,t.amount,t.book_before,t.book_after,
    row_number() over (partition by t.symbol order by t.trade_date,t.trade_key collate "C",t.broker,t.market) seq,
    case when t.side='buy' then t.quantity else -t.quantity end net,
    coalesce(t.book_before>=0 and t.book_after>=0 and t.book_after=t.book_before+
      (case when t.side='buy' then t.quantity else -t.quantity end),false) verified
  from public.atlas_statement_trades t join owned a on a.id=t.account_id
  where t.line_user_id=actor and t.applied_at is not null and t.disposition is distinct from 'skipped'
), adjacent as (
  select fills.*,lag(book_after) over receipt_order prior_end,lag(verified) over receipt_order prior_verified
  from fills window receipt_order as(partition by symbol,currency order by seq)
), receipt_chains as (
  -- Neither today's position nor an unrelated old discrepancy invalidates a
  -- closed interval with its own independently corroborated opening and exit.
  select adjacent.*,sum(case when not verified or not coalesce(prior_verified,false)
      or book_before=0 or prior_end is distinct from book_before then 1 else 0 end)
    over(partition by symbol,currency order by seq rows unbounded preceding) chain
  from adjacent
), proven as (
  select symbol,currency,chain,min(trade_date) opened,max(trade_date) closed,max(seq) close_seq,
    sum(quantity) filter(where side='buy') b,sum(quantity) filter(where side='sell') s,
    sum(price*quantity) filter(where side='buy') bv,sum(price*quantity) filter(where side='sell') sv,
    sum(case when side='sell' then amount else -amount end) gain,
    bool_and(side='sell' or (price>0 and amount>0)) basis,true reliable
  from receipt_chains group by symbol,currency,chain
  having bool_and(verified) and min(book_before)=0 and min(book_after)=0 and sum(net)=0
), proof_gaps as (
  select r.*,p.close_seq,
    count(p.close_seq) filter(where r.seq=p.close_seq)
      over(partition by r.symbol,r.currency order by r.seq rows unbounded preceding) gap,
    count(p.close_seq) filter(where r.seq=p.close_seq) over(partition by r.symbol,r.currency) proof_count
  from receipt_chains r left join proven p using(symbol,currency,chain)
), legacy as (
  -- Do not pair cost across an independently established flat-to-flat interval.
  select g.*,row_number() over day_order n,lag(book_after) over day_order legacy_prior_end
  from proof_gaps g where g.close_seq is null
  window day_order as(partition by symbol,currency,gap,trade_date order by seq)
), pieces as (
  -- A date-only export is one daily pool, not an invented execution clock.
  select legacy.*,case when bool_and(verified and (n=1 or legacy_prior_end=book_before))
    over(partition by symbol,currency,gap,trade_date) then n else 0 end leg from legacy
), daily as (
  select symbol,currency,gap,proof_count,trade_date d,leg,max(seq) seq,sum(net) net,
   sum(case when side='buy' then quantity else 0 end) as buys,
   sum(case when side='sell' then quantity else 0 end) as sells,
   sum(case when side='buy' then price*quantity else 0 end) buy_value,
   sum(case when side='sell' then price*quantity else 0 end) sell_value,
   sum(case when side='buy' then amount else 0 end) as debit,
   sum(case when side='sell' then amount else 0 end) as credit,
   case when count(*)=1 then max(book_after) end as observed_end,
   case when count(*)=1 and bool_and(verified) then max(book_after) end as verified_end,
   bool_and(side='sell' or (price>0 and amount>0)) known_buy
  from pieces group by symbol,currency,gap,proof_count,trade_date,leg
), running as (
  select daily.*,sum(net) over(qty_order rows unbounded preceding) balance,
    last_value(verified_end) over(qty_order rows between unbounded preceding and unbounded following) latest_evidence
  from daily window qty_order as(partition by symbol,currency,gap order by d,leg)
), ending_balance as (
  -- Today's inventory belongs to the latest gap only, not to a gap before
  -- a proven opening. Without a trailing receipt, an older gap is unproven.
  select r.*,case when gap=proof_count then coalesce(h.quantity,0)
    else coalesce(latest_evidence,0) end end_qty,
    gap=proof_count or latest_evidence is not null end_supported
  from running r left join public.atlas_holdings h on h.line_user_id=actor and h.account_id=account_key and h.symbol=r.symbol
), book as (
  select ending_balance.*,greatest(0,end_qty-sum(net) over ledger,-min(balance) over ledger) initial,
    end_qty-sum(net) over ledger implied
  from ending_balance window ledger as(partition by symbol,currency,gap)
), checked as (
  select book.*,bool_and(observed_end is null or observed_end=balance+initial)
    over(partition by symbol,currency,gap) and initial=implied and end_supported as matched from book
), episodes as (
  select checked.*,coalesce(sum(case when balance+initial=0 then 1 else 0 end)
    over(partition by symbol,currency,gap order by d,leg rows between unbounded preceding and 1 preceding),0) episode
  from checked
), roundtrips as (
  select symbol,currency,opened,closed,close_seq,b,s,bv,sv,gain,basis,reliable from proven
  union all
  select symbol,currency,min(d),max(d),max(seq),sum(buys),sum(sells),sum(buy_value),sum(sell_value),
    sum(credit)-sum(debit),
    bool_and(known_buy) and (episode>0 or min(initial)=0) and sum(buys)=sum(sells) and bool_and(matched),
    bool_and(matched)
  from episodes group by symbol,currency,gap,episode having min(balance+initial)=0 and sum(sells)>0
), keyed as (
  select *,closed::text||'|'||symbol||'|'||lpad(close_seq::text,12,'0') k from roundtrips
), page as (
 select * from keyed where after_key is null or k collate "C" < after_key collate "C" order by k collate "C" desc limit 21
), shown as (select * from page order by k collate "C" desc limit 20)
select jsonb_build_object('rows',coalesce((select jsonb_agg(jsonb_build_object(
 'key',k,'symbol',symbol,'currency',currency,'opened',case when basis then opened end,'closed',closed,
 'quantity',trim_scale(s)::text,'buyAvg',case when basis then trim_scale(bv/nullif(b,0))::text end,
 'sellAvg',trim_scale(sv/s)::text,'profit',case when basis then trim_scale(gain)::text end,
 'days',case when basis then closed-opened end,'reliable',reliable
 ) order by k collate "C" desc) from shown),'[]'::jsonb),'next',case when (select count(*) from page)>20 then (select min(k collate "C") from shown) end)
$$;
revoke all on function public.atlas_history_settings(text,uuid), public.atlas_history_latest(text,uuid),
 public.atlas_history_closed(text,uuid,text) from public,anon,authenticated;
grant execute on function public.atlas_history_settings(text,uuid), public.atlas_history_latest(text,uuid),
 public.atlas_history_closed(text,uuid,text) to service_role;
notify pgrst, 'reload schema';
commit;
