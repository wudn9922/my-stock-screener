from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / "atlas" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import download_sec_facts as bulk  # noqa: E402
import sec_client  # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
FACTS = {"cik": 320193, "entityName": "Apple Inc.", "facts": {}}


def archive(companies=3):
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as out:
        out.writestr("CIK0000320193.json", json.dumps(FACTS))
        out.writestr("CIK0000000002.json", "not json")
        for n in range(companies - 2):
            out.writestr(f"CIK{n + 10:010d}.json", "{}")
    return body.getvalue()


class Response(io.BytesIO):
    def __init__(self, body, size=None, built="Wed, 23 Dec 2026 06:04:50 GMT"):
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body) if size is None else size), "Last-Modified": built}


class DownloadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "companyfacts.zip"

    def fetch(self, response, **options):
        seen = []
        with patch.object(bulk, "MIN_COMPANIES", 3):
            count = bulk.download(sec_client.BULK_FACTS_URL, "name mail@example.com", self.target, NOW,
                                  opener=lambda request, timeout: seen.append(request) or response, **options)
        self.assertEqual(seen[0].get_header("User-agent"), "name mail@example.com")
        return count

    def test_a_complete_recent_archive_answers_without_a_request(self):
        self.assertEqual(self.fetch(Response(archive())), 3)
        requests = []
        client = sec_client.SecClient("x", opener=lambda request: requests.append(request.full_url) or (404, b""),
                                      sleeper=lambda _: None, archive=sec_client.facts_archive({"SEC_FACTS_ARCHIVE": str(self.target)}))
        self.assertEqual(client.company_facts(320193), FACTS)
        self.assertEqual(requests, [])
        # Not in the archive, or unreadable there: SEC is asked about that one company.
        self.assertIsNone(client.company_facts(999))
        self.assertIsNone(client.company_facts(2))
        self.assertEqual([url[-15:] for url in requests], ["0000000999.json", "0000000002.json"])

    def test_nothing_is_left_behind_when_it_cannot_be_trusted(self):
        slow = iter([0, *[bulk.BUDGET_SECONDS + 1] * 9])
        cases = {
            "cut off": (Response(archive(), size=10 ** 6), {}),
            "no size": (Response(archive(), size=0), {}),
            "old": (Response(archive(), built="Thu, 10 Dec 2026 06:04:50 GMT"), {}),
            "error page": (Response(b"<html>Request Rate Threshold Exceeded</html>"), {}),
            "too few companies": (Response(archive(2)), {}),
            "too slow": (Response(archive()), {"clock": lambda: next(slow)}),
        }
        for name, (response, options) in cases.items():
            with self.subTest(name), self.assertRaises((bulk.Unusable, zipfile.BadZipFile)):
                self.fetch(response, **options)
            self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_a_failed_download_only_warns(self):
        env = self.target.parent / "env"
        with patch.object(bulk, "download", side_effect=OSError("HTTP Error 403: Forbidden")), patch("builtins.print") as said:
            bulk.main([str(self.target)], {"SEC_USER_AGENT": "name mail@example.com", "GITHUB_ENV": str(env)})
        self.assertIn("::warning::", said.call_args.args[0])
        self.assertFalse(env.exists())
        self.assertIsNone(sec_client.facts_archive({}))
        self.assertIsNone(sec_client.facts_archive({"SEC_FACTS_ARCHIVE": str(self.target)}))


if __name__ == "__main__":
    unittest.main()
