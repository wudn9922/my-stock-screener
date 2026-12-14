"""Short-lived private project attestation for a single standard free-tier route.

Google publishes model availability, but not this project's remaining quota:
https://aistudio.google.com/docs/pricing#gemini-3.6-flash
https://aistudio.google.com/docs/thinking#thinking-levels
https://aistudio.google.com/docs/rate-limits

CONSERVATIVE_PE_PROJECT_REVIEW is an operator's *private*, independently
reviewed AI Studio project quota snapshot. It is not a billing credential.
Check the key's project, tier, billing and usage against the local ledger;
do not issue one if another client/project key uses this model during the grant.
Renew in the same secret, never via a dispatch input, at most one Pacific day.
"""
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
import json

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
