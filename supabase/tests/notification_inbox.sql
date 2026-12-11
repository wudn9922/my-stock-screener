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
end $$;
rollback;
