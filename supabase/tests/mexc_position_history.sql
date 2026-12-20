-- Disposable local account + MEXC samples only (no exchange credentials or HTTP calls).
begin;
insert into public.atlas_holding_accounts(line_user_id,id,definition)
select owner,'aaaa0000-0000-4000-8000-000000000001','{"broker":"mexc","kind":"crypto-exchange","currency":"USDT"}'
from (values('U11111111111111111111111111111111'),('U22222222222222222222222222222222')) owners(owner);
insert into atlas_private.atlas_mexc_connections(line_user_id,account_id,credential,key_last4,snapshot_id,holding_revision,needs_review,balances,quotes)
select line_user_id,id,'{"fixture":true}','test',id,0,false,'[]','{}' from public.atlas_holding_accounts;
set local role service_role;
do $$
declare
  u constant text := 'U11111111111111111111111111111111'; b constant text := 'U22222222222222222222222222222222';
  a constant text := 'aaaa0000-0000-4000-8000-000000000001'; req constant text := '00000000-1111-4000-8000-000000000001';
  p jsonb := jsonb_build_object('accountId',a,'requestId',req);
  item jsonb := '{"id":"901","symbol":"BTC_USDT","side":"long","leverage":"2","quantity":"1","entryPrice":"60000","exitPrice":"61000","realized":"9.9","fees":"0.1","funding":"0","openedAt":"2026-10-01T02:00:00Z","updatedAt":"2026-10-02T06:00:10Z","partial":true,"closedAt":null}';
  d jsonb := '{"id":"5555555555555555555","positionId":"901","orderId":"123","qty":"1","price":"61000","fee":"0.1","profit":"10","at":"2026-10-02T06:00:00Z"}';
  change jsonb; outj jsonb; other_claim jsonb;
begin
  if has_function_privilege('anon','public.atlas_mexc_history_action(text,text,jsonb)','execute')
  or has_function_privilege('authenticated','public.atlas_mexc_history_action(text,text,jsonb)','execute')
  or has_table_privilege('authenticated','atlas_private.mexc_position_history','select')
  or not (select relrowsecurity from pg_class where oid='atlas_private.mexc_position_history'::regclass)
  then raise exception 'history must be private'; end if;
  if public.atlas_mexc_history_action('list',u,p)->'realized'<>'null'::jsonb then raise exception 'unknown before first sync'; end if;
  outj:=public.atlas_mexc_history_action('claim',u,p);
  if outj->>'status'<>'ok' or outj->>'page'<>'1' then raise exception 'first claim failed'; end if;
  other_claim:=public.atlas_mexc_history_action('claim',b,p);
  change:=p||jsonb_build_object('credential',other_claim->'credential','rows','[]'::jsonb,'deals','[]'::jsonb,'openCovered',false,'more',false);
  if public.atlas_mexc_history_action('finish',b,change)->'realized'<>'null'::jsonb then raise exception 'partial empty snapshot must not fabricate a zero'; end if;
  if public.atlas_mexc_history_action('claim',u,p)->>'status'<>'rate_limited' then raise exception 'missing quota'; end if;
  change:=p||jsonb_build_object('credential',outj->'credential','rows',jsonb_build_array(item),'deals',jsonb_build_array(d),'openCovered',true,'more',true);
  if public.atlas_mexc_history_action('finish',b,change)->>'status'<>'conflict' then raise exception 'owner mismatch'; end if;
  if public.atlas_mexc_history_action('finish',u,change||'{"credential":{"changed":true}}')->>'status'<>'conflict' then raise exception 'key mismatch'; end if;
  if public.atlas_mexc_history_action('finish',u,change)->>'realized'<>'9.9' then raise exception 'partial PnL missing'; end if;
  if jsonb_array_length(public.atlas_mexc_history_action('list',u,p)->'rows')<>0 then raise exception 'partial position listed as fully closed'; end if;
  update atlas_private.mexc_history_sync set next_allowed_at=clock_timestamp()-interval '1 second' where line_user_id=u;
  if public.atlas_mexc_history_action('claim',u,p)->>'page'<>'2' then raise exception 'cursor did not advance'; end if;
  item:=item||'{"quantity":"2","realized":"19.8","fees":"0.2","partial":false,"closedAt":null,"updatedAt":"2026-10-03T23:00:10Z"}'::jsonb;
  change:=change||jsonb_build_object('rows',jsonb_build_array(item),'deals',jsonb_build_array(d,d||'{"id":"5555555555555555556","at":"2026-10-03T23:00:00Z"}'),'more',false);
  if public.atlas_mexc_history_action('finish',u,change)->>'realized'<>'19.8' then raise exception 'double-counted partial or fees'; end if;
  outj:=public.atlas_mexc_history_action('list',u,p);
  if jsonb_array_length(outj->'rows')<>1 or outj->>'complete'<>'true' or outj->>'latestClosedDay'<>'2026-10-04'
    or outj#>>'{rows,0,id}'<>'901' then raise exception 'invalid closed history'; end if;
  if jsonb_array_length(public.atlas_mexc_history_action('list',u,p||'{"week":"2026-09-28"}')->'rows')<>1
    or jsonb_array_length(public.atlas_mexc_history_action('list',u,p||'{"week":"2026-10-05"}')->'rows')<>0
    then raise exception 'weekly filter should use confirmed close in Taipei'; end if;
  if (select count(*) from atlas_private.mexc_close_deals where line_user_id=u)<>2 then raise exception 'deal dedup failed'; end if;
  if jsonb_array_length(public.atlas_mexc_history_action('list',b,p)->'rows')<>0 then raise exception 'owner isolation failed'; end if;
end;
$$;
rollback;
