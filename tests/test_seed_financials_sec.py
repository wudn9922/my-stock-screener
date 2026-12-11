"""Compatibility of the legacy SEC command-line script after splitting its modules.

Full seeder suite: python -m unittest discover -s tests -p "test_seed_financials_sec*.py" -v
"""

import unittest
from unittest.mock import patch

from sec_seed_fixtures import sec  # Makes the script imports available for direct unittest discovery.
import sec_client
import sec_merge
import sec_parse


class LegacyBindingsTest(unittest.TestCase):
    def test_legacy_names_are_the_same_objects(self):
        self.assertIs(sec.SecClient, sec_client.SecClient)
        self.assertIs(sec.SecForbidden, sec_client.SecForbidden)
        self.assertIs(sec.SecResult, sec_parse.SecResult)
        self.assertIs(sec.merge_into_document, sec_merge.merge_into_document)
        self.assertIs(sec._UNIT_OF_CONCEPT, sec_parse._UNIT_OF_CONCEPT)

    def test_legacy_client_patch_reaches_the_actual_transport(self):
        original = sec.urllib_opener
        with patch.object(sec, "urllib_opener", return_value=(200, b'{"offline": true}')) as opener:
            client = sec_client.SecClient("Test Contact hello@example.test", sleeper=lambda _: None)
            self.assertEqual(client.get_json(sec.TICKERS_URL), {"offline": True})
            self.assertEqual(opener.call_count, 1)
        self.assertIs(sec.urllib_opener, original)
        self.assertIs(sec_client.urllib_opener, original)

    def test_legacy_configuration_patch_updates_both_pure_modules(self):
        original = sec.YAHOO_MATCH_DAYS
        with patch.object(sec, "YAHOO_MATCH_DAYS", 15):
            self.assertEqual(sec_parse.YAHOO_MATCH_DAYS, 15)
            self.assertEqual(sec_merge._window("annual"), 15)
        self.assertEqual(sec_parse.YAHOO_MATCH_DAYS, original)
        self.assertEqual(sec_merge._window("annual"), original)


if __name__ == "__main__":
    unittest.main()
