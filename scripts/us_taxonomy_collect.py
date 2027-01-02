"""Use only spare capacity in the existing SEC IPO/listed-class lane; no requests in universe builds."""
import json
import time
from urllib.error import HTTPError

from scripts import us_listed_equity as eq
from scripts import us_taxonomy as tax

# The old listing sweep reads one mapping plus at most 4 requests x 8 issuers.
# Classification borrows unused requests only, never preempts listing checks.
LANE_REQUEST_CAP = 1 + 4 * eq.MAX_ISSUERS
EXTRA_CAP = 5  # inclusive of the directory request when not already downloaded
FRESH_DAYS = 21


class Budget:
    def __init__(self, get):
        self.get, self.count, self.mapping, self.stopped = get, 0, None, False

    def __call__(self, url, limit, deadline):
        if url == eq.MAPPING and self.mapping is not None:
            return self.mapping
        if self.stopped or self.count >= LANE_REQUEST_CAP:
            raise TimeoutError("SEC budget exhausted")
        self.count += 1
        try:
            raw = self.get(url, limit, deadline)
        except (OSError, ValueError) as exc:
            if not isinstance(exc, HTTPError) or exc.code != 404:
                self.stopped = True
            raise
        if url == eq.MAPPING:
            self.mapping = raw
        return raw


def refresh(state, targets, today, get, deadline, log=print, prior=None):
    if not targets or state.get("taxonomyDay") == today or get.stopped or time.monotonic() >= deadline:
        return
    start = get.count
    state["taxonomyDay"] = today
    try:
        directory = tax.directory_bindings(json.loads(get(eq.MAPPING, 1_500_000, deadline)))
        if len(directory) < 5_000 or not all(sum(v == ex for _, v in directory.values()) >= 1_000
                                             for ex in ("NYSE", "NASDAQ")):
            return  # absent bindings in a truncated response cannot revoke known data
        cache = state.setdefault(tax.CACHE_KEY, {})
        attempts = state.setdefault("taxonomyAttempts", {})
        for key in list(cache):
            if key not in targets:
                del cache[key]
                attempts.pop(key, None)
        for s, name in targets.items():
            cik = directory.get(s, (None, None))[0]
            # After runner-cache eviction, carry the published receipt only when
            # today's SEC binding and current listing name still corroborate it.
            old = cache.get(s)
            if not old:
                published = ((prior or {}).get(s) or {}).get("evidence") or {}
                old = cache[s] = (dict(published) if published.get("cik") == cik and
                                  published.get("name") == name else {})
            if cik != old.get("cik") or name != old.get("name"):
                cache[s] = {"name": name, "cik": cik,
                            "reason": "unchecked-submissions" if cik else "no-unique-sec-listing"}
                attempts.pop(s, None)
            elif "peers" in old:
                old["peers"] = [p for p in old["peers"] if directory.get(p, (None,))[0] == cik]
        ciks = {}
        for s in targets:
            if cache[s].get("cik") and eq.age(cache[s].get("checked"), today) >= FRESH_DAYS:
                ciks.setdefault(cache[s]["cik"], []).append(s)
        for cik, symbols in sorted(ciks.items(), key=lambda item: (min(attempts.get(s, "") for s in item[1]), item[0])):
            if get.count - start >= EXTRA_CAP or get.count >= LANE_REQUEST_CAP or time.monotonic() >= deadline:
                break
            for s in symbols:
                attempts[s] = today
            sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik}.json", 4_000_000, deadline))
            for s in symbols:
                cache[s] = tax.checked_receipt(s, targets[s], cik, sub, directory, today)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log(f"SEC classification evidence stopped ({type(exc).__name__}); retaining confirmed receipts.")
