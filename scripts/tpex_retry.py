"""Bounded retries for public TPEx reads, never malformed payloads or rate limits."""
from time import sleep
from urllib.error import URLError
from urllib.parse import urlsplit


def transient(error, *, extra=(), retry_origin_5xx=False):
    status = getattr(error, "status", None) or getattr(error, "code", None)
    if status is not None:
        return isinstance(status, int) and (520 <= status <= 527 or (retry_origin_5xx and 500 <= status <= 504))
    cause = error.__cause__ or error
    if isinstance(cause, URLError):
        cause = cause.reason
    return isinstance(cause, (TimeoutError, ConnectionError, *extra))


def tpex_read(read, url, *, wait=sleep, delays=(2, 5), extra=(), allow_twse=False, retry_origin_5xx=False):
    allowed = ("www.tpex.org.tw", "openapi.twse.com.tw") if allow_twse else ("www.tpex.org.tw",)
    host = urlsplit(url).hostname
    if host not in allowed:
        return read(url)
    label = "TWSE" if host == "openapi.twse.com.tw" else "TPEx"
    for attempt in range(len(delays)+1):
        try:
            return read(url)
        except Exception as exc:
            if not transient(exc, extra=extra, retry_origin_5xx=retry_origin_5xx) or attempt == len(delays):
                raise
            print(f"::warning::{label} public read interrupted ({type(exc).__name__}); "
                  f"retry {attempt+1}/{len(delays)} in {delays[attempt]} seconds")
            wait(delays[attempt])
