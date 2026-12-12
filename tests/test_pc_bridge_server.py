import importlib.util
import json
import pathlib
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "bridge/pc_bridge.py"
SPEC = importlib.util.spec_from_file_location("voxellive_pc_bridge_under_test", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PCBridgeServerTests(unittest.TestCase):
    def test_letter_and_special_key_mapping(self):
        self.assertEqual(MODULE.key_code("a"), ord("A"))
        self.assertEqual(MODULE.key_code("SPACE"), 0x20)
        self.assertEqual(MODULE.key_code("F12"), 0x7B)

    def test_rejects_unapproved_keys(self):
        with self.assertRaises(ValueError):
            MODULE.key_code("CTRL+ALT+DELETE")

    def test_authenticated_health_and_key_event_endpoint(self):
        token = "test-token-for-unit-tests-123456"
        server = MODULE.create_server({"token": token, "port": 0})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            wrong = urllib.request.Request(base + "/health", headers={"X-VoxelLive-Token": "wrong"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(wrong, timeout=2)
            self.assertEqual(error.exception.code, 401)

            correct = urllib.request.Request(base + "/health", headers={"X-VoxelLive-Token": token})
            with urllib.request.urlopen(correct, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(response.read().decode("utf-8"))["ok"])

            payload = json.dumps({"type": "like", "key": "A", "repeat": 2, "delay_ms": 80}).encode()
            event = urllib.request.Request(
                base + "/event", data=payload, method="POST",
                headers={"Content-Type": "application/json", "X-VoxelLive-Token": token},
            )
            with mock.patch.object(MODULE, "press_key") as press:
                with urllib.request.urlopen(event, timeout=2) as response:
                    result = json.loads(response.read().decode("utf-8"))
                    self.assertEqual(response.status, 200)
                    self.assertTrue(result["ok"])
                press.assert_called_once_with("A", 2, 80)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
