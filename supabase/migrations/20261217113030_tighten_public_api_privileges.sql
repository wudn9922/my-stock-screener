-- Legacy public Data API grants. This does not grant browser access anywhere.
-- Run as the project's SQL Editor migration owner (normally postgres).
begin;
set local search_path = pg_catalog, public;

-- Default ACLs belong to the creating role, not the schema owner. Postgres
-- is the repository's migration creator. Extensions own separate schemas
-- and are not swept. Current deployment role is also included if different.
do $$
declare maker name; kind text;
begin
  for maker in select rolname from pg_roles
    where rolname=current_user or (rolname='postgres' and pg_has_role(current_user,oid,'MEMBER'))
  loop
    foreach kind in array array['TABLES','SEQUENCES','FUNCTIONS'] loop
      execute format('alter default privileges for role %I in schema public revoke all on %s from public, anon, authenticated',maker,kind);
      -- A schema ACL can add to, not subtract from, a global default ACL.
      -- In particular PostgreSQL grants EXECUTE on new functions to PUBLIC
      -- globally. Revoke from these same grantees at the creator level too.
      execute format('alter default privileges for role %I revoke all on %s from public, anon, authenticated',maker,kind);
    end loop;
  end loop;
end $$;

-- Existing intentionally readable index configurations keep SELECT. App writes
-- still use the administrative Edge/RPC path, including its storage checks.
revoke truncate, references, trigger on table public.index_configs from public, anon, authenticated;

do $$
declare target regprocedure;
begin
  -- Enumerate signatures from the local catalog: pg_net defaults/overloads
  -- vary by extension version. Do not touch queues/schemas or grant new access.
  for target in select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid=p.pronamespace
    where (n.nspname='public' and p.prorettype='pg_catalog.trigger'::regtype and p.pronargs=0
      and p.proname in ('atlas_alert_settings_updated_at','atlas_watchlist_updated_at','set_breakout_alert_updated_at'))
      or (n.nspname='net' and p.prokind='f' and p.proname in ('http_post','http_get','http_delete'))
  loop
    execute format('revoke execute on function %s from public, anon, authenticated',target);
    -- A managed extension may not be owned by this migration role. REVOKE
    -- can warn rather than fail when the role has no grant option; never
    -- report a successful lockdown if inherited EXECUTE is still effective.
    if has_function_privilege('anon',target,'EXECUTE')
      or has_function_privilege('authenticated',target,'EXECUTE') then
      raise exception 'Browser roles retain EXECUTE on %; review function owner or inherited grants before applying',target;
    end if;
  end loop;
  if has_table_privilege('anon','public.index_configs','TRUNCATE,REFERENCES,TRIGGER')
    or has_table_privilege('authenticated','public.index_configs','TRUNCATE,REFERENCES,TRIGGER') then
    raise exception 'Browser roles retain legacy index_configs privileges; review inherited grants';
  end if;
end $$;
commit;
