"""Offline tests of Discord scope and ingress on stubbed signature/caches."""
import importlib
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

USER = "1" * 18
GUILD = "2" * 18
ENV = {"DISCORD_VOLUME_USER_ID": USER, "DISCORD_VOLUME_GUILD_ID": GUILD}


class DiscordVolumeScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The authorization tests never execute crypto or contact Discord.
        # Keep the separate container's optional NaCl dependency out of report CI.
        nacl = types.ModuleType("nacl")
        errors, signing = types.ModuleType("nacl.exceptions"), types.ModuleType("nacl.signing")
        errors.BadSignatureError = type("BadSignatureError", (ValueError,), {})
        signing.VerifyKey = Mock(side_effect=lambda _: object())
        with patch.dict(sys.modules, {"nacl": nacl, "nacl.exceptions": errors, "nacl.signing": signing}), \
             patch.dict(os.environ, {"DISCORD_PUBLIC_KEY": "12" * 32}):
            cls.handler = importlib.import_module("breakout_alert.discord_app")


    def test_volume_query_requires_both_configured_actor_and_guild_before_cache(self):
        payload = {"type": 2, "guild_id": GUILD, "member": {"user": {"id": USER}},
                   "data": {"name": "量比", "options": [{"name": "股票代號", "value": "2330"}]}}
        client = self.handler.app.test_client()
        with patch.object(self.handler, "verify_discord_request", return_value=True), \
             patch.object(self.handler, "CacheQueryService") as cache:
            scenarios = [
                ({}, payload),
                (ENV, {**payload, "member": {"user": {"id": "3" * 18}}}),
                (ENV, {**payload, "guild_id": "4" * 18}),
                (ENV, {**payload, "guild_id": None, "member": None, "user": {"id": USER}}),
            ]
            for env, event in scenarios:
                with patch.dict(os.environ, env, clear=True):
                    result = client.post("/discord/interactions", json=event)
                self.assertEqual(result.status_code, 200)
                self.assertIn("未開放", result.get_json()["data"]["content"])
                cache.assert_not_called()
            cache.return_value.build_volume_ratio_message.return_value = "offline fixture"
            with patch.dict(os.environ, ENV, clear=True):
                allowed = client.post("/discord/interactions", json=payload)
            self.assertEqual(allowed.get_json()["data"]["content"], "offline fixture")
            cache.assert_called_once_with()
            cache.return_value.close.assert_called_once_with()

    def test_failed_cache_does_not_return_or_log_upstream_details(self):
        payload = {"type": 2, "guild_id": GUILD, "member": {"user": {"id": USER}},
                   "data": {"name": "量比", "options": [{"name": "股票代號", "value": "2330"}]}}
        with patch.object(self.handler, "verify_discord_request", return_value=True), \
             patch.object(self.handler, "CacheQueryService", side_effect=RuntimeError("private-fixture-note")), \
             patch.dict(os.environ, ENV, clear=True), self.assertLogs("discord_volume_query") as observed:
            result = self.handler.app.test_client().post("/discord/interactions", json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertIn("暫時失敗", result.get_json()["data"]["content"])
        self.assertNotIn("private-fixture-note", result.get_data(as_text=True) + str(observed.output))

    def test_discord_ping_still_works_and_invalid_signature_still_fails(self):
        client = self.handler.app.test_client()
        with patch.object(self.handler, "verify_discord_request", return_value=False):
            self.assertEqual(client.post("/discord/interactions", json={"type": 1}).status_code, 401)
        with patch.object(self.handler, "verify_discord_request", return_value=True), \
             patch.dict(os.environ, {}, clear=True):
            self.assertEqual(client.post("/discord/interactions", json={"type": 1}).get_json(), {"type": 1})


if __name__ == "__main__":
    unittest.main()
