"""Build output is staged privately; only an approved delivery step sends LINE."""
import argparse
from datetime import date, datetime, timedelta
import json
import os
import re
from pathlib import Path
import tempfile
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import requests

from line_messaging import resolve_line_recipient
from report_line_messages import build_line_messages, split_line_text
from . import report_line_bundle as daily_bundle
from .report_line_receipts import (
    REPLAY_WINDOW, ReceiptError, fingerprint, read_history, recipient_secret, seal, unseal,
)
from .scheduled_workflow_guard import DAILY, EARLY_DISPATCH, github_request, parse_timestamp

TAIPEI = ZoneInfo("Asia/Taipei")
KINDS = ("daily",)
STAGED = (*KINDS, "news-part")
LINE_ENDPOINT = "https://api.line.me/v2/bot/message/push"
REPORT_PATH = Path("docs/report/latest.json")


def outbox(kind, env=None):
    env = os.environ if env is None else env
    target = env.get("ATLAS_LINE_OUTBOX")
    return Path(target) / f"{kind}.json" if target and kind in STAGED else None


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
    parts = [{"type": "text", "text": text} for text in split_line_text(content)]
    # Even oversized source reports get one capped delivery, not a missing outbox.
    return stage("daily", day, daily_bundle.combine(parts) if len(parts) > 30 else parts, env=env)


def stage_news(day, text, image_urls, *, env=None):
    if not isinstance(text, str) or not text.strip() or not image_urls:
        return False
    # Anything beyond these five chunks can never fit beside even one daily object.
    # combine() will replace screenshots with the website link before truncating.
    text = daily_bundle.prefix(text, daily_bundle.TEXT_UNITS * daily_bundle.MAX_OBJECTS)
    return stage("news-part", day, build_line_messages(text, image_urls, as_flex=True), env=env)


def current_bundle(env):
    bundle = read_bundle("daily", outbox("daily", env))
    origin = outbox("news-part", env)
    news = None
    if origin and origin.is_file():
        try:
            candidate = read_bundle("news-part", origin)
            if candidate["day"] == bundle["day"]:
                news = candidate["messages"]
            messages = daily_bundle.combine(bundle["messages"], news)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            messages = daily_bundle.combine(bundle["messages"])
    else:
        messages = daily_bundle.combine(bundle["messages"])
    return {**bundle, "messages": messages}


def freeze_intent(run, attempt, day, current, now, bundle, key, env):
    if env.get("ATLAS_LINE_USE_ENVELOPE") == "true":
        daily_bundle.save_frozen(Path(env["ATLAS_LINE_OUTBOX"]) / daily_bundle.FILE, bundle, key)
    return intent(run, attempt, day, current, now, bundle, key)


def slot_day(raw):
    try:
        timestamp = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(TAIPEI).date() if timestamp.tzinfo else None


def intended_day(env=None, now=None):
    env = os.environ if env is None else env
    return slot_day(env.get("ATLAS_LINE_SLOT")) or (now or datetime.now(TAIPEI)).astimezone(TAIPEI).date()


def manual(env):
    return (env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("ATLAS_LINE_EXPLICIT") == "true" and not env.get("ATLAS_LINE_SLOT"))


def owner_dispatch(env):
    repository = env.get("GITHUB_REPOSITORY", "")
    actor = env.get("GITHUB_ACTOR", "").casefold()
    trigger = env.get("GITHUB_TRIGGERING_ACTOR", actor).casefold()
    return (env.get("GITHUB_REF") == "refs/heads/main" and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            and repository.split("/")[0].casefold() == actor == trigger)


def delivery_day(env, now=None):
    now = now or datetime.now(TAIPEI)
    if env.get("GITHUB_REF") != "refs/heads/main" or env.get("ATLAS_LINE_PUBLISHED") != "true":
        return None
    event = env.get("GITHUB_EVENT_NAME")
    if event not in {"schedule", "workflow_dispatch"}:
        return None
    if env.get("ATLAS_LINE_SLOT"):
        try:
            slot = parse_timestamp(env["ATLAS_LINE_SLOT"])
            lead = EARLY_DISPATCH if event == "workflow_dispatch" else timedelta(0)
            # The same clock drives the actual Sunday–Friday 16:47 Taipei
            # deliveries and the 17:00 external dispatch. Midnight is not
            # a boundary. Friday's next LINE slot is Sunday, not Saturday.
            if slot <= now + lead and DAILY.containing_slot(max(now, slot)) == slot:
                return slot.astimezone(TAIPEI).date().isoformat()
        except (TypeError, ValueError):
            pass
        return None
    if manual(env) and owner_dispatch(env):
        return now.astimezone(TAIPEI).date().isoformat()
    return None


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
    updates = payload.get("marketUpdates")
    if isinstance(updates, dict):
        retained = [market for market in ("TW", "US")
                    if isinstance(updates.get(market), dict) and updates[market].get("status") == "retained"]
        if retained:
            # The raw daily outbox is a mixed scan. A partial publication
            # replaces a rejected market on disk, not inside that outbox.
            # Never substitute yesterday's mixed text or sign delivery of
            # rejected market content. The healthy publication stays intact.
            raise ReceiptError(f"{'/'.join(retained)} was retained; the original mixed LINE report was not sent")
    return market_dates(payload)


def latest_has_new_session(prior, current):
    if not current or not prior:
        return False
    if prior.keys() != current.keys():
        # Maps of different shapes cannot establish that each market retained
        # or advanced its actual session. Compare only like-for-like evidence.
        raise ReceiptError("market session shape differs from the last successful LINE receipt")
    if any(current[key] < prior[key] for key in prior):
        raise ReceiptError("published market sessions would regress a successful LINE receipt")
    return any(current[key] > prior[key] for key in prior)


def retry_key(kind, scope, batch):
    """Stable per original attempt: a retry reuses it, a different intent never does."""
    return str(uuid5(NAMESPACE_URL, f"atlas:report-line:{kind}:{scope}:{batch}"))


def accepted(response):
    return (200 <= response.status_code < 300
            or (response.status_code == 409 and bool(response.headers.get("x-line-accepted-request-id"))))


def authorization(env, resolve):
    token = env.get("LINE_ACCESS_TOKEN", "").strip()
    account = env.get("LINE_USER_ID", "").strip()
    recipient = (resolve or resolve_line_recipient)(account) if token and account else None
    if not recipient:
        raise ReceiptError("configured LINE recipient could not be verified")
    return token, recipient, recipient_secret(token, env.get("GITHUB_REPOSITORY", ""), account, recipient)


def read_bundle(kind, dest):
    if dest is None or not dest.is_file():
        raise ReceiptError("the published run did not stage a LINE bundle")
    bundle = json.loads(dest.read_text(encoding="utf-8"))
    messages = bundle["messages"]
    if (bundle["version"] != 1 or bundle["kind"] != kind
            or date_marker(bundle["day"]) is None
            or not isinstance(messages, list) or not 1 <= len(messages) <= 30
            or any(not isinstance(obj, dict) or obj.get("type") not in ("text", "flex", "image")
                   for obj in messages)):
        raise ReceiptError("invalid staged LINE bundle")
    return bundle


def prepare(env, *, now, resolve=None, fetch=None, report_path=REPORT_PATH):
    """Return an intent for this completed publication or a trusted original retry."""
    seed = env.get("ATLAS_LINE_RECEIPT_SEED", "").strip()
    if seed:
        if not owner_dispatch(env) or manual(env) or env.get("ATLAS_LINE_SLOT"):
            raise ReceiptError("receipt migration requires the repository owner's separate manual dispatch")
    else:
        if not env.get("ATLAS_LINE_SLOT") and not manual(env):
            return "skipped", ""
        if not delivery_day(env, now):
            raise ReceiptError("publication, owner or scheduled LINE window could not be verified")
        current = read_market_dates(report_path)
        if not current:
            raise ReceiptError("publication has no verifiable market sessions")
    _, _, key = authorization(env, resolve)
    repo = env["GITHUB_REPOSITORY"]
    run, attempt = int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])
    fetch = fetch or github_request(repo, env.get("GH_TOKEN"))
    last, pending, claims = read_history(fetch, repository=repo, key=key, now=now, run_id=run, attempt=attempt,
                                         seeding=bool(seed))
    if seed:
        if last or pending:
            raise ReceiptError("receipt migration cannot replace an existing LINE receipt or unresolved attempt")
        match = re.fullmatch(r"TW=(\d{4}-\d{2}-\d{2}),US=(\d{4}-\d{2}-\d{2})", seed)
        today = now.astimezone(TAIPEI).date()
        if not match or any(date_marker(d) is None or not 0 <= (today - date.fromisoformat(d)).days <= 14
                            for d in match.groups()):
            raise ReceiptError("enter the recent, personally verified last LINE market dates as TW=YYYY-MM-DD,US=YYYY-MM-DD")
        dates = dict(zip(("TW", "US"), match.groups(), strict=True))
        # Receipts from before a token change cannot prove a delivery, but they can stop a mistyped seed
        # from sending the same sessions twice.
        if any(dates.get(market, "9") < day for claim in claims for market, day in claim[4].items()):
            raise ReceiptError("the entered dates are older than a LINE report already accepted before the token or "
                               "recipient changed; enter the last LINE market dates actually received")
        return "seed", seal(["s", run, attempt, today.isoformat(), dates, int(now.timestamp()), ""], key)

    live = pending is not None and replayable(pending, now)
    # The newest unresolved attempt may have reached LINE; never send the same
    # sessions again outside its retry key. Otherwise compare with the last
    # receipt LINE accepted, never with what was merely published (Saturday).
    baseline = pending or last
    if baseline and baseline[0] == "s" and any(claim[3] == delivery_day(env, now) for claim in claims):
        # A daily report was already accepted today under the previous token or recipient.
        return "already-accepted" if manual(env) else "skipped", ""
    if manual(env):
        if live:
            # Do not check whether the session is new, but never change which
            # published session, recipient, message contents or UUID are retried.
            if env.get("ATLAS_LINE_USE_ENVELOPE") == "true":
                if pending[4] != current:
                    raise ReceiptError("published sessions differ from the original attempt")
                if env.get("GITHUB_OUTPUT"):
                    with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                        output.write(f"original_run={pending[1]}\noriginal_attempt={pending[2]}\n")
            else:
                ensure_replay(pending, current, current_bundle(env)["messages"], key, now)
            return "retry", seal(pending, key)
        if baseline and baseline[4] == current:
            if pending:
                raise ReceiptError("original LINE attempt is outside the safe retry-key window; "
                                   "it may have been delivered, so the same sessions are not resent")
            return "already-accepted", ""
        if baseline and any(current.get(market, "9") < day for market, day in baseline[4].items()):
            raise ReceiptError("published market sessions would regress a successful LINE receipt")
        if baseline and baseline[0] != "s" and baseline[3] == delivery_day(env, now):
            return "already-accepted" if baseline[0] == "a" else "skipped", ""
        # The owner explicitly asked: no new-session requirement. A fresh
        # intent has its own retry keys, so it can never collide with another.
        bundle = current_bundle(env)
        return "ready", freeze_intent(run, attempt, bundle["day"], current, now, bundle, key, env)

    if not baseline:
        raise ReceiptError("no verified prior LINE receipt; an owner-confirmed migration is required")
    if not latest_has_new_session(baseline[4], current):
        if live:
            raise ReceiptError("an earlier LINE attempt is unresolved; use the explicit daily LINE retry")
        return "skipped", ""
    day = delivery_day(env, now)
    if baseline[0] != "s" and baseline[3] == day:
        return "skipped", ""
    bundle = current_bundle(env)
    if bundle["day"] != day:
        raise ReceiptError("the staged LINE bundle is not for the scheduled slot")
    return "ready", freeze_intent(run, attempt, day, current, now, bundle, key, env)


def intent(run, attempt, day, dates, now, bundle, key):
    return seal(["i", run, attempt, day, dates, int(now.timestamp()), fingerprint(bundle["messages"], key)], key)


def replayable(record, now):
    return 0 <= now.timestamp() - record[5] < REPLAY_WINDOW.total_seconds()


def ensure_replay(record, dates, messages, key, now):
    if not replayable(record, now):
        raise ReceiptError("original LINE attempt is outside the safe retry-key window")
    if dates != record[4] or fingerprint(messages, key) != record[6]:
        raise ReceiptError("published sessions or ordered LINE payload differ from the original attempt")


def send_parts(kind, scope, messages, token, recipient, http, *, check_window=None):
    if kind != "daily" or not 1 <= len(messages) <= daily_bundle.MAX_OBJECTS:
        raise ReceiptError("only one daily LINE push of up to five objects is permitted")
    if check_window:
        check_window()
    response = http.post(LINE_ENDPOINT, json={"to": recipient, "messages": messages},
                         headers={"Authorization": f"Bearer {token}", "X-Line-Retry-Key": retry_key(kind, scope, 0)},
                         timeout=15, allow_redirects=False)
    if not accepted(response):
        raise ReceiptError(f"LINE did not accept the batch (HTTP {response.status_code})")


def publish(kind, env=None, *, now=None, session=None, resolve=None, report_path=REPORT_PATH):
    """No send without publication plus a durably recorded original daily intent."""
    env = os.environ if env is None else env
    clock = (lambda: now) if now is not None else (lambda: datetime.now(TAIPEI))
    day = delivery_day(env, clock())
    if day is None:
        raise ReceiptError("publication, owner or scheduled LINE window could not be verified")
    if kind != "daily":
        raise ReceiptError("standalone news LINE delivery is disabled")
    dates = read_market_dates(report_path)
    token, recipient, key = authorization(env, resolve)
    if env.get("ATLAS_LINE_USE_ENVELOPE") == "true":
        bundle = daily_bundle.restore_frozen(Path(env["ATLAS_LINE_OUTBOX"]) / daily_bundle.FILE, key)
    else:
        bundle = current_bundle(env)
    messages = bundle["messages"]
    http = requests if session is None else session
    if env.get("ATLAS_LINE_INTENT_RECORDED") != "true":
        raise ReceiptError("original LINE intent was not durably recorded")
    record = unseal(env.get("ATLAS_LINE_INTENT", ""), key)
    if record[0] != "i":
        raise ReceiptError("the recorded LINE marker is not an intent")
    if not manual(env) and (record[1:3] != [int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])]
                            or record[3] != day or bundle["day"] != day):
        raise ReceiptError("LINE intent is not for this scheduled delivery attempt")

    def check_window():
        ensure_replay(record, dates, messages, key, clock())
        if not manual(env) and delivery_day(env, clock()) != day:
            raise ReceiptError("the next expected LINE delivery window has started")

    scope = f"{record[3]}:{record[1]}:{record[2]}"  # original day, run and attempt
    send_parts(kind, scope, messages, token, recipient, http, check_window=check_window)
    return "accepted", seal(["a", *record[1:]], key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=(*KINDS, "prepare"))
    args = parser.parse_args()
    reason = ""
    try:
        result, marker = (prepare(os.environ, now=datetime.now(TAIPEI)) if args.kind == "prepare"
                          else publish(args.kind))
    except ReceiptError as error:
        reason = str(error)
        print(f"::warning::Atlas LINE {args.kind}: {reason}")
        result, marker = "failed", ""
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError) as error:
        # Never print responses, exception arguments, provider tokens or account IDs.
        reason = f"could not verify delivery ({type(error).__name__})"
        print(f"::warning::Atlas LINE {args.kind}: {reason}")
        result, marker = "failed", ""
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write(f"result={result}\n")
            if marker:
                output.write(f"marker={marker}\n")
            if reason:
                output.write(f"reason={reason}\n")
    print(f"LINE {args.kind} delivery: {result}")
    return 1 if result == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
