"""Shared SEC fair-access policy; no financial or filing parser logic."""
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

REQUEST_GAP_SECONDS = 0.7
COOLDOWN_FLOOR_SECONDS = 1800
# Under the existing, unchanged per-workflow concurrency groups: at most 2+1+1+1
# starts in any sliding second across the scheduled non-financial readers.
# Other machines, operators and the separate financials pipeline aren't covered by this bound.
LANE_GAPS = {"archives": .7, "ipo": 1.05, "pe": 1.05, "pe-fill": 1.05}


def identified_agent(agent):
    """Require a printable, declared EDGAR contact; never return it in errors."""
    agent = agent.strip() if isinstance(agent, str) else ""  # a pasted repository secret often ends with a newline
    if (not agent or any(not 32 <= ord(ch) <= 126 for ch in agent)
            or not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", agent)):
        raise ValueError("SEC_USER_AGENT must include a contact email on one printable line")
    return agent


def configured_agent():
    value = os.environ.get("SEC_USER_AGENT")
    if not value or not value.strip():
        raise ValueError("SEC_USER_AGENT is required; no fallback identity is permitted")
    return identified_agent(value)


def check_endpoint(url):
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ("www.sec.gov", "data.sec.gov"):
        raise ValueError("not an official HTTPS SEC endpoint")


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

    @contextmanager
    def _lock(self):
        if not self.path:
            yield
            return
        # Linux Actions runners; offline imports/tests on other platforms never take this lock.
        import fcntl
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    @classmethod
    def network(cls):
        # Scheduled: a stable absolute path, also from a child working directory.
        # Local: the same checkpoint for real readers in this checkout. No new SEC requests.
        path = (os.environ.get("ATLAS_SEC_STATE") or os.environ.get("SEC_EDGAR_THROTTLE_FILE")
                or Path(__file__).resolve().parents[2] / ".cache/sec-edgar-cooldown.json")
        return cls(path)

    @staticmethod
    def gap():
        lane = os.environ.get("ATLAS_SEC_LANE")
        return LANE_GAPS[lane] if lane else 1.05

    def opener(self, agent):
        # Pace each wire attempt, including downstream libraries' bounded retries.
        # Do not follow redirects into another endpoint with an uncounted request.
        import urllib.request as request
        throttle = self
        contact = identified_agent(agent)
        class NoRedirect(request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        class HTTPS(request.HTTPSHandler):
            def https_open(self, req):
                check_endpoint(req.full_url)
                req.remove_header("User-agent")
                req.add_unredirected_header("User-Agent", contact)
                open_https = super().https_open
                return throttle.admit(lambda: open_https(req), gap=throttle.gap())
        open_ = request.build_opener(NoRedirect(), HTTPS()).open

        def guarded(req, **kwargs):
            check_endpoint(req.full_url)
            return open_(req, **kwargs)
        return guarded

    def requests_get(self, get, url, **kwargs):
        # The range-limited IPO and local segment clients use requests, with redirects disabled.
        check_endpoint(url)
        identified_agent(kwargs["headers"]["User-Agent"])
        if kwargs.get("allow_redirects") is not False:
            raise ValueError("SEC requests must not follow redirects")
        kwargs.setdefault("stream", True)  # release the gate at headers, not after the complete body
        return self.admit(lambda: get(url, **kwargs), gap=self.gap())

    def until(self):
        if not self.path or not self.path.exists():
            return 0
        try:
            value = json.loads(self.path.read_text())["cooldownUntil"]
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise ValueError("unreadable SEC cooldown checkpoint") from exc
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("unreadable SEC cooldown checkpoint")
        return value

    def active(self):
        try:
            return self.until() > self.clock()
        except (ValueError, OSError):
            return True  # Lost checkpoint integrity is never permission for a live request.

    def _save(self, until):
        # Old readers still see the same format. Nothing identifies a URL, issuer or contact.
        if self.path and self.until() < until:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w") as f:
                tmp = Path(f.name)
                try:
                    f.write(json.dumps({"cooldownUntil": until}) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                    tmp.replace(self.path)
                finally:
                    tmp.unlink(missing_ok=True)

    def record(self, headers):
        now = self.clock()
        # A local refusal isn't another response from the SEC; do not restart the clock.
        local = getattr(headers, "edgar_local_until", None)
        if local is not None:
            return max(0, math.ceil(local - now))
        wait = delay_for_throttle(headers, now)
        with self._lock():
            self._save(now + wait)
        return wait

    def admit(self, send, *, sleep=time.sleep, gap=1.05):
        """One in-flight SEC request per runner, including multiple Python processes.

        Lock through response headers so a second process cannot slip between 403 and
        persisting its deadline. Never hold it during body download or non-SEC work.
        """
        from email.message import Message
        from urllib.error import HTTPError
        with self._lock():
            until = self.until()
            if until > self.clock():
                headers = Message()
                headers.edgar_local_until = until
                headers["Retry-After"] = str(math.ceil(until - self.clock()))
                raise HTTPError(None, 429, "shared SEC cooldown (no request sent)", headers, None)
            if self.path:
                last = self.path.with_suffix(".last")
                if last.exists():
                    # This is transient on this runner, not restored to the next machine.
                    previous = float(last.read_text())
                    if not math.isfinite(previous):
                        raise ValueError("unreadable SEC request clock")
                    delta = previous + gap - time.monotonic()
                    if delta > 0:
                        sleep(delta)
                else:
                    # A newly assigned runner still observes a full gap after its predecessor.
                    sleep(gap)
                last.write_text(str(time.monotonic()))
            try:
                response = send()
            except HTTPError as error:
                if error.code in (403, 429) or "Retry-After" in (error.headers or {}):
                    self._save(self.clock() + delay_for_throttle(error.headers, self.clock()))
                raise
            headers = response.headers
            code = getattr(response, "status", getattr(response, "status_code", None))
            if code in (403, 429) or "Retry-After" in headers:
                now = self.clock()
                self._save(now + delay_for_throttle(headers, now))
                if code not in (403, 429):
                    response.close()
                    raise HTTPError(None, code, "SEC requested a wait", headers, None)
            return response
