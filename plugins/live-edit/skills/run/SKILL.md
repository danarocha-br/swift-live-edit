---
name: run
description: Start Swift Live Edit on the SwiftUI app in this folder - build the tagged Debug copy, launch it on a private copy of its data, and open the inspector page in the Browser pane. With no live-edit.json, it works one out and writes it after your yes.
allowed-tools: Bash(swift-live-edit:*)
---

# Swift Live Edit: run

The plugin data folder is `${CLAUDE_PLUGIN_DATA}`. Pass it to every `Swift Live Edit` command as `--data "${CLAUDE_PLUGIN_DATA}"`:
it is not exported to the environment of `bin/swift-live-edit`, so this text is the only way the helper learns it.
Run every command from the app's worktree (the current folder).

1. Run `swift-live-edit status --data "${CLAUDE_PLUGIN_DATA}"` and read the JSON. If `config.exists` is false, do
   "No config yet" below first, and come back to step 2 once the file is written.
2. If `pin.state` is `missing`, ask the user in chat, in their language, before anything is downloaded:
   "Swift Live Edit needs InjectionNext 2.0.2RC6 to reload your edits. May I download it from
   https://github.com/johnno1962/InjectionNext/releases/download/2.0.2RC6/InjectionNext.zip (13,024,132 bytes, checked by
   sha256) into ~/Library/Application Support/swift-live-edit/InjectionNext/2.0.2RC6/? InjectionNext is MIT-licensed (© 2024 John
   Holdsworth); it bundles fishhook (BSD-3), Quick and Nimble (Apache-2.0), CwlPreconditionTesting (ISC), DLKit,
   InjectionLite, SwiftRegex5, SwiftTrace, Fortify and Popen (MIT)."
   In the same message, before the question, tell them where their data goes, with both paths in full:
   "Swift Live Edit runs your app on a copy of its data. The working copy lives in `${CLAUDE_PLUGIN_DATA}/copies/`; the safety
   copies made before a real-data run live in `~/Library/Application Support/swift-live-edit/apps/<clone id>/safety/`. Erasing data
   in your app doesn't erase the plugin's copies. `Refresh copy` replaces the working copy; safety copies stay until
   `/swift-live-edit:uninstall`. To remove the plugin later, run `/swift-live-edit:uninstall` first, then
   `claude plugin uninstall swift-live-edit`."
   Only on a clear yes, run `"${CLAUDE_PLUGIN_ROOT}/scripts/install-pin" --data "${CLAUDE_PLUGIN_DATA}"` and report its result.
   On no, stop and say Swift Live Edit can't run without it.
3. If `pin.state` is `changed`, install nothing. Say what was found against what is needed (from the JSON) and offer to
   reinstall the pinned copy; reinstall only on a clear yes, with the same script.
4. If `otherInjection` lists a process, stop and ask the user to quit that InjectionNext. Never kill it.
5. Run `swift-live-edit start --data "${CLAUDE_PLUGIN_DATA}"` with a 10-minute timeout. It starts the helper if needed, runs setup
   when it is stale or Swift files changed since the last build (a first setup takes about two minutes; later ones under a
   minute) and launches the app. While it runs, tell the user it is building. If it answers `"ok": false`, show the user the start's own reason, word for word
   (`refusal.sentence`, else `sentence`, else `error`), say that the start didn't finish, without claiming the app never
   opened (its window may be up), and, when you wrote `live-edit.json` in this run, that the file stays. A failed start never changes `live-edit.json`: don't delete or rewrite it. Then stop, with three exceptions: an answer with
   `"repair": true` goes on to "Repair" below, `refusal.id` `cloud-store` goes on as said at the end of this step, and
   `refusal.id` `app-didnt-close` goes on as said after it. When it has `noDataFile`, see "No database where the file says".
   When `refusal.id` is `app-didnt-close`, the copy already running didn't close when asked. Ask `refusal.extra.question`,
   word for word (in the user's language if they write in another). Only on a clear yes, run the same command again with
   `--force` added (it sends TERM to that copy, never to another app). On no, or no answer, stop: the user can
   close it themselves and run `/swift-live-edit:run` again. Never add `--force` without that yes.
   When `refusal.id` is `cloud-store`, the app syncs with iCloud and the start is waiting for the user, also with
   `"data": "none"`. Show the reason the same way, then open the inspector page as step 6 does, tell the user in their
   language that nothing starts until they press `Start anyway` there (and give step 7's line for once the app is up), and
   stop. Never press `Start anyway` for them, with browser tools or the page's API.
6. Run `swift-live-edit ticket --data "${CLAUDE_PLUGIN_DATA}"` and open the `url` it prints in the Browser pane with
   `preview_start` (pass it as `url`). The link works once, within two minutes. If the user wants the link in chat to click
   themselves, run `swift-live-edit ticket --chat --data "${CLAUDE_PLUGIN_DATA}"` instead: it works once, within ten minutes.
7. Tell the user, in one or two lines: option-click a view in the app's window to select it, then change a value in the page
   and press Return; the change is written into the real Swift file and the app reloads. Also say, in one line, that the page's **Changes** tab
   holds `Undo last step`, and that `/swift-live-edit:rebuild` rebuilds the app when they want to (the page shows a Rebuild
   button only when a change needs one).

## No config yet

The file is `live-edit.json`, at `config.path` from `status`. The plugin never writes it. You do, and only after the user
has seen the proposal and said yes.

1. Run `swift-live-edit onboard --data "${CLAUDE_PLUGIN_DATA}"` with a 10-minute timeout (the first one may build Swift Live Edit's
   reader, a few minutes). It reads the project and its code. It writes nothing and never opens the app's data.
2. If it answers `"ok": false`, show `sentence` word for word and stop. Nothing is written. When what it refuses is something
   you put in the candidate yourself (`entryPoints`, or an answer under "Questions"), correct that and run it again instead,
   three times at most.
3. If `config` is null, there are `questions` left. Take only the first one and settle it (see "Questions"), put the answer
   into `partial`, and run it again with that as the candidate:

   ```bash
   swift-live-edit onboard --candidate --data "${CLAUDE_PLUGIN_DATA}" <<'JSON'
   {
     "schema": 1
   }
   JSON
   ```

   The heredoc holds `partial` with the answer in it, indented by two spaces. Repeat until `config` isn't null.
4. Show the user, in their language, every line of `summary.lines`, in order, as a short list, and below it the file
   (`text`) in a `json` block. Leave no line out and add no claims of your own. Then ask, and wait: "Write this
   `live-edit.json` and start?"
5. On a clear yes, write `text` to `config.path` exactly as it is, and go straight on with the list at the top, from its
   step 2 to its end. On anything else, write nothing, say "Nothing was written." and stop.

## Questions

One question at a time, and none that the proposal didn't leave open. Ask it in the user's language from its `sentence`,
offering the `choices` by their `label`. The answer is the chosen choice's `set`, merged into `partial`.

- `entry-points` (it has no choices) is yours to settle. Read the files in `look` and add `entryPoints` for the window to
  edit: a `reload-start` entry and an `attach-window` entry, each `{"template", "file", "anchor"}`, where `anchor` is one
  whole line copied from that file, found there only once. `reload-start` goes in front of its line, so take the first line
  of a statement that runs when the window is made. `attach-window` goes after its line, so take the line that shows the
  window, and give it `"args": {"window": "<the NSWindow variable>"}`. Ask the user only which window, when the code has
  several.
- `database` with a `sentence` that says to read the code is yours too, when the code settles it: `"data": {"redirect":
  "home", "base": "container", "folder": "<folder in Application Support>", "file": "<file name>"}` (`base` only when
  `summary.app.sandboxed`; `folder` only when there is one). Otherwise ask the user. `"data": "none"` runs the app on its
  real files, so never choose it yourself: only when the user says the app keeps no data. Never open the database itself,
  and never put `"redirect"` beside a `dataRedirect` entry.

## Repair

`"repair": true` on a failed start means `live-edit.json` no longer matches the code. Show the start's reason and work out
the repair, once per run. Don't ask before working it out: the one yes is in step 3. Never repair a file you wrote in this
run: show the reason and stop.

1. Work out the new file from the one that's there, changing only what the reason (`refusal.id`) is about and keeping every
   other key:
   - the window (`window-not-found`, `several-windows`, `no-window`): take `window` out and run `onboard --candidate` with
     the rest. It asks which window, hands you `entryPoints`, or takes the file as it is without `window`, and then
     dropping that line is the repair.
   - a quoted line (`anchor-changed`, `redirect-anchor-changed`): read the entry's file, find the line that now does what
     the old one did, and change that entry's `anchor` (and its `file`, if the code moved).
   - `data-none-contradicted`: run `onboard --candidate` with only the file's `schema`, `project`, `scheme` and `window`,
     and take `data` from its proposal. Ask its questions first, as above.
   - `scheme-ambiguous`, `scheme-missing`, `project-ambiguous`, `project-missing`, `project-several-apps`: set `scheme` or
     `project` to the right name (a scheme is a `.xcscheme` file under `xcshareddata/xcschemes`, or the app target's name).
     Ask the user which one when there are several.
   - `copy-extra-missing`: find where the listed file went and name it. Take it out of `copy.extra` only if it's gone.

   Never remove a `dataRedirect` or `dataRedirectInit` entry, never swap one for `"redirect": "home"`, and never change
   `data` to `"none"`: they keep the run off the real data.
2. Check the new file: run `onboard --candidate` with all of it. A `config` that isn't null means its entries match the
   code. If it's null, settle its questions first, as in step 3 of "No config yet". If it refuses another entry for one of
   the reasons in step 1 (a change in the code can break more than one), change that one too and check again. On any other
   `"ok": false`, or the same reason for the same entry twice over, show its `sentence` and stop, leaving the file as it
   was.
3. Show what would change, the old lines and the new ones, and ask, in the user's language: "Update `live-edit.json` like
   this and start again?" Nothing is written before a clear yes.
4. On a yes, write it and start again: step 5 of the list at the top, then the rest of it. On anything else, stop; the file
   stays as it was.

## No database where the file says

A start with `noDataFile` found no database at the path `live-edit.json` names: the app started with no data, or with the
copy made before. If you wrote the file under "No config yet" in this run, its proposal already said so: go on with step 6.
If its `data` has no `"redirect": "home"`, tell the user the path and go on. Otherwise run `onboard --candidate` with only
the file's `schema`, `project`, `scheme` and `window`. If it proposes a database that exists (`summary.database.exists`)
under another name, offer that as a repair (from step 2 of "Repair"); a no there leaves the app running, so go on with step
6. If not, tell the user the path and go on with step 6.
