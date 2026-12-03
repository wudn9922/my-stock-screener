-- Weekly/monthly index MA parameters (Atlas: index chart SMAs on 1D/1W/1M are the shared index MA set,
-- edited only by the administrator through user-settings admin.index.save; everyone reads it via index.list).
-- Run once in the Supabase SQL Editor BEFORE deploying the user-settings build that writes timeframe_mas.
-- Additive and idempotent: daily parameters stay in ma1–ma4 with the same meaning (index_charts.py, main.py
-- and breakout_alert select explicit columns and never read this column). Existing rows keep timeframe_mas = null.
-- Same shape and CHECK as stocks.timeframe_mas (supabase/manual/stocks_timeframe_mas.sql):
--   {"1W": [10, 30], "1M": [12], "empty": ["1W"]}
--   "1W"/"1M": up to 4 unique periods (1–1000; validated by user-settings).
--   "empty":   timeframes the administrator deliberately cleared, so Atlas does not show its display-only default MA20.
--              user-settings never stores "1D" here for indices: the daily set keeps 1–4 MAs.
-- Rollback (after redeploying a user-settings build that no longer selects the column):
--   alter table public.index_configs drop constraint if exists index_configs_timeframe_mas_check;
--   alter table public.index_configs drop column if exists timeframe_mas;
begin;
alter table public.index_configs add column if not exists timeframe_mas jsonb;
alter table public.index_configs drop constraint if exists index_configs_timeframe_mas_check;
alter table public.index_configs add constraint index_configs_timeframe_mas_check check (
  timeframe_mas is null or (
    jsonb_typeof(timeframe_mas) = 'object'
    and (timeframe_mas - array['1W', '1M', 'empty']) = '{}'::jsonb
    and (not timeframe_mas ? '1W' or (jsonb_typeof(timeframe_mas -> '1W') = 'array' and jsonb_array_length(timeframe_mas -> '1W') <= 4))
    and (not timeframe_mas ? '1M' or (jsonb_typeof(timeframe_mas -> '1M') = 'array' and jsonb_array_length(timeframe_mas -> '1M') <= 4))
    and (not timeframe_mas ? 'empty' or (jsonb_typeof(timeframe_mas -> 'empty') = 'array'
      and (timeframe_mas -> 'empty') <@ '["1D", "1W", "1M"]'::jsonb))
  )
);
commit;
