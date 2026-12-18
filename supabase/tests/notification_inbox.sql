begin;
set local role service_role;
do $$
declare
  a text := 'U'||repeat('1',32); b text := 'U'||repeat('2',32);
  event jsonb := jsonb_build_object('eventId',gen_random_uuid(),'message',jsonb_build_object('title','mock'));
  phone jsonb := '{"endpoint":"https://web.push.apple.com/test"}';
  claim jsonb;
  dispatch jsonb;
  reserved jsonb;
begin
  assert not has_function_privilege('authenticated','public.atlas_notification_inbox(text,text,jsonb)','EXECUTE');
  assert atlas_notification_inbox('offer',a,event) is null;
  perform atlas_notification_inbox('save',a,'{"enabled":true}');
  perform atlas_notification_inbox('offer',a,event);
  claim := atlas_notification_inbox('claim',a,phone);
  assert claim->>'ticket' is not null;
  assert atlas_notification_inbox('claim',a,phone) is null, 'second tab cannot take the same offer';
  assert atlas_notification_inbox('confirmed',a,event)='[]', 'claim is not display';
  assert atlas_notification_inbox('unread',b,'{}')='[]', 'switching accounts hides the first inbox';
  assert atlas_notification_inbox('shown',a,claim)='false', 'other device cannot confirm phone';
  assert atlas_notification_inbox('shown',a,claim||phone)='true';
  assert jsonb_array_length(atlas_notification_inbox('confirmed',a,event))=1;
  assert jsonb_array_length(atlas_notification_inbox('unread',a,'{}'))=1;
  dispatch := event || jsonb_build_object('attempt',gen_random_uuid(),'ids',
    (atlas_notification_inbox('confirmed',a,event)) || '["other-phone"]'::jsonb);
  reserved := atlas_notification_inbox('reservePush',a,dispatch);
  assert jsonb_array_length(reserved->'handled')=1 and reserved->'busy'='[]';
  reserved := atlas_notification_inbox('reservePush',a,dispatch || jsonb_build_object('attempt',gen_random_uuid()));
  assert reserved->'busy'='["other-phone"]', 'parallel redelivery cannot post twice';
  perform atlas_notification_inbox('pushed',a,event || '{"ids":["other-phone"]}'::jsonb);
  assert jsonb_array_length(atlas_notification_inbox('reservePush',a,dispatch)->'handled')=2;
  perform atlas_notification_inbox('read',a,event);
  perform atlas_notification_inbox('offer',a,event);
  assert atlas_notification_inbox('unread',a,'{}')='[]', 'redelivery preserves read state';
  -- A delayed 10-second claim is still fresh; a 31-second row is unread,
  -- but cannot unexpectedly take over the current toast. User b is isolated.
  perform atlas_notification_inbox('save',b,'{"enabled":true}');
  insert into atlas_private.notification_events(line_user_id,event_id,message,created_at)
    values(a,gen_random_uuid(),'{"title":"over-age"}',clock_timestamp()-interval '31 seconds'),
          (b,gen_random_uuid(),'{"title":"another owner"}',clock_timestamp()-interval '10 seconds');
  assert atlas_notification_inbox('claim',a,phone) is null;
  insert into atlas_private.notification_events(line_user_id,event_id,message,created_at)
    values(a,gen_random_uuid(),'{"title":"still fresh"}',clock_timestamp()-interval '10 seconds');
  claim := atlas_notification_inbox('claim',a,phone);
  assert claim->>'title'='still fresh';
  assert atlas_notification_inbox('claim',b,phone)->>'title'='another owner';
  assert atlas_notification_inbox('shown',a,claim||phone)='true';
  assert jsonb_array_length(atlas_notification_inbox('unread',a,'{}'))=2;

  perform atlas_notification_inbox('readAll',a,'{}');
  assert atlas_notification_inbox('unread',a,'{}')='[]';
  assert jsonb_array_length(atlas_notification_inbox('unread',b,'{}'))=1;
  -- Simulate the production >50 case without touching any real notification.
  insert into atlas_private.notification_events(line_user_id,event_id,message,created_at)
    select a,gen_random_uuid(),jsonb_build_object('title',num::text),
      clock_timestamp()-(54-num)*interval '1 hour' from generate_series(1,53) num;
  assert jsonb_array_length(atlas_notification_inbox('unread',a,'{}'))=50;
  assert atlas_notification_inbox('unread',a,'{}')->0->>'title'='53';
  assert atlas_notification_inbox('unread',a,'{}')->49->>'title'='4';
  perform atlas_notification_inbox('readAll',a,'{}');
  assert atlas_notification_inbox('unread',a,'{}')='[]', 'includes rows omitted from the limited UI page';
  assert (select count(*) from atlas_private.notification_events where line_user_id=a and read_at is null)=0;
  update atlas_private.notification_events set read_at=statement_timestamp()-interval '31 days' where line_user_id=a;
  -- Similar old data for a different account must not be pruned by this owner's offer.
  insert into atlas_private.notification_events(line_user_id,event_id,message,created_at,is_read,read_at)
    values(b,gen_random_uuid(),'{"title":"keep another owner"}',now()-interval '40 days',true,now()-interval '31 days'),
          (a,gen_random_uuid(),'{"title":"old yet unread"}',now()-interval '40 days',false,null);
  perform atlas_notification_inbox('offer',a,event||jsonb_build_object('eventId',gen_random_uuid()));
  assert (select count(*) from atlas_private.notification_events where line_user_id=a and is_read)=0;
  assert (select count(*) from atlas_private.notification_displays where line_user_id=a)=0, 'expired parent deletes only its display records';
  assert (select count(*) from atlas_private.notification_events where line_user_id=b and is_read)=1;
  assert jsonb_array_length(atlas_notification_inbox('unread',a,'{}'))=2;
end $$;
rollback;
