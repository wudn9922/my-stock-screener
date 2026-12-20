-- Synthetic, transaction-local. The caller already installed the real holdings/statement/history schema.
begin;
set local role service_role;
do $fixture$
declare
  actor text := 'U'||repeat('a',32); stranger text := 'U'||repeat('c',32);
  a uuid := 'e2100000-0000-4000-8000-000000000001'; other uuid := 'e2100000-0000-4000-8000-000000000002';
  receipt uuid := 'e2100000-0000-4000-8000-000000000003';
  response jsonb; result jsonb; item jsonb; prior jsonb; marker jsonb; revision bigint;
begin
  insert into public.atlas_storage_access(line_user_id,storage_mode,updated_by) values
    (actor,'cloud',public.atlas_storage_owner_id()),(stranger,'cloud',public.atlas_storage_owner_id())
    on conflict(line_user_id) do update set storage_mode='cloud';
  prior:=jsonb_build_object('id','e2100000-0000-4000-8000-000000000004','at','2026-01-01T00:00:00.000Z','amount','12','note','synthetic');
  insert into public.atlas_holding_accounts(line_user_id,id,definition) values
   (actor,a,jsonb_build_object('id',a,'name','synthetic','broker','cathay','kind','us-broker','currency','USD','principal','1000','cashAdjustments',jsonb_build_array(prior))),
   (stranger,a,jsonb_build_object('id',a,'name','separate','broker','cathay','kind','us-broker','currency','USD','principal','500')),
   (actor,other,jsonb_build_object('id',other,'name','detached','broker','cathay','kind','us-broker','currency','USD','principal','1000'));
  insert into public.atlas_holdings(line_user_id,account_id,id,symbol,market,quantity,average_cost,cost_currency,source)
    values(actor,a,receipt,'OPEN','US',2,100,'USD','manual');
  insert into public.atlas_statement_links(line_user_id,account_id,broker,market) values(actor,a,'cathay','US');
  if not(public.atlas_history_settings(actor,a)->'tracking' @> to_jsonb(a)) then raise exception 'link did not start capture'; end if;
  if public.atlas_history_settings(stranger,a)->'tracking'<>'[]'::jsonb then raise exception 'owner isolation'; end if;
  if public.atlas_initialize_broker_cash(actor,other,'100',receipt,0)->>'status'<>'invalid' then raise exception 'unlinked basis'; end if;
  if public.atlas_initialize_broker_cash(stranger,a,'100',receipt,0)->>'status'<>'invalid' then raise exception 'foreign basis'; end if;
  if public.atlas_initialize_broker_cash(actor,a,'750',receipt,9)->>'status'<>'conflict' then raise exception 'revision bypass'; end if;
  response:=public.atlas_initialize_broker_cash(actor,a,'750',receipt,0);
  if response->>'status'<>'ok' then raise exception 'opening basis failed %',response->>'status'; end if;
  select definition,aa.revision into item,revision from public.atlas_holding_accounts aa where aa.line_user_id=actor and aa.id=a;
  marker:=item->'cashAdjustments'->1;
  if item->'cashAdjustments'->0<>prior or item->'principalOpening'<>'[["OPEN","2","100"]]'::jsonb
    or marker->>'amount'<>'-50' or marker->>'opening'<>'true' or marker->>'openingCash'<>'750' or marker->>'at'<>item->>'principalSetAt'
    or not(revision=1 and item->>'principal'='1000') then raise exception 'basis, old adjustment or revision changed incorrectly'; end if;
  if public.atlas_initialize_broker_cash(actor,a,'750',receipt,0)->>'status'<>'ok' or
     public.atlas_initialize_broker_cash(actor,a,'751',receipt,0)->>'status'<>'conflict' or
     public.atlas_initialize_broker_cash(actor,a,'760',other,1)->>'status'<>'conflict' then raise exception 'replay not safe'; end if;

  insert into public.atlas_statement_links(line_user_id,account_id,broker,market) values(stranger,a,'cathay','US');
  if public.atlas_initialize_broker_cash(stranger,a,'-25.5',receipt,0)->>'status'<>'ok'
    or (select definition->'cashAdjustments'->0->>'amount' from public.atlas_holding_accounts where id=a and line_user_id=stranger)<>'-525.5'
    then raise exception 'negative settled or margin cash not preserved'; end if;

  -- Date-only statement arrives later on the same local day. Only the exact
  -- owner, account, matching receipt and basis timestamp may record the answer.
  declare
    origin text; d date;
  begin
    select definition->>'principalSetAt' into origin from public.atlas_holding_accounts where id=a and line_user_id=actor;
    d:=(origin::timestamptz at time zone 'America/New_York')::date;
    insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at,disposition)
      values(actor,'cathay','US','date-only',d,'OPEN','buy',1,10,10,'USD','offline',a,origin::timestamptz+interval '1 second','applied');
    if public.atlas_broker_cash_boundary(stranger,a,'cathay:US:date-only',1,origin,true)->>'status'='ok'
      or public.atlas_broker_cash_boundary(actor,a,'cathay:US:date-only',2,origin,true)->>'status'<>'conflict'
      or public.atlas_broker_cash_boundary(actor,a,'cathay:US:date-only',1,origin,true)->>'status'<>'ok'
      or public.atlas_broker_cash_boundary(actor,a,'cathay:US:date-only',1,origin,true)->>'status'<>'ok'
      or public.atlas_broker_cash_boundary(actor,a,'cathay:US:date-only',2,origin,false)->>'status'<>'conflict'
      then raise exception 'unconfirmed, wrong-owner or duplicate date-only boundary';end if;
    if(select opening_cash_included from public.atlas_statement_trades where line_user_id=actor and trade_key='date-only') is not true
      then raise exception 'boundary inclusion not persisted';end if;
    delete from public.atlas_statement_trades where line_user_id=actor and trade_key='date-only';
  end;

  -- Null disposition is common in older applied statements. A different owner's receipt for
  -- the same UUID and a skipped row must not contribute. Zero-cost orphan sales remain visible.
  insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at,disposition)
    select actor,'cathay','US',k,d::date,s,dir,q,p,c,'USD','offline',a,now(),disp from (values
     ('b1','2026-09-24','XYZ','buy',2,10,21,null),('b2','2026-09-25','XYZ','buy',1,16,17,null),
     ('s1','2026-10-02','XYZ','sell',1,20,19,null),('s2','2026-10-09','XYZ','sell',2,22,43,'applied'),
     ('orphan','2026-10-10','OLD','sell',3,12,35,null),('skip','2026-10-12','OLD','sell',7,999,6999,'skipped'),
     ('later','2026-11-02','DAY','buy',1,12,13,'applied'),('exit','2026-11-02','DAY','sell',1,19,18,'applied')
    ) t(k,d,s,dir,q,p,c,disp);
  insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at)
    values(stranger,'cathay','US','b1','2026-09-24','ALIEN','sell',1,10,10,'USD','offline',a,now());
  result:=public.atlas_history_closed(actor,a,null);
  if jsonb_array_length(result->'rows')<>3 or result->'rows'->0->>'symbol'<>'DAY' or result->'rows'->0->>'profit'<>'5'
    or result->'rows'->1->>'symbol'<>'OLD' or result->'rows'->1->>'buyAvg' is not null
    or result->'rows'->1->>'profit' is not null or result->'rows'->1->>'days' is not null then raise exception 'legacy or day trade incorrect'; end if;
  item:=result->'rows'->2;
  if item->>'symbol'<>'XYZ' or (item->>'buyAvg')::numeric<>12 or round((item->>'sellAvg')::numeric,12)<>round(64::numeric/3,12)
    or item->>'profit'<>'24' or item->>'days'<>'15' or item->>'quantity'<>'3' then raise exception 'weighted multiweek round trip incorrect: %', item; end if;
  if public.atlas_history_closed(actor,other,null)->'rows'<>'[]'::jsonb then raise exception 'foreign account receipt returned'; end if;

  -- Nonmatching independent book evidence must not produce a made-up profit.
  update public.atlas_statement_trades set book_after=13 where line_user_id=actor and trade_key='s2';
  if public.atlas_history_closed(actor,a,null)->'rows'->2->>'profit' is not null then raise exception 'inconsistent book'; end if;
  for idx in 1..22 loop
    insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at)
     select actor,'cathay','US',dir||idx,'2026-12-01','S'||lpad(idx::text,3,'0'),dir,1,10,10,'USD','offline',a,now()
      from (values('buy'),('sell')) as t(dir);
  end loop;
  result:=public.atlas_history_closed(actor,a,null);
  item:=public.atlas_history_closed(actor,a,result->>'next');
  if jsonb_array_length(result->'rows')<>20 or jsonb_array_length(item->'rows')<>5
    or result->'rows'->0->>'symbol'<>'S022' or item->'rows'->0->>'symbol'<>'S002' or item->>'next' is not null
    then raise exception 'stable keyset pagination'; end if;
  -- Two proven stock-to-zero cycles within the same day are two different closures/cursors.
  insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at,disposition,book_before,book_after)
    select actor,'cathay','US',k,'2026-12-02','DUAL',dir,q,10,q*10,'USD','offline',a,now(),'applied',b,e from(values
      ('leg1','buy',1,0,1),('leg2','sell',1,1,0),('leg3','buy',2,0,2),('leg4','sell',2,2,0)
    ) x(k,dir,q,b,e);
  result:=public.atlas_history_closed(actor,a,null);
  if result->'rows'->0->>'symbol'<>'DUAL' or result->'rows'->1->>'symbol'<>'DUAL'
    or result->'rows'->0->>'quantity'<>'2' or result->'rows'->1->>'quantity'<>'1'
    or (result->'rows'->0->>'key')=(result->'rows'->1->>'key') then raise exception 'same-day proven round trips merged';end if;
  -- A partial sale followed by a manual removal is not a recorded close, and
  -- it must not contaminate a later independently verified purchase and sale.
  -- Keep this proof fixture on its own account so the pagination case above
  -- cannot inadvertently hide the months being checked.
  insert into public.atlas_holding_accounts(line_user_id,id,definition) values
   (actor,'e2100000-0000-4000-8000-000000000005',jsonb_build_object('id','e2100000-0000-4000-8000-000000000005',
   'name','reset fixture','broker','cathay','kind','us-broker','currency','USD'));
  insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id,account_id,applied_at,disposition,book_before,book_after)
    select actor,'cathay','US',k,d::date,s,dir,q,p,net,'USD','offline','e2100000-0000-4000-8000-000000000005',now(),'applied',b,e from (values
      ('reset1','2026-06-01','RESET','buy',10,10,100,0,10),
      ('reset2','2026-06-02','RESET','sell',5,11,55,10,5),
      ('reset3','2026-07-01','RESET','buy',3,10,31,0,3),
      ('reset4','2026-07-02','RESET','sell',3,21,61,3,0),
      -- Legacy rows on either side of a known-flat interval cannot be cost-paired.
      ('no-bridge1','2026-06-01','BRIDGE','buy',4,10,40,null,null),
      ('no-bridge2','2026-07-01','BRIDGE','buy',2,10,20,0,2),
      ('no-bridge3','2026-07-02','BRIDGE','sell',2,12,24,2,0),
      ('no-bridge4','2026-08-01','BRIDGE','sell',4,20,80,null,null)
    ) x(k,d,s,dir,q,p,net,b,e);
  if (select count(*) from jsonb_array_elements(public.atlas_history_closed(actor,'e2100000-0000-4000-8000-000000000005',null)->'rows') r
      where r->>'symbol'='RESET')<>1 then raise exception 'manual removal hid a recorded later round trip'; end if;
  select r into item from jsonb_array_elements(public.atlas_history_closed(actor,'e2100000-0000-4000-8000-000000000005',null)->'rows') r
    where r->>'symbol'='RESET';
  if item->>'closed' is distinct from '2026-07-02' or item->>'opened' is distinct from '2026-07-01'
    or item->>'profit' is distinct from '30' or item->>'quantity' is distinct from '3'
    or item->>'buyAvg' is distinct from '10' or item->>'sellAvg' is distinct from '21'
    or item->>'reliable' is distinct from 'true' then raise exception 'independent reset cycle incorrect %',item;end if;
  if not exists(select 1 from jsonb_array_elements(public.atlas_history_closed(actor,'e2100000-0000-4000-8000-000000000005',null)->'rows') r
      where r->>'symbol'='BRIDGE' and r->>'closed'='2026-08-01' and r->>'buyAvg' is null and r->>'profit' is null)
    or exists(select 1 from jsonb_array_elements(public.atlas_history_closed(actor,'e2100000-0000-4000-8000-000000000005',null)->'rows') r
      where r->>'symbol'='BRIDGE' and r->>'closed'='2026-08-01' and (r->>'buyAvg' is not null or r->>'profit' is not null))
    then raise exception 'legacy costs crossed a corroborated flat book';end if;
  if exists(select 1 from jsonb_array_elements(public.atlas_history_closed(stranger,'e2100000-0000-4000-8000-000000000005',null)->'rows') r where r->>'symbol' in ('RESET','BRIDGE'))
    or has_function_privilege('anon','public.atlas_history_closed(text,uuid,text)','execute')
    or has_function_privilege('authenticated','public.atlas_history_closed(text,uuid,text)','execute')
    then raise exception 'historical recovery leaked across private owners';end if;
  if not public.atlas_position_history_capture(actor,a,false) then raise exception 'optout failed'; end if;
  delete from public.atlas_statement_links where line_user_id=actor and account_id=a;
  insert into public.atlas_statement_links(line_user_id,account_id,broker,market) values(actor,a,'cathay','US');
  if public.atlas_history_settings(actor,a)->'tracking'<>'[]'::jsonb then raise exception 'explicit off lost on reconnect'; end if;
  if public.atlas_history_latest(actor,a)->>'day'<>'2026-12-02' then raise exception 'latest not scoped'; end if;
end $fixture$;
rollback;
