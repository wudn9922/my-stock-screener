from unittest import TestCase
from unittest.mock import Mock

from breakout_alert.account_permissions import CloudStorageDenied
from breakout_alert.supabase_store import SupabaseRequestError, SupabaseStore


class MonitorReadAuthTests(TestCase):
    def fixture(self, status, data):
        store = SupabaseStore.__new__(SupabaseStore)
        store.rest_url = "https://example.invalid/rest/v1"
        store.user_id = "U" + "1" * 32
        store.session = Mock()
        store._request = Mock(return_value=[])
        store.session.post.return_value = Mock(status_code=status)
        store.session.post.return_value.json.return_value = data
        return store

    def test_reads_scoped_ma_rows_in_one_permission_checked_rpc(self):
        row = {"line_user_id": "U" + "1" * 32, "group_id": "tw_g1", "ticker": "2330.TW", "ma_period": 20}
        store = self.fixture(200, {"rows": [row]})
        self.assertEqual(store.get_states_for_stock("tw_g1","2330.TW"), [row])
        store.session.post.assert_called_once_with(
            "https://example.invalid/rest/v1/rpc/atlas_monitor_read_states",
            json={"owner_key":store.user_id,"stock_group":"tw_g1","stock_symbol":"2330.TW"},timeout=25)
        store._request.assert_not_called()

    def test_denied_and_other_scope_stop_without_legacy_fallback(self):
        denied = self.fixture(403, {"code":"42501"})
        with self.assertRaises(CloudStorageDenied):
            denied.get_states_for_stock("tw_g1","2330.TW")
        denied._request.assert_not_called()
        different = self.fixture(200, {"rows": [{"line_user_id":"U"+"2"*32,"group_id":"tw_g1","ticker":"2330.TW"}]})
        with self.assertRaises(SupabaseRequestError):
            different.get_states_for_stock("tw_g1","2330.TW")
        different._request.assert_not_called()

    def test_only_missing_function_uses_existing_permission_checked_path(self):
        old = self.fixture(404, {"code":"PGRST202"})
        for ticker in ("2330.TW", "2317.TW"):
            self.assertEqual(old.get_states_for_stock("tw_g1",ticker), [])
        self.assertEqual(old.session.post.call_count,1)
        self.assertEqual(old._request.call_count,2)
        self.assertEqual(old._request.call_args.kwargs["params"]["line_user_id"],f"eq.{old.user_id}")
        unauthorized = self.fixture(404, {"code":"not-missing-rpc"})
        with self.assertRaises(SupabaseRequestError):
            unauthorized.get_states_for_stock("tw_g1","2330.TW")
        unauthorized._request.assert_not_called()
