-- Idempotent cleanup of blank standalone stock parameter rows, after stocks_timeframe_mas.sql.
-- Keeps group memberships, deliberate overrides and resetDaily notification-suppression markers.
-- SQL migration only: running it against a deployed database is a separate operator action.
begin;
delete from public.stocks
where group_id = 'ungrouped'
  and coalesce(ma1, 0) = 0 and coalesce(ma2, 0) = 0
  and coalesce(ma3, 0) = 0 and coalesce(ma4, 0) = 0
  and (
    timeframe_mas is null or (
      jsonb_typeof(timeframe_mas) = 'object'
      and (timeframe_mas - array['1W', '1M', 'empty']) = '{}'::jsonb
      and coalesce(timeframe_mas -> '1W', '[]'::jsonb) = '[]'::jsonb
      and coalesce(timeframe_mas -> '1M', '[]'::jsonb) = '[]'::jsonb
      and coalesce(timeframe_mas -> 'empty', '[]'::jsonb) = '[]'::jsonb
    )
  );
commit;
