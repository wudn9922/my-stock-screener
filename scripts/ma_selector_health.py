"""Read published recommendation inputs; distinguish a monthly run from every stock."""
from collections import Counter
from datetime import date
import json
import re


MAX_FILES = 10000
MAX_BYTES = 1_000_000
STALE_CALENDAR_DAYS = 100  # 3 monthly shards plus up to 1 week of publication grace.
VERSIONS = (2, 3, 4, 5)  # 4 adds shortRule, 5 adds breakout odds; both keep every version 3 field.
TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,19}$")


def valid_day(value, today):
    try:
        candidate = date.fromisoformat(value)
        return candidate if candidate.isoformat() == value and candidate <= today else None
    except (ValueError, TypeError):
        return None


def nonnegative(value):
    return value if type(value) is int and value >= 0 else None


def inspect(index, folder, today):
    if not isinstance(index, dict) or not isinstance(index.get("symbols"), list) or len(index["symbols"]) > MAX_FILES:
        return None
    expected = set()
    invalid_index = 0
    for row in index["symbols"]:
        ticker = row.get("ticker") if isinstance(row, dict) else None
        if not isinstance(ticker, str) or not TICKER.fullmatch(ticker) or ticker in expected:
            invalid_index += 1
            continue
        expected.add(ticker)
    counts = Counter()
    days = []
    reference_days = []
    versions = Counter()
    for ticker in sorted(expected):
        path = folder / (ticker + ".json")
        try:
            if path.is_symlink() or path.stat().st_size > MAX_BYTES:
                raise ValueError
            row = json.loads(path.read_text(encoding="utf-8"))
            version = row["version"]
            day = valid_day(row.get("asof"), today)
            if (row.get("ticker") != ticker or row.get("kind") != "SMA" or type(version) is not int
                    or version not in VERSIONS or day is None):
                raise ValueError
        except FileNotFoundError:
            counts["missing"] += 1
            continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            counts["invalid"] += 1
            continue
        days.append(day)
        versions[version] += 1
        if (today - day).days > STALE_CALENDAR_DAYS:
            counts["old"] += 1
        if ref := valid_day(row.get("referenceAsof"), today):
            reference_days.append(ref)
    return {"indexed": len(expected), "indexInvalid": invalid_index,
            "requested": nonnegative(index.get("requested")), "processed": nonnegative(index.get("processed")),
            "updated": nonnegative(index.get("updated")),
            "v2": versions[2], "v3": sum(n for version, n in versions.items() if version >= 3), "missing": counts["missing"], "invalid": counts["invalid"],
            "staleIndividual": counts["old"], "oldestBar": min(days).isoformat() if days else None,
            "newestBar": max(days).isoformat() if days else None,
            "oldestReference": min(reference_days).isoformat() if reference_days else None}


def reason(audit):
    def number(key):
        value = audit.get(key)
        return f"{value:,}" if type(value) is int else "未知"
    oldest = audit["oldestBar"] or "未知"
    latest = audit["newestBar"] or "未知"
    ref_oldest = audit["oldestReference"] or "未知"
    return (f"按月分三批。這一輪要求 {number('requested')} 檔、實際處理 {number('processed')} 檔、"
            f"更新 {number('updated')} 檔；索引有 {number('indexed')} 檔，不等於本輪更新。"
            f"個股檔案 v2 舊格式 {number('v2')}、v3 以上 {number('v3')}、缺檔／無效 "
            f"{number('missing')}／{number('invalid')} 檔。日 K 資料日 {oldest} 至 {latest}，"
            f"已超過 {STALE_CALENDAR_DAYS} 天 {number('staleIndividual')} 檔；"
            f"各檔實際使用的最早基準日 {ref_oldest}。")
