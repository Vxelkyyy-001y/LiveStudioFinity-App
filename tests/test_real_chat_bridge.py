import asyncio
import importlib.util
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock


PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
LAUNCHER_DIR = PROJECT_ROOT / "app/src/main/python"
sys.path.insert(0, str(LAUNCHER_DIR))
LAUNCHER = LAUNCHER_DIR / "local_launcher.py"
SPEC = importlib.util.spec_from_file_location("voxellive_launcher_under_test", LAUNCHER)
LAUNCHER_MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LAUNCHER_MODULE
SPEC.loader.exec_module(LAUNCHER_MODULE)


class CommentEvent:
    pass


class FakeServer:
    def __init__(self, data_dir, connected=True):
        self.DATA_DIR = data_dir
        self.state = {
            "tiktok_status": "connected",
            "minecraft_connected": connected,
        }
        self.sent_commands = []

    async def send_minecraft_command_async(self, command):
        self.sent_commands.append(command)
        return {"ok": True}


class RealChatBridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        class FakeTikTokClient:
            def __init__(self, *args, **kwargs):
                self.listeners = {}

            def add_listener(self, event_type, callback):
                self.listeners.setdefault(event_type, []).append(callback)
                return self

        self.FakeTikTokClient = FakeTikTokClient
        self.fake_tiktok = types.ModuleType("TikTokLive")
        self.fake_tiktok.TikTokLiveClient = FakeTikTokClient
        self.fake_events = types.ModuleType("TikTokLive.events")
        self.fake_events.CommentEvent = CommentEvent
        self.module_patcher = mock.patch.dict(
            sys.modules,
            {"TikTokLive": self.fake_tiktok, "TikTokLive.events": self.fake_events},
        )
        self.module_patcher.start()
        self.server = FakeServer(self.temp_dir.name)
        self.manager = LAUNCHER_MODULE._RealChatManager()
        self.manager.bind(self.server)
        self.manager.enable(True)

    def tearDown(self):
        self.module_patcher.stop()
        self.temp_dir.cleanup()

    async def test_listener_attached_when_client_is_created(self):
        client = self.FakeTikTokClient()
        self.assertIn(CommentEvent, client.listeners)
        self.assertEqual(len(client.listeners[CommentEvent]), 1)

    async def test_comment_is_sent_as_colored_json_safe_tellraw(self):
        client = self.FakeTikTokClient()
        callback = client.listeners[CommentEvent][0]
        event = types.SimpleNamespace(
            user=types.SimpleNamespace(unique_id="zidan"),
            comment='Halo "Voxel" \\ world',
        )
        await callback(event)

        self.assertEqual(len(self.server.sent_commands), 1)
        command = self.server.sent_commands[0]
        self.assertTrue(command.startswith("tellraw @a "))
        payload = json.loads(command[len("tellraw @a "):])
        self.assertEqual(payload["rawtext"][0]["text"], "§ezidan ")
        self.assertEqual(payload["rawtext"][1]["text"], '§fHalo "Voxel" \\ world')
        snapshot = self.manager.snapshot()
        self.assertEqual(snapshot["comments_received"], 1)
        self.assertEqual(snapshot["comments_forwarded"], 1)
        self.assertEqual(snapshot["comments_failed"], 0)
        self.assertTrue(snapshot["listener_installed"])

    async def test_comment_is_not_sent_when_minecraft_is_disconnected(self):
        self.server.state["minecraft_connected"] = False
        client = self.FakeTikTokClient()
        callback = client.listeners[CommentEvent][0]
        event = types.SimpleNamespace(
            user=types.SimpleNamespace(unique_id="viewer"),
            comment="Hello",
        )
        await callback(event)
        self.assertEqual(self.server.sent_commands, [])
        self.assertEqual(self.manager.snapshot()["comments_forwarded"], 0)

    async def test_disabled_bridge_does_not_forward_comments(self):
        self.manager.enable(False)
        client = self.FakeTikTokClient()
        callback = client.listeners[CommentEvent][0]
        event = types.SimpleNamespace(
            user=types.SimpleNamespace(unique_id="viewer"),
            comment="Hello",
        )
        await callback(event)
        self.assertEqual(self.server.sent_commands, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
