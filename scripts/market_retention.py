"""Carry independently verified published markets, never blend partial observations."""
from datetime import date, datetime
import json
from pathlib import Path


class InsufficientCoverage(ValueError):
    """Only a known coverage failure is recoverable, never arbitrary errors."""


def retained(key, old, generated, checked, detail):
    """Preserve the original calculation time across consecutive partial runs."""
    day = date.fromisoformat(old["asOf"])
    stamp = (old.get("update") or {}).get("generatedAt") or generated
    built = datetime.fromisoformat(stamp)
    if day.isoformat() != old["asOf"] or day > built.date() or built > datetime.fromisoformat(checked):
        raise ValueError("Invalid retained session or generation time")
    label = {"tw": "台股", "us": "美股"}[key]
    reason = f"{label}覆蓋不足，沿用 {day}（{detail}）"
    print(f"⚠️ {reason}", flush=True)
    return {**old, "update": {"status": "retained", "reason": reason,
                              "generatedAt": stamp, "checkedAt": checked}}


def resolve_coverage(payload, path, problems, validate):
    """Never publish when neither market passed, or the required prior is unverified."""
    if not problems:
        return
    message = "；".join(problems.values())
    if len(problems) != 1:
        raise InsufficientCoverage(message)
    key, detail = next(iter(problems.items()))
    try:
        previous = json.loads(Path(path).read_text())
        old = previous["markets"][key]
        if (previous["version"] != payload["version"] or previous.get("params") != payload.get("params")
                or old["scope"] != "full" or not validate(key, old)):
            raise ValueError("舊資料不符合相同口徑或門檻")
        payload["markets"][key] = retained(key, old, previous["generatedAt"], payload["generatedAt"], detail)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ValueError) as exc:
        raise InsufficientCoverage(f"{message}；無法核實上次完整資料：{exc}") from exc
