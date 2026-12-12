"""Runtime shim: keep VoxelLive local to this installation and extend command tokens."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import sys
import threading
import time
from urllib.parse import urlparse
from functools import wraps
from pathlib import Path

import pc_event_bridge

LOCAL_HOST = "127.0.0.1"
DASHBOARD_PORT = 8766
MINECRAFT_PORT = 6464
STATUS_BRIDGE_PORT = 8767
FOLLOW_COMMAND_SEPARATOR = "__VOXELLIVE_FOLLOW_BREAK_311__"
_CURRENT_GIFT_AMOUNT = contextvars.ContextVar("voxellive_current_gift_amount", default="1")
_AMOUNT_KEYS = ("repeat_count", "repeatCount", "gift_count", "giftCount", "quantity", "amount", "count", "repeat")
_NESTED_EVENT_KEYS = ("gift", "gift_info", "data", "event", "payload", "common", "msg")


def _positive_amount(value):
    try:
        amount = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return str(amount) if 0 < amount <= 1_000_000 else None


def _extract_gift_amount(args, kwargs):
    """Find TikTok's repeat_count/count without mistaking gift diamond value for quantity."""
    seen = set()

    def visit(value, depth=0):
        if value is None or depth > 4:
            return None
        identity = id(value)
        if identity in seen:
            return None
        seen.add(identity)

        if isinstance(value, dict):
            lowered = {str(key).lower(): item for key, item in value.items()}
            for key in _AMOUNT_KEYS:
                amount = _positive_amount(lowered.get(key.lower()))
                if amount is not None:
                    return amount
            for key in _NESTED_EVENT_KEYS:
                if key in lowered:
                    amount = visit(lowered[key], depth + 1)
                    if amount is not None:
                        return amount
            # Some SDK event payloads wrap GiftEvent fields in one nested object.
            for item in value.values():
                if isinstance(item, (dict, list, tuple)):
                    amount = visit(item, depth + 1)
                    if amount is not None:
                        return amount
            return None

        if isinstance(value, (list, tuple)):
            for item in value:
                amount = visit(item, depth + 1)
                if amount is not None:
                    return amount
            return None

        for key in _AMOUNT_KEYS:
            try:
                raw = getattr(value, key)
            except Exception:
                continue
            amount = _positive_amount(raw)
            if amount is not None:
                return amount
        for key in _NESTED_EVENT_KEYS:
            try:
                nested = getattr(value, key)
            except Exception:
                continue
            amount = visit(nested, depth + 1)
            if amount is not None:
                return amount
        return None

    # Explicit keyword arguments are checked before event objects.
    direct = visit(kwargs)
    if direct is not None:
        return direct
    direct = visit(args)
    return direct or "1"


def _replace_amount_in_result(value, amount):
    if isinstance(value, str):
        return value.replace("AmountGift", amount)
    if isinstance(value, list):
        return [_replace_amount_in_result(item, amount) for item in value]
    if isinstance(value, tuple):
        return tuple(_replace_amount_in_result(item, amount) for item in value)
    return value


def _patch_amount_expander(server):
    patched = False
    for function_name in ("expand_gift_placeholders", "_expand_gift_placeholders"):
        original = getattr(server, function_name, None)
        if not callable(original) or getattr(original, "_voxellive_amount_patched", False):
            continue

        @wraps(original)
        def expand_wrapper(*args, __original=original, **kwargs):
            result = __original(*args, **kwargs)
            return _replace_amount_in_result(result, _CURRENT_GIFT_AMOUNT.get())

        expand_wrapper._voxellive_amount_patched = True
        setattr(server, function_name, expand_wrapper)
        patched = True

    processor = getattr(server, "process_tiktok_gift", None)
    if callable(processor) and not getattr(processor, "_voxellive_amount_context_patched", False):
        if inspect.iscoroutinefunction(processor):
            @wraps(processor)
            async def process_gift_wrapper(*args, **kwargs):
                token = _CURRENT_GIFT_AMOUNT.set(_extract_gift_amount(args, kwargs))
                try:
                    return await processor(*args, **kwargs)
                finally:
                    _CURRENT_GIFT_AMOUNT.reset(token)
        else:
            @wraps(processor)
            def process_gift_wrapper(*args, **kwargs):
                amount = _extract_gift_amount(args, kwargs)
                token = _CURRENT_GIFT_AMOUNT.set(amount)
                try:
                    result = processor(*args, **kwargs)
                except BaseException:
                    _CURRENT_GIFT_AMOUNT.reset(token)
                    raise
                _CURRENT_GIFT_AMOUNT.reset(token)
                if inspect.isawaitable(result):
                    async def await_with_amount():
                        async_token = _CURRENT_GIFT_AMOUNT.set(amount)
                        try:
                            return await result
                        finally:
                            _CURRENT_GIFT_AMOUNT.reset(async_token)
                    return await_with_amount()
                return result

        process_gift_wrapper._voxellive_amount_context_patched = True
        server.process_tiktok_gift = process_gift_wrapper
        patched = True

    return patched


def _find_encoded_command(args, kwargs):
    for key, value in kwargs.items():
        if isinstance(value, str) and FOLLOW_COMMAND_SEPARATOR in value:
            return ("kw", key, value)
    for index, value in enumerate(args):
        if isinstance(value, str) and FOLLOW_COMMAND_SEPARATOR in value:
            return ("arg", index, value)
    return None


def _replace_command_arg(args, kwargs, location, command):
    new_args = list(args)
    new_kwargs = dict(kwargs)
    kind, key, _old_value = location
    if kind == "kw":
        new_kwargs[key] = command
    else:
        new_args[key] = command
    return tuple(new_args), new_kwargs


def _split_encoded_commands(value):
    return [part.strip() for part in value.split(FOLLOW_COMMAND_SEPARATOR) if part.strip()]


def _patch_multiline_sender(server, function_name):
    original = getattr(server, function_name, None)
    if not callable(original) or getattr(original, "_voxellive_multiline_patched", False):
        return False

    if inspect.iscoroutinefunction(original):
        @wraps(original)
        async def sender_wrapper(*args, **kwargs):
            location = _find_encoded_command(args, kwargs)
            if location is None:
                return await original(*args, **kwargs)
            commands = _split_encoded_commands(location[2])
            if not commands:
                return False
            result = None
            for command in commands:
                call_args, call_kwargs = _replace_command_arg(args, kwargs, location, command)
                result = await original(*call_args, **call_kwargs)
                if result is False:
                    return False
            return result
    else:
        @wraps(original)
        def sender_wrapper(*args, **kwargs):
            location = _find_encoded_command(args, kwargs)
            if location is None:
                return original(*args, **kwargs)
            commands = _split_encoded_commands(location[2])
            if not commands:
                return False
            first_args, first_kwargs = _replace_command_arg(args, kwargs, location, commands[0])
            first_result = original(*first_args, **first_kwargs)
            if inspect.isawaitable(first_result):
                async def finish_async_sequence():
                    result = await first_result
                    if result is False:
                        return False
                    for command in commands[1:]:
                        call_args, call_kwargs = _replace_command_arg(args, kwargs, location, command)
                        result = original(*call_args, **call_kwargs)
                        if inspect.isawaitable(result):
                            result = await result
                        if result is False:
                            return False
                    return result
                return finish_async_sequence()
            result = first_result
            for index, command in enumerate(commands[1:], start=1):
                call_args, call_kwargs = _replace_command_arg(args, kwargs, location, command)
                result = original(*call_args, **call_kwargs)
                if inspect.isawaitable(result):
                    async def finish_remaining(previous_result=result, remaining=commands[index + 1:]):
                        current = await previous_result
                        if current is False:
                            return False
                        for next_command in remaining:
                            next_args, next_kwargs = _replace_command_arg(args, kwargs, location, next_command)
                            current = original(*next_args, **next_kwargs)
                            if inspect.isawaitable(current):
                                current = await current
                            if current is False:
                                return False
                        return current
                    return finish_remaining()
                if result is False:
                    return False
            return result

    sender_wrapper._voxellive_multiline_patched = True
    setattr(server, function_name, sender_wrapper)
    return True


def _patch_follow_multiline(server):
    patched = False
    # Patch the lowest-level sender(s): dispatch_live_command applies cooldown once
    # before this layer, then each line is sent in order through the same connection.
    for name in ("send_minecraft_command_async", "send_minecraft_command"):
        patched = _patch_multiline_sender(server, name) or patched
    return patched


def _patch_runtime_features(server):
    amount_ok = _patch_amount_expander(server)
    follow_ok = _patch_follow_multiline(server)
    print(
        "VoxelLive feature extensions: AmountGift=%s, multiline Follow=%s"
        % ("ready" if amount_ok else "helper not found", "ready" if follow_ok else "sender not found")
    )



class _AndroidStatusBridge:
    """Expose the connection booleans needed by the Android notification.

    This endpoint binds to loopback only and does not expose account credentials,
    event contents, or dashboard configuration.
    """

    def __init__(self):
        self.server = None
        self.httpd = None
        self.thread = None
        self._lock = threading.RLock()

    def _snapshot(self):
        backend = self.server
        state = getattr(backend, "state", {}) or {}
        try:
            tiktok_status = str(state.get("tiktok_status", "disconnected")).lower()
        except Exception:
            tiktok_status = "disconnected"
        try:
            minecraft_connected = bool(state.get("minecraft_connected", False))
        except Exception:
            minecraft_connected = False
        with pc_event_bridge.PC_BRIDGE_LOCK:
            finity_connected = bool(pc_event_bridge.PC_BRIDGE_CONNECTED)
        return {
            "ok": True,
            "tiktok_connected": tiktok_status == "connected",
            "minecraft_connected": minecraft_connected,
            "finity_connected": finity_connected,
        }

    def start(self, backend):
        with self._lock:
            self.server = backend
            if self.httpd is not None:
                return

            bridge = self

            class StatusHandler(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.path.split("?", 1)[0] != "/status":
                        self.send_error(404)
                        return
                    body = json.dumps(bridge._snapshot(), separators=(",", ":")).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, _format, *_args):
                    return

            class LoopbackStatusServer(ThreadingHTTPServer):
                daemon_threads = True
                allow_reuse_address = True

            try:
                self.httpd = LoopbackStatusServer((LOCAL_HOST, STATUS_BRIDGE_PORT), StatusHandler)
            except OSError:
                # A previous in-process server may still own the port after an
                # Activity recreation; leave that server in place.
                self.httpd = None
                raise

            self.thread = threading.Thread(
                target=self.httpd.serve_forever,
                name="VoxelLive-Android-StatusBridge",
                daemon=True,
            )
            self.thread.start()


_ANDROID_STATUS_BRIDGE = _AndroidStatusBridge()


class _AutoConnectManager:
    """Per-installation TikTok LIVE gate for initial connect and backend retries.

    The original VoxelLive listener and event callbacks remain in server.pyc.
    This wrapper only waits for TikTok's is_live() check before each connect().
    """

    POLL_SECONDS = 60
    CONFIG_NAME = "auto_connect.json"
    USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,50}$")

    def __init__(self):
        self.server = None
        self._lock = threading.RLock()
        self.enabled = False
        self.username = ""
        self.status = "off"
        self.detail = "Auto Connect nonaktif."
        self._generation = 0
        self._patched = False
        self._patch_error = ""
        self._handler_classes = set()

    def bind(self, server):
        self.server = server
        try:
            self._patch_tiktok_client()
        except Exception as exc:
            # Never prevent the existing app/backend from starting because an
            # optional Auto Connect hook could not be installed.
            self._patch_error = str(exc)
        self._patch_http_server_factory()
        self._patch_profile_switches()

    def _config_path(self):
        data_dir = getattr(self.server, "DATA_DIR", None) or os.environ.get("VOXELLIVE_DATA_DIR", "data")
        path = Path(data_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path / self.CONFIG_NAME

    def _save_config(self):
        with self._lock:
            payload = {"enabled": bool(self.enabled), "username": self.username}
        path = self._config_path()
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def _load_profile_config(self):
        try:
            payload = json.loads(self._config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
        username = str(payload.get("username", "")).strip().lstrip("@")
        enabled = bool(payload.get("enabled")) and bool(self.USERNAME_RE.fullmatch(username))
        with self._lock:
            self._generation += 1
            self.enabled = enabled
            self.username = username if enabled else username
            self.status = "waiting_live" if enabled else "off"
            self.detail = (
                f"Menunggu @{username} LIVE. Pemeriksaan LIVE dilakukan otomatis setiap {self.POLL_SECONDS} detik."
                if enabled else "Auto Connect nonaktif."
            )
        if enabled:
            self._schedule_listener_start()

    def _schedule_listener_start(self):
        def worker():
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                loop = getattr(self.server, "ws_loop", None)
                if loop is not None and loop.is_running():
                    try:
                        self._start_backend_listener()
                    except Exception as exc:
                        self._set_status("error", f"Tidak dapat memulai Auto Connect: {exc}")
                    return
                time.sleep(0.25)
            self._set_status("error", "Event loop VoxelLive belum siap. Buka kembali aplikasi atau tekan Auto Connect.")
        threading.Thread(target=worker, name="VoxelLive-AutoConnect-Restore", daemon=True).start()

    def _set_status(self, status, detail):
        with self._lock:
            self.status = status
            self.detail = str(detail)[:300]

    def is_enabled_for(self, client):
        with self._lock:
            if not self.enabled or not self.username:
                return False
            expected = self.username.casefold()
        client_name = str(getattr(client, "unique_id", "") or "").strip().lstrip("@").casefold()
        return not client_name or client_name == expected

    async def wait_until_live(self, client):
        while True:
            with self._lock:
                enabled = self.enabled
                expected = self.username
            if not enabled:
                raise asyncio.CancelledError("VoxelLive Auto Connect dinonaktifkan")

            client_name = str(getattr(client, "unique_id", "") or "").strip().lstrip("@").casefold()
            if client_name and client_name != expected.casefold():
                raise asyncio.CancelledError("Username Auto Connect berubah")

            self._set_status("checking_live", f"Memeriksa apakah @{expected} sedang LIVE…")
            try:
                live = bool(await client.is_live())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._set_status(
                    "checking_live",
                    f"Pemeriksaan LIVE gagal sementara ({type(exc).__name__}). Mencoba lagi dalam {self.POLL_SECONDS} detik."
                )
                await asyncio.sleep(self.POLL_SECONDS)
                continue

            if live:
                self._set_status("live_detected", f"@{expected} LIVE terdeteksi. Menyambungkan TikTok…")
                return

            self._set_status(
                "waiting_live",
                f"Menunggu @{expected} LIVE. Cek berikutnya dalam {self.POLL_SECONDS} detik."
            )
            await asyncio.sleep(self.POLL_SECONDS)

    def _patch_tiktok_client(self):
        if self._patched:
            return
        try:
            import TikTokLive
            client_class = TikTokLive.TikTokLiveClient
            original_connect = client_class.connect
        except Exception as exc:
            raise RuntimeError(f"TikTokLive tidak dapat dimuat untuk Auto Connect: {exc}") from exc

        if getattr(original_connect, "_voxellive_auto_connect_gate", False):
            self._patched = True
            return

        manager = self

        async def gated_connect(client, *args, **kwargs):
            if manager.is_enabled_for(client):
                await manager.wait_until_live(client)
                manager._set_status("connecting", "LIVE terdeteksi. Menghubungkan ke TikTok LIVE…")
            try:
                result = await original_connect(client, *args, **kwargs)
                if manager.is_enabled_for(client):
                    manager._set_status("reconnecting", "Koneksi TikTok berakhir. Memeriksa status LIVE sebelum menyambungkan ulang…")
                return result
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if manager.is_enabled_for(client):
                    manager._set_status("reconnecting", f"Koneksi terputus ({type(exc).__name__}). Memeriksa LIVE sebelum mencoba ulang…")
                raise

        gated_connect._voxellive_auto_connect_gate = True
        gated_connect._voxellive_original_connect = original_connect
        client_class.connect = gated_connect
        # A module-level import in the legacy backend holds the same class object;
        # changing its method above updates that reference without replacing it.
        self._patched = True

    def _call_on_backend_loop(self, function, *args):
        loop = getattr(self.server, "ws_loop", None)
        if loop is None or not loop.is_running():
            raise RuntimeError("Event loop VoxelLive belum siap")

        async def invoke():
            result = function(*args)
            if inspect.isawaitable(result):
                result = await result
            return result

        future = asyncio.run_coroutine_threadsafe(invoke(), loop)
        return future.result(timeout=25)

    def _start_backend_listener(self):
        state = getattr(self.server, "state", {}) or {}
        current_username = str(state.get("tiktok_username", "")).lstrip("@")
        current_status = str(state.get("tiktok_status", "disconnected"))
        with self._lock:
            username = self.username
            enabled = self.enabled
        if not enabled or not username:
            return {"ok": False, "message": "Auto Connect tidak aktif."}

        if current_username.casefold() == username.casefold() and current_status in ("connected", "connecting", "reconnecting"):
            return {"ok": True, "message": f"Auto Connect aktif untuk @{username}.", "already_running": True}

        if current_status not in ("", "disconnected"):
            stop_fn = getattr(self.server, "stop_tiktok_connection", None)
            if callable(stop_fn):
                self._call_on_backend_loop(stop_fn)

        start_fn = getattr(self.server, "start_tiktok_connection", None)
        if not callable(start_fn):
            raise RuntimeError("Fungsi koneksi TikTok backend tidak ditemukan")
        return self._call_on_backend_loop(start_fn, username)

    def enable(self, username):
        if self._patch_error:
            raise RuntimeError("Auto Connect belum tersedia: " + self._patch_error[:180])
        if not self._patched:
            raise RuntimeError("Auto Connect tidak berhasil menyiapkan pemeriksaan LIVE.")
        cleaned = str(username or "").strip().lstrip("@")
        if not self.USERNAME_RE.fullmatch(cleaned):
            raise ValueError("Username TikTok tidak valid. Gunakan huruf, angka, titik, atau garis bawah.")
        with self._lock:
            self._generation += 1
            self.enabled = True
            self.username = cleaned
            self.status = "waiting_live"
            self.detail = f"Auto Connect aktif. Menunggu @{cleaned} LIVE…"
        self._save_config()
        try:
            result = self._start_backend_listener()
        except Exception:
            self._set_status("error", "Auto Connect belum bisa dimulai. Periksa status server lalu coba lagi.")
            raise
        if isinstance(result, dict) and result.get("ok") is False:
            message = result.get("message") or "Backend menolak permintaan koneksi."
            self._set_status("error", message)
            raise RuntimeError(message)
        return {"ok": True, "message": f"Auto Connect aktif untuk @{cleaned}. Menunggu LIVE.", "auto_connect": self.snapshot()}

    def disable(self):
        with self._lock:
            self._generation += 1
            self.enabled = False
            self.status = "off"
            self.detail = "Auto Connect dinonaktifkan."
        self._save_config()
        stop_fn = getattr(self.server, "stop_tiktok_connection", None)
        if callable(stop_fn):
            try:
                self._call_on_backend_loop(stop_fn)
            except Exception as exc:
                return {"ok": True, "message": f"Auto Connect OFF. Listener sedang dihentikan: {exc}", "auto_connect": self.snapshot()}
        return {"ok": True, "message": "Auto Connect dinonaktifkan.", "auto_connect": self.snapshot()}

    def snapshot(self):
        with self._lock:
            enabled = self.enabled
            username = self.username
            status = self.status
            detail = self.detail
        state = getattr(self.server, "state", {}) or {}
        current_username = str(state.get("tiktok_username", "")).lstrip("@")
        current_status = str(state.get("tiktok_status", "disconnected"))
        if enabled and current_username.casefold() == username.casefold():
            if current_status == "connected":
                status = "connected"
                detail = f"Terhubung ke LIVE @{username}. Auto reconnect tetap aktif."
            elif current_status == "reconnecting" and status not in ("waiting_live", "checking_live"):
                status = "reconnecting"
        return {
            "enabled": enabled,
            "username": username,
            "status": status,
            "detail": detail,
            "poll_seconds": self.POLL_SECONDS,
        }

    def _send_json(self, handler, status_code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        handler.send_response(status_code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(raw)

    def _authorized(self, handler):
        auth = str(handler.headers.get("Authorization", ""))
        if not auth.lower().startswith("bearer "):
            return False
        token = auth[7:].strip()
        validator = getattr(self.server, "validate_local_token", None)
        if not callable(validator):
            return bool(getattr(self.server, "ACTIVE_USER_ID", None))
        try:
            result = validator(token)
        except Exception:
            return False
        if isinstance(result, tuple):
            return bool(result[0])
        return bool(result)

    def _handle_auto_get(self, handler):
        if not self._authorized(handler):
            self._send_json(handler, 401, {"ok": False, "message": "Login diperlukan."})
            return
        self._send_json(handler, 200, {"ok": True, **self.snapshot()})

    def _handle_auto_post(self, handler):
        if not self._authorized(handler):
            self._send_json(handler, 401, {"ok": False, "message": "Login diperlukan."})
            return
        try:
            length = int(handler.headers.get("Content-Length", "0"))
            if length < 0 or length > 8192:
                raise ValueError("Ukuran request tidak valid.")
            payload = json.loads(handler.rfile.read(length).decode("utf-8")) if length else {}
            if not isinstance(payload, dict):
                raise ValueError("Format request harus object JSON.")
            if bool(payload.get("enabled")):
                result = self.enable(payload.get("username", ""))
            else:
                result = self.disable()
            self._send_json(handler, 200, result)
        except ValueError as exc:
            self._send_json(handler, 400, {"ok": False, "message": str(exc), "auto_connect": self.snapshot()})
        except Exception as exc:
            self._send_json(handler, 503, {"ok": False, "message": str(exc)[:240], "auto_connect": self.snapshot()})

    def _patch_handler_class(self, handler_class):
        marker = id(handler_class)
        if marker in self._handler_classes:
            return
        original_get = handler_class.do_GET
        original_post = handler_class.do_POST
        manager = self

        def do_get(handler):
            path = urlparse(handler.path).path
            if path == "/api/tiktok/auto-connect/status":
                manager._handle_auto_get(handler)
                return
            return original_get(handler)

        def do_post(handler):
            path = urlparse(handler.path).path
            if path == "/api/tiktok/auto-connect":
                manager._handle_auto_post(handler)
                return
            return original_post(handler)

        handler_class.do_GET = do_get
        handler_class.do_POST = do_post
        self._handler_classes.add(marker)

    def _patch_http_server_factory(self):
        original_factory = getattr(self.server, "ThreadingHTTPServer", None)
        if not callable(original_factory) or getattr(original_factory, "_voxellive_auto_connect_factory", False):
            return
        manager = self

        def patched_factory(server_address, handler_class, *args, **kwargs):
            manager._patch_handler_class(handler_class)
            return original_factory(server_address, handler_class, *args, **kwargs)

        patched_factory._voxellive_auto_connect_factory = True
        self.server.ThreadingHTTPServer = patched_factory

    def _patch_profile_switches(self):
        activate = getattr(self.server, "activate_local_user", None)
        if callable(activate) and not getattr(activate, "_voxellive_auto_connect_hook", False):
            manager = self
            @wraps(activate)
            def activate_with_auto_restore(*args, **kwargs):
                result = activate(*args, **kwargs)
                manager._schedule_profile_restore()
                return result
            activate_with_auto_restore._voxellive_auto_connect_hook = True
            self.server.activate_local_user = activate_with_auto_restore

        deactivate = getattr(self.server, "deactivate_local_user", None)
        if callable(deactivate) and not getattr(deactivate, "_voxellive_auto_connect_hook", False):
            manager = self
            @wraps(deactivate)
            def deactivate_with_auto_pause(*args, **kwargs):
                with manager._lock:
                    manager._generation += 1
                    manager.enabled = False
                    manager.status = "off"
                    manager.detail = "Login keluar; Auto Connect dijeda."
                return deactivate(*args, **kwargs)
            deactivate_with_auto_pause._voxellive_auto_connect_hook = True
            self.server.deactivate_local_user = deactivate_with_auto_pause

    def _schedule_profile_restore(self):
        def restore():
            time.sleep(0.2)
            self._load_profile_config()
        threading.Thread(target=restore, name="VoxelLive-AutoConnect-Profile", daemon=True).start()

    def restore_after_server_start(self):
        # Restore the default local profile if it has an Auto Connect setting.
        # Account-profile activation is also hooked above and reloads its own file.
        self._schedule_profile_restore()


class _RealChatManager:
    """Reliable TikTok CommentEvent -> local Minecraft tellraw bridge."""

    CONFIG_NAME = "real_chat.json"
    MAX_USERNAME_CHARS = 48
    MAX_MESSAGE_CHARS = 240

    def __init__(self):
        self.server = None
        self.enabled = False
        self.status = "off"
        self.detail = "Real Chat nonaktif."
        self._lock = threading.RLock()
        self._registered_clients = set()
        self._handler_classes = set()
        self._patch_error = ""
        self._patched = False
        self._listener_installed = False
        self.received_count = 0
        self.forwarded_count = 0
        self.failed_count = 0
        self.last_sender = ""

    def bind(self, server):
        self.server = server
        self._load_config()
        try:
            self._patch_tiktok_client()
        except Exception as exc:
            self._patch_error = "%s: %s" % (type(exc).__name__, str(exc)[:160])
            print("VoxelLive Real Chat listener unavailable: %s" % self._patch_error, flush=True)
        self._patch_http_server_factory()

    def _config_path(self):
        data_dir = getattr(self.server, "DATA_DIR", None) or os.environ.get("VOXELLIVE_DATA_DIR", "data")
        path = Path(data_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path / self.CONFIG_NAME

    def _load_config(self):
        try:
            payload = json.loads(self._config_path().read_text(encoding="utf-8"))
            enabled = bool(payload.get("enabled", False))
        except (OSError, ValueError, TypeError):
            enabled = False
        with self._lock:
            self.enabled = enabled
            self.status = "enabled" if enabled else "off"
            self.detail = (
                "Real Chat aktif. Hubungkan TikTok LIVE dan Minecraft untuk meneruskan komentar."
                if enabled else "Real Chat nonaktif."
            )

    def _save_config(self):
        with self._lock:
            payload = {"enabled": bool(self.enabled)}
        path = self._config_path()
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    @staticmethod
    def _read_attr(obj, *names):
        for name in names:
            try:
                value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name)
            except Exception:
                continue
            if value is not None and str(value).strip():
                return value
        return None

    @staticmethod
    def _clean_single_line(value, max_chars):
        text = str(value or "")
        text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:max_chars]

    def _minecraft_is_connected(self):
        state = getattr(self.server, "state", {}) or {}
        return bool(state.get("minecraft_connected"))

    async def _forward_comment(self, event):
        with self._lock:
            if not self.enabled:
                return
            self.received_count += 1

        user = self._read_attr(event, "user")
        # TikTokLive 7.x exposes unique_id on the event's user object. Keep
        # username fallbacks for event objects returned by older SDK builds.
        raw_username = self._read_attr(user, "unique_id", "username", "uniqueId")
        if not raw_username:
            raw_username = self._read_attr(event, "unique_id", "username", "uniqueId")
        raw_comment = self._read_attr(event, "comment", "content", "text")
        username = self._clean_single_line(raw_username, self.MAX_USERNAME_CHARS).lstrip("@").replace("§", "")
        message = self._clean_single_line(raw_comment, self.MAX_MESSAGE_CHARS).replace("§", "")
        if not username or not message:
            with self._lock:
                self.failed_count += 1
                self.status = "error"
                self.detail = "Komentar TikTok diterima, tetapi username atau isi komentar kosong."
            print("VoxelLive Real Chat: event komentar tidak memiliki username/pesan", flush=True)
            return

        if not self._minecraft_is_connected():
            with self._lock:
                self.status = "waiting_minecraft"
                self.detail = "Komentar diterima, tetapi Minecraft belum terhubung. Komentar ini tidak diulang."
            print("VoxelLive Real Chat: komentar dari @%s dilewati; Minecraft belum terhubung" % username, flush=True)
            return

        tellraw_payload = json.dumps(
            {"rawtext": [{"text": "§e" + username + " "}, {"text": "§f" + message}]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        command = "tellraw @a " + tellraw_payload

        sender = getattr(self.server, "send_minecraft_command_async", None)
        if not callable(sender):
            sender = getattr(self.server, "send_minecraft_command", None)
        if not callable(sender):
            with self._lock:
                self.failed_count += 1
                self.status = "error"
                self.detail = "Fungsi pengirim command Minecraft tidak tersedia di backend."
            print("VoxelLive Real Chat: backend tidak menyediakan fungsi pengirim command", flush=True)
            return

        try:
            result = sender(command)
            if inspect.isawaitable(result):
                result = await result
            if result is False or (isinstance(result, dict) and result.get("ok") is False):
                with self._lock:
                    self.failed_count += 1
                    self.status = "waiting_minecraft"
                    self.detail = "Minecraft menolak command. Periksa koneksi /connect dan izin command."
                print("VoxelLive Real Chat: pengiriman command gagal untuk @%s; result=%r" % (username, result), flush=True)
                return
            with self._lock:
                self.forwarded_count += 1
                self.last_sender = username
                self.status = "ready"
                self.detail = "Komentar @%s berhasil diteruskan ke Minecraft." % username
            print("VoxelLive Real Chat: komentar @%s berhasil diteruskan" % username, flush=True)
        except Exception as exc:
            with self._lock:
                self.failed_count += 1
                self.status = "error"
                self.detail = "Gagal mengirim chat ke Minecraft: %s" % type(exc).__name__
            print("VoxelLive Real Chat send error: %s: %s" % (type(exc).__name__, str(exc)[:180]), flush=True)

    def _patch_tiktok_client(self):
        if self._patched:
            return
        import TikTokLive
        from TikTokLive.events import CommentEvent

        client_class = TikTokLive.TikTokLiveClient
        original_add_listener = getattr(client_class, "add_listener", None)
        if not callable(original_add_listener):
            raise RuntimeError("TikTokLiveClient.add_listener tidak tersedia")

        manager = self

        # Attach directly when each client is constructed. This does not depend
        # on the backend registering one of its own event handlers afterwards.
        original_init = getattr(client_class, "__init__", None)
        if callable(original_init) and not getattr(original_init, "_voxellive_real_chat_init_patch", False):
            @wraps(original_init)
            def init_with_real_chat(client, *args, **kwargs):
                result = original_init(client, *args, **kwargs)
                try:
                    manager._install_comment_listener(client, original_add_listener, CommentEvent)
                except Exception as exc:
                    manager._record_listener_error(exc)
                return result

            init_with_real_chat._voxellive_real_chat_init_patch = True
            init_with_real_chat._voxellive_original = original_init
            client_class.__init__ = init_with_real_chat

        # Also catch clients that register handlers through add_listener/on.
        if not getattr(original_add_listener, "_voxellive_real_chat_patch", False):
            @wraps(original_add_listener)
            def add_listener_with_real_chat(client, *args, **kwargs):
                result = original_add_listener(client, *args, **kwargs)
                try:
                    manager._install_comment_listener(client, original_add_listener, CommentEvent)
                except Exception as exc:
                    manager._record_listener_error(exc)
                return result

            add_listener_with_real_chat._voxellive_real_chat_patch = True
            add_listener_with_real_chat._voxellive_original = original_add_listener
            client_class.add_listener = add_listener_with_real_chat

        # A client can already have been created by the backend before the
        # runtime shim is bound; attach to any direct client global if present.
        for value in vars(self.server).values():
            try:
                if isinstance(value, client_class):
                    self._install_comment_listener(value, original_add_listener, CommentEvent)
            except Exception as exc:
                self._record_listener_error(exc)

        self._patched = True
        print("VoxelLive Real Chat: TikTokLive client hooks installed", flush=True)

    def _record_listener_error(self, exc):
        with self._lock:
            self._patch_error = "%s: %s" % (type(exc).__name__, str(exc)[:160])
            self.status = "error"
            self.detail = "Gagal memasang listener komentar TikTok: " + self._patch_error
        print("VoxelLive Real Chat listener error: %s" % self._patch_error, flush=True)

    def _install_comment_listener(self, client, original_add_listener, comment_event):
        client_id = id(client)
        if getattr(client, "_voxellive_real_chat_listener_installed", False):
            with self._lock:
                self._listener_installed = True
            return

        with self._lock:
            if client_id in self._registered_clients:
                return
            self._registered_clients.add(client_id)

        manager = self

        async def on_comment(event):
            await manager._forward_comment(event)

        try:
            original_add_listener(client, comment_event, on_comment)
            try:
                setattr(client, "_voxellive_real_chat_listener_installed", True)
            except Exception:
                pass
            with self._lock:
                self._listener_installed = True
                self._patch_error = ""
            print("VoxelLive Real Chat: CommentEvent listener attached to client", flush=True)
        except Exception:
            with self._lock:
                self._registered_clients.discard(client_id)
            raise

    def snapshot(self):
        with self._lock:
            enabled = self.enabled
            status = self.status
            detail = self.detail
            listener_installed = self._listener_installed
            patch_error = self._patch_error
            received = self.received_count
            forwarded = self.forwarded_count
            failed = self.failed_count
        if not enabled:
            return {"enabled": False, "status": "off", "detail": "Real Chat nonaktif."}

        state = getattr(self.server, "state", {}) or {}
        tiktok_status = str(state.get("tiktok_status", "disconnected"))
        if patch_error:
            status = "error"
            detail = "Listener komentar belum siap: " + patch_error
        elif tiktok_status != "connected":
            status = "waiting_tiktok"
            detail = "Real Chat aktif. Menunggu koneksi TikTok LIVE."
        elif not listener_installed:
            status = "enabled"
            detail = "TikTok tersambung, menunggu TikTokLiveClient dan pemasangan listener komentar."
        elif not self._minecraft_is_connected():
            status = "waiting_minecraft"
            detail = "Listener komentar siap. Hubungkan Minecraft dengan /connect."
        elif status not in ("error",):
            status = "ready"
            if not detail or detail.startswith("Real Chat aktif") or detail.startswith("TikTok terhubung"):
                detail = "Listener siap menerima komentar TikTok."
        return {
            "enabled": True,
            "status": status,
            "detail": detail,
            "listener_installed": listener_installed,
            "comments_received": received,
            "comments_forwarded": forwarded,
            "comments_failed": failed,
        }

    def enable(self, enabled):
        with self._lock:
            self.enabled = bool(enabled)
            self.status = "enabled" if self.enabled else "off"
            self.detail = (
                "Real Chat aktif. Hubungkan TikTok LIVE dan Minecraft untuk meneruskan komentar."
                if self.enabled else "Real Chat dinonaktifkan."
            )
        self._save_config()
        return {"ok": True, "message": self.detail, "real_chat": self.snapshot()}

    def _send_json(self, handler, status_code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        handler.send_response(status_code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(raw)

    def _authorized(self, handler):
        auth = str(handler.headers.get("Authorization", ""))
        if not auth.lower().startswith("bearer "):
            return False
        token = auth[7:].strip()
        validator = getattr(self.server, "validate_local_token", None)
        if not callable(validator):
            return bool(getattr(self.server, "ACTIVE_USER_ID", None))
        try:
            result = validator(token)
        except Exception:
            return False
        return bool(result[0] if isinstance(result, tuple) else result)

    def _handle_get(self, handler):
        if not self._authorized(handler):
            self._send_json(handler, 401, {"ok": False, "message": "Login diperlukan."})
            return
        self._send_json(handler, 200, {"ok": True, **self.snapshot()})

    def _handle_post(self, handler):
        if not self._authorized(handler):
            self._send_json(handler, 401, {"ok": False, "message": "Login diperlukan."})
            return
        try:
            length = int(handler.headers.get("Content-Length", "0"))
            if length < 0 or length > 4096:
                raise ValueError("Ukuran request tidak valid.")
            payload = json.loads(handler.rfile.read(length).decode("utf-8")) if length else {}
            if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
                raise ValueError("Payload harus berisi enabled true/false.")
            self._send_json(handler, 200, self.enable(payload["enabled"]))
        except ValueError as exc:
            self._send_json(handler, 400, {"ok": False, "message": str(exc)})
        except Exception as exc:
            self._send_json(handler, 503, {"ok": False, "message": str(exc)[:200]})

    def _patch_handler_class(self, handler_class):
        marker = id(handler_class)
        if marker in self._handler_classes:
            return
        original_get = handler_class.do_GET
        original_post = handler_class.do_POST
        manager = self

        def do_get(handler):
            if urlparse(handler.path).path == "/api/tiktok/real-chat/status":
                manager._handle_get(handler)
                return
            return original_get(handler)

        def do_post(handler):
            if urlparse(handler.path).path == "/api/tiktok/real-chat":
                manager._handle_post(handler)
                return
            return original_post(handler)

        handler_class.do_GET = do_get
        handler_class.do_POST = do_post
        self._handler_classes.add(marker)

    def _patch_http_server_factory(self):
        original_factory = getattr(self.server, "ThreadingHTTPServer", None)
        if not callable(original_factory) or getattr(original_factory, "_voxellive_real_chat_factory", False):
            return
        manager = self

        def patched_factory(server_address, handler_class, *args, **kwargs):
            manager._patch_handler_class(handler_class)
            return original_factory(server_address, handler_class, *args, **kwargs)

        patched_factory._voxellive_real_chat_factory = True
        self.server.ThreadingHTTPServer = patched_factory


_AUTO_CONNECT = _AutoConnectManager()
_REAL_CHAT = _RealChatManager()


def _patch_auto_connect(server):
    """Install additive Auto Connect hooks without replacing the legacy backend."""
    _AUTO_CONNECT.bind(server)

def _patch_real_chat(server):
    """Install the opt-in TikTok CommentEvent -> Minecraft bridge."""
    _REAL_CHAT.bind(server)

def start(runtime_dir: str, dependencies_dir: str, data_dir: str) -> str:
    runtime_path = str(Path(runtime_dir).resolve())
    dependency_path = str(Path(dependencies_dir).resolve())
    data_path = str(Path(data_dir).resolve())

    Path(data_path).mkdir(parents=True, exist_ok=True)
    os.environ["VOXELLIVE_DATA_DIR"] = data_path

    for search_path in (dependency_path, runtime_path):
        if search_path in sys.path:
            sys.path.remove(search_path)
        sys.path.insert(0, search_path)

    import server  # noqa: PLC0415 - import only after sys.path and data directory are set.

    server.HTTP_HOST = LOCAL_HOST
    server.MC_HOST = LOCAL_HOST
    server.HTTP_PORT = DASHBOARD_PORT
    server.MC_PORT = MINECRAFT_PORT
    server.get_lan_ip = lambda: LOCAL_HOST

    # Runtime patches only extend command placeholders and Follow command handling.
    # Original TikTok, presets, dashboard, and Minecraft WebSocket backend remain intact.
    _patch_runtime_features(server)
    _patch_auto_connect(server)
    _patch_real_chat(server)
    pc_event_bridge.PC_EVENT_BRIDGE.bind(server, data_path)

    start_fn = server.start_background
    signature = inspect.signature(start_fn)
    required_positional = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
        and parameter.default is inspect.Parameter.empty
    ]

    if len(required_positional) == 0:
        start_fn()
    elif len(required_positional) == 1:
        start_fn(data_path)
    else:
        raise RuntimeError(
            "Unsupported VoxelLive backend start_background signature: "
            + str(signature)
        )

    _AUTO_CONNECT.restore_after_server_start()
    try:
        _ANDROID_STATUS_BRIDGE.start(server)
    except Exception as exc:
        # Notification polling can report NOT CONNECTED if the optional bridge
        # cannot bind; never fail the main VoxelLive runtime for this endpoint.
        print(f"VoxelLive Android status bridge unavailable: {type(exc).__name__}: {exc}", flush=True)

    return f"VoxelLive local-only ready: HTTP {LOCAL_HOST}:{DASHBOARD_PORT}, " \
           f"Minecraft WebSocket {LOCAL_HOST}:{MINECRAFT_PORT}"
