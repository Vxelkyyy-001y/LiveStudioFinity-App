# VoxelLive Ultimate — Independent Mode 3.3.0

Project Android baru berdasarkan APK VoxelLive Ultimate terbaru yang dikirim untuk percakapan ini.

## Tujuan perubahan

Setiap pemasangan VoxelLive menjalankan backend lokal milik instalasi itu sendiri:

- Dashboard HTTP: `127.0.0.1:8766`
- Android PC-event controller: `127.0.0.1:8769` (loopback only)
- Android connection-status bridge: `127.0.0.1:8767` (loopback only)
- Minecraft Bedrock WebSocket: `127.0.0.1:6464`
- Windows VoxelLive PC Bridge: TCP/HTTP `0.0.0.0:8768` on the PC, protected by a pairing token
- Command Minecraft yang ditampilkan: `/connect ws://127.0.0.1:6464`
- Minecraft harus dipasang dan dijalankan pada HP yang sama dengan VoxelLive.
- Koneksi dari HP lain, IP LAN, atau jaringan internet lain tidak diterima oleh WebSocket lokal ini.
- Backend aslinya membatasi satu koneksi Minecraft aktif untuk satu instalasi.
- Data lokal tiap pemasangan disimpan di sandbox Android masing-masing (`files/voxellive-data`).

Internet TikTok LIVE dan Cloud API tetap digunakan langsung oleh masing-masing HP. Tidak ada relay WebSocket Minecraft bersama.

## Yang dipertahankan

Backend utama `server.pyc` dan arsip dependency asli dipertahankan tanpa perubahan. Dashboard mempertahankan desain VoxelLive yang ada dan mendapat panel LIVE Auto Connect dan Real Chat tambahan. File `app.js` dan `style.css` diperbarui untuk kontrol serta status fitur tersebut.

File `local_launcher.py` menambahkan lapisan runtime: ia mempertahankan binding lokal `HTTP_HOST` dan `MC_HOST`, dukungan AmountGift dan multi-command Follow, LIVE Auto Connect, notifikasi status, serta listener Real Chat. Modul baru `pc_event_bridge.py` menambahkan controller loopback untuk Event to Keybind dan koneksi terautentikasi ke Windows PC Bridge. Dashboard menambahkan halaman PC Bridge dan pengaturan event yang disimpan lokal.

## Penting: repository harus PRIVATE

Folder `app/src/main/assets/voxel_payload/` berisi payload backend VoxelLive yang dikompilasi dan dependency dari APK referensi. Jangan unggah repository ini sebagai public repository. Pilih **Private** saat membuat repository GitHub.

Jangan menaruh password, token admin, atau secret Cloudflare di source code.

## Build APK melalui GitHub Actions

1. Buat repository GitHub baru bernama `VoxelLive-Independent` dan pilih **Private**.
2. Extract ZIP project ini.
3. Upload seluruh isi folder project ke root repository, termasuk `.github/workflows/android.yml`.
4. Buka tab **Actions**.
5. Jalankan workflow **Build VoxelLive Independent APK**.
6. Setelah job berhasil, unduh artifact `VoxelLive-Independent-3.3.0-debug` dari job Android.
7. Unduh artifact `VoxelLive-PC-Bridge-Windows` dari job Windows untuk mendapatkan `VoxelLive-PC-Bridge.exe`.

Workflow memakai Java 17, Python 3.14 untuk Android, Python 3.12 untuk Windows, Gradle 8.13, Android SDK 36, AGP 8.10.1, dan Chaquopy 17.2.0.

## Instalasi berdampingan

Application ID build ini adalah `com.voxellive.independent`, berbeda dari APK referensi. Jadi build baru dapat dipasang berdampingan untuk pengujian tanpa mengganti aplikasi lama atau menghapus data lokal APK lama.

## PC Bridge dan Event to Keybind

1. Jalankan `VoxelLive-PC-Bridge.exe` di Windows. Jika Windows Firewall meminta izin, izinkan hanya untuk jaringan privat yang kamu percaya.
2. Jendela console menampilkan IP PC, port `8768`, dan pairing code. Jangan bagikan pairing code.
3. HP dan PC harus berada di Wi-Fi/LAN yang sama. Di VoxelLive, buka menu `PC Bridge`, masukkan IP PC dan pairing code, lalu tekan `Save & Connect`.
4. Simpan event mapping di halaman yang sama. Format Gift: `Rose = A` (satu aturan per baris). Pilih jendela game/aplikasi di PC agar aktif menerima input keyboard.
5. Jangan meneruskan port `8768` ke internet publik. Bridge hanya dirancang untuk jaringan lokal yang dipercaya.

Aturan awal: Like dihitung per penonton menggunakan jumlah Like pada event dan menjalankan tombol setiap kelipatan target (20, 40, 60, dan seterusnya); Follow menggunakan ID akun dan hanya sekali dalam satu sesi LIVE; Share Anti-Spam dapat dinyalakan/dimatikan; Comment harus sama persis dan case-sensitive. Gift streakable hanya diproses ketika streak selesai agar event perantara tidak menekan tombol berulang.

Finity pada notifikasi Android adalah indikator koneksi Windows PC Bridge. Jika Bridge belum disiapkan, statusnya akan tetap `NOT CONNECTED`.

## Batas verifikasi

Project ini dibuat dari APK, bukan source repository asli. Backend Python utama di dalam APK hanya tersedia sebagai `server.pyc`; file tersebut dipertahankan apa adanya. Pemeriksaan lokal dan unit tests dapat dijalankan, tetapi build APK/EXE GitHub Actions dan pengujian langsung pada perangkat belum dilakukan dari lingkungan ini. Event listener menggunakan paket pihak ketiga TikTokLive 7.0.1, bukan API resmi TikTok; kompatibilitas event live tetap harus diuji pada perangkat dan sesi yang sesuai.

Setelah APK berhasil dibuat, uji di satu HP dengan VoxelLive dan Minecraft pada HP yang sama:

```mcfunction
/connect ws://127.0.0.1:6464
```

Jangan gunakan IP HP teman. Perubahan ini mengisolasi socket ke loopback, tetapi keberhasilan `/connect` tetap harus dikonfirmasi langsung pada Minecraft di perangkat target.



## 3.2.0 — Connection Status Notification

- The persistent foreground notification displays both TikTok and Minecraft as `CONNECTED` or `NOT CONNECTED`.
- Android status updates are read from a separate local-only endpoint at `127.0.0.1:8767`; the endpoint returns only those two connection booleans.
- The notification refreshes every two seconds and falls back to NOT CONNECTED when the local status bridge cannot be reached, avoiding stale connected indicators.
- Android 13+ requests notification permission when VoxelLive is first opened. If permission is denied, the dashboard still starts, but Android may hide the foreground notification from the notification drawer.
- A STOP action on the notification stops the foreground service and terminates the app process, including the embedded Python runtime.
- No overlay permission or Usage Access permission is requested.

Validation performed for this update: Python launcher syntax check and a local status-bridge test for connected/disconnected state changes. A full Android Gradle build and on-device notification/TikTok/Minecraft tests have not been run in this environment.

## 3.1.2 — Gift, Follow, and LIVE Auto Connect

- Gift command templates support `PlayerName`, `NameGift`, and `AmountGift`.
- Follow Mapping accepts up to 10 commands, one per line, and sends them sequentially after the original Follow trigger/cooldown check.
- Optional LIVE Auto Connect waits for the configured TikTok username to be LIVE before starting the listener.
- The original listener's reconnect path is guarded by a fresh LIVE check before each connect attempt. Offline/temporary check failures wait 60 seconds before checking again.
- Auto Connect settings are stored in the active local profile. Auto Connect OFF stops the TikTok listener.
- The original compiled backend payload, local-only Minecraft WebSocket binding, and dashboard design are retained; the dashboard receives only an additive Auto Connect panel.
- The Android payload marker is incremented to extract updated files while leaving the user's `voxellive-data` directory in place.

Validation: Python syntax, dashboard JavaScript syntax, a simulated LIVE-gate test (offline then live), and ZIP integrity checks passed locally. A full Android Gradle build and live TikTok/Minecraft on-device test have not been run in this environment.


## LIVE Auto Connect (3.1.2)

The TikTok connection panel now includes an optional LIVE Auto Connect switch. When enabled, VoxelLive waits for the selected creator to be LIVE before opening the TikTok event connection. Before each reconnect attempt, the client checks LIVE status again. Offline/error checks are spaced at 60-second intervals. Disabling Auto Connect stops the listener. The setting is stored in the active local user profile on this device.

This feature uses TikTokLive 7.0.1 `TikTokLiveClient.is_live()` and is not an official TikTok API. Network errors, platform changes, rate limits, and account restrictions can delay or prevent detection. The APK must be tested on-device before release.


## VoxelLive 3.1.3 — Real Chat → Minecraft

- Dashboard toggle: **Real Chat → Minecraft** (default OFF).
- Uses TikTokLive `CommentEvent` and the event user's `unique_id` (TikTok username), not the display nickname.
- Sends one Bedrock `tellraw @a` command per accepted comment. The username is `§e` yellow and the chat body is `§f` white.
- JSON-encodes the text payload and removes line breaks/control characters to keep a comment inside one command.
- The setting is stored in this installation's local data directory in `real_chat.json`; it is not a shared relay setting.
- Comments are not queued while Minecraft is disconnected. Connect TikTok LIVE and the local Minecraft world first.
- The existing `server.pyc`, Gift/Follow mapping, AmountGift, LIVE Auto Connect, and local WebSocket source were preserved.

### Build and verification status

This update is source code only. Python syntax and JavaScript syntax should be checked in CI; an Android build and a real TikTok comment-to-Bedrock test are still required before calling the feature production-ready.


## Real Chat → Minecraft (3.1.3)

The TikTok connection panel includes an opt-in **Real Chat → Minecraft** switch, OFF by default. When enabled, the runtime attaches a TikTokLive `CommentEvent` listener to the local TikTok client. It uses `event.user.unique_id` (the TikTok username) and `event.comment`/`event.content` (the chat text).

Each accepted comment is sent to this installation's local Minecraft connection as a Bedrock `tellraw @a` command. The username component starts with `§e` (yellow); the comment component starts with `§f` (white). The comment is JSON-encoded and limited to 240 characters; line breaks/control characters and section-sign formatting from viewer text are removed. The setting is saved locally in `real_chat.json`. Comments arriving while Minecraft is disconnected are skipped and are not replayed later.

The compiled legacy backend `server.pyc`, existing Gift/Follow handlers, AmountGift processing, LIVE Auto Connect logic, and local Minecraft WebSocket implementation are kept unchanged. The update only adds a runtime event listener, a small local API toggle, and dashboard UI.

**Validation:** local Python syntax check, JavaScript syntax check, simulated TikTok CommentEvent listener registration, exact tellraw JSON/color check, toggle persistence, and disabled-state behavior passed. A full Android Gradle build and real TikTok LIVE + Bedrock 26.66 device test still need to be run through GitHub Actions and on-device.


## Real Chat fix 3.2.1

Perbaikan ini membuat listener `CommentEvent` terpasang pada saat instance `TikTokLiveClient` dibuat, menambahkan fallback hook, serta menampilkan error/counter listener pada status Real Chat. Jalankan test dengan `python -m unittest discover -s tests -v`. Pengujian lokal tidak menggantikan tes LIVE TikTok asli dan Minecraft Bedrock pada HP. Detail: `REAL-CHAT-3.2.1.md`.


## 3.3.0 — UI Stability, Finity, and PC Event Bridge

- Added responsive overflow safeguards for the dashboard and a dedicated Windows PC Bridge page.
- Added a Windows `.exe` Bridge with pairing-token authentication and keyboard tap support.
- Added Gift, Like, Follow, Share, and exact-match Comment to Keybind mappings.
- Like counters are per viewer and trigger on each target multiple (for example 20, 40, 60).
- Follow and optional Share Anti-Spam use stable viewer identifiers. Follow resets only on LIVE end or a changed room ID, not a temporary reconnect.
- Added a Finity connection indicator to the dashboard and Android foreground notification. It represents the paired Windows PC Bridge connection.
- Local Python tests and dashboard JavaScript syntax checks are included in the workflow. Real hardware, TikTok LIVE, Windows key delivery, and the GitHub APK/EXE build still require external validation.
