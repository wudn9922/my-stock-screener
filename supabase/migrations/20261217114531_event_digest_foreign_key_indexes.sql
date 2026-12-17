-- Explicit supporting keys for the two outgoing FKs, independent of pg_stat resets.
begin;
create index if not exists atlas_event_digest_receipts_owner_fk_idx
  on public.atlas_event_digest_receipts(digest_id,line_user_id,channel);
create index if not exists atlas_event_digest_scans_owner_fk_idx
  on public.atlas_event_digest_scans(line_user_id);

-- The new composite index already covers the earlier digest_id prefix.
-- Remove only the exact plain, nonunique index created by the prior SQL.
do $$ begin
  if exists (select from pg_catalog.pg_index new where
      new.indexrelid='public.atlas_event_digest_receipts_owner_fk_idx'::regclass
      and new.indrelid='public.atlas_event_digest_receipts'::regclass
      and new.indisvalid and new.indpred is null and new.indexprs is null
      and pg_get_indexdef(new.indexrelid,1,false)='digest_id'
      and pg_get_indexdef(new.indexrelid,2,false)='line_user_id'
      and pg_get_indexdef(new.indexrelid,3,false)='channel')
  and exists (select from pg_catalog.pg_index i
      join pg_catalog.pg_class c on c.oid=i.indexrelid
      join pg_catalog.pg_am am on am.oid=c.relam
      where c.oid=to_regclass('public.atlas_event_digest_receipts_digest_idx')
      and i.indrelid='public.atlas_event_digest_receipts'::regclass
      and i.indisvalid and not i.indisunique and not i.indisreplident and not i.indisclustered
      and i.indnkeyatts=1 and i.indnatts=1 and i.indpred is null
      and i.indexprs is null and am.amname='btree'
      and pg_get_indexdef(c.oid,1,false)='digest_id') then
    drop index public.atlas_event_digest_receipts_digest_idx;
  end if;
end $$;
commit;
