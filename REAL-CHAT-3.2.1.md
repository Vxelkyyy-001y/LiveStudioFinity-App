# VoxelLive Independent 3.2.1 — Real Chat listener fix

## What changed
- The previous 3.1.3/3.2.0 runtime only tried to attach `CommentEvent` after `add_listener()` was called by the legacy backend. That was not a dependable attachment point for every client lifecycle.
- The updated runtime installs the `CommentEvent` listener immediately after each `TikTokLiveClient` instance is constructed, and also keeps a fallback hook on `add_listener()`.
- Listener attachment errors are logged and surfaced in the Real Chat status instead of reporting READY without a listener.
- It reports received, forwarded, and failed comment counters through the local Real Chat status endpoint.
- It accepts the TikTok username from `event.user.unique_id` (with safe field fallbacks), JSON-encodes the tellraw text, and sends it through the existing local Minecraft command sender.
- The message is one line; the username is yellow (`§e`) and the message is white (`§f`).

## Required runtime conditions
1. Enable **Real Chat → Minecraft** in the VoxelLive dashboard.
2. Connect the TikTok account to a LIVE session.
3. Connect Minecraft Bedrock on the same phone using `/connect ws://127.0.0.1:6464`.
4. Keep both connections active while testing. A comment received while Minecraft is disconnected is skipped and is not replayed later.

## Verification
The included Python unit tests verify client-construction listener attachment, comment extraction, JSON-safe tellraw formatting, sending through the Minecraft command callback, and status counters. This does not prove a live TikTok session or Minecraft Bedrock device test; those still need to be tested on the target phone.
