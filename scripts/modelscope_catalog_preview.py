"""Read-only ModelScope catalog check; never send a completion request."""
from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

CATALOG = "https://api-inference.modelscope.cn/v1/models"
TARGET = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
MAX_BYTES = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check(token, opener=None):
    if not token:
        return "Token not configured", False
    opener = opener or build_opener(NoRedirect()).open
    request = Request(CATALOG, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, method="GET")
    try:
        with opener(request, timeout=15) as response:
            raw = response.read(MAX_BYTES + 1)
    except HTTPError as exc:
        with exc:
            return f"Catalog unavailable (HTTP {exc.code})", False
    except (URLError, OSError, ValueError):
        return "Catalog request failed", False

    if len(raw) > MAX_BYTES:
        return "Catalog response too large", False
    try:
        document = json.loads(raw)
    except (UnicodeError, ValueError):
        return "Invalid catalog JSON", False
    rows = document.get("data") if isinstance(document, dict) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in rows
    ):
        return "Unexpected catalog format", False
    if any(row["id"] == TARGET for row in rows):
        return "Exact model listed for this token", True
    return "Exact model not listed in the returned catalog", False


def main():
    result, found = check(os.environ.get("MODELSCOPE_API_TOKEN"))
    summary = f"### ModelScope catalog preview\n\n- Model: `{TARGET}`\n- Result: {result}\n"
    summary += "- Catalog availability only; price, quota, and inference were not verified. No inference request was sent.\n"
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as file:
            file.write(summary)
    print(summary)
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
