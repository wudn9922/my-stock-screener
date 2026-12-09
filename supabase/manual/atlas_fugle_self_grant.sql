-- Optional second Atlas identity for the same holder of one Fugle account.
-- Applying this migration alone grants nobody access. FUGLE_SELF_ACCOUNT_GRANTS=true
-- must be enabled separately after review; do not set or rotate any Fugle key here.
begin;
create table if not exists public.atlas_fugle_self_grant (
  owner_key text primary key check (owner_key ~ '^U[0-9a-f]{32}$'),
  secondary_key text not null unique check (secondary_key ~ '^[UE][0-9a-f]{32}$'),
  granted_at timestamptz not null default clock_timestamp(),
  constraint atlas_fugle_self_grant_distinct_accounts check (owner_key <> secondary_key)
);
alter table public.atlas_fugle_self_grant enable row level security;
revoke all on public.atlas_fugle_self_grant from public, anon, authenticated;
grant select, insert, update, delete on public.atlas_fugle_self_grant to service_role;
commit;
