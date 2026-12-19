"""Offline error-class tests for notification providers; no live credentials or APIs."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dify_client
from breakout_alert.supabase_store import SupabaseRequestError, SupabaseStore

FIXTURE_DETAIL = "inert-private-error-marker"


class SafeNotifierErrors(unittest.TestCase):
    def test_supabase_http_status_without_echoing_upstream_response(self):
        store = SupabaseStore.__new__(SupabaseStore)
        store.user_id = "U" + "a" * 32
        store.rest_url = "https://offline.invalid/rest/v1"
        store.session = Mock(headers={})
        store.session.request.return_value = Mock(status_code=503, text=FIXTURE_DETAIL)
        with patch("breakout_alert.supabase_store.require_cloud_storage"), \
             self.assertRaises(SupabaseRequestError) as seen:
            store._request("GET", "stocks")
        self.assertEqual(seen.exception.status_code, 503)
        self.assertNotIn(FIXTURE_DETAIL, str(seen.exception))

    def test_supabase_legacy_column_retry_uses_only_known_postgrest_error_fields(self):
        store = SupabaseStore.__new__(SupabaseStore)
        store.user_id = "U" + "b" * 32
        store.rest_url = "https://offline.invalid/rest/v1"
        store.session = Mock(headers={})
        row = {"line_user_id": store.user_id, "ticker": "AAPL"}
        old_api = Mock(status_code=400, json=Mock(return_value={
            "code": "42703", "message": "column timeframe_mas does not exist", "debug": FIXTURE_DETAIL,
        }))
        store.session.request.side_effect = [old_api, Mock(status_code=200, text="rows", json=Mock(return_value=[row]))]
        with patch("breakout_alert.supabase_store.require_cloud_storage"):
            self.assertEqual(store.get_user_stocks(), [row])
        self.assertEqual(store.session.request.call_count, 2)
        self.assertNotIn("timeframe_mas", store.session.request.call_args.kwargs["params"]["select"])

    def test_dify_5xx_keeps_http_code_and_discards_upstream_body_and_auth(self):
        with tempfile.TemporaryDirectory() as folder:
            picture = Path(folder) / "tiny-fixture.jpg"
            picture.write_bytes(b"offline")
            response = Mock(ok=False, status_code=503, text=FIXTURE_DETAIL)
            with patch.object(dify_client, "DIFY_API_KEY", "offline-key"), \
                 patch.object(dify_client.requests, "post", return_value=response), \
                 self.assertRaises(RuntimeError) as seen:
                dify_client.upload_image_to_dify(str(picture))
        self.assertIn("503", str(seen.exception))
        self.assertNotIn(FIXTURE_DETAIL, str(seen.exception))

    def test_dify_logged_retry_does_not_print_transport_detail(self):
        output = io.StringIO()
        with patch.object(dify_client, "DIFY_API_KEY", "offline-key"), \
             patch.object(dify_client, "upload_image_to_dify", return_value="fixture-image"), \
             patch.object(dify_client.requests, "post", side_effect=dify_client.requests.Timeout(FIXTURE_DETAIL)), \
             patch.object(dify_client.time, "sleep"), redirect_stdout(output), self.assertRaises(RuntimeError) as seen:
            dify_client.run_dify_workflow([{"name": "fixture", "path": "offline.jpg"}], "")
        self.assertIn("Timeout", output.getvalue())
        self.assertNotIn(FIXTURE_DETAIL, output.getvalue() + str(seen.exception))


if __name__ == "__main__":
    unittest.main()
