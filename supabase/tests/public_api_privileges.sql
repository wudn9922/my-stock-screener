create table public.test_new_table(id bigint);
create sequence public.test_new_seq;
create function public.test_new_rpc() returns int language sql as $$ select 5 $$;
do $$
declare r text; f text;
begin
  foreach r in array array['anon','authenticated'] loop
    assert has_table_privilege(r,'public.index_configs','SELECT'), 'legacy public read still available';
    assert not has_table_privilege(r,'public.index_configs','TRUNCATE, REFERENCES, TRIGGER');
    assert not has_table_privilege(r,'public.test_new_table','SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER');
    assert not has_sequence_privilege(r,'public.test_new_seq','USAGE, SELECT, UPDATE');
    assert not has_function_privilege(r,'public.test_new_rpc()','EXECUTE'), 'PUBLIC default must not leak execute';
    foreach f in array array['public.atlas_alert_settings_updated_at()','public.atlas_watchlist_updated_at()',
      'public.set_breakout_alert_updated_at()','net.http_post(text)','net.http_get(text)','net.http_delete(text)'] loop
      assert not has_function_privilege(r,f,'EXECUTE');
    end loop;
  end loop;
  assert has_table_privilege('service_role','public.index_configs','UPDATE');
  assert has_function_privilege('service_role','public.test_service_rpc()','EXECUTE');
  assert has_function_privilege('service_role','net.http_post(text)','EXECUTE');
end $$;
