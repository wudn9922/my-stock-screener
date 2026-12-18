-- Explicit supporting keys for the two outgoing FKs, independent of pg_stat resets.
begin;
do $$
declare receipts regclass := to_regclass('public.atlas_event_digest_receipts');
        scans regclass := to_regclass('public.atlas_event_digest_scans');
begin
  -- This optional feature may not yet have its manually installed tables.
  -- Run this same SQL again after installing atlas_event_digest.sql.
  if scans is not null then
    execute 'create index if not exists atlas_event_digest_scans_owner_fk_idx
      on public.atlas_event_digest_scans(line_user_id)';
  end if;
  if receipts is null then return; end if;
  execute 'create index if not exists atlas_event_digest_receipts_owner_fk_idx
    on public.atlas_event_digest_receipts(digest_id,line_user_id,channel)';

  -- The new composite index covers the earlier digest_id prefix.
  -- Remove only the exact plain, nonunique index created by the prior SQL.
  if exists (select from pg_catalog.pg_index new where
      new.indexrelid=to_regclass('public.atlas_event_digest_receipts_owner_fk_idx')
      and new.indrelid=receipts
      and new.indisvalid and new.indpred is null and new.indexprs is null
      and pg_get_indexdef(new.indexrelid,1,false)='digest_id'
      and pg_get_indexdef(new.indexrelid,2,false)='line_user_id'
      and pg_get_indexdef(new.indexrelid,3,false)='channel')
  and exists (select from pg_catalog.pg_index i
      join pg_catalog.pg_class c on c.oid=i.indexrelid
      join pg_catalog.pg_am am on am.oid=c.relam
      where c.oid=to_regclass('public.atlas_event_digest_receipts_digest_idx')
      and i.indrelid=receipts
      and i.indisvalid and not i.indisunique and not i.indisreplident and not i.indisclustered
      and i.indnkeyatts=1 and i.indnatts=1 and i.indpred is null
      and i.indexprs is null and am.amname='btree'
      and pg_get_indexdef(c.oid,1,false)='digest_id') then
    drop index public.atlas_event_digest_receipts_digest_idx;
  end if;
end $$;
commit;
