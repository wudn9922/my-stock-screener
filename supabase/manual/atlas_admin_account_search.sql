-- Run after atlas_account_links.sql and account_storage_permissions.sql.
-- Roll back by dropping public.atlas_admin_find_accounts(text, text), then
-- atlas_private.find_atlas_accounts(text, text). No account data is modified.
begin;

create schema if not exists atlas_private;
revoke all on schema atlas_private from public, anon, authenticated;
grant usage on schema atlas_private to service_role;

-- The private definer exposes only a bounded projection of a matching linked
-- user. This keeps auth.users out of the Data API and requires no broad
-- SELECT grant on auth.users for PostgREST.
create or replace function atlas_private.find_atlas_accounts(actor_key text, search_text text)
returns table(account_key text, email text)
language plpgsql stable security definer set search_path = '' as $$
declare
  term text := btrim(search_text);
begin
  if actor_key is null or actor_key is distinct from public.atlas_storage_owner_id() then
    raise exception 'Admin account required' using errcode = '42501';
  end if;

  if term ~ '^[UE][0-9a-f]{32}$' then
    return query
      select l.account_key, u.email::text
      from public.atlas_account_links l
      join auth.users u on u.id = l.auth_user_id
      where l.account_key = term;
    if not found then
      -- The original admin and previously granted LINE accounts can also
      -- be selected by their existing key before they link an email.
      return query select term, null::text where left(term, 1) = 'U' and (
        term = actor_key or exists (select from public.atlas_storage_access g where g.line_user_id = term)
      );
    end if;
  elsif char_length(term) <= 254 and term ~ '^[^@[:space:]]+@[^@[:space:]]+$' then
    return query
      select l.account_key, u.email::text
      from public.atlas_account_links l
      join auth.users u on u.id = l.auth_user_id
      where lower(u.email) = lower(term)
      order by l.account_key
      limit 25;
  else
    raise exception 'Invalid account query' using errcode = '22023';
  end if;
end;
$$;
revoke all on function atlas_private.find_atlas_accounts(text, text) from public, anon, authenticated;
grant execute on function atlas_private.find_atlas_accounts(text, text) to service_role;

create or replace function public.atlas_admin_find_accounts(actor_key text, search_text text)
returns table(account_key text, email text)
language sql stable security invoker set search_path = '' as $$
  select result.account_key, result.email
  from atlas_private.find_atlas_accounts(actor_key, search_text) as result;
$$;
revoke all on function public.atlas_admin_find_accounts(text, text) from public, anon, authenticated;
grant execute on function public.atlas_admin_find_accounts(text, text) to service_role;

notify pgrst, 'reload schema';
commit;
