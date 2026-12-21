---
name: rebuild
description: Rebuild the tagged Debug copy of the app and relaunch it.
disable-model-invocation: true
allowed-tools: Bash(swift-live-edit:*)
---

# Swift Live Edit: rebuild

Run `swift-live-edit rebuild --data "${CLAUDE_PLUGIN_DATA}"` from the app's worktree with a 10-minute timeout, and tell the user the
result in one line: the time it took, or the `sentence`/`error` it gives, word for word. The app closes while it rebuilds and
reopens on its own; the inspector page reconnects by itself.

When it answers `refusal.id` `app-didnt-close`, the app didn't close when asked, and nothing was rebuilt. Show its sentence,
then ask `refusal.extra.question`, word for word (in the user's language if they write in another). Only on a clear yes,
run the same command again with `--force` added (it sends TERM to that copy, never to another app). On no, or no
answer, stop. Never add `--force` without that yes.

The page's Rebuild and `Refresh copy` buttons are disabled while a Claude turn is open; this command is not, so Claude can
rebuild inside its own turn.
