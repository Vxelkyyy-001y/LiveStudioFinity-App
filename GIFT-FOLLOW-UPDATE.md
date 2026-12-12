# VoxelLive 3.1.2 — Gift, Follow, and Auto Connect update

## Gift placeholders
- `PlayerName`: TikTok sender username.
- `NameGift`: gift display name.
- `AmountGift`: gift repeat/count from the TikTok event; falls back to `1` if unavailable.

## Follow commands
Enter up to 10 Minecraft commands, one per line. Commands are stored in a backend-compatible single-line token format and expanded by the app runtime into sequential sends. Existing one-line Follow presets remain compatible.

The original backend bytecode and dashboard features are preserved. The local runtime shim wraps the existing gift placeholder helper and Minecraft command senders rather than replacing the backend.


## LIVE Auto Connect
- Optional switch in the TikTok connection panel.
- Waits for the selected creator to be LIVE before creating the TikTok event connection.
- Before each retry from the existing listener loop, calls TikTokLive `is_live()` again.
- Waits 60 seconds between offline or temporary status-check failures.
- Auto Connect can be disabled to stop its listener.
- The setting is saved per active local profile on the device.
