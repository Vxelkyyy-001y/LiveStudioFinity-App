"""TikTok event -> local Windows PC Bridge dispatcher for VoxelLive.

This module runs inside the Android Chaquopy runtime. It exposes a loopback-only
configuration API and forwards only validated key events to the paired Windows
bridge. Per-viewer counters/deduplication live for the current LIVE session.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

LOCAL_HOST = "127.0.0.1"
LOCAL_API_PORT = 8769
PC_DEFAULT_PORT = 8768
PC_BRIDGE_CONNECTED = False
PC_BRIDGE_LOCK = threading.RLock()

DEFAULT_CONFIG = {
    "enabled": False,
    "host": "",
    "port": PC_DEFAULT_PORT,
    "token": "",
    "delay_ms": 120,
    "gift_rules": [{"gift": "Rose", "key": "A", "enabled": True}],
    "like": {"enabled": False, "target": 20, "key": "B"},
    "follow": {"enabled": False, "key": "G"},
    "share": {"enabled": False, "anti_spam": True, "key": "H"},
    "comment": {"enabled": False, "text": "Action", "key": "F"},
}

ALLOWED_KEYS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") | {
    "SPACE", "ENTER", "ESC", "TAB", "BACKSPACE", "UP", "DOWN", "LEFT", "RIGHT",
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
}


def _read(value: Any, *names: str, default=None):
    for name in names:
        if isinstance(value, dict) and name in value:
            return value[name]
        try:
            result = getattr(value, name)
        except Exception:
            continue
        if result is not None:
            return result
    return default


def _user(event):
    user = _read(event, "user", "author", "user_info", default={})
    # Prefer stable platform identifiers for anti-spam/counters; use handle as fallback.
    identifier = _read(user, "user_id", "id", "sec_uid", "unique_id", "uniqueId", "username", "nickname", default="")
    return str(identifier or "").strip().lstrip("@")


def _clean_key(value):
    key = str(value or "").strip().upper()
    return key if key in ALLOWED_KEYS else ""


def _bounded_int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


class PCEventBridge:
    def __init__(self):
        self.backend = None
        self.data_dir = None
        self.config_path = None
        self.httpd = None
        self.api_thread = None
        self.watch_thread = None
        self._lock = threading.RLock()
        self._patched = False
        self._registered = set()
        self._event_types = {}
        self._like_totals = {}
        self._follow_seen = set()
        self._share_seen = set()
        self._active_room_id = ""
        self._last_tiktok_status = "disconnected"
        self._config = json.loads(json.dumps(DEFAULT_CONFIG))
        self._event_counters = {"gift": 0, "like": 0, "follow": 0, "share": 0, "comment": 0, "sent": 0, "failed": 0}

    def bind(self, backend, data_dir):
        self.backend = backend
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "pc_event_bridge.json"
        self._load_config()
        self._start_api()
        self._start_watcher()
        self._patch_tiktok_client()

    def _load_config(self):
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            self._config = self._normalize_config(raw)
        except FileNotFoundError:
            self._save_config_file()
        except Exception as exc:
            print("VoxelLive PC Bridge config ignored: %s" % type(exc).__name__, flush=True)

    def _save_config_file(self):
        if not self.config_path:
            return
        temporary = self.config_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._config, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(temporary), str(self.config_path))

    def _normalize_config(self, raw):
        source = raw if isinstance(raw, dict) else {}
        config = json.loads(json.dumps(DEFAULT_CONFIG))
        config["enabled"] = bool(source.get("enabled", False))
        host = str(source.get("host", "")).strip()
        config["host"] = host[:253]
        config["port"] = _bounded_int(source.get("port"), PC_DEFAULT_PORT, 1, 65535)
        config["token"] = str(source.get("token", "")).strip()[:128]
        config["delay_ms"] = _bounded_int(source.get("delay_ms"), 120, 40, 2000)
        rules = source.get("gift_rules", [])
        normalized_rules = []
        if isinstance(rules, list):
            for item in rules[:50]:
                if not isinstance(item, dict):
                    continue
                gift = str(item.get("gift", "")).strip()[:50]
                key = _clean_key(item.get("key"))
                if gift and key:
                    normalized_rules.append({"gift": gift, "key": key, "enabled": bool(item.get("enabled", True))})
        config["gift_rules"] = normalized_rules
        for name, defaults in (("like", DEFAULT_CONFIG["like"]), ("follow", DEFAULT_CONFIG["follow"]), ("share", DEFAULT_CONFIG["share"]), ("comment", DEFAULT_CONFIG["comment"])):
            incoming = source.get(name, {}) if isinstance(source.get(name, {}), dict) else {}
            block = dict(defaults)
            block["enabled"] = bool(incoming.get("enabled", defaults["enabled"]))
            block["key"] = _clean_key(incoming.get("key", defaults["key"])) or defaults["key"]
            if name == "like":
                block["target"] = _bounded_int(incoming.get("target"), 20, 1, 1_000_000)
            elif name == "share":
                block["anti_spam"] = bool(incoming.get("anti_spam", True))
            elif name == "comment":
                block["text"] = str(incoming.get("text", "Action"))[:80]
            config[name] = block
        return config

    def get_config(self):
        with self._lock:
            return json.loads(json.dumps(self._config))

    def save_config(self, payload):
        config = self._normalize_config(payload)
        with self._lock:
            self._config = config
            self._save_config_file()
        self._check_bridge_once()
        return config

    def _set_connected(self, value):
        global PC_BRIDGE_CONNECTED
        value = bool(value)
        with PC_BRIDGE_LOCK:
            PC_BRIDGE_CONNECTED = value

    def _bridge_url(self, path):
        config = self.get_config()
        host = config.get("host", "")
        port = int(config.get("port", PC_DEFAULT_PORT))
        return "http://%s:%d%s" % (host, port, path)

    def _headers(self):
        token = self.get_config().get("token", "")
        return {"Content-Type": "application/json", "X-VoxelLive-Token": token, "User-Agent": "VoxelLive-Android/3.3"}

    def _check_bridge_once(self):
        config = self.get_config()
        if not config.get("enabled") or not config.get("host") or not config.get("token"):
            self._set_connected(False)
            return False
        request = urllib.request.Request(self._bridge_url("/health"), headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=1.2) as response:
                data = json.loads(response.read(4096).decode("utf-8"))
                connected = response.status == 200 and data.get("ok") is True
        except Exception:
            connected = False
        self._set_connected(connected)
        return connected

    def _start_watcher(self):
        if self.watch_thread and self.watch_thread.is_alive():
            return
        def watch():
            while True:
                try:
                    state = getattr(self.backend, "state", {}) or {}
                    self.on_tiktok_status(state.get("tiktok_status", "disconnected"))
                except Exception:
                    self.on_tiktok_status("disconnected")
                self._check_bridge_once()
                time.sleep(3.0)
        self.watch_thread = threading.Thread(target=watch, name="VoxelLive-PC-Bridge-Watch", daemon=True)
        self.watch_thread.start()

    def snapshot(self):
        with PC_BRIDGE_LOCK:
            connected = PC_BRIDGE_CONNECTED
        config = self.get_config()
        return {
            "ok": True,
            "enabled": config["enabled"],
            "connected": connected,
            "host": config["host"],
            "port": config["port"],
            "events": dict(self._event_counters),
            "available_events": sorted(self._event_types.keys()),
        }

    def _start_api(self):
        if self.httpd is not None:
            return
        manager = self
        class Handler(BaseHTTPRequestHandler):
            def _reply(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:8766")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                self.wfile.write(body)
            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:8766")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()
            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path == "/config": self._reply(200, manager.get_config())
                elif path == "/status": self._reply(200, manager.snapshot())
                else: self._reply(404, {"ok": False, "message": "Not found"})
            def do_POST(self):
                if self.path.split("?", 1)[0] != "/config":
                    self._reply(404, {"ok": False, "message": "Not found"}); return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 2 or length > 65536: raise ValueError("Invalid body length")
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    config = manager.save_config(payload)
                    self._reply(200, {"ok": True, "config": config, "status": manager.snapshot()})
                except Exception as exc:
                    self._reply(400, {"ok": False, "message": str(exc)[:160]})
            def log_message(self, *_args): return
        class LoopbackServer(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True
        try:
            self.httpd = LoopbackServer((LOCAL_HOST, LOCAL_API_PORT), Handler)
        except OSError as exc:
            print("VoxelLive PC Bridge local API unavailable: %s" % type(exc).__name__, flush=True)
            return
        self.api_thread = threading.Thread(target=self.httpd.serve_forever, name="VoxelLive-PC-Event-API", daemon=True)
        self.api_thread.start()

    def _patch_tiktok_client(self):
        if self._patched:
            return
        try:
            import TikTokLive
            import TikTokLive.events as events
            client_class = TikTokLive.TikTokLiveClient
        except Exception as exc:
            print("VoxelLive PC Bridge cannot load TikTok event types: %s" % type(exc).__name__, flush=True)
            return
        names = ("GiftEvent", "LikeEvent", "FollowEvent", "ShareEvent", "CommentEvent", "LiveEndEvent")
        self._event_types = {name.removesuffix("Event").lower(): getattr(events, name) for name in names if getattr(events, name, None) is not None}
        original_add = getattr(client_class, "add_listener", None)
        original_init = getattr(client_class, "__init__", None)
        if not callable(original_add) or not callable(original_init):
            return
        manager = self
        marker = "_voxellive_pc_event_listener_"
        def install(client):
            for event_name, event_class in manager._event_types.items():
                attribute = marker + event_name
                if getattr(client, attribute, False):
                    continue
                async def callback(event, kind=event_name):
                    await manager.handle_event(kind, event)
                try:
                    original_add(client, event_class, callback)
                    setattr(client, attribute, True)
                except Exception as exc:
                    print("VoxelLive PC Bridge listener %s failed: %s" % (event_name, type(exc).__name__), flush=True)
        if not getattr(original_init, "_voxellive_pc_event_init_patch", False):
            @__import__("functools").wraps(original_init)
            def init_with_events(client, *args, **kwargs):
                result = original_init(client, *args, **kwargs)
                install(client)
                return result
            init_with_events._voxellive_pc_event_init_patch = True
            client_class.__init__ = init_with_events
        for value in vars(self.backend).values():
            try:
                if isinstance(value, client_class): install(value)
            except Exception:
                pass
        self._patched = True
        print("VoxelLive PC Bridge listeners: %s" % ", ".join(sorted(self._event_types)), flush=True)

    async def handle_event(self, kind, event):
        kind = str(kind).lower()
        if kind == "liveend":
            with self._lock:
                self._like_totals.clear()
                self._follow_seen.clear()
                self._share_seen.clear()
                self._active_room_id = ""
            return
        config = self.get_config()
        if not config.get("enabled"):
            return
        username = _user(event)
        if not username:
            username = "unknown"
        common = _read(event, "common", default={})
        room_id = str(_read(event, "room_id", "roomId", default=_read(common, "room_id", "roomId", default="")) or "")
        if room_id:
            with self._lock:
                if self._active_room_id and self._active_room_id != room_id:
                    self._like_totals.clear()
                    self._follow_seen.clear()
                    self._share_seen.clear()
                self._active_room_id = room_id
        key = ""
        repeats = 1
        if kind == "gift":
            gift = _read(event, "gift", "gift_info", default={})
            streakable = bool(_read(gift, "streakable", default=(_read(gift, "type", default=0) == 1)))
            streaking = bool(_read(event, "streaking", default=False))
            if streakable and streaking:
                # Streakable gifts emit intermediate events. Only run after the streak ends.
                return
            gift_name = _read(gift, "name", "gift_name", default=None) or _read(event, "gift_name", "name", default="")
            gift_name = str(gift_name or "").strip()
            for rule in config.get("gift_rules", []):
                if rule.get("enabled") and str(rule.get("gift", "")).casefold() == gift_name.casefold():
                    key = _clean_key(rule.get("key"))
                    break
            quantity = _read(event, "repeat_count", "repeatCount", "gift_count", "giftCount", "quantity", "count", default=1)
            repeats = _bounded_int(quantity, 1, 1, 100)
        elif kind == "like":
            block = config.get("like", {})
            if not block.get("enabled"):
                return
            target = _bounded_int(block.get("target"), 20, 1, 1_000_000)
            delta = _bounded_int(_read(event, "count", "like_count", "likeCount", default=1), 1, 1, 1_000_000)
            with self._lock:
                previous = self._like_totals.get(username, 0)
                current = previous + delta
                self._like_totals[username] = current
            repeats = (current // target) - (previous // target)
            key = _clean_key(block.get("key"))
            if repeats <= 0:
                return
        elif kind == "follow":
            block = config.get("follow", {})
            if not block.get("enabled"):
                return
            with self._lock:
                if username in self._follow_seen:
                    return
                self._follow_seen.add(username)
            key = _clean_key(block.get("key"))
        elif kind == "share":
            block = config.get("share", {})
            if not block.get("enabled"):
                return
            with self._lock:
                if block.get("anti_spam") and username in self._share_seen:
                    return
                if block.get("anti_spam"):
                    self._share_seen.add(username)
            key = _clean_key(block.get("key"))
        elif kind == "comment":
            block = config.get("comment", {})
            if not block.get("enabled"):
                return
            actual = str(_read(event, "comment", "content", "text", default=""))
            expected = str(block.get("text", ""))
            if not expected or actual != expected:
                return
            key = _clean_key(block.get("key"))
        else:
            return
        if not key:
            return
        with self._lock:
            self._event_counters[kind] = self._event_counters.get(kind, 0) + 1
        self._dispatch_key(kind, username, key, repeats, config.get("delay_ms", 120))

    def _dispatch_key(self, kind, username, key, repeats, delay_ms):
        def send():
            config = self.get_config()
            if not config.get("enabled") or not self._check_bridge_once():
                with self._lock: self._event_counters["failed"] += 1
                return
            payload = {"type": kind, "username": username[:50], "key": key, "repeat": _bounded_int(repeats, 1, 1, 100), "delay_ms": _bounded_int(delay_ms, 120, 40, 2000)}
            request = urllib.request.Request(self._bridge_url("/event"), data=json.dumps(payload).encode("utf-8"), headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(request, timeout=2.0) as response:
                    result = json.loads(response.read(4096).decode("utf-8"))
                    if response.status != 200 or not result.get("ok"):
                        raise RuntimeError("PC Bridge rejected event")
                with self._lock: self._event_counters["sent"] += 1
            except Exception as exc:
                self._set_connected(False)
                with self._lock: self._event_counters["failed"] += 1
                print("VoxelLive PC Bridge event send failed: %s" % type(exc).__name__, flush=True)
        threading.Thread(target=send, name="VoxelLive-PC-Key-Event", daemon=True).start()

    def on_tiktok_status(self, status):
        """Track connection state without resetting a LIVE session on reconnect.

        Follow/Share deduplication and per-viewer Like counters are reset only
        by LiveEndEvent or a changed room ID. A temporary network disconnect
        must not let the same viewer trigger Follow again during the same LIVE.
        """
        self._last_tiktok_status = str(status or "disconnected").lower()


PC_EVENT_BRIDGE = PCEventBridge()
