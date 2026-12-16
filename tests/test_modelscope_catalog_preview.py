"""Offline tests for the exact-version read-only preview."""
from io import BytesIO
import json
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

from scripts import modelscope_catalog_preview as preview


class ModelScopeCatalogPreviewTest(unittest.TestCase):
    def test_no_token_never_calls(self):
        opener = Mock()
        self.assertEqual(preview.check("", opener), ("Token not configured", False))
        opener.assert_not_called()

    def test_exact_version_and_read_only_call(self):
        data = json.dumps({"data": [{"id": preview.TARGET}]}).encode()
        opener = Mock(return_value=BytesIO(data))
        self.assertEqual(preview.check("fixture-key", opener), ("Exact model listed for this token", True))
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, preview.CATALOG)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture-key")
        self.assertEqual(opener.call_args.kwargs, {"timeout": 15})
        opener.assert_called_once()

    def test_no_alias_fallback(self):
        payload = b'{"data":[{"id":"deepseek-ai/DeepSeek-V4.1-Flash-1017"}]}'
        self.assertEqual(preview.check("fixture", Mock(return_value=BytesIO(payload))),
                         ("Exact model not listed in the returned catalog", False))

    def test_http_errors_do_not_print_details_or_retry(self):
        for code in (302, 401, 402, 403, 429, 503):
            with self.subTest(code=code):
                opener = Mock(side_effect=HTTPError(preview.CATALOG, code, "private", {}, BytesIO(b"private")))
                self.assertEqual(preview.check("fixture", opener), (f"Catalog unavailable (HTTP {code})", False))
                opener.assert_called_once()

    def test_transport_error_does_not_leak_details(self):
        self.assertEqual(preview.check("fixture", Mock(side_effect=URLError("private"))),
                         ("Catalog request failed", False))

    def test_unexpected_or_oversized_catalog_fails_closed(self):
        for value in (b"bad", b'{"data":"bad"}', b'{"data":[{}]}', b"x" * (preview.MAX_BYTES + 1)):
            with self.subTest(size=len(value)):
                self.assertFalse(preview.check("fixture", Mock(return_value=BytesIO(value)))[1])

    def test_redirect_handler_never_creates_new_request(self):
        self.assertIsNone(preview.NoRedirect().redirect_request(None, None, 302, "", {}, "https://provider.example"))
