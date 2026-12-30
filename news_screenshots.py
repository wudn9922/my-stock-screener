
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright


# 可在 GitHub Actions Secrets / Variables 自訂捲動距離
WSJ_SCROLL_Y = int(os.environ.get("WSJ_SCROLL_Y", "650"))
BARRONS_SCROLL_Y = int(os.environ.get("BARRONS_SCROLL_Y", "400"))

# WSJ 會擋 GitHub Actions 的資料中心 IP（驗證頁），所以 WSJ 不直接連線，
# 改截 Internet Archive（Wayback Machine）最近一次的首頁存檔。
# 存檔比現在舊，超過這個小時數就視為過期、不使用。
WAYBACK_MAX_AGE_HOURS = int(os.environ.get("WAYBACK_MAX_AGE_HOURS", "36"))
WAYBACK_CDX_API = "https://web.archive.org/cdx/search/cdx"
WAYBACK_AVAILABLE_API = "https://archive.org/wayback/available"

# JPEG 比 PNG 小很多，LINE 圖片大小有限制（約 1MB）
JPEG_QUALITY = 85

# LINE 的 Flex 圖片每次打開訊息都會重新讀取網址。若網址指向會被覆寫的
# docs/wsj.jpg，舊訊息永遠顯示最新的圖（2026-11-04～06 都顯示同一張）。
# 因此每張送出的圖都另存成「日期＋內容指紋」的檔名，永不覆寫，只保留 30 天。
NEWS_DIR = "docs/news"
NEWS_STATE_PATH = "docs/news/state.json"
NEWS_RETENTION_DAYS = int(os.environ.get("NEWS_RETENTION_DAYS", "30"))
# 同一來源連續失敗時，只在第 1 次和第 7 次補充診斷。
NEWS_FAILURE_NOTICE_ATTEMPTS = (1, 7)
# Skip entire scheduled attempts, not just the screenshot: the archive index can be unavailable too.
BARRONS_PAUSE_AFTER_FAILURES = 2
BARRONS_PROBE_INTERVAL = timedelta(hours=72)
NEWS_FAILURE_DETAILS = {
    "archive-too-old": "近期存檔已過期",
    "archive-unavailable": "沒有可用存檔",
    "access-denied": "擷取遭來源拒絕",
    "replay-no-resource": "找不到可回放的頁面",
    "replay-rate-limited": "回放來源暫時限制請求",
    "replay-url": "無法驗證存檔網址",
    "connection-reset": "連線重設",
    "timeout": "連線逾時",
}
NEWS_PUBLISHER_HOMES = {"WSJ": "https://www.wsj.com/", "Barron's": "https://www.barrons.com/"}
NEWS_FILE_PATTERN = re.compile(r"^(?P<key>[a-z0-9]+)-(?P<date>\d{8})-(?P<digest>[0-9a-f]{12})\.jpg$")

# 防機器人驗證頁的特徵文字與 iframe 網址
BLOCKED_PAGE_MARKERS = (
    "Verification Required",
    "Slide right to secure your access",
    "there is a robot on the same network",
)
BLOCKED_FRAME_URL_MARKERS = (
    "captcha-delivery.com",
    "datadome",
)



def is_blocked_page(text):
    """頁面文字是否為防機器人驗證頁，而不是新聞首頁。"""
    text = text or ""
    return any(marker in text for marker in BLOCKED_PAGE_MARKERS)


def detect_blocked_page(page, response):
    """
    判斷 Playwright 目前頁面是不是防機器人驗證頁，是的話回傳原因。

    驗證頁的文字常放在 iframe 內，只讀主頁面 body 會漏掉，
    所以檢查 HTTP 狀態碼、iframe 網址與所有 frame 的文字。
    """
    status = getattr(response, "status", None)

    if status is not None and status >= 400:
        return f"HTTP {status}"

    for frame in page.frames:
        frame_url = str(getattr(frame, "url", "") or "").lower()

        if any(marker in frame_url for marker in BLOCKED_FRAME_URL_MARKERS):
            return "出現驗證用 iframe"

        try:
            frame_text = frame.evaluate(
                "() => document.body ? "
                "document.body.innerText.slice(0, 3000) : ''"
            )
        except Exception as e:
            print(f"讀取 frame 文字失敗（略過）：{e}")
            continue

        if is_blocked_page(frame_text):
            return "頁面出現 Verification Required"

    return None


class ArchiveAccessRefused(RuntimeError):
    pass


def _check_archive_response(response, site):
    # An actual refusal from the index is not the same as a non-200 *archived* row.
    # Do not retry it, switch APIs or navigate to the publisher.
    if site == "barrons.com" and response.status_code in (401, 403, 429):
        raise ArchiveAccessRefused(f"Wayback 索引拒絕請求：HTTP {response.status_code}")
    response.raise_for_status()


def get_wayback_snapshot(site, page_url, max_age_hours=None, *, backup=None, probe=False):
    """
    用 CDX 選取期限內最新的 200 HTML 存檔，失敗時退回 available API。

    回傳 (可直接開啟的存檔網址, 存檔時間)。
    網址使用 if_ 模式，不會顯示 Wayback 工具列。
    找不到、不是 200、或超過 max_age_hours 都會丟出 RuntimeError。
    """
    if max_age_hours is None:
        max_age_hours = WAYBACK_MAX_AGE_HOURS

    tries = 1 if probe else 3
    now = datetime.now(timezone.utc)
    cdx_params = {
        "url": site,
        "from": (now - timedelta(hours=max_age_hours)).strftime("%Y%m%d%H%M%S"),
        "to": now.strftime("%Y%m%d%H%M%S"),
        "output": "json",
        "fl": "timestamp,statuscode,mimetype",
    }
    # 不在伺服器端過濾狀態與 MIME，才能記錄跳過了幾筆較新的壞存檔及原因。
    cdx_rows = None
    for attempt in range(1, tries + 1):
        try:
            response = requests.get(WAYBACK_CDX_API, params=cdx_params, timeout=30)
            _check_archive_response(response, site)
            data = response.json()
            if not isinstance(data, list) or (data and (
                data[0] != ["timestamp", "statuscode", "mimetype"]
                or any(not isinstance(row, list) or len(row) != 3 for row in data[1:])
            )):
                raise ValueError("CDX 回傳格式錯誤")
            cdx_rows = data[1:]
            break
        except ArchiveAccessRefused:
            raise
        except Exception as e:
            print(f"Wayback CDX 查詢第 {attempt}/{tries} 次失敗：{e}")
            if attempt < tries:
                time.sleep(5)

    captures = []
    for timestamp, status, mimetype in cdx_rows or []:
        try:
            snapshot_time = datetime.strptime(
                str(timestamp), "%Y%m%d%H%M%S"
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            print(f"Wayback CDX 略過存檔：時間格式錯誤 {timestamp}")
            continue
        captures.append((snapshot_time, str(timestamp), str(status), mimetype))

    skipped = []
    selected = None
    for snapshot_time, timestamp, status, mimetype in sorted(
        captures, key=lambda capture: capture[0], reverse=True
    ):
        age_hours = (now - snapshot_time).total_seconds() / 3600
        reasons = []
        if status != "200":
            reasons.append(f"HTTP {status}")
        if mimetype != "text/html":
            reasons.append(f"mimetype {mimetype}")
        if age_hours > max_age_hours:
            reasons.append(f"超過上限 {max_age_hours} 小時")
        if snapshot_time > now:
            reasons.append("存檔時間晚於現在")
        if reasons:
            reason = "、".join(reasons)
            skipped.append((snapshot_time, reason))
            print(f"Wayback CDX 略過存檔 {timestamp}：{reason}")
            continue

        candidate = (f"https://web.archive.org/web/{timestamp}if_/{page_url}", snapshot_time)
        if selected:
            if snapshot_time < selected[1]:
                backup.append(candidate)
                break
            continue
        newer_skipped = sum(capture_time > snapshot_time for capture_time, _ in skipped)
        print(
            f"Wayback CDX 選用存檔 {timestamp}（{age_hours:.1f} 小時前）；"
            f"略過 {newer_skipped} 筆較新存檔（原因見上方紀錄）"
        )
        selected = candidate
        if backup is None:
            break

    if selected:
        return selected

    print("Wayback CDX 查詢失敗或沒有期限內可用的 HTML 存檔，改用 available API")
    params = {
        "url": site,
        "timestamp": now.strftime("%Y%m%d%H%M%S"),
    }

    closest = None
    last_error = None

    for attempt in range(1, tries + 1):
        try:
            response = requests.get(
                WAYBACK_AVAILABLE_API,
                params=params,
                timeout=30,
            )
            _check_archive_response(response, site)

            data = response.json()
            closest = (
                data.get("archived_snapshots") or {}
            ).get("closest")
            break

        except ArchiveAccessRefused:
            raise
        except Exception as e:
            last_error = e
            print(f"Wayback 查詢第 {attempt}/{tries} 次失敗：{e}")

            if attempt < tries:
                time.sleep(5)

    if not closest:
        raise RuntimeError(
            f"Wayback 沒有 {site} 的存檔"
            + (f"（{last_error}）" if last_error else "")
        )

    if not closest.get("available") or str(closest.get("status")) != "200":
        raise RuntimeError(
            f"Wayback 最近存檔不可用：{closest.get('status')}"
        )

    timestamp = str(closest.get("timestamp", ""))

    try:
        snapshot_time = datetime.strptime(
            timestamp, "%Y%m%d%H%M%S"
        ).replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise RuntimeError(f"Wayback 存檔時間格式錯誤：{timestamp}") from error

    age_hours = (now - snapshot_time).total_seconds() / 3600

    if snapshot_time > now:
        raise RuntimeError("Wayback 存檔時間晚於現在")
    if age_hours > max_age_hours:
        # The availability index can choose a stale bare-domain capture while
        # the canonical www HTTPS homepage has a separate, newer capture.
        # One exact-URL read may recover it without extending freshness or
        # contacting the publisher. A remapped host is never accepted at replay.
        exact = None
        try:
            response = requests.get(WAYBACK_AVAILABLE_API, params={**params, "url": page_url}, timeout=15)
            _check_archive_response(response, site)
            exact = (response.json().get("archived_snapshots") or {}).get("closest")
            alternate = str(exact.get("timestamp", ""))
            alternate_time = datetime.strptime(alternate, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            if (exact.get("available") is True and str(exact.get("status")) == "200"
                    and timedelta(0) <= now - alternate_time <= timedelta(hours=max_age_hours)):
                timestamp, snapshot_time = alternate, alternate_time
                age_hours = (now - snapshot_time).total_seconds() / 3600
        except (AttributeError, ValueError, OverflowError, requests.RequestException):
            pass
        if age_hours > max_age_hours:
            raise RuntimeError(
                f"Wayback 最近存檔已是 {age_hours:.1f} 小時前，"
                f"超過上限 {max_age_hours} 小時"
            )

    if cdx_rows is None:
        skipped_info = "CDX 查詢失敗，無法確認較新存檔略過數"
    else:
        newer_skipped = sum(capture_time > snapshot_time for capture_time, _ in skipped)
        skipped_info = f"略過 {newer_skipped} 筆 CDX 回傳的較新存檔（原因見上方紀錄）"
    print(
        f"Wayback available 選用存檔 {timestamp}（{age_hours:.1f} 小時前）；"
        f"{skipped_info}"
    )

    return (
        f"https://web.archive.org/web/{timestamp}if_/{page_url}",
        snapshot_time,
    )


def _navigation_failure(reason):
    if ("超過上限" in reason or "回放時間超出範圍" in reason) and "Wayback" in reason:
        return "archive-too-old"
    if "Wayback 沒有" in reason or "Wayback 最近存檔不可用" in reason:
        return "archive-unavailable"
    http = re.fullmatch(r"(?:回放請求失敗|Wayback 索引拒絕請求|網站回傳防機器人驗證頁)：HTTP ([45]\d{2})", reason)
    if http:
        return {
            "401": "access-denied", "403": "access-denied",
            "404": "replay-no-resource", "410": "replay-no-resource",
            "429": "replay-rate-limited",
        }.get(http[1], "capture-failed")
    if reason in {"網站回傳防機器人驗證頁：出現驗證用 iframe", "網站回傳防機器人驗證頁：頁面出現 Verification Required"}:
        return "access-denied"
    if "Wayback 回放網址不符" in reason:
        return "replay-url"
    if "NS_ERROR_NET_RESET" in reason:
        return "connection-reset"
    if "Timeout" in reason or "NS_ERROR_NET_TIMEOUT" in reason:
        return "timeout"
    return "capture-failed"


def _navigate(page, page_url, snapshot_time, backup, *, probe=False):
    """Retry only transient Wayback transport failures, never denied pages."""
    for attempt in (1, 2):
        try:
            return page.goto(page_url, timeout=90000, wait_until="domcontentloaded"), snapshot_time
        except Exception as exc:
            if probe or not snapshot_time or attempt == 2 or _navigation_failure(str(exc)) not in {"connection-reset", "timeout"}:
                raise
            if backup:
                page_url, snapshot_time = backup[0]
            print(f"Wayback 暫時連線失敗，重試一次：{snapshot_time.isoformat()}")
            time.sleep(5)


def news_key(name):
    """'WSJ' → 'wsj'，"Barron's" → 'barrons'。"""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def file_sha256(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_news_state(path=NEWS_STATE_PATH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "sources": {}}
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
        return {"version": 1, "sources": {}}
    return {"version": 1, "sources": data["sources"]}


def save_news_state(state, path=NEWS_STATE_PATH):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def prune_news_files(now, news_dir=NEWS_DIR, keep_days=NEWS_RETENTION_DAYS):
    """刪除超過保留天數的每日截圖；檔名不符格式的檔案不動。"""
    cutoff = (now - timedelta(days=keep_days)).strftime("%Y%m%d")
    removed = []
    folder = Path(news_dir)
    if not folder.is_dir():
        return removed
    for file in sorted(folder.glob("*.jpg")):
        match = NEWS_FILE_PATTERN.match(file.name)
        if match and match.group("date") < cutoff:
            file.unlink()
            removed.append(file.as_posix())
    return removed


def prepare_news_items(captured_items, failures, now, state, news_dir=NEWS_DIR):
    """
    決定今天哪些截圖要送出，並把要送出的圖另存成不會被覆寫的檔名。

    - 與上次送出的圖完全相同（SHA-256）→ 不送、不給 Dify，標示截圖未變。
    - 截圖失敗 → 累計連續失敗次數，標示未取得新截圖。
    回傳 (send_items, no_news)；no_news = [{"name", "reason", "streak"}]。
    state 會就地更新，呼叫端在發佈前寫回。
    """
    sources = state.setdefault("sources", {})
    send_items, no_news = [], []
    day = now.strftime("%Y%m%d")

    for item in captured_items:
        entry = sources.setdefault(item["name"], {})
        digest = file_sha256(item["path"])
        if item["name"] == "Barron's":
            # A verified capture can be identical and therefore not published again.
            entry["lastCaptureAt"] = now.isoformat()
            entry["lastCaptureSnapshot"] = item.get("snapshot")
        if entry.get("sha256") == digest:
            print(f"{item['name']} 截圖與上次送出的相同，今日不重複發送。")
            no_news.append({"name": item["name"], "reason": "same", "streak": 0})
            entry["failStreak"] = 0
            continue
        Path(news_dir).mkdir(parents=True, exist_ok=True)
        publish_path = f"{news_dir}/{news_key(item['name'])}-{day}-{digest[:12]}.jpg"
        Path(publish_path).write_bytes(Path(item["path"]).read_bytes())
        send_items.append({**item, "publish_path": publish_path, "sha256": digest})
        entry.update(sha256=digest, sentAt=now.isoformat(), file=publish_path, failStreak=0)
        if item.get("snapshot"):
            entry["snapshot"] = item["snapshot"]
        else:
            entry.pop("snapshot", None)

    for failure in failures:
        entry = sources.setdefault(failure["name"], {})
        entry["failStreak"] = int(entry.get("failStreak") or 0) + 1
        entry["lastFailure"] = now.isoformat()
        entry["failureCode"] = _navigation_failure(failure["reason"])
        no_news.append({"name": failure["name"], "reason": "failed", "streak": entry["failStreak"],
                        "failureCode": entry["failureCode"]})

    return send_items, no_news


def no_news_lines(no_news):
    """報告擷取結果而不是推測編輯部有無新聞；不附用已保留的舊圖。"""
    lines = []
    for item in no_news:
        label = "截圖與上次相同，未重送" if item["reason"] == "same" else "未取得新截圖"
        line = f"📰 {item['name']}：{label}"
        if item["reason"] == "failed" and item["streak"] in NEWS_FAILURE_NOTICE_ATTEMPTS:
            detail = NEWS_FAILURE_DETAILS.get(item.get("failureCode"), "擷取失敗")
            count = f"，已連續 {item['streak']} 次" if item["streak"] > 1 else ""
            line += f"（{detail}{count}）"
        if home := NEWS_PUBLISHER_HOMES.get(item["name"]):
            line += f"；原站 {home}"
        lines.append(line)
    return "\n".join(lines)


def publish_screenshots(captured_items):
    """
    將截圖推送到 GitHub，提供 LINE 可公開讀取的圖片網址。

    GENERATED_BRANCH_MODE=1 時改由 scripts/generated_branch.py 發佈到
    generated 分支；否則直接推送到目前分支。
    推送失敗時（例如其他流程同時推送）先 rebase 再重試一次；
    仍失敗就不提供圖片網址，避免 LINE 顯示舊圖。
    """
    print("正在將截圖同步至 GitHub...")

    generated_mode = os.environ.get("GENERATED_BRANCH_MODE") == "1"

    def git(*args):
        return subprocess.run(["git", *args]).returncode

    if generated_mode:
        # LINE 會立刻讀取圖片：先發佈，再使用 generated 分支的 raw 網址
        pushed = subprocess.run([
            sys.executable,
            "scripts/generated_branch.py",
            "publish",
            "screenshots",
        ]).returncode == 0
    else:
        git("config", "--local", "user.name", "github-actions[bot]")
        git(
            "config", "--local", "user.email",
            "github-actions[bot]@users.noreply.github.com",
        )

        # 舊版 PNG 截圖不再使用（其中 WSJ 那張是驗證頁）
        git(
            "rm", "-q", "--ignore-unmatch",
            "docs/wsj.png", "docs/barrons.png",
        )
        if captured_items:
            git("add", "-f", *[item.get("publish_path", item["path"]) for item in captured_items])
        # 每日截圖、刪除的過期檔與去重狀態檔一起提交（docs/news 平時被 .gitignore 排除）
        git("add", "-A", "-f", "--", NEWS_DIR)

        if git("diff", "--cached", "--quiet") != 0:
            git("commit", "-q", "-m", "Update financial news screenshots")
        else:
            print("截圖沒有變化")

        pushed = git("push") == 0

        if not pushed:
            print("git push 失敗，嘗試 rebase 後重試...")
            git("pull", "--rebase")
            pushed = git("push") == 0

    repo = os.environ.get("GITHUB_REPOSITORY")
    branch = (
        "generated"
        if generated_mode
        else os.environ.get("GITHUB_REF_NAME", "main")
    )

    if not pushed or not repo:
        print("截圖未能同步，LINE 不附圖片。")
        return

    # 每張圖都是「日期＋內容指紋」的專屬檔名，永不覆寫：
    # 舊的 LINE 訊息重新讀取網址時，仍拿到當天那張圖。
    for item in captured_items:
        item["url"] = (
            f"https://raw.githubusercontent.com/"
            f"{repo}/{branch}/{item.get('publish_path', item['path'])}"
        )


def barrons_next_probe(entry):
    """Uses existing published v1 state as well as new failures; skipped slots never advance the clock."""
    if not isinstance(entry, dict):
        return None
    streak = entry.get("failStreak")
    if not isinstance(streak, int) or streak <= 0 or (
        streak < BARRONS_PAUSE_AFTER_FAILURES and entry.get("failureCode") not in {"access-denied", "replay-rate-limited"}
    ):
        return None
    try:
        failed = datetime.fromisoformat(entry["lastFailure"])
        return failed + BARRONS_PROBE_INTERVAL if failed.tzinfo is not None else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def capture_and_upload_screenshots(state=None, *, now=None):
    """
    截取 WSJ 與 Barron's 首頁（向下捲動後），存成 JPEG。

    只使用 Wayback 期限內的公開存檔，沒有存檔或拒絕存取時保留舊圖。
    任何一個被擋或失敗都不會被送出，而是記錄在 failures。
    發佈與去重複由 capture_prepare_and_publish() 處理。

    回傳 (captured_items, failures)：
    captured_items = [{"name": "WSJ", "path": "docs/wsj.jpg", "url": "https://..."}]
    failures = [{"name": "WSJ", "reason": "..."}]
    """
    print("正在啟動 Firefox，準備截取財經新聞頁面...")

    os.makedirs("docs", exist_ok=True)

    targets = [
        {
            "name": "WSJ",
            "url": "https://www.wsj.com/",
            "path": "docs/wsj.jpg",
            "scroll_y": WSJ_SCROLL_Y,
            "wayback_site": "wsj.com",
        },
        {
            "name": "Barron's",
            "url": "https://www.barrons.com/",
            "path": "docs/barrons.jpg",
            "scroll_y": BARRONS_SCROLL_Y,
            # 2026-11-05 起直接連線一律回 401 防機器人驗證頁，比照 WSJ 改截 Wayback
            "wayback_site": "barrons.com",
        },
    ]

    now = now or datetime.now(timezone.utc)
    next_probe = barrons_next_probe((state or {}).get("sources", {}).get("Barron's", {}))
    if next_probe and next_probe > now:
        targets = [t for t in targets if t["name"] != "Barron's"]
        print(f"Barron's 截圖暫停；{next_probe.isoformat()} 後的既有排程才查公開存檔。")

    captured_items = []
    failures = []

    def record_failure(name, reason):
        print(f"{name} 截圖失敗：{reason}")
        failures.append({"name": name, "reason": str(reason)})

    try:
        with sync_playwright() as p:
            browser = p.firefox.launch(headless=True)

            context = browser.new_context(
                # 增加高度，讓 Dify 一次看到更多新聞標題
                viewport={"width": 1440, "height": 1200},
                locale="en-US",
                timezone_id="America/New_York",
                device_scale_factor=1,
            )

            page = context.new_page()

            for target in targets:
                try:
                    probe = target["name"] == "Barron's" and next_probe is not None
                    backup = []
                    page_url, snapshot_time = get_wayback_snapshot(
                        target["wayback_site"], target["url"], backup=backup, probe=probe,
                    )

                    print(f"正在進入 {target['name']} 首頁...")

                    response, snapshot_time = _navigate(page, page_url, snapshot_time, backup, probe=probe)

                    # 等候網頁主要內容及延遲載入區塊
                    page.wait_for_timeout(6000)

                    # Reject HTTP errors without asserting that the response is a challenge.
                    # Never capture either an error response or a verified bot challenge.
                    status = getattr(response, "status", None)
                    if status is not None and status >= 400:
                        raise RuntimeError(f"回放請求失敗：HTTP {status}")
                    blocked_reason = detect_blocked_page(page, response)
                    if blocked_reason:
                        raise RuntimeError(
                            f"網站回傳防機器人驗證頁：{blocked_reason}"
                        )

                    if snapshot_time:
                        # Replay can redirect to another capture; never date it
                        # using CDX's originally selected timestamp.
                        if getattr(response, "status", None) != 200:
                            raise RuntimeError("Wayback 回放未成功")
                        match = re.fullmatch(
                            # Same publisher homepage only: Wayback may canonicalise
                            # the archived protocol, www or replay modifier.
                            r"https://web\.archive\.org/web/(\d{14})(?:if_)?/https?://(?:www\.)?"
                            + re.escape(target["wayback_site"]) + r"/?",
                            page.url,
                        )
                        if not match:
                            raise RuntimeError("Wayback 回放網址不符")
                        snapshot_time = datetime.strptime(match[1], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                        age = datetime.now(timezone.utc) - snapshot_time
                        if not timedelta(0) <= age <= timedelta(hours=WAYBACK_MAX_AGE_HOURS):
                            raise RuntimeError("Wayback 回放時間超出範圍")
                        prior = (state or {}).get("sources", {}).get(target["name"], {})
                        if prior.get("snapshot") and snapshot_time < datetime.fromisoformat(prior["snapshot"]):
                            raise RuntimeError("Wayback 回放時間早於上次已發佈的存檔")

                    # 向下捲動，避開首頁上方廣告
                    page.evaluate(
                        "(scrollY) => window.scrollTo(0, scrollY)",
                        target["scroll_y"],
                    )

                    # 等待捲動後的圖片及新聞內容載入
                    page.wait_for_timeout(2500)

                    actual_scroll_y = page.evaluate("window.scrollY")

                    # 驗證頁很短、捲不動；真正的首頁一定捲得動
                    if actual_scroll_y < target["scroll_y"] / 2:
                        raise RuntimeError(
                            f"頁面只能捲到 Y={actual_scroll_y}"
                            f"（目標 {target['scroll_y']}），"
                            "可能不是新聞首頁"
                        )

                    print(
                        f"{target['name']} 已捲動至 Y={actual_scroll_y}，"
                        "開始截圖..."
                    )

                    page.screenshot(
                        path=target["path"],
                        type="jpeg",
                        quality=JPEG_QUALITY,
                        full_page=False,
                        animations="disabled",
                    )

                    captured_items.append({
                        "name": target["name"],
                        "path": target["path"],
                        "url": None,
                        **({"snapshot": snapshot_time.isoformat()} if snapshot_time else {}),
                    })

                    print(f"{target['name']} 截圖完成。")

                except Exception as e:
                    record_failure(target["name"], e)

            browser.close()

    except Exception as e:
        print(f"Playwright Firefox 啟動失敗：{e}")

        done = {item["name"] for item in captured_items}
        done |= {item["name"] for item in failures}

        for target in targets:
            if target["name"] not in done:
                record_failure(target["name"], f"瀏覽器啟動失敗：{e}")

    return captured_items, failures


def capture_prepare_and_publish(now=None):
    """
    截圖 → 去重複並另存不會被覆寫的檔名 → 刪除過期檔 → 與狀態檔一起發佈。

    回傳 (send_items, no_news)：send_items 才會交給 Dify 與 LINE。
    發佈失敗時 send_items 沒有 url，LINE 不附圖（不送舊圖）。
    """
    now = now or datetime.now(timezone.utc)
    state = load_news_state()
    captured_items, failures = capture_and_upload_screenshots(state, now=now)
    for failure in failures:
        print(
            f"::warning title={failure['name']} 截圖失敗::"
            f"{failure['reason']}"
        )
    send_items, no_news = prepare_news_items(captured_items, failures, now, state)
    removed = prune_news_files(now)
    if removed:
        print(f"刪除超過 {NEWS_RETENTION_DAYS} 天的新聞截圖：{len(removed)} 張")
    save_news_state(state)
    # 即使今天沒有新圖，也要發佈狀態檔與刪除，讓明天的去重複與連續失敗天數正確
    publish_screenshots(send_items)
    return send_items, no_news
