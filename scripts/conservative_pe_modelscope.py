"""Pinned ModelScope community route; no proxy, model alias, or asserted reasoning tier."""
from __future__ import annotations

import datetime as dt
import math
import re

from scripts.modelscope_catalog_preview import TARGET

ROUTE = "modelscope-native"
BASE = "https://api-inference.modelscope.cn/v1"
SECRET = "MODELSCOPE_API_TOKEN"
DAILY = 10  # Atlas rollout ceiling, not the provider's account allowance.
EFFORT = "provider-default-unverified"
BLOCKED_UNTIL = "modelscopeBlockedUntil"


def receipt_matches(payload):
    if not isinstance(payload, dict) or payload.get("model") != TARGET or "error" in payload:
        return False
    usage = payload.get("usage")
    if usage is not None and not isinstance(usage, dict):
        return False
    # The API does not attest a zero price in ordinary token-only usage.
    # Refuse any reported price other than zero; never infer cost from tokens.
    for cost in (payload.get("cost"), (usage or {}).get("cost")):
        if cost is not None and (type(cost) not in (int, float, str) or not re.fullmatch(r"0+(?:\.0+)?", str(cost))):
            return False
    return True


def hold_until(current, retry_after):
    utc = current.astimezone(dt.timezone.utc)
    midnight = dt.datetime.combine(utc.date() + dt.timedelta(days=1), dt.time.min, dt.timezone.utc)
    return max(int(midnight.timestamp()), math.ceil(current.timestamp() + (retry_after or 0)))
