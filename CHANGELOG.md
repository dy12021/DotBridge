# Changelog

## 0.10.1 — send reliability patch

- Treat blank, absent, malformed or non-identifier upstream receipts as uncertain; do not automatically retry.
- Serialize duplicate and capacity checks with SQLite attachment staging to keep the eight-active-transfer limit under concurrent use.
- Reject an identical attachment payload under a different filename within the same approval reference.
- Preserve existing owner-reply 120-second duplicate window; no durable per-request key was added.
- Add eleven isolated synthetic regression tests, including real SQLite concurrency and mock OneBot HTTP. No live QQ or Android validation.

## 0.10.0 — public-source edition

- Single-owner authenticated local MCP gateway, optional event delivery and official tunnel integration.
- Independent QQ owner/bot identity, scoped personal account reads, selected attachments and voice transcription, quote and recent history, and group-origin temporary history with fail-closed restrictions.
- Exact draft approval, immutable media staging and one-use sending, durable transfer statuses, no uncertain-send retry.
- Dedicated Android emulator state/screen/UI tools, opt-in control, and local management panel.
- Public release: generic SDK and optional local-model paths, expanded ignore list, fresh installs disabled by default, optional local-programmatic approval disabled by default, separate setup instructions and synthetic tests. Private operational history and runtime material are excluded.
