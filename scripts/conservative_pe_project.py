"""Short-lived private project attestation for a single standard free-tier route.

Google publishes model availability, but not this project's remaining quota:
https://aistudio.google.com/docs/pricing#gemini-3.6-flash
https://aistudio.google.com/docs/thinking#thinking-levels
https://aistudio.google.com/docs/rate-limits

CONSERVATIVE_PE_PROJECT_REVIEW is an operator's *private*, independently
reviewed AI Studio project quota snapshot. It is not a billing credential.
Check the key's project, tier, billing and usage against the local ledger;
do not issue one if another client/project key uses this model during the grant.
Renew in the same secret, at most one Pacific day. Never pass this secret
as an input. A separate owner-confirmed observation is single-use and
supplies no key, digest, private data or ratings through the dispatch.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_catalog as catalog
from scripts.conservative_pe_pool import BAD_DATA, standard_scores

ID = "gemini-direct-high"
MODEL = "gemini-3.6-flash"
OUTPUT = 8192
TIMEOUT = 180
# One request per full minute including the first request in a new sweep.
TOKENS = pe.MAX_PROMPT_BYTES + pe.CHAT_OVERHEAD_TOKENS + OUTPUT


@dataclass(frozen=True)
class Grant:
    row: dict
    expires: int
    scores: dict = field(repr=False)

    def current(self, stamp, *, wait=0):
        return stamp.timestamp() + wait + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS < self.expires


def grant(env, rows, state, stamp, *, reserved=False):
    """Recheck *after* publishing each reservation. Never add LHS and RHS
    allowances: every attempt since the snapshot reduces its remaining amount.
    """
    key = env.get("GEMINI_API_KEY", "")
    raw = env.get("CONSERVATIVE_PE_PROJECT_REVIEW", "")
    if not key.strip() or not raw:
        return None
    try:
        doc = json.loads(raw, parse_constant=catalog.invalid, object_pairs_hook=catalog.unique)
        if (type(doc["version"]) is not int or doc["version"] != 1
                or doc["keySha256"] != sha256(key.encode()).hexdigest()
                or doc["model"] != MODEL or doc["effort"] != "high"
                or not all(doc[k] is True for k in ("projectChecked", "freeTier", "billingDisabled",
                                                    "dedicatedWindow", "noPaidFallback", "noOtherLimits"))
                or not all(type(doc[k]) is int and doc[k] >= 0 for k in (
                    "observedAt", "expires", "rpm", "tpm", "rpd", "remaining", "used", "ledgerAttempts"))
                or not (doc["rpm"] >= 1 and doc["tpm"] >= TOKENS and 1 <= doc["rpd"] <= 1000)
                or doc["used"] + doc["remaining"] != doc["rpd"] or not doc["remaining"]):
            return None

        observed, expires = doc["observedAt"], doc["expires"]
        if not observed <= stamp.timestamp() < expires <= observed + 86400:
            return None
        day = stamp.astimezone(pe.PACIFIC).date().isoformat()
        if (doc["pacificDay"] != day or datetime.fromtimestamp(observed, pe.PACIFIC).date().isoformat() != day
                or datetime.fromtimestamp(expires - 1, pe.PACIFIC).date().isoformat() != day):
            return None

        # rpd/remaining are observed for this project+model only. The local
        # ledger counts all HTTP attempts, even failed ones. No quota is
        # inferred from other models or extra credentials.
        start = doc["ledgerAttempts"]
        cap = min(doc["rpd"], start + doc["remaining"])
        row = dict(id=ID, type="gemini", base_url="https://generativelanguage.googleapis.com/v1beta",
                   model=MODEL, secret="GEMINI_API_KEY", daily_limit=cap, min_interval_seconds=60,
                   max_output_tokens=OUTPUT, thinking_level="HIGH", timeout_seconds=TIMEOUT,
                   counts_failed_requests=True)
        usage = pe.provider_usage(state, row, stamp)
        attempts = usage.get("attempts", usage["used"])
        if (not start <= attempts <= cap or (reserved and attempts <= start)
                or (not reserved and not pe.provider_available(state, row, stamp))):
            return None
        # The grant never authorizes another direct endpoint or a router
        # rating. Missing AA evidence means unranked, never a guessed score.
        standard = {k: v for k, v in rows.items() if k != "openrouter-free"}
        ratings = standard_scores(doc, {**standard, ID: row}, int(stamp.timestamp()))
        result = Grant(row, expires, ratings)
        return result if result.current(stamp, wait=0 if reserved else 60) else None
    except (OSError, *BAD_DATA):
        return None


def owner_window(env, state, stamp, mode):
    """A fresh, explicit owner confirmation, not an arbitrary grant document.

    After a 503 a fresh confirmation must match both gross and used counters.
    One reservation consumes the observation. The in-process grant is
    revalidated by grant() on every POST, with the ordinary durable counters.
    """
    confirmed = env.get("PROJECT_CONFIRMED", "0")
    observation = env.get("PROJECT_OBSERVATION", "")
    if confirmed == "0" and not observation:
        return None
    owner = env.get("GITHUB_REPOSITORY_OWNER")
    actor_id = env.get("GITHUB_ACTOR_ID", "")
    key = env.get("GEMINI_API_KEY", "")
    if (confirmed != "1" or not key.strip() or mode != "normal"
            or env.get("PROJECT_DELIVERY") != "0" or env.get("GITHUB_RUN_ATTEMPT") != "1"
            or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY") != "wudn9922/my-stock-screener"
            or owner != "wudn9922" or env.get("GITHUB_ACTOR") != owner
            or env.get("GITHUB_TRIGGERING_ACTOR") != owner or not re.fullmatch("[1-9][0-9]*", actor_id)
            or env.get("GITHUB_REPOSITORY_OWNER_ID") != actor_id):
        raise ValueError("Invalid project confirmation")
    match = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z) "
                         + re.escape(MODEL) + r" HIGH (?:0|RESUME-503 ([1-9]|1[0-9]))/(20) 0/(5) 0/(250000)", observation)
    if not match:
        raise ValueError("Unsupported project observation")
    observed = datetime.strptime(match[1], "%Y-%m-%dT%H:%MZ").replace(tzinfo=pe.UTC)
    used = int(match[2] or 0)
    rpd, rpm, tpm = map(int, match.groups()[2:])
    if used and stamp - observed > timedelta(minutes=30):
        raise ValueError("Resume requires a fresh quota observation")

    def midnight(tz):
        return (observed.astimezone(tz) + timedelta(days=1)).replace(hour=0, minute=0)

    expiry = min(observed + timedelta(hours=6), midnight(pe.PACIFIC), midnight(ZoneInfo("Asia/Taipei")))
    if not observed <= stamp < expiry:
        raise ValueError("Expired project observation")
    # Only the owner attests to project membership, tier, exclusivity and
    # absence of other limits. No fingerprint leaves the analysis process.
    proof = dict(version=1, keySha256=sha256(key.encode()).hexdigest(), model=MODEL, effort="high",
                 observedAt=int(observed.timestamp()), expires=int(expiry.timestamp()),
                 pacificDay=observed.astimezone(pe.PACIFIC).date().isoformat(),
                 projectChecked=True, freeTier=True, billingDisabled=True, dedicatedWindow=True,
                 noPaidFallback=True, noOtherLimits=True, rpm=rpm, tpm=tpm, rpd=rpd, used=used,
                 remaining=rpd - used, ledgerAttempts=used, standard=[])
    private = dict(GEMINI_API_KEY=key, CONSERVATIVE_PE_PROJECT_REVIEW=json.dumps(proof))
    checked = grant(private, {}, state, stamp)
    # Require exact agreement, never reset a window or infer that a 503 was
    # free. A new attempt (including a failed retry) invalidates this input.
    if not checked or state["day"] != stamp.astimezone(pe.UTC).date().isoformat():
        raise ValueError("Project window unavailable")
    usage = pe.provider_usage(state, checked.row, stamp)
    if (state["providers"].get(ID, 0) != used or usage["used"] != used
            or usage.get("attempts", 0) != used or bool(usage["tokens"]) != bool(used)):
        raise ValueError("Project usage does not match reservations")
    return private
