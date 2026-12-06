begin;

create table if not exists public.atlas_event_digest_preferences (
  line_user_id text primary key check (line_user_id ~ '^[UE][0-9a-f]{32}$'),
  enabled boolean not null default false,
  updated_at timestamptz not null default clock_timestamp()
);

create table if not exists public.atlas_event_digest_deliveries (
  id uuid primary key default gen_random_uuid(),
  line_user_id text not null references public.atlas_event_digest_preferences(line_user_id),
  digest_date date not null,
  channel text not null check (channel in ('web','line')),
  body text not null check (char_length(body) between 1 and 400),
  status text not null default 'reserved'
    check (status in ('reserved','sending','accepted','partial','unknown','failed','no-target','cancelled','retryable')),
  attempts smallint not null default 0 check (attempts between 0 and 2),
  started_at timestamptz,
  finished_at timestamptz,
  retry_at timestamptz,
  unique (line_user_id, digest_date, channel),
  unique (id, line_user_id, channel)
);

create table if not exists public.atlas_event_digest_receipts (
  digest_id uuid not null,
  line_user_id text not null,
  channel text not null,
  event_key text not null check (length(event_key) between 1 and 96),
  primary key (line_user_id, channel, event_key),
  foreign key (digest_id, line_user_id, channel)
    references public.atlas_event_digest_deliveries(id, line_user_id, channel) on delete cascade
);
create index if not exists atlas_event_digest_receipts_digest_idx on public.atlas_event_digest_receipts (digest_id);
create index if not exists atlas_event_digest_deliveries_date_idx on public.atlas_event_digest_deliveries (digest_date);

alter table public.atlas_event_digest_preferences enable row level security;
alter table public.atlas_event_digest_deliveries enable row level security;
alter table public.atlas_event_digest_receipts enable row level security;
revoke all on public.atlas_event_digest_preferences, public.atlas_event_digest_deliveries,
  public.atlas_event_digest_receipts from public, anon, authenticated, service_role;
grant select, insert, update on public.atlas_event_digest_preferences to service_role;
grant select, insert, update, delete on public.atlas_event_digest_deliveries to service_role;
grant select, insert on public.atlas_event_digest_receipts to service_role;

-- Pending event keys are not receipts. Keep reservations unique per owner/channel/day,
-- and acknowledge them atomically with the successful finish. Also upgrade old reservations.
alter table public.atlas_event_digest_deliveries
  add column if not exists event_keys text[] not null default '{}',
  add column if not exists line_uncertain boolean not null default false,
  add column if not exists transport_started_at timestamptz;
update public.atlas_event_digest_deliveries d set event_keys = r.keys,
  line_uncertain=(d.channel='line' and d.status in ('sending','unknown','retryable'))
  from (select digest_id, array_agg(event_key order by event_key) as keys
    from public.atlas_event_digest_receipts group by digest_id) r
  where r.digest_id = d.id and cardinality(d.event_keys) = 0;
delete from public.atlas_event_digest_receipts r using public.atlas_event_digest_deliveries d
  where d.id = r.digest_id and d.status not in ('accepted','partial');

-- A LINE 5xx/timeout may already be accepted. Only retry its existing delivery UUID,
-- never combine those keys in a new next-day digest. This hold is not a success receipt.
-- A worker crash while sending has the same ambiguity; reclaim LINE only with its existing UUID.
create or replace view public.atlas_event_digest_seen with (security_invoker=true) as
  select r.line_user_id,r.channel,r.event_key from public.atlas_event_digest_receipts r
  union all
  select d.line_user_id,d.channel,k.event_key from public.atlas_event_digest_deliveries d
    cross join lateral pg_catalog.unnest(d.event_keys) k(event_key)
    where d.channel='line' and d.status not in ('partial','accepted') and (d.line_uncertain or (d.status='sending' and d.transport_started_at is not null));
revoke all on public.atlas_event_digest_seen from public, anon, authenticated;
grant select on public.atlas_event_digest_seen to service_role;

create or replace function public.atlas_ack_event_digest()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  if new.status in ('accepted','partial') and old.status is distinct from new.status then
    insert into public.atlas_event_digest_receipts (digest_id, line_user_id, channel, event_key)
      select new.id, new.line_user_id, new.channel, key from pg_catalog.unnest(new.event_keys) as e(key)
      on conflict (line_user_id, channel, event_key) do nothing;
  end if;
  return new;
end $$;
revoke all on function public.atlas_ack_event_digest() from public, anon, authenticated;
drop trigger if exists atlas_ack_event_digest on public.atlas_event_digest_deliveries;
create trigger atlas_ack_event_digest after update of status on public.atlas_event_digest_deliveries
  for each row execute function public.atlas_ack_event_digest();

-- Reuse the storage policy lock so opting in cannot win a concurrent revocation.
drop trigger if exists atlas_require_cloud_storage on public.atlas_event_digest_preferences;
create trigger atlas_require_cloud_storage before insert or update on public.atlas_event_digest_preferences
for each row execute function public.atlas_require_cloud_storage();

create or replace function public.atlas_reserve_event_digest(
  owner_id text, local_day date, delivery_channel text, event_keys text[], message_body text
) returns uuid
language plpgsql security invoker set search_path = '' as $$
declare delivery_id uuid;
begin
  if owner_id is null or owner_id !~ '^[UE][0-9a-f]{32}$'
     or local_day is distinct from (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date
     or delivery_channel is null or delivery_channel not in ('web','line')
     or coalesce(pg_catalog.cardinality(event_keys),0) not between 1 and 6000
     or message_body is null or pg_catalog.char_length(message_body) not between 1 and 400
     or exists (
       select from pg_catalog.unnest(event_keys) as e(key)
       where key is null or key !~ '^(TW|US)/[A-Z0-9][A-Z0-9.^=-]{0,31}/(earnings|stock-dividend|cash-dividend|notice|disposal-start)/[0-9]{4}-[0-9]{2}-[0-9]{2}$'
     )
     or (select count(distinct key) from pg_catalog.unnest(event_keys) as e(key))
       <> pg_catalog.cardinality(event_keys) then
    return null;
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-storage-user:' || owner_id, 0));
  if coalesce(
       (select a.storage_mode from public.atlas_storage_access a where a.line_user_id = owner_id),
       case when owner_id = public.atlas_storage_owner_id() then 'cloud' else 'none' end
     ) <> 'cloud' then return null; end if;
  perform 1 from public.atlas_event_digest_preferences p where p.line_user_id = owner_id and p.enabled for update;
  if not found then return null; end if;
  if exists (
    select from public.atlas_event_digest_seen r
    where r.line_user_id = owner_id and r.channel = delivery_channel and r.event_key = any(event_keys)
  ) then return null; end if;

  insert into public.atlas_event_digest_deliveries (line_user_id, digest_date, channel, body, event_keys)
    values (owner_id, local_day, delivery_channel, message_body, event_keys)
    on conflict (line_user_id, digest_date, channel) do nothing returning id into delivery_id;
  return delivery_id;
end $$;

revoke all on function public.atlas_reserve_event_digest(text,date,text,text[],text)
  from public, anon, authenticated, service_role;
grant execute on function public.atlas_reserve_event_digest(text,date,text,text[],text) to service_role;

-- One scan receipt per opted-in account/day. No event or destination details are logged.
create table if not exists public.atlas_event_digest_scans (
  line_user_id text not null references public.atlas_event_digest_preferences(line_user_id),
  digest_date date not null,
  primary key (digest_date, line_user_id)
);
alter table public.atlas_event_digest_scans enable row level security;
revoke all on public.atlas_event_digest_scans from public, anon, authenticated, service_role;
grant select, insert, update, delete on public.atlas_event_digest_scans to service_role;

-- Old scan rows meant completed. Insert new first-attempt rows explicitly incomplete.
alter table public.atlas_event_digest_scans
  add column if not exists completed boolean not null default true,
  add column if not exists scan_attempts smallint not null default 0,
  add column if not exists last_attempt_at timestamptz;

-- Atomic admission (even when ticks overlap); at most six scan attempts/account/day,
-- at most two transport claims/channel/day. Give unvisited accounts first choice.
create or replace function public.atlas_start_event_digest_scan(owner_id text, local_day date)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare stamp timestamptz := pg_catalog.clock_timestamp(); admitted boolean;
begin
  if local_day is distinct from (stamp at time zone 'Asia/Taipei')::date
    or (stamp at time zone 'Asia/Taipei')::time not between time '20:05' and time '20:59:59.999999'
    or not exists (select from public.atlas_event_digest_preferences p where p.line_user_id=owner_id and p.enabled)
    then return false; end if;
  insert into public.atlas_event_digest_scans as s(line_user_id,digest_date,completed,scan_attempts,last_attempt_at)
    values (owner_id,local_day,false,1,stamp)
    on conflict (digest_date,line_user_id) do update set
      scan_attempts=s.scan_attempts+1, last_attempt_at=excluded.last_attempt_at,
      completed=false
    where s.scan_attempts < 6 and (s.last_attempt_at is null or s.last_attempt_at < date_trunc('minute',stamp))
    returning true into admitted;
  return coalesce(admitted,false);
end $$;
revoke all on function public.atlas_start_event_digest_scan(text,date) from public, anon, authenticated;
grant execute on function public.atlas_start_event_digest_scan(text,date) to service_role;

create or replace function public.atlas_due_event_digests(local_day date, batch_limit integer)
returns table (line_user_id text)
language sql security invoker set search_path = '' as $$
  select p.line_user_id from public.atlas_event_digest_preferences p
  left join public.atlas_event_digest_scans s on s.digest_date=local_day and s.line_user_id=p.line_user_id
  where local_day = (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date and p.enabled
    and coalesce(s.scan_attempts,0) < 6
    and (s.last_attempt_at is null or s.last_attempt_at < date_trunc('minute',pg_catalog.clock_timestamp()))
    and (not coalesce(s.completed,false) or exists (select from public.atlas_event_digest_deliveries d
      where d.digest_date=local_day and d.line_user_id=p.line_user_id and (d.status='reserved' or
        (d.attempts < 2 and ((d.status='retryable' and d.retry_at <= pg_catalog.clock_timestamp()) or
          ((d.channel='line' or d.transport_started_at is null) and d.status='sending' and d.started_at <= pg_catalog.clock_timestamp()-interval '2 minutes'))))))
  order by (s.line_user_id is not null), coalesce(s.scan_attempts,0), s.last_attempt_at nulls first, p.line_user_id
  limit least(greatest(coalesce(batch_limit, 0), 0), 40);
$$;
revoke all on function public.atlas_due_event_digests(date,integer) from public, anon, authenticated, service_role;
grant execute on function public.atlas_due_event_digests(date,integer) to service_role;

-- Claims a retry or first delivery under the same lock as storage downgrades.
-- The request must still confirm its account is enabled just before transport.
create or replace function public.atlas_claim_event_digest(delivery_id uuid, owner_id text)
returns smallint
language plpgsql security invoker set search_path = '' as $$
declare attempt smallint;
begin
  if owner_id is null or owner_id !~ '^[UE][0-9a-f]{32}$' then return null; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('atlas-storage-user:' || owner_id, 0));
  if coalesce(
       (select a.storage_mode from public.atlas_storage_access a where a.line_user_id = owner_id),
       case when owner_id = public.atlas_storage_owner_id() then 'cloud' else 'none' end
     ) <> 'cloud' or not exists (select from public.atlas_event_digest_preferences p
       where p.line_user_id=owner_id and p.enabled for update) then
    update public.atlas_event_digest_deliveries d set status='cancelled', retry_at=null, finished_at=pg_catalog.clock_timestamp()
      where d.line_user_id=owner_id and d.id=delivery_id and d.status in ('reserved','retryable');
    return null;
  end if;
  update public.atlas_event_digest_deliveries d set status = 'sending', attempts = d.attempts + 1,
    started_at = pg_catalog.clock_timestamp(), retry_at = null
  where d.id = delivery_id and d.line_user_id = owner_id
    and d.digest_date = (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date
    and (d.status = 'reserved' and d.attempts = 0 or
         d.attempts = 1 and
           ((d.status = 'retryable' and d.retry_at <= pg_catalog.clock_timestamp()) or
            ((d.channel = 'line' or d.transport_started_at is null) and d.status = 'sending' and d.started_at <= pg_catalog.clock_timestamp() - interval '2 minutes')))
  returning d.attempts into attempt;
  return attempt;
end $$;
revoke all on function public.atlas_claim_event_digest(uuid,text) from public, anon, authenticated, service_role;
grant execute on function public.atlas_claim_event_digest(uuid,text) to service_role;

create or replace function public.atlas_expire_event_digests()
returns void
language sql security invoker set search_path = '' as $$
  -- Close abandoned reservations on the next daily cleanup without issuing a receipt.
  update public.atlas_event_digest_deliveries set status=case when (status='sending' and transport_started_at is not null) or line_uncertain then 'unknown' else 'failed' end,
    line_uncertain=line_uncertain or (status='sending' and channel='line' and transport_started_at is not null),
    retry_at=null, finished_at=pg_catalog.clock_timestamp()
    where digest_date < (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date and status in ('retryable','reserved','sending');
  delete from public.atlas_event_digest_scans
    where digest_date < (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date - 29;
  delete from public.atlas_event_digest_deliveries
    where digest_date < (pg_catalog.clock_timestamp() at time zone 'Asia/Taipei')::date - 29;
$$;
revoke all on function public.atlas_expire_event_digests() from public, anon, authenticated, service_role;
grant execute on function public.atlas_expire_event_digests() to service_role;

commit;
