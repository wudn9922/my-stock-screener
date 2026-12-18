-- SUPERSEDED: do not run this file. It has been replaced by
-- supabase/migrations/20261217112907_inbox_read_claim_retention.sql; apply that
-- migration instead. The function below is kept in sync with the migration only
-- so re-running this file by mistake cannot downgrade the inbox function.
-- Original note: apply after web_push_subscriptions.sql and before user-settings.
begin;
create table if not exists atlas_private.notification_preferences (
  line_user_id text primary key, enabled boolean not null
);
create table if not exists atlas_private.notification_events (
  line_user_id text not null, event_id uuid not null, message jsonb not null,
  created_at timestamptz not null default clock_timestamp(), is_read boolean not null default false,
  primary key (line_user_id,event_id)
);
create index if not exists notification_unread on atlas_private.notification_events(line_user_id,created_at) where not is_read;
create table if not exists atlas_private.notification_displays (
  line_user_id text not null, event_id uuid not null, device text not null, ticket uuid not null,
  sending_until timestamptz, shown boolean not null default false, primary key (line_user_id,event_id,device),
  foreign key (line_user_id,event_id) references atlas_private.notification_events on delete cascade
);
do $$
declare t text;
begin
  foreach t in array array['notification_preferences','notification_events','notification_displays'] loop
    execute format('alter table atlas_private.%I enable row level security',t);
    execute format('revoke all on atlas_private.%I from public, anon, authenticated',t);
    execute format('grant select,insert,update on atlas_private.%I to service_role',t);
    execute format('drop trigger if exists atlas_require_cloud_storage on atlas_private.%I',t);
    execute format('create trigger atlas_require_cloud_storage before insert or update on atlas_private.%I for each row execute function public.atlas_require_cloud_storage()',t);
  end loop;
end $$;

alter table atlas_private.notification_events add column if not exists read_at timestamptz;
-- Existing read rows have no read timestamp. Start their retention at migration
-- time rather than guessing they were just read or automatically deleting them.
update atlas_private.notification_events set read_at=statement_timestamp() where is_read and read_at is null;
grant delete on atlas_private.notification_events to service_role;
create index if not exists notification_read_retention
  on atlas_private.notification_events(line_user_id,read_at,event_id) where is_read;
-- The existing notification_unread index supports backward time ordering; keep it
-- to avoid a redundant index build. event_id breaks ties deterministically.

create or replace function public.atlas_notification_inbox(operation text, account text, payload jsonb)
returns jsonb language plpgsql security invoker set search_path = atlas_private, pg_catalog as $$
declare
  active boolean;
  eid uuid := (payload->>'eventId')::uuid;
  subscriber uuid;
  device_key text;
  receipt uuid;
begin
  if operation = 'save' then
    insert into notification_preferences values(account,(payload->>'enabled')::boolean)
      on conflict(line_user_id) do update set enabled=excluded.enabled;
  end if;
  select enabled into active from notification_preferences where line_user_id=account;
  if operation in ('status','save') then return jsonb_build_object('enabled',coalesce(active,false)); end if;
  if operation = 'unread' then
    return coalesce((select jsonb_agg(message || jsonb_build_object('eventId',event_id) order by created_at desc,event_id desc)
      from (select * from notification_events where line_user_id=account and not is_read order by created_at desc,event_id desc limit 50) n),'[]');
  end if;
  if operation in ('read','readAll') then
    update notification_events set is_read=true,read_at=statement_timestamp()
      where line_user_id=account and not is_read and (operation='readAll' or event_id=eid);
    return 'true';
  end if;
  if active is not true then return null; end if;
  if operation = 'offer' then
    -- Opportunistic, bounded maintenance for this owner only. Never evict unread rows.
    -- Skip the offered ID so a provider retry cannot reset its state during cleanup.
    delete from notification_events as n using (
      select event_id from notification_events
      where line_user_id=account and is_read and read_at < statement_timestamp()-interval '30 days'
        and event_id<>eid
      order by read_at,event_id limit 100
    ) expired
    where n.line_user_id=account and n.event_id=expired.event_id and n.is_read;
    insert into notification_events(line_user_id,event_id,message) values(account,eid,payload->'message')
      on conflict do nothing;
    return 'true';
  end if;
  if operation = 'reservePush' then
    -- Competing dispatchers must observe the first dispatcher's receipt or retryable lease.
    perform pg_advisory_xact_lock(hashtextextended(account || eid::text,0));
    insert into notification_displays(line_user_id,event_id,device,ticket,sending_until)
      select account,eid,value,(payload->>'attempt')::uuid,clock_timestamp()+interval '15 seconds'
      from jsonb_array_elements_text(payload->'ids')
      on conflict(line_user_id,event_id,device) do update set
        ticket=excluded.ticket,sending_until=excluded.sending_until
        where not notification_displays.shown and
          (notification_displays.sending_until is null or notification_displays.sending_until < clock_timestamp());
    return (select jsonb_build_object(
      'handled',coalesce(jsonb_agg(device) filter(where shown),'[]'),
      'busy',coalesce(jsonb_agg(device) filter(where not shown and ticket<>(payload->>'attempt')::uuid),'[]'))
      from notification_displays where line_user_id=account and event_id=eid and payload->'ids' ? device);
  end if;
  if operation = 'release' then
    update notification_displays set sending_until=null where line_user_id=account and event_id=eid
      and ticket=(payload->>'attempt')::uuid;
    return 'true';
  end if;
  if operation = 'pushed' then
    insert into notification_displays(line_user_id,event_id,device,ticket,shown)
      select account,eid,value,gen_random_uuid(),true from jsonb_array_elements_text(payload->'ids')
      on conflict(line_user_id,event_id,device) do update set shown=true;
    return 'true';
  end if;
  if operation = 'confirmed' then
    return coalesce((select jsonb_agg(device) from notification_displays where line_user_id=account and event_id=eid and shown),'[]');
  end if;
  select id into subscriber from web_push_subscriptions where line_user_id=account and endpoint=payload->>'endpoint';
  device_key := coalesce(subscriber::text,'browser:' || coalesce(payload->>'browserId','shared'));
  if operation = 'claim' then
    select n.event_id into eid from notification_events n where n.line_user_id=account and not n.is_read
      and n.created_at > statement_timestamp()-interval '30 seconds'
      and not exists (select from notification_displays d where d.line_user_id=account and d.event_id=n.event_id and d.device=device_key)
      order by n.created_at desc,n.event_id desc limit 1;
    if eid is null then return null; end if;
    insert into notification_displays(line_user_id,event_id,device,ticket) values(account,eid,device_key,gen_random_uuid())
      on conflict do nothing returning ticket into receipt;
    if receipt is null then return null; end if;
    return (select message from notification_events where line_user_id=account and event_id=eid)
      || jsonb_build_object('eventId',eid,'ticket',receipt);
  end if;
  if operation='shown' then
    update notification_displays set shown=true where line_user_id=account and event_id=eid
      and device=device_key and ticket=(payload->>'ticket')::uuid;
    return to_jsonb(found);
  end if;
  raise exception 'Unknown notification operation';
end $$;
revoke all on function public.atlas_notification_inbox(text,text,jsonb) from public,anon,authenticated;
grant execute on function public.atlas_notification_inbox(text,text,jsonb) to service_role;
commit;
