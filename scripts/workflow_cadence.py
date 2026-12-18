"""Expected UTC schedules and freshness classification for the public Actions inventory."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache


# Saturday and Sunday UTC close one day later at 00:00; research's
# regular Tuesday–Saturday run already handles every other UTC close.
RESEARCH_BTC_ONLY_CRON = "23 5 * * 0,1"
RESEARCH_SEC_ONLY_CRON = "23 9 * * 2-6"

# Keep configured GitHub schedules (not workload start times or ad-hoc dispatches).
# The test compares this inventory against every checked-in workflow on each PR;
# the scheduled collector need not install a YAML dependency to read the catalog.
SCHEDULES = {
    "breadth-calibration.yml": ("市場寬度參數校準", ("0 8 1 1,4,7,10 *",)),
    "conservative-pe-ai.yml": ("保守本益比 AI", ("17 3 * * *", "43 15 * * *")),
    "conservative-pe-free-fill.yml": ("保守本益比免費補值", ("37 * * * *",)),
    "daily-watchdog.yml": ("每日報告健康檢查", ("23 17 * * *",)),
    "startup-failure-watchdog.yml": ("排程啟動失敗監控", ("43 */3 * * *",)),
    "data-status.yml": ("資料狀態", ("35 0 * * *", "35 10 * * *", "35 15 * * *")),
    "dependency-audit.yml": ("依賴項稽核", ("20 3 * * 0",)),
    "fundamentals.yml": ("官方財報", ("37 19 * * *",)),
    "generated-squash.yml": ("產出分支整理", ("11 22 * * *",)),
    "ma-recommendations.yml": ("均線建議", ("17 7 2 * *", "17 7 3 * *")),
    "insider-buys-us.yml": ("美股內部人買進", ("13 8 * * 2-6",)),
    "margin-temperature.yml": ("融資溫度", ("30 14 * * 1-5",)),
    "market-calendar.yml": ("市場行事曆", ("20 0 * * *",)),
    "market-extras.yml": ("市場補充行情", ("41 1 * * 2-6", "17 3 * * 2-6", "41 12 * * 1-5", "41 13 * * 1-5", "41 21 * * 1-5", "41 22 * * 1-5")),
    "research-data.yml": ("研究資料", ("23 11 * * 1-5", "23 5 * * 2-6", RESEARCH_SEC_ONLY_CRON, RESEARCH_BTC_ONLY_CRON)),
    "refresh-us-rates.yml": ("美國利率", ("13 1 * * 1-5",)),
    "schedule.yml": ("每日報告", ("47 8 * * 0-5",)),
    "schedule-us-saturday.yml": ("週六美股報告", ("47 8 * * 6",)),
    "tw-chips.yml": ("台股籌碼", ("41 11 * * 1-5",)),
    "universe-full.yml": ("全市場資料／K 線封存", ("17 3 * * 1-6",)),
    "warrant-data.yml": ("權證資料", ("24 12 * * 1-5",)),
}


def cron_numbers(value: str, first: int, last: int) -> frozenset[int]:
    result = set()
    for token in value.split(","):
        item, slash, frequency = token.partition("/")
        step = int(frequency) if slash else 1
        bounds = item.split("-")
        if item == "*":
            start, end = first, last
        elif len(bounds) == 1 and not slash:
            start = end = int(item)
        elif len(bounds) == 2:
            start, end = map(int, bounds)
        else:
            raise ValueError("Unsupported workflow cron field")
        if not first <= start <= end <= last or step <= 0:
            raise ValueError("Invalid workflow cron field")
        result.update(range(start, end + 1, step))
    return frozenset(result)


@dataclass(frozen=True)
class Schedule:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    all_days: bool
    all_weekdays: bool

    def times_for(self, day):
        if day.month not in self.months:
            return set()
        month_day = day.day in self.days
        weekday = (day.weekday() + 1) % 7 in self.weekdays
        # POSIX/GitHub cron combines constrained day-of-month and weekday
        # fields with OR, not AND. An unconstrained field doesn't narrow it.
        if self.all_days or self.all_weekdays:
            matches = month_day and weekday
        else:
            matches = month_day or weekday
        if not matches:
            return set()
        return {datetime.combine(day, time(hour, minute), tzinfo=timezone.utc)
                for hour in self.hours for minute in self.minutes}


@lru_cache(maxsize=32)
def parse_cron(value: str) -> Schedule:
    minute, hour, day, month, weekday = value.split()
    weekdays = cron_numbers(weekday, 0, 7)
    return Schedule(
        cron_numbers(minute, 0, 59), cron_numbers(hour, 0, 23), cron_numbers(day, 1, 31),
        cron_numbers(month, 1, 12), frozenset(d % 7 for d in weekdays),
        day == "*", weekday == "*",
    )


def expected_interval_minutes(cron: tuple[str, ...], anchor: datetime) -> int:
    """Distance between the two schedule ticks straddling the last completion."""
    anchor = anchor.astimezone(timezone.utc)
    schedules = [parse_cron(item) for item in cron]
    previous = upcoming = None
    for offset in range(401):
        for movement in (-offset, offset) if offset else (0,):
            day = anchor.date() + timedelta(days=movement)
            for schedule in schedules:
                for tick in schedule.times_for(day):
                    if tick <= anchor and (previous is None or tick > previous):
                        previous = tick
                    if tick > anchor and (upcoming is None or tick < upcoming):
                        upcoming = tick
        if previous is not None and upcoming is not None:
            return (upcoming - previous) // timedelta(minutes=1)
    raise ValueError("Workflow schedule has no adjacent ticks within 400 days")


def cadence(cron: tuple[str, ...], now: datetime, last_success: datetime | None, available: bool) -> dict:
    minutes = expected_interval_minutes(cron, last_success or now)
    if not available:
        status = "unknown"
    elif last_success is None:
        status = "missing"
    else:
        elapsed = now - last_success
        interval = timedelta(minutes=minutes)
        status = "missing" if elapsed > 3 * interval else "late" if elapsed > 1.5 * interval else "ok"
    return {
        "cron": list(cron), "expectedIntervalMinutes": minutes,
        "lastSuccessAt": last_success.isoformat() if last_success else None,
        "status": status,
    }
