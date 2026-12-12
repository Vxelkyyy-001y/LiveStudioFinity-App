"""VoxelLive Windows PC Bridge.

Receives authenticated event-to-key commands from the paired Android app and
sends keyboard taps to the foreground Windows application.
"""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "0.0.0.0"
DEFAULT_PORT = 8768
MAX_BODY = 8192
ALLOWED_KEYS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") | {
    "SPACE", "ENTER", "ESC", "TAB", "BACKSPACE", "UP", "DOWN", "LEFT", "RIGHT",
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
}
VK_SPECIAL = {
    "SPACE": 0x20, "ENTER": 0x0D, "ESC": 0x1B, "TAB": 0x09, "BACKSPACE": 0x08,
    "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    **{"F%d" % number: 0x70 + number - 1 for number in range(1, 13)},
}


def config_path() -> Path:
    root = Path(os.environ.get("APPDATA") or Path.home()) / "VoxelLivePCBridge"
    root.mkdir(parents=True, exist_ok=True)
    return root / "config.json"


def load_config() -> dict:
    path = config_path()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        config = {}
    token = str(config.get("token", "")).strip()
    if len(token) < 24:
        token = secrets.token_urlsafe(32)
    try:
        port = int(config.get("port", DEFAULT_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    if not 1 <= port <= 65535:
        port = DEFAULT_PORT
    config = {"token": token, "port": port}
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config


def key_code(key: str) -> int:
    normalized = str(key or "").strip().upper()
    if normalized not in ALLOWED_KEYS:
        raise ValueError("Keybind tidak diizinkan")
    if normalized in VK_SPECIAL:
        return VK_SPECIAL[normalized]
    if len(normalized) == 1 and normalized.isalnum():
        return ord(normalized)
    raise ValueError("Keybind tidak valid")


def press_key(key: str, repeat: int = 1, delay_ms: int = 120) -> None:
    if os.name != "nt":
        raise RuntimeError("Keyboard injection hanya tersedia pada Windows")
    vk = key_code(key)
    repeat = max(1, min(100, int(repeat)))
    delay_ms = max(40, min(2000, int(delay_ms)))
    user32 = ctypes.windll.user32
    keyup = 0x0002
    extended = 0x0001 if str(key).strip().upper() in {"UP", "DOWN", "LEFT", "RIGHT"} else 0
    for index in range(repeat):
        user32.keybd_event(vk, 0, extended, 0)
        time.sleep(0.025)
        user32.keybd_event(vk, 0, keyup | extended, 0)
        if index + 1 < repeat:
            time.sleep(delay_ms / 1000.0)


def local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def create_server(config: dict):
    token = config["token"]

    class Handler(BaseHTTPRequestHandler):
        server_version = "VoxelLivePCBridge/1.0"

        def _send(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            from hmac import compare_digest
            supplied = self.headers.get("X-VoxelLive-Token", "")
            return compare_digest(str(supplied), str(token))

        def do_GET(self):
            if self.path.split("?", 1)[0] != "/health":
                self._send(404, {"ok": False, "message": "Not found"})
                return
            if not self._authorized():
                self._send(401, {"ok": False, "message": "Pairing code salah"})
                return
            self._send(200, {"ok": True, "service": "VoxelLive PC Bridge", "version": "1.0"})

        def do_POST(self):
            if self.path.split("?", 1)[0] != "/event":
                self._send(404, {"ok": False, "message": "Not found"})
                return
            if not self._authorized():
                self._send(401, {"ok": False, "message": "Pairing code salah"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > MAX_BODY:
                    raise ValueError("Ukuran request tidak valid")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                event_type = str(payload.get("type", "event"))[:20]
                key = str(payload.get("key", "")).strip().upper()
                count = max(1, min(100, int(payload.get("repeat", 1))))
                delay = max(40, min(2000, int(payload.get("delay_ms", 120))))
                key_code(key)
                press_key(key, count, delay)
                print("[%s] %s -> %s (%d tap)" % (time.strftime("%H:%M:%S"), event_type, key, count), flush=True)
                self._send(200, {"ok": True, "key": key, "repeat": count})
            except Exception as exc:
                self._send(400, {"ok": False, "message": str(exc)[:160]})

        def log_message(self, fmt, *args):
            print("[HTTP] " + (fmt % args), flush=True)

    class BridgeHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return BridgeHTTPServer((HOST, int(config["port"])), Handler)


def main() -> int:
    if os.name != "nt":
        print("VoxelLive PC Bridge harus dijalankan di Windows.", flush=True)
        return 2
    config = load_config()
    try:
        server = create_server(config)
    except OSError as exc:
        print("Tidak dapat membuka port %s: %s" % (config["port"], exc), flush=True)
        print("Tutup Bridge lain atau ubah port di config.json.", flush=True)
        input("Tekan Enter untuk keluar...")
        return 1
    print("=" * 56)
    print(" VOXELLIVE PC BRIDGE 1.0")
    print("=" * 56)
    print("Status : RUNNING")
    print("Alamat : http://%s:%s" % (local_ip(), config["port"]))
    print("Port   : %s" % config["port"])
    print("Pairing code (rahasia): %s" % config["token"])
    print("Masukkan IP dan pairing code ini di menu PC Bridge VoxelLive.")
    print("Pilih jendela game/aplikasi tujuan agar menerima tombol keyboard.")
    print("Jangan bagikan pairing code atau port ke internet publik.")
    print("Tekan Ctrl+C untuk menghentikan Bridge.")
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nMenghentikan VoxelLive PC Bridge...")
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
