"""Eligibility for recent domestic US quarterly comparisons, not archive retention."""
from datetime import date


def quarter_observation(document):
    q = (document.get("quarterly") or {})
    dates = q.get("end") or []
    if not dates:
        return None, None
    actual = q.get("secEnd") or []
    return (actual[-1] if actual and actual[-1] else dates[-1], (q.get("fq") or [None])[-1])


def domestic_quarter_stale(document, today):
    if (document.get("market") != "US" or document.get("foreignReporter")
            or "foreign-filer" in ((document.get("quality") or {}).get("issues") or [])):
        return False
    end, fq = quarter_observation(document)
    if not end:
        return False
    try:
        age = (today - date.fromisoformat(end)).days
    except (TypeError, ValueError):
        return True
    # One 13-week cycle + filing delay and buffer. An annual Q4 10-K can
    # take 90 days, so only the preceding Q3 gets the longer allowance.
    return age < 0 or age > (195 if fq in (None, 3) else 153)
