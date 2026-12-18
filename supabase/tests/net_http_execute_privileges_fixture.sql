-- Disposable managed-like fixture: setup and migration roles differ.
-- These fake SQL functions never perform networking.
create role atlas_public_migration_fixture;
create role pgnet_extension_owner_fixture;
grant usage, create on schema public to atlas_public_migration_fixture;
create schema net authorization pgnet_extension_owner_fixture;
set role pgnet_extension_owner_fixture;
grant usage on schema net to anon, authenticated, service_role, atlas_public_migration_fixture;
create function net.http_post(url text) returns int language sql as $$ select 1 $$;
create function net.http_get(url text) returns int language sql as $$ select 2 $$;
create function net.http_delete(url text) returns int language sql as $$ select 3 $$;
grant execute on all functions in schema net to anon, authenticated, service_role;
reset role;
-- Some disposable clusters run with postgres and some with the OS account.
-- When postgres exists, simulate its preauthorized cron access explicitly.
set role pgnet_extension_owner_fixture;
do $$ begin
  if exists (select from pg_roles where rolname='postgres') then
    execute 'grant usage on schema net to postgres';
    execute 'grant execute on all functions in schema net to postgres';
  end if;
end $$;
reset role;
