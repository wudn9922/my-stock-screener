"""Bounded retries for public TPEx reads, never malformed payloads or rate limits."""
from time import sleep
from urllib.error import URLError
from urllib.parse import urlsplit


def transient(error):
    status = getattr(error, "status", None) or getattr(error, "code", None)
    if status is not None:
        return isinstance(status, int) and 520 <= status <= 527
    cause = error.__cause__ or error
    if isinstance(cause, URLError):
        cause = cause.reason
    return isinstance(cause, (TimeoutError, ConnectionError))


def tpex_read(read, url, *, wait=sleep, delays=(2, 5)):
    if urlsplit(url).hostname != "www.tpex.org.tw":
        return read(url)
    for attempt in range(len(delays)+1):
        try:
            return read(url)
        except Exception as exc:
            if not transient(exc) or attempt == len(delays):
                raise
            print(f"::warning::TPEx public read interrupted ({type(exc).__name__}); "
                  f"retry {attempt+1}/{len(delays)} in {delays[attempt]} seconds")
            wait(delays[attempt])
