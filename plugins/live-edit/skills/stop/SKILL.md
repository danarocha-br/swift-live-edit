---
name: stop
description: Stop Swift Live Edit - close the app, InjectionNext, SourceKit-LSP and the helper. Edits stay in the files, uncommitted.
---

# Swift Live Edit: stop

Run `"${CLAUDE_PLUGIN_ROOT}/scripts/stop" --data "${CLAUDE_PLUGIN_DATA}"` with a 20-minute timeout. It first lets the
helper write any edit still on its way, then quits the app by its quit event (the app may show its own dialog; the script
waits up to 30 seconds), then closes InjectionNext, SourceKit-LSP and the helper. It never forces the app closed unless the
user says yes in chat.

Read the JSON it prints:

- `"ask": true` without `force`: an edit isn't written to its file yet. Ask the user the `question`, in their language,
  naming the file, and wait. Only on a clear yes, run the same command again with `--yes` added. On no, or no answer, stop
  nothing more and say so.
- `"ask": true` with `"force": true`: the app didn't close within 30 seconds. Ask the user the `question`, in their language:
  may it be forced closed (anything the app hasn't saved is lost)? Only on a clear yes, run the same command again with
  `--force` added (and `--yes` too if that was already answered). On no, or no answer, stop nothing more: tell the user to
  close the app themselves and run `/swift-live-edit:stop` again.
- Never answer either question for the user.
- Otherwise tell the user the `line`, word for word, and nothing else. It is "Stopped." or says how many files have
  uncommitted edits on which branch; or, when the app didn't close, that nothing else was stopped.

Edits are not committed by `stop`; they stay in the real files.
