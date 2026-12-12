import importlib.util
import pathlib
import tempfile
import time
import unittest
from unittest import mock

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE_PATH = PROJECT_ROOT / "app/src/main/python/pc_event_bridge.py"
SPEC = importlib.util.spec_from_file_location("pc_event_bridge_under_test", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PCEventBridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manager = MODULE.PCEventBridge()
        self.manager.data_dir = pathlib.Path(self.temp_dir.name)
        self.manager.config_path = pathlib.Path(self.temp_dir.name) / "pc_event_bridge.json"
        self.sent = []
        self.manager._dispatch_key = lambda kind, username, key, repeats, delay: self.sent.append((kind, username, key, repeats, delay))
        self.manager.save_config({
            "enabled": True,
            "host": "127.0.0.1",
            "port": 8768,
            "token": "test-pairing-token-123456789",
            "delay_ms": 100,
            "gift_rules": [{"gift": "Rose", "key": "A", "enabled": True}],
            "like": {"enabled": True, "target": 20, "key": "B"},
            "follow": {"enabled": True, "key": "G"},
            "share": {"enabled": True, "anti_spam": True, "key": "H"},
            "comment": {"enabled": True, "text": "Action", "key": "F"},
        })

    def tearDown(self):
        self.temp_dir.cleanup()

    async def test_like_counter_is_per_viewer_and_fires_each_multiple(self):
        alice = {"user": {"unique_id": "alice"}, "count": 20}
        await self.manager.handle_event("like", alice)
        await self.manager.handle_event("like", {"user": {"unique_id": "alice"}, "count": 20})
        await self.manager.handle_event("like", {"user": {"unique_id": "bob"}, "count": 20})
        self.assertEqual(self.sent, [
            ("like", "alice", "B", 1, 100),
            ("like", "alice", "B", 1, 100),
            ("like", "bob", "B", 1, 100),
        ])

    async def test_follow_is_once_per_session_and_ignores_repeat(self):
        event = {"user": {"unique_id": "viewer1"}}
        await self.manager.handle_event("follow", event)
        await self.manager.handle_event("follow", event)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0:3], ("follow", "viewer1", "G"))

    async def test_follow_guard_survives_temporary_disconnect_and_resets_on_live_end(self):
        event = {"user": {"unique_id": "viewer-reconnect"}}
        await self.manager.handle_event("follow", event)
        self.manager.on_tiktok_status("disconnected")
        self.manager.on_tiktok_status("connected")
        await self.manager.handle_event("follow", event)
        self.assertEqual(len(self.sent), 1)
        await self.manager.handle_event("liveend", {})
        await self.manager.handle_event("follow", event)
        self.assertEqual(len(self.sent), 2)

    async def test_share_antispam_can_be_disabled(self):
        event = {"user": {"unique_id": "viewer2"}}
        await self.manager.handle_event("share", event)
        await self.manager.handle_event("share", event)
        self.assertEqual(len(self.sent), 1)
        config = self.manager.get_config()
        config["share"]["anti_spam"] = False
        self.manager.save_config(config)
        await self.manager.handle_event("share", event)
        self.assertEqual(len(self.sent), 2)

    async def test_comment_requires_exact_case(self):
        await self.manager.handle_event("comment", {"user": {"unique_id": "a"}, "comment": "action"})
        await self.manager.handle_event("comment", {"user": {"unique_id": "a"}, "comment": "Action"})
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0:3], ("comment", "a", "F"))

    async def test_gift_quantity_becomes_repeated_key_taps(self):
        await self.manager.handle_event("gift", {
            "user": {"unique_id": "giftuser"},
            "gift": {"name": "Rose"},
            "repeat_count": 5,
        })
        self.assertEqual(self.sent, [("gift", "giftuser", "A", 5, 100)])

    async def test_unknown_gift_is_ignored(self):
        await self.manager.handle_event("gift", {"user": {"unique_id": "a"}, "gift": {"name": "Lion"}, "count": 1})
        self.assertEqual(self.sent, [])

    async def test_streakable_gift_waits_for_final_event(self):
        await self.manager.handle_event("gift", {
            "user": {"unique_id": "giftuser"},
            "gift": {"name": "Rose", "streakable": True},
            "streaking": True,
            "repeat_count": 3,
        })
        self.assertEqual(self.sent, [])
        await self.manager.handle_event("gift", {
            "user": {"unique_id": "giftuser"},
            "gift": {"name": "Rose", "streakable": True},
            "streaking": False,
            "repeat_count": 5,
        })
        self.assertEqual(self.sent, [("gift", "giftuser", "A", 5, 100)])

    async def test_live_end_resets_follow_and_like_session_state(self):
        await self.manager.handle_event("follow", {"user": {"unique_id": "viewer1"}})
        await self.manager.handle_event("like", {"user": {"unique_id": "viewer1"}, "count": 10})
        await self.manager.handle_event("liveend", {})
        await self.manager.handle_event("follow", {"user": {"unique_id": "viewer1"}})
        await self.manager.handle_event("like", {"user": {"unique_id": "viewer1"}, "count": 20})
        self.assertEqual([item[0] for item in self.sent], ["follow", "follow", "like"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
