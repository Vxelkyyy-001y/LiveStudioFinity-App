# VoxelLive 3.1.2 — LIVE Auto Connect

- Adds optional Auto Connect switch to the existing TikTok connection panel.
- The selected username is checked with `TikTokLiveClient.is_live()` before the first connection.
- The same guard runs before every backend reconnect attempt, so a reconnect is not attempted while the creator is offline.
- Offline and temporary lookup failures wait 60 seconds before checking again.
- Auto Connect settings are stored inside the active local profile in `auto_connect.json`.
- Auto Connect OFF stops the TikTok listener. Manual Connect remains available when Auto Connect is OFF.
- Existing `server.pyc`, Minecraft WebSocket endpoints, gift/follow handlers, embedded dashboard design, and Android service code are preserved.

## Verification status

Python syntax and dashboard JavaScript syntax are checked in this build. A full Android Gradle build and live TikTok network test have not been run in this environment. Test before distributing the APK.
