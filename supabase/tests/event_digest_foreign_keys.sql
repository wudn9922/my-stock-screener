do $$ begin
  assert pg_get_indexdef('public.atlas_event_digest_receipts_owner_fk_idx'::regclass,1,false)='digest_id';
  assert pg_get_indexdef('public.atlas_event_digest_receipts_owner_fk_idx'::regclass,2,false)='line_user_id';
  assert pg_get_indexdef('public.atlas_event_digest_receipts_owner_fk_idx'::regclass,3,false)='channel';
  assert pg_get_indexdef('public.atlas_event_digest_scans_owner_fk_idx'::regclass,1,false)='line_user_id';
  assert to_regclass('public.atlas_event_digest_receipts_digest_idx') is null;
  assert to_regclass('public.atlas_event_digest_deliveries_date_idx') is not null;
  assert not has_table_privilege('authenticated','public.atlas_event_digest_receipts','SELECT');
  assert not has_table_privilege('anon','public.atlas_event_digest_scans','SELECT');
end $$;
