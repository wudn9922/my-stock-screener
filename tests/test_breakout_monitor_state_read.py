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

def baseline(period):
    return {"group_id":"tw_g1","ticker":"2330.TW","ma_period":period,
            "market":"TW","session_type":"regular","previous_side":"above"}


class BaselineBatchTests(TestCase):
    def test_one_owner_stock_batch_does_not_send_delivery_fields(self):
        store = MonitorReadAuthTests().fixture(200, {})
        store.upsert_alert_baselines([baseline(20), baseline(50), baseline(200)])
        store._request.assert_called_once()
        payload = store._request.call_args.kwargs["json_body"]
        self.assertEqual([row["ma_period"] for row in payload], [20, 50, 200])
        self.assertTrue(all(row["line_user_id"] == store.user_id for row in payload))
        self.assertTrue(all(not any(key.startswith("last_alert_") for key in row) for row in payload))
        self.assertEqual(store._request.call_args.kwargs["extra_headers"]["Prefer"],
                         "resolution=merge-duplicates,return=minimal")
        with self.assertRaises(ValueError):
            store.upsert_alert_baselines([{**baseline(20), "last_alert_at":"prior receipt"}])

    def test_bad_row_isolates_only_after_confirmed_batch_rejection(self):
        store = MonitorReadAuthTests().fixture(200, {})
        store._request.side_effect = [
            SupabaseRequestError("invalid batch",400), SupabaseRequestError("invalid first row",400), []
        ]
        with self.assertRaises(SupabaseRequestError):
            store.upsert_alert_baselines([baseline(20), baseline(50)])
        self.assertEqual(store._request.call_count,3)
        self.assertEqual(store._request.call_args.kwargs["json_body"]["ma_period"],50)
        for error in (CloudStorageDenied("revoked"), SupabaseRequestError("unknown",503), TimeoutError()):
            with self.subTest(error=error):
                candidate = MonitorReadAuthTests().fixture(200, {})
                candidate._request.side_effect=error
                with self.assertRaises(type(error)):
                    candidate.upsert_alert_baselines([baseline(20), baseline(50)])
                candidate._request.assert_called_once()

    def test_baselines_flush_before_alert_without_batching_its_receipt(self):
        from types import SimpleNamespace
        from breakout_alert.breakout_engine import BreakoutEngine
        from breakout_alert.price_provider import PriceQuote

        calls = []

        class Store:
            def get_states_for_stock(self, *args):
                return [{"ma_period":200, "previous_side":"below"}]

            def upsert_alert_baselines(self, states):
                calls.append(("batch",[row["ma_period"] for row in states]))
                self.test_assert_safe_fields(states)

            def upsert_alert_state(self, **state):
                calls.append(("receipt",state["ma_period"]))

            @staticmethod
            def test_assert_safe_fields(states):
                assert all("last_alert_at" not in row for row in states)

        def send(**event):
            calls.append(("send",event["ma_period"]))
            return True

        engine = BreakoutEngine(store=Store(), notifier=SimpleNamespace(send_breakout=send))
        config = {"group_id":"tw_g1","ticker":"2330.TW","ma_list":[20,50,200],"market":"TW","group_name":"test"}
        decision = SimpleNamespace(session_type="regular",session_date="2026-12-17",slot_key="fixture",interval_minutes=5)
        analysis = SimpleNamespace(ma_values={"20":100,"50":100,"200":100},
                    volume_ratio=None, volume_source=None,current_session_date=None,previous_session_date=None,
                    volume_cutoff_minute=None,current_cumulative_volume=None,previous_cumulative_volume=None)
        quote = PriceQuote("2330.TW","TW",110,"fixture","2026-12-17T03:00:00Z")
        results = engine.process_config(config=config, decision=decision, analysis=analysis, quote=quote)
        self.assertEqual(calls,[("batch",[20,50]),("send",200),("receipt",200)])
        self.assertEqual([row.action for row in results],["initialized","initialized","alert_sent"])
