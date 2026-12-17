-- Disposable mock states; tested after the existing grants/triggers and the read RPC.
begin;
alter table public.breakout_alert_state add column group_id text, add column ticker text, add column ma_period integer;
-- The enclosing fixture created explicit synthetic cloud grants.
insert into public.breakout_alert_state(line_user_id,group_id,ticker,ma_period)
 values('U'||repeat('1',32),'tw_fixture','2330.TW',20),
       ('U'||repeat('1',32),'tw_other','2330.TW',60),
       ('U'||repeat('2',32),'tw_fixture','2330.TW',50);
set local role service_role;
do $$
declare mine text:='U'||repeat('1',32); other text:='U'||repeat('2',32); result jsonb;
begin
  assert not has_function_privilege('anon','public.atlas_monitor_read_states(text,text,text)','EXECUTE');
  assert not has_function_privilege('authenticated','public.atlas_monitor_read_states(text,text,text)','EXECUTE');
  result:=public.atlas_monitor_read_states(mine,'tw_fixture','2330.TW');
  assert jsonb_array_length(result->'rows')=1;
  assert result->'rows'->0->>'line_user_id'=mine;
  assert result->'rows'->0->>'ma_period'='20';
  assert public.atlas_monitor_read_states(other,'tw_fixture','2330.TW')->'rows'->0->>'ma_period'='50';
  begin
    perform public.atlas_monitor_read_states('U'||repeat('3',32),'tw_fixture','2330.TW');
    raise exception 'unexpected cloud state grant';
  exception when insufficient_privilege then null; end;
end $$;
rollback;
