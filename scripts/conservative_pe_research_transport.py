"""Bounded, non-proxy HTTPS reads with verified public DNS pinned through TLS."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit, urlunsplit

AGENT = "AtlasPublicEvidence"
MAX_BYTES = 512 * 1024
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
BEARER = re.compile(r"tvly-[A-Za-z0-9_-]{12,180}")


class ResearchUnavailable(ValueError):
    """No verifiable permitted research; retain the caller's existing evidence."""


def public_url(raw: str) -> str:
    if (not isinstance(raw, str) or len(raw) > 2048 or not raw.startswith("https://")
            or re.search(r"[\s\x00-\x1f\x7f\\]", raw)):
        raise ResearchUnavailable("invalid HTTPS research link")
    try:
        url = urlsplit(raw)
        host = (url.hostname or "").encode("idna").decode("ascii").lower()
        labels = host.split(".")
        if (not re.fullmatch(r"[a-zA-Z0-9.-]+(?::443)?", url.netloc)
                or url.port not in (None, 443) or len(host) > 253 or len(labels) < 2
                or not any(char.isalpha() for char in labels[-1])
                or labels[-1] in {"local", "localhost", "internal", "onion", "home", "test", "invalid"}
                or not all(HOST_LABEL.fullmatch(label) for label in labels)
                or re.search(r"%(?![0-9a-fA-F]{2})|%0[0-9a-fA-F]|%1[0-9a-fA-F]|%7f", raw, re.I)):
            raise ValueError
        path = quote(url.path or "/", safe="/~!$&'()*+,;=:@%")
        query = quote(url.query, safe="/~!$&'()*+,;=:@%?")
        return urlunsplit(("https", host, path, query, ""))
    except (ValueError, UnicodeError):
        raise ResearchUnavailable("untrusted research URL") from None


def public_ip(values) -> str:
    """Reject the entire answer if any address is private or non-unicast."""
    addresses = [ipaddress.ip_address(value) for value in values]
    nat64 = ipaddress.ip_network("64:ff9b::/96")
    for ip in addresses:
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or (ip.version == 6 and (ip.ipv4_mapped or ip.teredo or ip.sixtofour or ip in nat64))):
            raise ResearchUnavailable("nonpublic research destination")
    if not addresses:
        raise ResearchUnavailable("missing research DNS")
    return str(min(addresses, key=lambda ip: (ip.version, int(ip))))


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    data: bytes


class PinnedHttps:
    def __init__(self, *, runner=subprocess.run, clock=time.monotonic):
        self.runner, self.clock = runner, clock

    def remaining(self, deadline):
        left = deadline - self.clock()
        if left <= 0:
            raise ResearchUnavailable("research deadline reached")
        return left

    def get(self, url, *, deadline, token=None, payload=None) -> Response:
        link = public_url(url)
        host = urlsplit(link).hostname
        # Vendor credentials are never attached to publisher URLs or redirects.
        if (token is not None or payload is not None) and (host != "api.tavily.com"
                or link not in {"https://api.tavily.com/search", "https://api.tavily.com/usage"}
                or not isinstance(token, str) or not BEARER.fullmatch(token)):
            raise ResearchUnavailable("untrusted research authentication target")
        try:
            resolver = self.runner([sys.executable, "-c", "import json,socket,sys;print(json.dumps("
                                    "sorted({x[4][0] for x in socket.getaddrinfo(sys.argv[1],443,"
                                    "type=socket.SOCK_STREAM)})))", host], check=True, capture_output=True,
                                   timeout=self.remaining(deadline))
            address = public_ip(json.loads(resolver.stdout))
            if ":" in address:
                address = "[" + address + "]"
            with tempfile.TemporaryDirectory() as folder:
                directory = Path(folder)
                headers_path, bytes_path = directory / "headers", directory / "body"
                command = ["curl", "--disable", "--silent", "--show-error", "--noproxy", "*",
                           "--proto", "=https", "--tlsv1.2", "--resolve", f"{host}:443:{address}",
                           "--max-filesize", str(MAX_BYTES), "--max-time", str(self.remaining(deadline)),
                           "--dump-header", str(headers_path), "--output", str(bytes_path),
                           "--write-out", "%{http_code}", "--user-agent", AGENT,
                           "--header", "Accept-Encoding: identity"]
                stdin = None
                if token:
                    stdin = f"Authorization: Bearer {token}\n".encode()
                    command += ["--header", "@-"]
                if payload is not None:
                    payload_file = directory / "payload"
                    payload_file.write_bytes(json.dumps(payload).encode())
                    command += ["--header", "Content-Type: application/json",
                                "--data-binary", "@" + str(payload_file)]
                result = self.runner(command + ["--", link], input=stdin, capture_output=True,
                                     check=True, timeout=self.remaining(deadline))
                self.remaining(deadline)
                if headers_path.stat().st_size > 65536 or bytes_path.stat().st_size > MAX_BYTES:
                    raise ResearchUnavailable("oversized research answer")
                lines = headers_path.read_text(encoding="iso-8859-1").strip().splitlines()
                headers = {}
                for line in lines:
                    if line.startswith("HTTP/"):
                        headers = {}
                    elif ":" in line:
                        key, value = line.split(":", 1)
                        key = key.lower()
                        if key in headers and key in {"location", "content-type", "content-encoding"}:
                            raise ResearchUnavailable("ambiguous research headers")
                        headers[key] = ", ".join(filter(None, (headers.get(key), value.strip())))
                if headers.get("content-encoding", "").lower() not in {"", "identity"}:
                    raise ResearchUnavailable("encoded research answer not allowed")
                return Response(int(result.stdout), headers, bytes_path.read_bytes())
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            raise ResearchUnavailable("bounded HTTPS research unavailable") from None
