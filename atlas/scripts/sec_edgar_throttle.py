"""Shared cooldown for the two scheduled EDGAR Archives collectors."""
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path
import re
import time

REQUEST_GAP_SECONDS = 0.7
COOLDOWN_FLOOR_SECONDS = 1800


def identified_agent(agent):
    """Require a printable, declared EDGAR contact; never return it in errors."""
    agent = agent.strip() if isinstance(agent, str) else ""  # a pasted repository secret often ends with a newline
    if (not agent or any(not 32 <= ord(ch) <= 126 for ch in agent)
            or not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", agent)):
        raise ValueError("SEC_USER_AGENT must include a contact email on one printable line")
    return agent


def delay_for_throttle(headers, now):
    value = (headers or {}).get("Retry-After", "").strip()
    try:
        if re.fullmatch(r"[0-9]{1,10}", value):
            return max(COOLDOWN_FLOOR_SECONDS, int(value))
        target = parsedate_to_datetime(value)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(COOLDOWN_FLOOR_SECONDS, math.ceil(target.timestamp() - now))
    except (ValueError, TypeError, OverflowError, OSError):
        return COOLDOWN_FLOOR_SECONDS


class ArchivesThrottle:
    def __init__(self, path=None, clock=time.time):
        configured = path if path is not None else os.environ.get("SEC_EDGAR_THROTTLE_FILE")
        self.path = Path(configured) if configured else None
        self.clock = clock

    def until(self):
        if not self.path:
            return 0
        try:
            value = json.loads(self.path.read_text())["cooldownUntil"]
            return value if type(value) in (int, float) and math.isfinite(value) else 0
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def active(self):
        return self.until() > self.clock()

    def record(self, headers):
        # Write only a timestamp, no per-issuer data or agent/response details.
        now = self.clock()
        wait = delay_for_throttle(headers, now)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"cooldownUntil": max(self.until(), now + wait)}) + "\n")
            temporary.replace(self.path)
        return wait
