-- The unreferenced standalone "last checked" index makes each poll update
-- an indexed write. Keep unique/constraint, market, alert, and regular indexes.
begin;
do $$ begin
  if exists (select from pg_catalog.pg_index i
      join pg_catalog.pg_class c on c.oid=i.indexrelid
      join pg_catalog.pg_am am on am.oid=c.relam
      where c.oid=to_regclass('public.breakout_alert_state_checked_at_idx')
      and i.indrelid=to_regclass('public.breakout_alert_state')
      and i.indisvalid and not i.indisunique and not i.indisreplident and not i.indisclustered
      and i.indnkeyatts=1 and i.indnatts=1 and i.indpred is null
      and i.indexprs is null and am.amname='btree'
      and pg_get_indexdef(c.oid,1,false) in ('last_checked_at','last_checked_at DESC')) then
    drop index public.breakout_alert_state_checked_at_idx;
  end if;
end $$;
commit;
