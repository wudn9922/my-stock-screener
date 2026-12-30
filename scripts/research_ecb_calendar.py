"""ECB reference-rate publication calendar shared by the producer and watchdog."""
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from dateutil.easter import easter

ECB_METHOD = "ecb-eur-cross"
ECB_ZONE = ZoneInfo("Europe/Berlin")


def target_session(day):
    # https://www.ecb.europa.eu/press/pr/date/2000/html/pr001214_4.en.html
    sunday = easter(day.year)
    return (day.weekday() < 5 and (day.month, day.day) not in {(1, 1), (5, 1), (12, 25), (12, 26)}
            and (day - sunday).days not in (-2, 1))


def ecb_due_day(now):
    local = now.astimezone(ECB_ZONE)
    day = local.date() - timedelta(days=local.time() < time(16))
    while not target_session(day):
        day -= timedelta(days=1)
    return day
