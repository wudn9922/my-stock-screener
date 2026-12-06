"""Bounded, read-only HTTP GETs for public data. Decoding and fallbacks stay with callers."""
from http.client import IncompleteRead
import math
import socket
import time
from urllib.error import HTTPError, URLError
from urllib import request


class ResponseTooLarge(ValueError):
    """The server body exceeded the limit supplied by the caller."""


_TRANSIENT_STATUS = frozenset({408, 500, 502, 503, 504})


def _transient(error):
    if isinstance(error, HTTPError):
        # In particular, do not retry supplier rate limiting or access refusals.
        return error.code in _TRANSIENT_STATUS
    reason = error.reason if isinstance(error, URLError) else error
    return (isinstance(reason, (TimeoutError, ConnectionError, IncompleteRead))
            or isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)


def get_bytes(url, *, timeout, max_bytes, user_agent=None, headers=None, retries=0,
              opener=None, sleep=None):
    """Return exact response bytes, or raise the underlying transport/HTTP error.

    timeout is the per-attempt urllib socket timeout. retries is the number of
    additional attempts (0–2); it never changes a caller's existing attempt
    policy unless enabled explicitly. None for user_agent keeps urllib's default
    (or any User-Agent in headers). URLs and response bodies are not logged.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("HTTP timeout must be finite and positive")
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("HTTP response limit must be a positive byte count")
    if type(retries) is not int or not 0 <= retries <= 2:
        raise ValueError("HTTP retries must be between 0 and 2")
    headers = dict(headers or {})
    if user_agent is not None:
        headers = {key: value for key, value in headers.items() if key.lower() != "user-agent"}
        headers["User-Agent"] = user_agent
    open_url = request.urlopen if opener is None else opener
    pause = time.sleep if sleep is None else sleep
    for attempt in range(retries + 1):
        try:
            with open_url(request.Request(url, headers=headers, method="GET"), timeout=timeout) as response:
                expected = getattr(response, "length", None)
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise ResponseTooLarge(f"HTTP response exceeds {max_bytes} bytes")
                # HTTPResponse.read(n) does not raise on a fixed-size truncated body like
                # read() does. Keep that rejection even when the remaining JSON could parse.
                if isinstance(expected, int) and len(body) < expected:
                    raise IncompleteRead(body, expected - len(body))
                return body
        except (OSError, IncompleteRead) as error:
            if attempt == retries or not _transient(error):
                raise
            if isinstance(error, HTTPError):
                error.close()
            pause(0.25 * 2**attempt)
