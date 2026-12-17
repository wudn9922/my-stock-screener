import hmac
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from breakout_alert.runner import main as run_breakout_monitor


app = Flask(__name__)

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s "
        "%(levelname)s "
        "%(message)s"
    )
)

logger = logging.getLogger(
    "breakout_alert"
)

# 防止同一個 Cloud Run 容器同時執行兩次監控。
# 正式部署時也會設定：
# max-instances=1、concurrency=1。
execution_lock = threading.Lock()


def utc_now_string():
    return (
        datetime.now(timezone.utc)
        .isoformat()
    )


@app.get("/")
def root():
    return jsonify(
        {
            "service": (
                "stock-breakout-alert"
            ),
            "status": "ready",
            "time": utc_now_string()
        }
    ), 200


@app.get("/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "time": utc_now_string()
        }
    ), 200


def is_run_request_authorized():
    """
    /run 必須提供正確的 X-Run-Token。未設定 RUN_TOKEN 時一律拒絕。
    """
    expected_token = os.environ.get(
        "RUN_TOKEN",
        ""
    ).strip()

    if not expected_token:
        return False

    provided_token = request.headers.get(
        "X-Run-Token",
        ""
    ).strip()

    return hmac.compare_digest(
        provided_token,
        expected_token
    )


@app.post("/run")
def run_monitor():
    if not os.environ.get("RUN_TOKEN", "").strip():
        logger.error("/run disabled: RUN_TOKEN is not configured")
        return jsonify(
            {
                "status": "unavailable",
                "message": "RUN_TOKEN 未設定，監控觸發端點暫不可用"
            }
        ), 503

    if not is_run_request_authorized():
        return jsonify(
            {
                "status": "unauthorized",
                "message": "缺少或錯誤的 X-Run-Token"
            }
        ), 401

    trace_id = request.headers.get("X-Cloud-Trace-Context", "").split("/", 1)[0].strip()
    request_id = trace_id if re.fullmatch(r"[a-fA-F0-9]{32}", trace_id) else str(uuid.uuid4())

    acquired = execution_lock.acquire(
        blocking=False
    )

    if not acquired:
        logger.warning(
            "監控已在執行，略過重複請求：%s",
            request_id
        )

        return jsonify(
            {
                "status": "busy",
                "request_id": request_id,
                "message": (
                    "另一個監控程序正在執行"
                ),
                "time": utc_now_string()
            }
        ), 409

    started_at = time.monotonic()

    logger.info(
        "開始執行突破監控：%s",
        request_id
    )

    try:
        result = run_breakout_monitor()
        partial = isinstance(result, dict) and result.get("partial") is True
        deferred = result.get("deferred", 0) if isinstance(result, dict) else 0
        if type(deferred) is not int or deferred < 0:
            deferred = 0

        elapsed_seconds = (
            time.monotonic()
            - started_at
        )

        logger.info(
            "突破監控完成：%s，%.2f 秒，狀態 %s",
            request_id,
            elapsed_seconds,
            "partial" if partial else "success"
        )

        return jsonify(
            {
                "status": "partial" if partial else "success",
                "request_id": request_id,
                "deferred_drawing_alerts": deferred,
                "elapsed_seconds": round(
                    elapsed_seconds,
                    2
                ),
                "time": utc_now_string()
            }
        ), 207 if partial else 200

    except Exception:
        elapsed_seconds = (
            time.monotonic()
            - started_at
        )

        # Raw upstream response bodies and signed URLs do not belong in
        # authenticated responses or the service's status/heartbeat log.
        logger.error("突破監控失敗：%s，狀態 500", request_id)

        return jsonify(
            {
                "status": "error",
                "request_id": request_id,
                "message": "突破監控執行失敗，請以請求編號查看服務狀態。",
                "elapsed_seconds": round(
                    elapsed_seconds,
                    2
                ),
                "time": utc_now_string()
            }
        ), 500

    finally:
        execution_lock.release()


if __name__ == "__main__":
    # 只供本機開發使用。
    # Cloud Run 正式環境使用 Gunicorn。
    app.run(
        host="0.0.0.0",
        port=8080,
        debug=False
    )
