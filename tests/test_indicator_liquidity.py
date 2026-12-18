import pandas as pd
import pytest

import _test_paths  # noqa: F401
from scripts import indicator_liquidity as liq
from scripts.market_sessions import UNKNOWN_VOLUME_DATES
from report_metrics import RS_SCORE_FIELD, apply_liquid_ranks


def test_only_prior_exchange_sessions_and_unknown_not_low():
    days = liq.sessions_for("us", "2026-11-01", "2026-12-15")
    today = days[-1]
    thin = pd.DataFrame({"Volume": 4_999.}, index=days)
    thin.loc[today, "Volume"] = 1_000_000
    exact = thin.assign(Volume=5_000)
    missing = thin.copy()
    missing.attrs[UNKNOWN_VOLUME_DATES] = tuple(d.isoformat() for d in days[-6:-1])
    halted = thin.assign(Volume=0)
    bars = {"thin": thin, "exact": exact, "missing": missing, "halted": halted}
    states = liq.membership(bars, "us", [today]).iloc[0]
    assert states.to_dict() == {"thin": liq.LOW, "exact": liq.QUALIFIED,
                                "missing": liq.UNKNOWN, "halted": liq.LOW}
    meta = liq.coverage(states, 5, "us", today)
    assert (meta["excludedLow"], meta["qualified"], meta["unknown"], meta["coverageUniverse"]) == (2, 1, 2, 3)
    thin.loc[today, "Volume"] = 0
    assert liq.membership(bars, "us", [today]).iloc[0].equals(states)


def test_historical_liquidity_is_immune_to_future_volume_and_dates():
    days = liq.sessions_for("tw", "2026-11-01", "2026-12-23")
    bars = pd.DataFrame({"Volume": 5_001.}, index=days)
    day = pd.Timestamp("2026-12-15")
    before = liq.membership({"stocks": bars.loc[:day]}, "tw", [day])
    changed = bars.copy()
    changed.loc[day:, "Volume"] = 0
    assert before.iloc[0, 0] == liq.QUALIFIED
    assert liq.membership({"stocks": changed}, "tw", [day]).equals(before)


def test_relative_strength_uses_only_same_date_qualified_distribution_without_removing_rows():
    rows = [{"asOf": "2026-12-15", "rsLiquid": i < 50, "metrics": {RS_SCORE_FIELD: i}} for i in range(70)]
    rows.append({"asOf": "2026-12-14", "rsLiquid": False, "metrics": {RS_SCORE_FIELD: 100}})
    apply_liquid_ranks(rows)
    assert len(rows) == 71
    assert rows[49]["metrics"]["rsRank"] == 99
    assert rows[50]["metrics"] == {RS_SCORE_FIELD: 50, "rsRank": None}
    assert rows[-1]["metrics"]["rsRank"] is None


def test_a_later_split_cannot_rewrite_earlier_trading_volume_used_for_membership():
    days = liq.sessions_for("tw", "2026-11-01", "2026-12-15")
    observed = pd.DataFrame({"Volume": 4_000.}, index=days)
    split_adjusted = observed.assign(Volume=8_000.)
    liq.preserve_raw_volume(observed, split_adjusted)
    states = liq.membership({"stock": split_adjusted}, "tw", [days[-1]])
    assert states.iloc[0, 0] == liq.LOW


@pytest.mark.parametrize("override", [
    {"market": "us"}, {"asOf": "2026-12-14"}, {"rule": "unknown"}, {"windowSessions": 21},
    {"minObservations": 15}, {"minAverageShares": 6000}, {"listed": 101},
    {"excludedLow": 6}, {"unknown": False}, {"qualified": 91}, {"coverageUniverse": 90},
    {"evaluated": 92},
])
def test_denominator_requires_exact_policy_and_consistent_counts(override):
    states = pd.Series([liq.LOW] * 5 + [liq.QUALIFIED] * 90 + [liq.UNKNOWN] * 5)
    correct = liq.coverage(states, 100, "tw", "2026-12-15")
    assert liq.validate_coverage(correct, 100, "tw", "2026-12-15", 88) == 95
    with pytest.raises(ValueError, match="Invalid full-market liquidity"):
        liq.validate_coverage({**correct, **override}, 100, "tw", "2026-12-15", 88)


def test_legacy_coverage_does_not_grant_old_files_the_new_denominator():
    assert liq.coverage_universe({"asOf": "2026-12-15"}, 100, "tw") == 100
    with pytest.raises(ValueError, match="Invalid full-market liquidity"):
        liq.coverage_universe({"asOf": "2026-12-15", "liquidity": {}}, 100, "tw")


@pytest.mark.parametrize("market", ["tw", "us"])
def test_negative_and_nonfinite_volumes_are_unknown_not_low(market):
    days = liq.sessions_for(market, "2026-11-01", "2026-12-15")
    bars = pd.DataFrame({"Volume": 4_000.}, index=days)
    bars.loc[days[-6:-1], "Volume"] = [-1., float("inf"), float("-inf"), float("nan"), float("nan")]
    assert liq.membership({"s": bars}, market, [days[-1]]).iloc[0, 0] == liq.UNKNOWN


def test_sixteen_actual_observations_does_not_use_a_day_outside_the_window():
    days = liq.sessions_for("tw", "2026-10-20", "2026-12-15")
    bars = pd.DataFrame({"Volume": 4_000.}, index=days)
    bars.loc[days[-5:-1], "Volume"] = float("nan")
    bars.loc[days[-22], "Volume"] = 100_000_000
    bars.loc[days[-1], "Volume"] = 100_000_000
    assert liq.membership({"s": bars}, "tw", [days[-1]]).iloc[0, 0] == liq.LOW
    bars.loc[days[-6], "Volume"] = float("nan")
    assert liq.membership({"s": bars}, "tw", [days[-1]]).iloc[0, 0] == liq.UNKNOWN
