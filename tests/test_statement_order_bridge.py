"""Out-of-order imports stay pending at the PDF-to-holdings boundary (no network)."""

import base64
import unittest
from unittest.mock import patch

try:
    from test_statement_sync_app import ENV, SECRET, FakeRepository, report, service
except ImportError as missing:
    raise unittest.SkipTest(f"statement sync test dependencies unavailable: {missing.name}") from None


class StatementOrderBridge(unittest.TestCase):
    def test_out_of_order_does_not_mark_mail_handled(self):
        fake = FakeRepository("out-of-order")
        with patch.dict("os.environ", ENV), patch.object(service, "repository", return_value=fake):
            result = service.app.test_client().post("/ingest", headers={"X-Statement-Secret": SECRET}, json={
                "messageId": "synthetic-1", "from": "report@cathaysec.com.tw",
                "pdf": base64.b64encode(report()).decode(),
            })
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json(), {"code": "out-of-order", "trades": len(fake.trades), "done": False})
        self.assertEqual(fake.messages[-1]["status"], "out-of-order")
