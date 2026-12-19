"""Research quota is consumed before sending, committed across Actions runs."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import uuid

BRANCH = "refs/heads/conservative-pe-research-budget"
REPOSITORY = "https://github.com/wudn9922/my-stock-screener"
BUDGET_FILE = "quota.json"
MAX_LEDGER_BYTES = 32768
SHA = re.compile(r"[0-9a-f]{40}")
SCHEDULED_CREDIT_LIMITS = (30, 900)


class ReservationUnavailable(ValueError):
    """No positive, durable reservation was obtained."""


def _object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError
    return values


def consume(raw: bytes, stamp: dt.datetime, daily_cap: int, rolling_cap: int) -> bytes:
    """Deterministic one-credit update. Missing/future/ambiguous state is rejected."""
    if (len(raw) > MAX_LEDGER_BYTES or stamp.utcoffset() is None
            or type(daily_cap) is not int or not 0 < daily_cap <= SCHEDULED_CREDIT_LIMITS[0]
            or type(rolling_cap) is not int or not 0 < rolling_cap <= SCHEDULED_CREDIT_LIMITS[1]):
        raise ReservationUnavailable("bad research quota cap or state")
    try:
        state = json.loads(raw, object_pairs_hook=_object)
        if (not isinstance(state, dict) or set(state) != {"version", "tavilyBasic"}
                or type(state["version"]) is not int or state["version"] != 1):
            raise ValueError
        past = state["tavilyBasic"]
        if not isinstance(past, dict) or len(past) > 31:
            raise ValueError
        today = stamp.astimezone(dt.timezone.utc).date()
        first = today - dt.timedelta(days=30)
        kept = {}
        for key, usage in past.items():
            day = dt.date.fromisoformat(key)
            if (key != day.isoformat() or day > today
                    or type(usage) is not int or not 0 <= usage <= SCHEDULED_CREDIT_LIMITS[0]):
                raise ValueError
            if day >= first:
                kept[key] = usage
    except (ValueError, TypeError, KeyError) as exc:
        raise ReservationUnavailable("invalid research quota ledger") from exc
    key = today.isoformat()
    if kept.get(key, 0) >= daily_cap or sum(kept.values()) >= rolling_cap:
        raise ReservationUnavailable("research quota reached")
    kept[key] = kept.get(key, 0) + 1
    return json.dumps({"version": 1, "tavilyBasic": kept}, sort_keys=True, separators=(",", ":")).encode() + b"\n"


class RepositoryQuota:
    """Own a separate pre-existing counter branch; no bootstrap or history rewrite.

    Independent Actions runners create sibling commits only from the fetched
    tip. Exactly one normal fast-forward can win; any rejected/unconfirmed
    push means no provider call. Never retry a possibly charged reservation.
    """
    def __init__(self, repo: Path, *, runner=subprocess.run):
        self.repo = Path(repo)
        self.runner = runner

    def _git(self, *args, data=None) -> bytes:
        try:
            result = self.runner(["git", *args], cwd=self.repo, input=data,
                                 capture_output=True, check=True, timeout=8)
        except (OSError, subprocess.SubprocessError):
            raise ReservationUnavailable("research counter unavailable") from None
        return result.stdout.strip()

    def reserve(self, stamp: dt.datetime, daily_cap: int, rolling_cap: int) -> None:
        # Match *all* fetch and push URLs. Do not accept a configured mirror,
        # local runner cache, substitute credentials URL, or another project.
        allowed = {REPOSITORY.encode(), (REPOSITORY + ".git").encode()}
        for args in (("get-url", "--all"), ("get-url", "--push", "--all")):
            if self._git("remote", *args, "origin") not in allowed:
                raise ReservationUnavailable("untrusted research budget repository")
        nonce = uuid.uuid4().hex
        local_ref = "refs/atlas-research-budget/" + nonce
        try:
            self._git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", f"{BRANCH}:{local_ref}")
            parent = self._git("rev-parse", f"{local_ref}^{{commit}}").decode("ascii")
            if not SHA.fullmatch(parent):
                raise ReservationUnavailable("bad research budget revision")
            old = self._git("show", f"{parent}:{BUDGET_FILE}")
            data = consume(old, stamp, daily_cap, rolling_cap)
            blob = self._git("hash-object", "-w", "--stdin", data=data).decode("ascii")
            if not SHA.fullmatch(blob):
                raise ReservationUnavailable("bad research budget blob")
            tree = self._git("mktree", data=f"100644 blob {blob}\t{BUDGET_FILE}\n".encode()).decode("ascii")
            if not SHA.fullmatch(tree):
                raise ReservationUnavailable("bad research budget tree")
            # A unique message is essential: competing sibling reservations
            # may otherwise have the same tree, parent and committer second.
            child = self._git("-c", "user.name=Atlas Budget", "-c",
                              "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                              "commit-tree", tree, "-p", parent, "-m",
                              "Reserve one Atlas research credit " + nonce).decode("ascii")
            if not SHA.fullmatch(child):
                raise ReservationUnavailable("bad research budget commit")
            self._git("push", "--quiet", "origin", f"{child}:{BRANCH}")
        finally:
            try:
                self._git("update-ref", "-d", local_ref)
            except ReservationUnavailable:
                pass  # private local ref only; remote result cannot be changed here
