-- Optional, separate from project migrations. Do not run through an
-- ordinary migration role that cannot modify managed pg_net functions.
-- Verify all authorized net callers have their own existing EXECUTE grant
-- before applying, including any custom scheduled job roles.
-- https://supabase.com/kb/troubleshooting/revoking-access-to-pg_net-objects-has-no-effect-0bbc16
begin;
set local search_path = pg_catalog;
do $$
declare target regprocedure; existing_callers name[]; caller name;
begin
  for target in select p.oid::regprocedure from pg_proc p
    join pg_namespace n on n.oid=p.pronamespace
    where n.nspname='net' and p.prokind='f'
      and p.proname in ('http_post','http_get','http_delete')
  loop
    -- No new grants. Preserve existing Atlas service/cron callers; if they
    -- depend solely on PUBLIC, roll this optional transaction back instead.
    select array_agg(rolname) into existing_callers from pg_roles
      where rolname in ('postgres','service_role')
      and has_function_privilege(rolname,target,'EXECUTE');
    execute format('revoke execute on function %s from public, anon, authenticated',target);
    if has_function_privilege('anon',target,'EXECUTE')
      or has_function_privilege('authenticated',target,'EXECUTE') then
      raise exception 'Browser roles retain EXECUTE on %; review the extension owner or inherited grants',target;
    end if;
    foreach caller in array coalesce(existing_callers,array[]::name[]) loop
      if not has_function_privilege(caller,target,'EXECUTE') then
        raise exception 'Optional pg_net restriction would remove existing EXECUTE for trusted role % on %; keep its authorized grant first',caller,target;
      end if;
    end loop;
  end loop;
end $$;
commit;
