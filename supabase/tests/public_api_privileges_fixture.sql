-- Disposable test fixture only. Fake pg_net functions never contact a network.
create function public.atlas_alert_settings_updated_at() returns trigger language plpgsql as $$ begin return new; end $$;
create function public.atlas_watchlist_updated_at() returns trigger language plpgsql as $$ begin return new; end $$;
create function public.set_breakout_alert_updated_at() returns trigger language plpgsql as $$ begin return new; end $$;
grant select on public.index_configs to anon, authenticated;
grant truncate, references, trigger on public.index_configs to public;
alter default privileges grant all on tables to anon;
alter default privileges in schema public grant all on sequences to authenticated;
alter default privileges in schema public grant execute on functions to anon, authenticated;
-- A pre-existing service RPC grant is not affected by tightening new-object defaults.
create function public.test_service_rpc() returns int language sql as $$ select 4 $$;
revoke execute on function public.test_service_rpc() from public, anon, authenticated;
grant execute on function public.test_service_rpc() to service_role;
