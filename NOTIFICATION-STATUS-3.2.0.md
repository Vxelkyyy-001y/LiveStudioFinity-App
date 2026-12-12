# VoxelLive Independent 3.2.1 — Connection Status Notification

## Changes
- The foreground notification now shows TikTok and Minecraft connection status.
- Status is refreshed from a loopback-only Python bridge at `127.0.0.1:8767/status`.
- TikTok is reported as CONNECTED only when the backend state is `connected`.
- Minecraft is reported from the existing `minecraft_connected` backend state.
- When the local status bridge is unreachable, both statuses fall back to NOT CONNECTED rather than showing stale green states.
- Android 13+ notification permission is requested before the runtime service starts.
- No overlay permission or Usage Access permission is added.

## Existing features
The dashboard assets and Python payload (`server.pyc`) are retained from the 3.1.3 source archive. The notification status bridge is additive and binds only to `127.0.0.1`.

## Validation note
The Python launcher syntax and status endpoint are checked in this source package. The Android APK still needs to be built with the included GitHub Actions workflow and tested on a physical phone for Android notification behavior and live TikTok/Minecraft status updates.
- A STOP action is provided on the ongoing notification. Pressing it removes the notification and terminates the VoxelLive app process, including its embedded local Python runtime.


## 3.3.0 — Finity status

- Added a third notification line: `Finity: CONNECTED` when the paired Windows PC Bridge passes its authenticated health check, otherwise `NOT CONNECTED`.
- The Android loopback status bridge now includes `finity_connected`; the foreground service polls it with TikTok and Minecraft status.


## 3.3.0 — Finity status

The Android foreground notification now shows TikTok, Minecraft, and Finity. Finity reflects the authenticated connection to the paired Windows VoxelLive PC Bridge.
