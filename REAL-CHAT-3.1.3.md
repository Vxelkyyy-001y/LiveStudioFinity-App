# Real Chat → Minecraft (VoxelLive 3.1.3)

Enable the switch in the TikTok connection panel. While a TikTok LIVE session is connected, each public `CommentEvent` is forwarded to the local Minecraft Bedrock WebSocket connection.

Output uses this Bedrock tellraw component format:

```json
{"rawtext":[{"text":"§eJoni "},{"text":"§fSemangat bang"}]}
```

The username comes from `event.user.unique_id`; the comment text comes from `event.comment`/`event.content`. The feature is OFF by default and saved locally in `real_chat.json`. If Minecraft is disconnected, incoming comments are skipped (not replayed later).
