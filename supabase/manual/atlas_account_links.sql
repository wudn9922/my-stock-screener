-- Apply before deploying the account-aware Edge Functions. Safe to run again.
-- Existing personal rows keep their original owner keys. Optional features whose
-- tables/RPCs are absent can be installed later using their updated manual SQL.
-- Roll back by redeploying the previous application while retaining this schema
-- and the links. Keep the links and broadened checks once anyone has used email:
-- restoring U-only checks would reject E-owned data or require deleting it.
-- Before first use only, the new RPC and empty link table can be dropped.

begin;

create table if not exists public.atlas_account_links (
  auth_user_id uuid primary key references auth.users(id) on delete cascade,
  account_key text unique not null check (account_key ~ '^[UE][0-9a-f]{32}$'),
  line_user_id text unique check (line_user_id ~ '^U[0-9a-f]{32}$'),
  created_at timestamptz not null default clock_timestamp(),
  updated_at timestamptz not null default clock_timestamp(),
  constraint atlas_account_links_identity_check check (
    (left(account_key, 1) = 'U' and line_user_id is not null and account_key = line_user_id)
    or account_key = 'E' || replace(auth_user_id::text, '-', '')
  )
);
alter table public.atlas_account_links enable row level security;
revoke all on public.atlas_account_links from public, anon, authenticated;
grant select, insert, update, delete on public.atlas_account_links to service_role;

-- Serialize changes for the same email account, including its initial choice.
-- Unique constraints arbitrate conflicting LINE proofs from different accounts.
create or replace function public.atlas_update_account_link(operation text, auth_id uuid, line_id text default null)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  link public.atlas_account_links%rowtype;
begin
  if auth_id is null or operation is null or operation not in ('account.linkLine', 'account.createEmailAccount', 'account.unlinkLine')
    or (operation in ('account.linkLine', 'account.unlinkLine') and (line_id is null or line_id !~ '^U[0-9a-f]{32}$')) then
    raise exception 'Invalid account link operation' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-account-link:' || auth_id::text, 0));
  select a.* into link from public.atlas_account_links a where a.auth_user_id = auth_id;
  if operation = 'account.unlinkLine' then
    -- Compare the destination confirmed by the Edge Function before making a change.
    if link.line_user_id = line_id then
      if left(link.account_key, 1) = 'U' then
        -- U ownership and delivery continue through LINE. Remove only the email association.
        delete from public.atlas_account_links where auth_user_id = auth_id;
        return jsonb_build_object('needsLink', true);
      end if;
      update public.atlas_account_links set line_user_id = null, updated_at = clock_timestamp()
      where auth_user_id = auth_id returning * into link;
    end if;
  elsif link.account_key is null then
    insert into public.atlas_account_links(auth_user_id, account_key, line_user_id)
    values (auth_id, coalesce(line_id, 'E' || replace(auth_id::text, '-', '')), line_id)
    returning * into link;
  elsif operation = 'account.linkLine' and link.line_user_id is distinct from line_id then
    if link.line_user_id is not null then
      raise exception 'LINE already linked' using errcode = '23505';
    end if;
    update public.atlas_account_links set line_user_id = line_id, updated_at = clock_timestamp()
    where auth_user_id = auth_id returning * into link;
  end if;
  if link.account_key is null then return jsonb_build_object('needsLink', true); end if;
  return jsonb_build_object('accountKey', link.account_key, 'lineUserId', link.line_user_id);
end;
$$;
revoke all on function public.atlas_update_account_link(text, uuid, text) from public, anon, authenticated;
grant execute on function public.atlas_update_account_link(text, uuid, text) to service_role;

-- Broaden only account-key checks and account RPC guards. Preserve any other
-- predicates, deployed function logic, privileges and the configured owner ID.
do $$
declare
  old_pattern constant text := '^U[0-9a-f]{32}$';
  new_pattern constant text := '^[UE][0-9a-f]{32}$';
  item record;
  signature text;
  function_id regprocedure;
  definition text;
begin
  for item in
    select c.conrelid::regclass as relation, c.conname, pg_get_constraintdef(c.oid) as definition
    from pg_constraint c
    join pg_class r on r.oid = c.conrelid
    join pg_namespace n on n.oid = r.relnamespace
    where c.contype = 'c' and (
      (n.nspname = 'public' and r.relname in (
        'atlas_storage_access', 'atlas_watchlists', 'atlas_holding_accounts', 'atlas_holdings',
        'atlas_sinopac_sync', 'atlas_alert_settings', 'atlas_statement_messages', 'atlas_statement_trades',
        'atlas_statement_snapshots', 'atlas_statement_links', 'atlas_statement_layouts',
        'groups', 'stocks', 'chart_drawings', 'breakout_alert_state'
      )) or (n.nspname = 'atlas_private' and r.relname in (
        'device_sessions', 'web_push_subscriptions', 'atlas_market_chart_usage', 'atlas_mexc_connections',
        'atlas_mexc_rate_limits', 'atlas_mexc_futures_limits'
      ))
    )
    and position(old_pattern in pg_get_constraintdef(c.oid)) > 0
  loop
    execute format('alter table %s drop constraint %I, add constraint %I %s',
      item.relation, item.conname, item.conname, replace(item.definition, old_pattern, new_pattern));
  end loop;

  foreach signature in array array[
    'public.atlas_require_cloud_storage()',
    'public.atlas_device_session(text,text,text,text)',
    'public.atlas_web_push(text,text,jsonb)',
    'public.atlas_market_chart_quota(text,integer,integer,integer,boolean)',
    'public.atlas_statement_apply(text,text,text)',
    'public.atlas_holdings_action(text,text,jsonb,bigint)',
    'public.atlas_mexc_action(text,text,jsonb)',
    'public.atlas_mexc_futures_read(text,text,jsonb)'
  ] loop
    function_id := to_regprocedure(signature);
    if function_id is null then continue; end if;
    definition := pg_get_functiondef(function_id);
    if position(old_pattern in definition) > 0 then
      execute replace(definition, old_pattern, new_pattern);
    end if;
  end loop;
end;
$$;

notify pgrst, 'reload schema';
commit;
