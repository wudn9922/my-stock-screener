-- Executed only in the disposable test cluster with a fixed Asia/Taipei clock.
begin;
set local role service_role;
select set_config('test.digest_now','2026-12-05T12:05:12Z',true);
do $test$
declare
  a text := 'U'||repeat('1',32); b text := 'U'||repeat('2',32);
  day date := date '2026-12-05'; claimed_id uuid; second_id uuid; outcome text;
  keys text[] := array['US/AAPL/earnings/2026-12-07'];
begin
  insert into atlas_event_digest_preferences(line_user_id,enabled) values (a,true),(b,true);
  assert not has_function_privilege('authenticated','atlas_start_event_digest_scan(text,date)','EXECUTE');
  -- A scan created by the old migration has scan_attempts=0 too. Its outstanding
  -- reservation must not outrank a completely unvisited account after upgrading.
  insert into atlas_event_digest_scans(line_user_id,digest_date) values(a,day);
  claimed_id:=atlas_reserve_event_digest(a,day,'line',keys,'legacy reservation');
  assert claimed_id is not null;
  assert (select line_user_id from atlas_due_event_digests(day,1))=b;
  delete from atlas_event_digest_scans s where s.line_user_id=a and s.digest_date=day;
  delete from atlas_event_digest_deliveries d where d.id=claimed_id;
  assert atlas_start_event_digest_scan(a,day);
  assert not atlas_start_event_digest_scan(a,day), 'overlapping ticks must not start a second scan';
  perform set_config('test.digest_now','2026-12-05T12:06:01Z',true);
  assert (select line_user_id from atlas_due_event_digests(day,1))=b,'unvisited first, before any retry';
  for i in 2..6 loop
    perform set_config('test.digest_now',format('2026-12-05T12:%s:01Z', lpad((i+4)::text,2,'0')),true);
    assert atlas_start_event_digest_scan(a,day),'six owner scans available';
  end loop;
  perform set_config('test.digest_now','2026-12-05T12:11:01Z',true);
  assert not atlas_start_event_digest_scan(a,day),'daily cap';
  assert not exists(select from atlas_due_event_digests(day,40) d where d.line_user_id=a);

  foreach outcome in array array['cancelled','failed','no-target','unknown','accepted','partial'] loop
    claimed_id := atlas_reserve_event_digest(a,day,'web',keys,'test');
    assert claimed_id is not null;
    assert not exists(select from atlas_event_digest_receipts r where r.digest_id=claimed_id),'reservation is not delivery';
    assert atlas_claim_event_digest(claimed_id,b) is null,'account isolation';
    assert (select d.status from atlas_event_digest_deliveries d where d.id=claimed_id)='reserved';
    assert atlas_claim_event_digest(claimed_id,a)=1;
    assert atlas_claim_event_digest(claimed_id,a) is null,'double claim';
    update atlas_event_digest_deliveries d set status='retryable',retry_at=public.digest_test_clock() where d.id=claimed_id;
    assert atlas_claim_event_digest(claimed_id,a)=2,'pre-send web retry may be claimed';
    update atlas_event_digest_deliveries d set status=outcome where d.id=claimed_id;
    assert (exists(select from atlas_event_digest_receipts r where r.digest_id=claimed_id))=(outcome in ('accepted','partial'));
    perform set_config('test.digest_now','2026-12-06T12:05:00Z',true);
    second_id := atlas_reserve_event_digest(a,day+1,'web',keys,'next day');
    assert (second_id is null)=(outcome in ('accepted','partial')),'only delivered events are suppressed on the next day';
    delete from atlas_event_digest_deliveries d where d.line_user_id=a;
    perform set_config('test.digest_now','2026-12-05T12:11:01Z',true);
  end loop;
  -- Crashed web preflight can safely reclaim; after a transport marker another worker may not POST.
  foreach outcome in array array['before-post','after-post'] loop
    claimed_id:=atlas_reserve_event_digest(a,day,'web',keys,'crash');
    assert atlas_claim_event_digest(claimed_id,a)=1;
    update atlas_event_digest_deliveries d set started_at=public.digest_test_clock()-interval '3 minutes',
      transport_started_at=case when outcome='after-post' then public.digest_test_clock() else null end where d.id=claimed_id;
    assert (atlas_claim_event_digest(claimed_id,a) is not null)=(outcome='before-post');
    delete from atlas_event_digest_deliveries d where d.id=claimed_id;
  end loop;
  -- POST timed out: the same LINE retry key may be claimed, but a new UUID cannot carry
  -- those events tomorrow, even if the last attempt failed in preflight.
  claimed_id:=atlas_reserve_event_digest(a,day,'line',keys,'same payload');
  assert atlas_claim_event_digest(claimed_id,a)=1;
  update atlas_event_digest_deliveries d set status='retryable',line_uncertain=true,
    retry_at=public.digest_test_clock() where d.id=claimed_id;
  assert atlas_claim_event_digest(claimed_id,a)=2;
  update atlas_event_digest_deliveries d set status='failed' where d.id=claimed_id;
  assert not exists(select from atlas_event_digest_receipts r where r.digest_id=claimed_id);
  perform set_config('test.digest_now','2026-12-06T12:05:00Z',true);
  assert atlas_reserve_event_digest(a,day+1,'line',keys,'different key') is null;
  delete from atlas_event_digest_deliveries d where d.line_user_id=a;
  perform set_config('test.digest_now','2026-12-05T12:11:01Z',true);
  claimed_id:=atlas_reserve_event_digest(a,day,'line',keys,'revocation');
  update atlas_event_digest_preferences p set enabled=false where p.line_user_id=a;
  assert atlas_claim_event_digest(claimed_id,a) is null;
  assert (select d.status from atlas_event_digest_deliveries d where d.id=claimed_id)='cancelled','rejected reserved claim is terminal';
  assert not exists(select from atlas_event_digest_receipts r where r.digest_id=claimed_id);
  -- The alternate owner is still unvisited. Admissions outside the scheduled window are refused.
  perform set_config('test.digest_now','2026-12-05T13:00:00Z',true);
  assert not atlas_start_event_digest_scan(b,day);
end $test$;
rollback;

-- Prove pagination across scheduler ticks with more than the real batch cap.
-- All 42 accounts are synthetic; the receipt/transport cases above still run.
begin;
insert into atlas_storage_access(line_user_id,storage_mode,updated_by)
  select 'E'||lpad(to_hex(n),32,'0'),'cloud',atlas_storage_owner_id()
  from generate_series(1,42) as n;
set local role service_role;
select set_config('test.digest_now','2026-12-05T12:05:12Z',true);
do $batch$
declare
  day date := date '2026-12-05'; first_batch text[]; next_batch text[]; owner text;
begin
  insert into atlas_event_digest_preferences(line_user_id,enabled)
    select 'E'||lpad(to_hex(n),32,'0'),true from generate_series(1,42) as n;
  select array_agg(q.line_user_id) into first_batch from atlas_due_event_digests(day,40) q;
  assert cardinality(first_batch)=40, 'first tick is capped at forty';
  foreach owner in array first_batch loop
    assert atlas_start_event_digest_scan(owner,day);
    if owner <> first_batch[1] then
      update atlas_event_digest_scans set completed=true where line_user_id=owner and digest_date=day;
    end if;
  end loop;
  assert not atlas_start_event_digest_scan(first_batch[1],day), 'same-tick re-scan refused even for pending owner';
  perform set_config('test.digest_now','2026-12-05T12:15:12Z',true);
  select array_agg(q.line_user_id) into next_batch from atlas_due_event_digests(day,40) q;
  assert cardinality(next_batch) = 3, 'two unvisited accounts plus first pending owner';
  assert not next_batch[1] = any(first_batch) and not next_batch[2] = any(first_batch),
    'pending first-batch owner cannot starve next-batch accounts';
  assert next_batch[3] = first_batch[1], 'only the pending account is retried';
end $batch$;
rollback;
