"""Build output is staged privately; only an approved delivery step sends LINE."""
import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import tempfile
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import requests

from line_messaging import resolve_line_recipient
from report_line_messages import split_line_text

TAIPEI = ZoneInfo("Asia/Taipei")
KINDS = ("daily", "dify")
LINE_ENDPOINT = "https://api.line.me/v2/bot/message/push"


def outbox(kind, env=None):
    env = os.environ if env is None else env
    target = env.get("ATLAS_LINE_OUTBOX")
    return Path(target) / f"{kind}.json" if target and kind in KINDS else None


def stage(kind, day, messages, *, env=None):
    """Never sends; the runner directory contains no credentials or recipient IDs."""
    dest = outbox(kind, env)
    if dest is None:
        return False
    if date.fromisoformat(day).isoformat() != day or not messages or len(messages) > 30:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent, delete=False) as target:
        json.dump({"version": 1, "kind": kind, "day": day, "messages": messages}, target, ensure_ascii=False)
    Path(target.name).replace(dest)
    return True


def stage_daily(day, parts, *, env=None):
    content = "\n\n".join(str(part).strip() for part in parts if part)
    return stage("daily", day, [{"type": "text", "text": text} for text in split_line_text(content)], env=env)


def delivery_day(env, now=None):
    today = (now or datetime.now(TAIPEI)).astimezone(TAIPEI).date().isoformat()
    if env.get("GITHUB_REF") != "refs/heads/main" or env.get("ATLAS_LINE_PUBLISHED") != "true":
        return None
    if env.get("ATLAS_LINE_EXPLICIT") == "true" and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return today
    slot = env.get("ATLAS_LINE_SLOT")
    if env.get("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch"} or not slot:
        return None
    try:
        timestamp = datetime.fromisoformat(slot)
    except ValueError:
        return None
    return timestamp.astimezone(TAIPEI).date().isoformat() if timestamp.tzinfo else None


def retry_key(kind, day, batch):
    return str(uuid5(NAMESPACE_URL, f"atlas:report-line:{kind}:{day}:{batch}"))


def accepted(response):
    return (200 <= response.status_code < 300
            or (response.status_code == 409 and bool(response.headers.get("x-line-accepted-request-id"))))


def publish(kind, env=None, *, now=None, session=None, resolve=None):
    """Use no credentials on preview/failed builds. A batch keeps its UUID on retry."""
    env = os.environ if env is None else env
    day = delivery_day(env, now=now)
    dest = outbox(kind, env)
    if not day or dest is None or not dest.is_file():
        return "skipped"
    try:
        bundle = json.loads(dest.read_text(encoding="utf-8"))
        messages = bundle["messages"]
        if (bundle["version"] != 1 or bundle["kind"] != kind or bundle["day"] != day
                or not isinstance(messages, list) or not 1 <= len(messages) <= 30
                or any(not isinstance(obj, dict) or obj.get("type") not in ("text", "flex", "image")
                       for obj in messages)):
            return "skipped"
        token = env.get("LINE_ACCESS_TOKEN", "").strip()
        account = env.get("LINE_USER_ID", "").strip()
        recipient = (resolve or resolve_line_recipient)(account) if token and account else None
        if not recipient:
            return "failed"
        http = requests if session is None else session
        for start in range(0, len(messages), 5):
            response = http.post(LINE_ENDPOINT, json={"to": recipient, "messages": messages[start:start + 5]},
                                 headers={"Authorization": f"Bearer {token}",
                                          "X-Line-Retry-Key": retry_key(kind, day, start // 5)},
                                 timeout=15, allow_redirects=False)
            if not accepted(response):
                print(f"⚠️ LINE 日報未獲接受：HTTP {response.status_code}")
                return "failed"
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"⚠️ LINE 日報傳送失敗：{type(exc).__name__}")
        return "failed"
    return "accepted"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=KINDS)
    args = parser.parse_args()
    result = publish(args.kind)
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"result={result}\n")
    print(f"LINE daily delivery: {result}")
    return 1 if result == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
