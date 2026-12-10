-- Weekly/monthly stock MA parameters (Atlas: chart SMAs on 1D/1W/1M are the stock's shared MA set).
-- Run once in the Supabase SQL Editor BEFORE deploying the user-settings build that writes timeframe_mas.
-- Additive and idempotent: daily parameters stay in ma1–ma4 with the same meaning (Python alerts/reports
-- read resetDaily only for notification suppression). Existing rows are not rewritten.
-- Shape: {"1W": [10, 30], "1M": [12], "empty": ["1D"]}
--   "1W"/"1M": up to 4 unique periods (1–1000; validated by user-settings).
--   "empty":   timeframes the user deliberately cleared, so Atlas does not show its display-only default MA20.
--              With "1D" in "empty", ma1–ma4 are all 0 (alert fallback behavior is unchanged).
--   "resetDaily": true suppresses legacy group MA alert fallback while no daily MA is saved.
-- Rollback (after redeploying a user-settings build that no longer selects the column):
--   alter table public.stocks drop constraint if exists stocks_timeframe_mas_check;
--   alter table public.stocks drop column if exists timeframe_mas;
begin;
alter table public.stocks add column if not exists timeframe_mas jsonb;
alter table public.stocks drop constraint if exists stocks_timeframe_mas_check;
alter table public.stocks add constraint stocks_timeframe_mas_check check (
  timeframe_mas is null or (
    jsonb_typeof(timeframe_mas) = 'object'
    and (timeframe_mas - array['1W', '1M', 'empty', 'resetDaily']) = '{}'::jsonb
    and (not timeframe_mas ? '1W' or (jsonb_typeof(timeframe_mas -> '1W') = 'array' and jsonb_array_length(timeframe_mas -> '1W') <= 4))
    and (not timeframe_mas ? '1M' or (jsonb_typeof(timeframe_mas -> '1M') = 'array' and jsonb_array_length(timeframe_mas -> '1M') <= 4))
    and (not timeframe_mas ? 'resetDaily' or (timeframe_mas -> 'resetDaily') = 'true'::jsonb)
    and (not timeframe_mas ? 'empty' or (jsonb_typeof(timeframe_mas -> 'empty') = 'array'
      and (timeframe_mas -> 'empty') <@ '["1D", "1W", "1M"]'::jsonb))
  )
);
commit;
