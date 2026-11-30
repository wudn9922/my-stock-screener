import os

import requests

from breakout_alert.account_permissions import ACCOUNT_KEY, LINE_USER_ID


def resolve_line_recipient(account_key):
    """Return the LINE destination for a configured account, with no lookup for legacy U keys."""
    if LINE_USER_ID.fullmatch(account_key):
        return account_key
    if not ACCOUNT_KEY.fullmatch(account_key):
        print("⚠️ LINE 推播略過：帳號 key 格式不正確")
        return None

    base = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base.startswith("https://") or not service_key:
        print("⚠️ LINE 推播略過：帳號連結查詢尚未設定")
        return None

    try:
        response = requests.post(
            f"{base}/functions/v1/user-settings",
            json={"action": "push.lineRecipient", "accountKey": account_key},
            headers={"Authorization": f"Bearer {service_key}"},
            timeout=5,
            allow_redirects=False,
        )
        if response.status_code != 200:
            print(f"⚠️ LINE 推播略過：帳號連結查詢 HTTP {response.status_code}")
            return None
        result = response.json()
        recipient = result["data"]["lineUserId"] if result.get("ok") else None
        if isinstance(recipient, str) and LINE_USER_ID.fullmatch(recipient):
            return recipient
        print("ℹ️ LINE 推播略過：此帳號沒有 LINE 收件人")
    except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError):
        print("⚠️ LINE 推播略過：帳號連結查詢失敗")
    return None


# =========================================================================
# LINE Messaging API
# =========================================================================
def send_line_message(
    message,
    access_token,
    user_id
):
    if not access_token or not user_id:
        print(
            "⚠️ LINE 設定不完整，略過推播"
        )
        return None

    access_token = str(
        access_token
    ).strip()

    user_id = str(
        user_id
    ).strip()

    message = str(message)

    user_id = resolve_line_recipient(user_id)
    if user_id is None:
        return None

    if len(message) > 5000:
        message = (
            message[:4980]
            + "\n...(訊息已截斷)"
        )

    url = (
        "https://api.line.me/"
        "v2/bot/message/push"
    )

    headers = {
        "Content-Type": "application/json",
        "Authorization": (
            f"Bearer {access_token}"
        )
    }

    payload = {
        "to": user_id,
        "messages": [
            {
                "type": "text",
                "text": message
            }
        ]
    }

    try:
        response = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=20
        )

        print(
            "📨 LINE 推播狀態："
            f"{response.status_code}"
        )

        if response.status_code >= 400:
            request_id = (
                response.headers.get(
                    "x-line-request-id",
                    "無"
                )
            )

            print(
                "⚠️ LINE 推播失敗："
                f"HTTP {response.status_code}"
            )

            print(
                f"LINE Request ID：{request_id}"
            )
        else:
            print("✅ LINE 推播成功")

        return response.status_code

    except Exception as exc:
        print(
            "⚠️ LINE 推播異常："
            f"{type(exc).__name__}"
        )

        return None


def send_line_messages_combined(
    messages,
    access_token,
    user_id,
    max_length=4900
):
    """
    把多段簡短訊息合併成一則 LINE 文字訊息再推播。

    各段之間空一行；合併後超過 LINE 單則 5000 字上限時，
    以「整段」為單位拆成最少則數，不會把單一段落切成兩半。
    """
    chunks = []
    current = ""

    for message in messages:
        message = str(message or "").strip()

        if not message:
            continue

        if not current:
            current = message
        elif len(current) + 2 + len(message) <= max_length:
            current = f"{current}\n\n{message}"
        else:
            chunks.append(current)
            current = message

    if current:
        chunks.append(current)

    for chunk in chunks:
        send_line_message(
            chunk,
            access_token,
            user_id
        )

    return len(chunks)
