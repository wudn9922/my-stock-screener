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
REPORT_PATH = Path("docs/report/latest.json")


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


def slot_day(raw):
    try:
        timestamp = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(TAIPEI).date() if timestamp.tzinfo else None


def intended_day(env=None, now=None):
    env = os.environ if env is None else env
    return slot_day(env.get("ATLAS_LINE_SLOT")) or (now or datetime.now(TAIPEI)).astimezone(TAIPEI).date()


def delivery_day(env, now=None):
    today = intended_day({}, now)
    if env.get("GITHUB_REF") != "refs/heads/main" or env.get("ATLAS_LINE_PUBLISHED") != "true":
        return None
    event = env.get("GITHUB_EVENT_NAME")
    if event not in {"schedule", "workflow_dispatch"}:
        return None
    if env.get("ATLAS_LINE_SLOT"):
        # A missed prior-date slot cannot become today's notice; the provider's
        # retry receipt also expires after 24h. An explicit opt-in is not a bypass.
        return today.isoformat() if slot_day(env["ATLAS_LINE_SLOT"]) == today else None
    return today.isoformat() if event == "workflow_dispatch" and env.get("ATLAS_LINE_EXPLICIT") == "true" else None


def date_marker(value):
    if not isinstance(value, str):
        return None
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def market_dates(document):
    """The accepted data session, not the generatedAt timestamp or today."""
    coverage = document.get("scanCoverage")
    if isinstance(coverage, dict):
        result = {}
        for market in ("TW", "US"):
            entry = coverage.get(market)
            day = date_marker(entry.get("asOf")) if isinstance(entry, dict) else None
            if day:
                result[market] = day
        return result
    return {"report": day} if (day := date_marker(document.get("reportDate"))) else {}


def read_market_dates(path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {}
    return market_dates(payload)


def record_baseline(env=None, report_path=REPORT_PATH):
    dest = outbox("daily", env)
    if dest is None:
        return
    baseline = dest.with_name("baseline.json")
    try:
        dates = read_market_dates(report_path) or None
    except FileNotFoundError:
        dates = {}
    except (OSError, ValueError):
        dates = None
    baseline.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    baseline.write_text(json.dumps(dates), encoding="utf-8")


def latest_has_new_session(dest, report_path=REPORT_PATH):
    try:
        prior = json.loads(dest.with_name("baseline.json").read_text(encoding="utf-8"))
        current = read_market_dates(report_path)
        if not isinstance(prior, dict) or not current:
            return False
        if not prior:
            return True  # first valid publication
        if prior.keys() != current.keys():
            return max(current.values()) > max(prior.values())
        return (all(current[key] >= prior[key] for key in prior)
                and any(current[key] > prior[key] for key in prior))
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def retry_key(kind, day, batch):
    return str(uuid5(NAMESPACE_URL, f"atlas:report-line:{kind}:{day}:{batch}"))


def accepted(response):
    return (200 <= response.status_code < 300
            or (response.status_code == 409 and bool(response.headers.get("x-line-accepted-request-id"))))


def publish(kind, env=None, *, now=None, session=None, resolve=None, report_path=REPORT_PATH):
    """Use no credentials on preview/failed builds. A batch keeps its UUID on retry."""
    env = os.environ if env is None else env
    day = delivery_day(env, now=now)
    dest = outbox(kind, env)
    if not day or dest is None or not dest.is_file():
        return "skipped"
    if kind == "daily" and not latest_has_new_session(dest, report_path):
        print("ℹ️ 每日 LINE 通知略過：沒有新的台／美交易資料日。")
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
    parser.add_argument("kind", choices=(*KINDS, "baseline"))
    args = parser.parse_args()
    if args.kind == "baseline":
        record_baseline()
        return 0
    result = publish(args.kind)
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"result={result}\n")
    print(f"LINE daily delivery: {result}")
    return 1 if result == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
