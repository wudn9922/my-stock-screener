from unittest.mock import Mock, patch

from line_messaging import resolve_line_recipient

LINE = "U" + "1" * 32
EMAIL = "E" + "2" * 32


def test_existing_line_recipient_requires_no_database():
    with patch("line_messaging.requests.post") as lookup:
        assert resolve_line_recipient(LINE) == LINE
        lookup.assert_not_called()


def test_email_recipient_uses_service_lookup_and_skips_unlinked(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://fixture.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-only")
    with patch("line_messaging.requests.post") as lookup:
        lookup.return_value = Mock(status_code=200)
        lookup.return_value.json.return_value = {"ok": True, "data": {"lineUserId": LINE}}
        assert resolve_line_recipient(EMAIL) == LINE
        assert lookup.call_args.kwargs["json"] == {"action": "push.lineRecipient", "accountKey": EMAIL}
        lookup.return_value.json.return_value = {"ok": True, "data": {"lineUserId": None}}
        assert resolve_line_recipient(EMAIL) is None
        lookup.return_value.json.return_value = {"ok": True, "data": {"lineUserId": EMAIL}}
        assert resolve_line_recipient(EMAIL) is None
