---
name: uninstall
description: Remove everything Swift Live Edit made on this Mac (the pinned InjectionNext, tagged copies, build folders, working copies, its state), asking first about the safety copies of the app's data. Run it before `claude plugin uninstall swift-live-edit`.
disable-model-invocation: true
---

# Swift Live Edit: uninstall

Every command below runs as `"${CLAUDE_PLUGIN_ROOT}/scripts/uninstall" --data "${CLAUDE_PLUGIN_DATA}" …`, with a 20-minute
timeout. Never pass an answer the user did not give.

If the user asked for a dry run (`/swift-live-edit:uninstall --dry-run`), run it with `--dry-run` only, show the list it prints
(each step's items with their sizes, from `done`), say that nothing was deleted, stopped or asked, and stop there.

1. Run it with `--list-safety`. If `safety` is empty, go to step 3.
2. Ask the user in chat, in their language, listing each safety copy with its app source, date and size:
   these are copies of the app's real data made before a real-data run, and they can't be remade. Offer exactly three
   answers: **Delete** (remove them with everything else), **Keep** (remove everything else and keep them; say where), or
   no answer (nothing is deleted). Wait for the user's own word. Claude never answers this for the user.
3. Run it with `--answer delete` or `--answer keep`, matching only the user's word (with no safety copies, run it with no
   `--answer`). If no word was given, stop: nothing was deleted.
4. Read the JSON:
   - `"ask": true` with `safety`: the safety copies need the user's answer; go back to step 2.
   - `"ask": true` with a `question` and no `force`: an edit isn't written to its file yet. Ask the user that question, in
     their language; only on a clear yes, run step 3's command again with `--yes` added.
   - `"ask": true` with `"force": true`: the app didn't close within 30 seconds. Ask the user that question, in their
     language; only on a clear yes, run step 3's command again with `--force` added. With no yes, nothing more is done.
   - Otherwise tell the user the `line`, word for word. It ends with the command the user runs to remove the plugin itself.

If anything stops it part way, running `/swift-live-edit:uninstall` again finishes the job: each step skips what is already gone,
and the safety copies are asked about again.
