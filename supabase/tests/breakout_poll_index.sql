do $$ begin
  assert to_regclass('public.breakout_alert_state_market_idx') is not null;
  assert to_regclass('public.breakout_alert_state_alert_at_idx') is not null;
  assert to_regclass('public.breakout_alert_state_regular_lookup_idx') is not null;
  assert to_regclass('public.breakout_alert_state_checked_at_idx') is null;
  assert to_regclass('public.breakout_alert_state_pkey') is not null;
end $$;
