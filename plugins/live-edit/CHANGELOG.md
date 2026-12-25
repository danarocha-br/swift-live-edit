# Changelog

## 0.16.0 (24 Dec 2026)

Slice 11 (Landing): every change now lands the same way, whether it comes from the panel, an insert or `Reset to default`,
a metric, Claude's turn, your own save or Undo. Where one of them did less than the others, or did it differently, it now
does what they do. Also the fixes found on the way.

- **A metric edit waits whole for a Rebuild.** If the metric's own file, or a file that reads it, is already waiting for
  one, nothing reloads, and the line says why, naming the waiting file when it isn't the metric's own. Before, it reloaded
  anyway. Undo of a metric edit does the same.
- **A file Claude is working on waits for Claude.** When Claude's turn holds a file that reads the metric, that file reloads
  when Claude finishes and the others reload now. Before, it reloaded with Claude's half-written text.
- **Undo reloads the files that read a metric,** as the edit did. It also waits its turn behind anything already on its way,
  and shows the value early only where a panel edit would. Its lines in the Write log say "after the undo", not "after a
  change outside the panel".
- **A metric edit starts the screen again when it needs to,** like any other edit. Before, it never did.
- **A change the running app is too old for now says "Needs a rebuild" everywhere.** When a symbol the change needs isn't
  there yet, a panel edit, an insert, `Reset to default` and a metric edit now ask for a Rebuild, as Claude's changes, your
  saves and Undo already did. Before, some of them only said the file didn't reload, with the compiler's words.
- **A file that keeps a copy of a value reloads with it.** A stored `static let` in another file that copied the value now
  reloads after a panel edit, an insert and `Reset to default` too; before, they ignored it. After Claude's change, your
  save or an Undo, that file no longer ends as a failed reload.
- **A metric edit says how soon the value showed.** Where the value shows before the reload, its line now says
  "applied in … s", as a panel edit's does.
- A metric's line no longer says a file "reads `None`".

Fixes:

- **A switch to another worktree no longer loads the first worktree's files into the app,** which could crash it while it
  opened. A switch now restarts InjectionNext and runs a full setup, so it takes longer: in the sample app, six of eight
  switches took 15–18 s, and two took 44 s, when InjectionNext needed another try. If inherited rows say "The panel can't
  trace inherited values in this app" after you hit this crash, delete `envtaps.json` from that worktree's folder in
  `~/Library/Application Support/swift-live-edit/worktrees/` and start again.
- **A value you type is applied when you leave its field,** not only when you press Return. Before, clicking away left the
  new value in the field without writing it, and a click on the field's name threw it away. Esc still puts the old value
  back. Switching to another window keeps what you typed and writes nothing. Undo waits for an edit
  that's still on its way.
- **A value typed while another edit adds a modifier goes to its own field.** Before, it could go to another field with the
  same value (a second padding, say), and text you were still typing was lost when the rows were drawn again. When
  Swift Live Edit can't tell which field it was, it writes nothing and says so.
- **Clicking or dragging a changed field's name no longer jumps to Changes.** Only its Δ does.
- **A file saved during a Rebuild is no longer lost.** Before, the app could also crash later. A file is now checked right
  before it reloads: a saved change that needs a Rebuild is left for one.
- **A file saved during the first build of a worktree is no longer lost,** or during a switch to another worktree. It's now
  picked up as a change, also when something fails right after the build ends (a half-saved `live-edit.json`, say).
- **`start` no longer opens the last build when Swift files have changed since it.** It builds again, and it does too after
  a new build that failed or never opened.
- **A layout save made just before a Rebuild from chat no longer leads to a needless "Needs a rebuild".**
- **A file a Rebuild built during Claude's turn no longer asks for another Rebuild** when Claude finishes (a new `@State`,
  say). A change of Claude's still waiting when the Rebuild ended is no longer dropped.
- **A file saved outside Swift Live Edit's copy no longer fails a reload** or asks for a Rebuild (another project under
  `~/Library/Developer`, say).
- **A moved or copied project folder no longer leaves the panel's rows locked** on "Still reading the project…".
- **An app with one local package** no longer gets every package name read-only.
- **Undo stays when a Claude step puts one file back and changes another,** for the changed one.
- **Files put back while Swift Live Edit was stopped** (with `git checkout`, say) no longer take the next step's Undo and its
  place in Changes.
- **"The rebuild failed: …" goes once a later Rebuild works,** and only the newest failure shows.
- **The outline follows a `List` row** after an edit or an Undo.
- **The helper uses far less of your Mac while nothing happens** (about 17% of a core down to under 1%, on a large app). It now
  reads the project only after a change, so a few things are noticed a little later:
  - within 30 seconds, or at your next Swift change: a second project or a workspace, a package's target folder or a path
    `live-edit.json` names that comes or goes, and the manifest of a package only another package names;
  - within 2 seconds: Swift files that changed because a folder above them was swapped for another.

## 0.15.1 (21 Dec 2026)

Small things from the 0.15.0 test.

- `start` and `rebuild` no longer print an internal Python object in a `watch` field. What the check after launch saw is in
  its own step, as before.
- The stop and uninstall skills ask for a 10-minute command timeout, the longest there is, not 20.
- The README says what the plugin's hooks do in your Claude sessions, and that the first run downloads and builds
  swift-syntax.

## 0.15.0 (20 Dec 2026)

Release 10b of slice 10 (onboarding): `/swift-live-edit:run` on an ordinary SwiftUI Mac app that nobody prepared works out
`live-edit.json` itself, shows it, and writes it after your yes. It went from a fresh clone of an open-source app (FocusPulse)
to edits on screen with one yes in a real Claude Code session. 0.14.3 and 0.14.4 were 10b's strings and fixes on the way;
this entry has all of 10b.

- **Onboarding.** With no `live-edit.json`, `run` reads your Xcode project and your code, asks what it can't tell (which
  window, where the database is), shows what a run would do and the file it would write, and writes it only on your yes. It
  opens none of your data and writes nothing in your folder before the yes. A new command, `swift-live-edit onboard`, does the
  working out. When a later start is refused because the file no longer matches your code (a renamed window, scheme or
  project, a moved line), `run` shows the change and asks "Update `live-edit.json` like this and start again?"
- **An app that can't run says why, before anything is built.** No Xcode project, no app for the Mac, only a menu bar item,
  no `@main` App or an App with its own `main()`, an App Group folder, a document app, a database outside your home folder
  or one `live-edit.json` can't name: each has its own sentence and says what to change. A custom window or panel is handed
  to Claude, with what was found, to add `entryPoints`. A start also refuses a database outside your home folder, and only
  the package code your app links is read.
- **Apps on `dataRedirect` entries refuse a second database** in your home folder that no entry moves (Application Support,
  Documents, Caches, Library, Desktop, Downloads, the home folder, a written `/Users/…` path, SwiftData's and Core Data's
  default stores). Before, it opened for real. A database whose place is built while the app runs still passes: see the
  README's limits.
- **Rebuild asks before it forces an app closed.** The app gets its own quit event and up to 30 seconds. If it is still
  open, nothing is rebuilt and Claude asks you in chat; only your yes sends TERM, to that copy and never to another app.
  The page's Rebuild never forces. This replaces the earlier rule that closed the app after 20 seconds on its own.
- **A plugin update can't leave an old helper acting on its own.** After an update, `start`, `rebuild` and the page link
  refuse while the earlier helper is still running (`helper-outdated`), and say to run `/swift-live-edit:stop` and try again.
- **Real data is only let go once the app has closed.** If the app on real data won't quit when its data code changes, the
  record of the run is kept, nothing more reaches the app, and the page says so, until it has closed. A start or a Rebuild
  on real data that couldn't write its record is refused. A setup that fails while an app is up on real data no longer quits
  that app.
- **An app that syncs with iCloud can be started from chat.** `run` opens the inspector page when a start waits for
  `Start anyway`, and never presses it for you. The button also shows when an app from an earlier start is still up.
- **The project file is read at any indentation,** and a `scheme` can be any name Xcode takes (spaces, hyphens and
  punctuation), not only a plain one. Before, a project file indented with spaces found no app folders, and could hang a
  start.
- **A failed build says what failed.** For a project that doesn't build at all, the refusal quotes the first error line, not
  the note that comes before it.
- **Undo and Rebuild are easier to find.** `run` says where Undo is (the page's Changes tab) and that `/swift-live-edit:rebuild`
  rebuilds at any time. A status in trouble wraps in a narrow pane, instead of being cut off.
- **Every sentence is final.** The 10b strings were answered by the user (S10-40 to S10-95), and no draft ships.
- **Limits, written down.** The README says what still doesn't work: a database whose place is built at run time, with
  `dataRedirect` entries; two ways of keeping a store off disk that are still refused on purpose; a scheme only in your own
  `xcuserdata`; a renamed database whose old file is still there; a database that is gone under `dataRedirect` entries; no
  repair for `redirect-uncovered`; a build error that names the file in Swift Live Edit's copy; symlinks the scan doesn't follow, and a package at the project's root
  that makes the whole project read.

## 0.14.4 (19 Dec 2026)

Two fixes left over from 10b's strings round.

- **An app that syncs with iCloud can be started from chat.** `/swift-live-edit:run` now opens the inspector page when a start
  waits for `Start anyway`, and never presses it for you. The button also shows when an app from an earlier start is still
  up, comes back after a `Cancel` when you start again, and waits while Claude is working.
- **A quoted line that isn't there any more** says to update the entry in `live-edit.json`, not to ask Claude to.

## 0.14.3 (19 Dec 2026)

The strings round for 10b: the sentences of onboarding and the new refusals are final. Ten change:

- **The summary** says what `"data": "none"` costs (no copy, and the app isn't kept away from your files), names "the
  app" where it said "it", says which button to press on which page when the app syncs with iCloud, and says of
  remembered or opened files that they're your real ones.
- **Two questions about where the app keeps its data** ask for "a file", not "one".
- **An app with only a menu bar item and a Settings window** is no longer told that the menu bar item's is its only
  window.
- **A failed onboarding** says what to do next, not only the error.
- **A missing project or window** named in `live-edit.json` says what to update.

## 0.14.2 (18 Dec 2026)

The strings round for 10a: the sentences 0.14.0 added are final. 34 keep their draft. Five change:

- **A copy macOS won't let Swift Live Edit read** now says where the switch is: "macOS didn't let Swift Live Edit read `<path>`, so I
  couldn't make a copy. In System Settings › Privacy & Security, let the app you run Claude Code in read other apps' data
  (App Management or Full Disk Access), then run /swift-live-edit:run again." Only for "operation not permitted"; a file you
  can't read keeps "I can't read `<path>`, so I couldn't make a copy."
- **A store whose columns don't match the app's models** no longer names them in the panel (`ZNOTE`, `ZPINNED` aren't
  names you wrote). Claude still gets them, as the line's `detail`.
- **A private home folder outside your home folder** now says which folder to look at: Claude Code's plugin data folder.
- **`Refresh copy` when the app's models can't be read** says it in one sentence with one "so".
- **A bad `window`** reads the same whether the config's check or the generator catches it.

## 0.14.1 (18 Dec 2026)

Fixes to the one-time move of the state folder from `live-edit`:

- A new folder with no files in it no longer blocks the move. When both folders hold files, the message counts the safety
  copies in each and says to delete neither.
- Recorded paths are rewritten under a home folder with a non-ASCII name too.
- Two sessions starting at once move it once.
- `/swift-live-edit:stop` no longer says "Stopped." while the old helper or app is running, and the move is refused while
  either runs.
- The upgrade steps uninstall the old plugin with `--keep-data`, which keeps its working copies and their backups.

## 0.14.0 (18 Dec 2026)

Release 10a of slice 10 (onboarding): an ordinary SwiftUI app runs with a short config written by hand, and stays off its
real data. The two hand-written configs that already ran are unchanged. Writing the config for you (onboarding) comes
in 0.15.0.

- **The plugin is now `swift-live-edit`** (Swift Live Edit). Commands are `/swift-live-edit:run`, `:stop`, `:rebuild`,
  `:uninstall`, and the launcher is `swift-live-edit`. `live-edit.json` in your project keeps its name.
- **Your data moves once.** The first command moves `~/Library/Application Support/live-edit/` to `swift-live-edit/`
  (moved, not copied; refused if both exist or the old helper is running) and logs it in `state/migration.log`. Build
  folders are now made under `~/Library/Developer/swift-live-edit/`; uninstall still removes the old ones.
- **A short config is enough.** `{"schema": 1, "data": {"redirect": "home", "base": "container", "file":
  "default.store"}}` runs a SwiftUI app made the way Xcode makes one today. `entryPoints` is no longer needed: the window
  is found from the app's `@main` struct at every start, and an app with several windows names one with `"window"`. An
  app whose window can't be found is refused, with the reason: document apps, apps that start from an `AppDelegate` or
  a `main()` of their own, folders with several `@main` apps.
- **New apps run in a private home folder.** With `"redirect": "home"` the app is launched with its home folder moved to
  one of its own, inside Swift Live Edit's copies, holding a copy of its data. A guard put in the copy's `@main` struct quits
  the app (exit 78) when it's launched any other way, so a build that escapes can't reach the real data. The start
  refuses before launch if the guard isn't in the copy. Code that would still reach the real home (`getpwuid`, a
  written-out `/Users/…` path) and App Group folders, in the code or in the entitlements, are refused with the line to
  change. Real data isn't offered for these apps.
- **A shared store is checked before the app uses it.** Unsandboxed apps that give SwiftData no store name share one
  `default.store`. The copy is compared with the app's own models, and a copy that holds another app's data is thrown
  away: the app starts empty, and the data line says why. Your files aren't changed.
- **The start waits for the window.** For an app with no entry points the start waits up to 60 seconds for its window
  and says so when it never opens, instead of ending as if it had.
- **The inspector follows its window.** The root view finds the window it's in, and attaches again after that window is
  closed and another opened. A second window isn't inspected; closing the first hands inspection to it.
- **Project facts come from Xcode.** The app target, its module, folders, sandbox and entitlements are read from
  `xcodebuild -showBuildSettings` and kept until the project file changes (the first start after a change pays 2–4 s).
  A project with several Mac apps names one as `scheme`. A project that shares no scheme (one Xcode made today) builds
  its app target's own, which `xcodebuild` makes when asked.
- **Every copy's project says `-interposable`.** Without it in the project file, InjectionNext offers to patch it and
  doesn't watch, so the prime failed on an Xcode 27 project whose project file sits at the top of the folder.
- **A moved data anchor is named.** When the `dataRedirect` line changes (gone, or there twice), the start says that
  line isn't there any more, rather than that a path in Application Support isn't covered, whether or not the file still
  names a data path.

## 0.13.3 (17 Dec 2026)

Two findings from the review of 0.13.0.

- **A Rebuild no longer waits behind a reload that never lands.** A reload holds the copy while it waits for
  InjectionNext, and when InjectionNext never answered it held it for ten minutes, so `/live-edit:rebuild` (and the
  page's Rebuild, which waited the same way) waited as long. A Rebuild now ends that wait at once and then rebuilds with
  the copy held, so nothing else writes to it meanwhile. The copy file was already written whole, so the Rebuild builds
  the change; the edit's line says it didn't reload ("a rebuild took over before it reloaded"), never that it did. A
  reload that has already landed still says it reloaded, and `/live-edit:run`, which may build nothing, waits as before.
- **The first pick is warmed on a package project's very first start.** SourceKit-LSP starts at setup's first step,
  before the copy has the file its warm-up name is read from, so on a first start it was marked as having none and the
  warm-up skipped it: the first pick paid the whole one-time cost. Once the app is up the name is looked for again, and
  the warm-up runs, still once per SourceKit-LSP and still giving way to a pick. With still no name, the next launch tries
  again.

## 0.13.2 (16 Dec 2026)

- **A config that says the app keeps no data is now checked against the app's code.** With `"data": "none"` in an app
  that imports a data library (GRDB, SQLite3, SQLite, CoreData or SwiftData), the app would have opened its real data:
  the check was written and tested, but no start called it. Every start and Rebuild now refuses first, with "`data`
  says none, but `<file>` imports SwiftData. Say where the data is." Apps that declare their data are unaffected.
- **More ways to import a data library are recognised.** Detection read only a plain `import GRDB`; `private import
  SwiftData`, `@preconcurrency import GRDB` and `import struct GRDB.Row` passed unseen. One rule now serves the check
  above and the data code that a real-data run watches, so a change to such a file ends a real-data run.
- **An import shown in a comment or a string doesn't count.** Detection skips both, so an app whose code only quotes
  `import SwiftData` isn't refused. An import that follows a comment on its line (`/* note */ import GRDB`) now counts.
- **A refused config at Rebuild leaves the running app alone.** With the app running on its copy, a config that was
  missing or refused crashed the Rebuild: the page showed the crash instead of the reason, and the check that keeps the
  app off the real data had stopped. The config is now read before anything is touched. A real-data run still ends.

## 0.13.1 (11 Dec 2026)

- **The prime passes when InjectionNext loses what it prints.** At start-up InjectionNext sometimes loses its printed
  output on the way to memory as well as to its log file, so "Setting derivedLog" reaches neither, though its watcher
  works (3 of the 21 starts of InjectionNext alone where its watch began). The prime now also reads the log path
  InjectionNext saves in its preferences, which the same change writes; the setup row says `seenIn: "saved"`. On a
  relaunch, or a setup that keeps InjectionNext running, the prime first puts back the path setup gives InjectionNext at
  its start, so only this prime's event counts. Found by the first start from the installed 0.13.0.

## 0.13.0 (11 Dec 2026)

Release 9b of slice 9 (the findings slice): the prime on Rebuild, the multi-file reload, and the first pick after a
start.

- **The prime passes on Rebuild.** It always worked; its check read the wrong copy of InjectionNext's output. InjectionNext
  sometimes loses the copy of what it prints into its log file at start-up (one of its file descriptors is reused by a
  socket), so "Setting derivedLog" never reached the file. The prime now also reads InjectionNext's own memory of its
  output, through its control socket, and the setup row says where the line was seen.
- **Editing comes back on after a Rebuild that launched its build.** The branch a setup built becomes the one the branch
  watch compares against, whatever asked for the setup: the page's Rebuild, `/live-edit:rebuild`, or a `start` that
  rebuilds. Before, only the page's button reset it.
- **A reload compiles the file with the tagging runtime file.** live-edit's command store gave older command lines, which
  list a module's files one by one, the newest line's `-filelist`, and makes a file a primary file only in its own newest
  line. Before, InjectionNext could compile a reload from a line older than `LiveEditSrc.swift`, and that file's views
  lost their tags (a popup app's header).
- **The first pick after a start is warmed.** After a setup, the helper asks SourceKit-LSP what a pick would ask, in the
  background, once per SourceKit-LSP: on the root view, then one lookup in each module on screen, giving way to any pick.
  A pick from about 20 s after `start` shows its rows in 1 to 2 s on a large app. A pick sooner still waits: 9 to 20 s,
  against about 25 s before (the user accepted the number; no new string).
- **Limit, written down:** a value read in several files reloads them one after another, because InjectionNext compiles,
  links and loads one file at a time (on a large app, about 1 to 3.5 s a file, up to 6.4 s while other builds run). README and spec 6.2.

## 0.12.0 (10 Dec 2026)

Release 9a of slice 9 (the findings slice): what the slice 9 map's tickets decided to fix in the helper, the generator, the
runtime and the page. The prime on Rebuild and the multi-file reload are 9b's.

- **A second project's start is refused.** `/live-edit:run` or a Rebuild from another project, while the helper runs a
  copy whose app is up, closes nothing and says "live-edit is already running on `<project>`. Run `/live-edit:stop` there
  first." Before, a stale setup quit the first project's app to set up the second.
- **`stop`'s count leaves out an untracked `live-edit.json`.** The config file alone now says "Stopped."
- **Changes: a step put back clears.** When a file comes back exactly to its text before a step (by hand, by git, or by a
  later panel edit), that step and the later ones on the file leave Changes, the count and the Δ marks. A row keeps the
  Δ of its newest step still there.
- **Changes: earlier runs fold.** Each `/live-edit:run` starts a new run: an earlier run's steps are one line per file,
  "From an earlier run: +a −r", and this run's steps are listed in full, numbered from 1. Step ids are never reused, an
  undone step's included. "Also changed outside this session's edits" counts this run's outside changes only.
- **Picking.** ⌥↓ goes into a component declared in its caller's own file (`InboxActivityRow` in `InboxView`), and ⌥↑
  right after comes back. The breadcrumb hides on a view at the top of Layers. A ternary whose copies evaluate it both
  ways says "differs between copies", where it said "can't tell".
- **The generator.** Only a closure that belongs to an appear call (`.onAppear`, `.task`) is appear code, so a value in a
  content closure that merely has a `.task` attached routes as an override again. A call with modifiers past a trailing
  `#if` is named by its own name (the `InboxView` layer read as the `#if`'s text).
- **Speed.** After each panel write, the helper checks the file's rows again in the background while the app reloads, so
  the next write's row check doesn't wait for SourceKit-LSP. Measured at load 11–16: 6 of 12 back-to-back writes under
  0.25 s, median 0.28 s (the user accepted the number).
- **The ledger.** An item made again after it was removed is recorded again, and the deletes that wrote no `removed` line
  (the real-data record, the undo index at Done, InjectionNext's stale state, a replaced pin folder) write one first.
- `live-edit start` waits up to 15 s for the helper. The In the app tile updates its latest picture's record under its lock.
- **Strings:** rounds 10 and 11 (the approved English): the data-file cell, the Rev and Δ titles, ⌥↓'s title, the empty
  Changes line, the refusal above, "From an earlier run", "differs between copies".
- **Limits, written down** (README and spec, with the user's decisions): an app that delays its own quit is closed after 20 s
  on Rebuild; following stops at a component made through its own init; branch marks are per site.

## 0.11.4 (10 Dec 2026)

- A leftover working copy gets a `removed` ledger line before it goes. When setup finds a working-copy folder with no
  `copy.json` or no data file, it deletes it and makes a fresh copy, but it wrote no `removed` line first, and
  `install_first` recorded the new folder only when the ledger had never held the path (`has`), so the replacement was
  never recorded again. The delete now writes the line first (only while the ledger holds the folder live), and
  `install_first` records the folder whenever it is not live, so the ledger reads `dir` → `removed` → `dir`.

## 0.11.3 (10 Dec 2026)

- A `.partial` folder gets a `removed` ledger line before it goes. Each one is recorded as `tmp` before it is made, but
  none of the places that delete it or rename it away wrote the `removed` line the ledger's rule asks for, so
  `Ledger.live` kept reporting gone partials as live. The sweep (copies and safety folders), the first copy's rename into
  place, the refresh's swap, the safety copy's cleanup and `make_copy`'s cleanup on a failed copy now write it first, and
  only for a partial the ledger holds live. Uninstall is unchanged: it never walked these, since they sit in the plugin's
  own folders.

## 0.11.2 (10 Dec 2026)

- **InjectionNext is pinned to 2.0.2RC6.** The 2.0.2RC5 download is gone from InjectionNext's releases, so a fresh setup
  stopped at the download. The pin now names 2.0.2RC6 (13,024,132 bytes, sha256 `d15862e3…`; build 14950, signed by the
  same developer as RC5). On the next start, live-edit asks once in chat to download RC6 into its own folder; the RC5
  folder stays until uninstall, which removes it with the rest. Stop live-edit before updating: an RC5 InjectionNext
  still running counts as another copy, and the next start refuses until it is quit.

## 0.11.1 (10 Dec 2026)

- The `.partial` sweep also covers the safety folder. A safety copy cut off by a crash left its hidden `.partial` folder, a
  copy of the real data, in `apps/<id>/safety/<key>/` until uninstall. Now any `.partial` there that nothing has written
  for 10 minutes is removed at helper start and before every copy, safety copies included, as in the copies folder (3b.3).
  Finished safety copies are never touched; only the rotation removes those.

## 0.11.0 (9 Dec 2026)

Slice 8b: the "In the app" tile under the selection on Inspect.

- **The tile.** Under the selection, a folding tile says where the view is in the app: its size and position in points
  ("356 × 36 at 12, 208"). With pictures on, it also shows a picture of the view's part of the window, with the view ringed;
  a click takes it again. One line under it says why there is no picture, or why the picture may be old: pictures are off
  for this app, the view is scrolled out of sight, the app's window is hidden, or the picture came back empty.
- **The `"pictures"` setting** in an app's `live-edit.json`. With `false` the helper takes no In the app picture of that app;
  the Before/After shots on Changes are not affected.
- **Details drops "Rectangle"**: the size line moved to the tile.
- **In the app pictures are off by default.** The In the app tile shows the view's size and position, and says pictures
  are off. On a large app a picture took a median 52 ms of the app's main thread and up to 759 ms (a tab switch into the
  Timeline); scrolling a list took one at nearly every pause, each 120–160 ms. That is past the bar of a median under
  50 ms and a worst under 100 ms, so pictures wait for a later slice. `"pictures": true` in an app's `live-edit.json`
  still turns them on, for measuring.

## 0.10.0 (9 Dec 2026)

Slice 8a: the inspector page takes the floating-card look. Every row does what it did in 0.9.4 and says what it said; what
changed is how the page is drawn and a few new places to look at things.

- **The look.** A ground with floating cards on it, tiles inside the cards, one blue accent and three readable text levels,
  in light and dark. The panel's tokens, widths and components are written down in `DESIGN.md`, and a check
  (`tools/design-check`) fails if the page's CSS and that file disagree.
- **Inspect.** The selection is a chip with a drawn glyph for its kind, with ⌥↑, ⌥↓ and Details at its right. The file line
  opens the file in Xcode at that line. A view that is a component has a folding Component tile with where it is used and
  how often. Each row is its own tile; a read-only field has a faint dashed edge.
- **Changes.** A hero with the session's file and step counts and Undo, Before/After pairs side by side, one folding tile
  per file, and each edit line drawn as parts: who made it, the old and new value, where, and the step. Claude's bigger
  changes show as − and + lines (up to 6 each), and Show diff uses the design's red and green.
- **The dock.** One sheet at the bottom: the request field shrinks to a single line, the Commit button is a pill above it on
  Changes, and committing opens a sheet with the files as tiles.
- **Widths.** The tab bar sits inside the card and rows scroll under it. At 760 px and wider the shell is two columns, Layers
  and Inspect or Changes. Nothing scrolls sideways at 301 pt.
- **Keyboard and screen readers.** Read-only fields now show the page's focus ring. Folding tiles are buttons with
  `aria-expanded`; the kind glyphs, the author icons and the ⋯ menus' digits are named or hidden as they should be.
- The helper's `/api/state` can send the lists of view names `kinds.py` uses, so the page draws a layer's glyph by the same
  rule; its review sends the lines of a Claude change for the page's − and + lines.

## 0.9.4 (7 Dec 2026)

- The helper passes the page's `/api/app` requests to the app only for the inspector commands the page sends (`layers`,
  `outline`, `state`, `row`, `up`, `down`, `show`); anything else, `insp shot` included, is refused and logged.

## 0.9.3 (7 Dec 2026)

- A metric's "Landed in your files" line gives the count its row showed. A file that declares the same name twice no
  longer adds the other one's uses.

## 0.9.2 (7 Dec 2026)

- In a button style's body, an Offset the panel adds goes right after the label's own modifiers, before its padding and
  background, so it moves the label inside the control rather than the whole control.
- A metric declared under the same name in several files (a private `Metrics` in each) is named in the "Landed in your
  files" line, with its count.
- A size or position read off an app's value (`Metrics.arrow.width`) says "a field of `Metrics.arrow`".

## 0.9.1 (7 Dec 2026)

- A Text's Font row, which the panel leaves to Claude, says why: "the panel leaves this choice to Claude". With no font
  set, it shows "system" rather than the system font's private name.
- The selection heading shows a Text's words ("Clipboard"), not the inside of its localized key.

## 0.9.0 (7 Dec 2026)

Slice 7b: design-system-aware property sets, write side.

- A row nothing sets can be written in place: typing a value adds the modifier on the selected view, starting from the
  value you see. "Reset to default" in the row's ⋯ removes a modifier or argument the selected line sets.
- A value that comes from somewhere else is written where it comes from, and the row says so before you type: a shared
  constant's declaration, a ButtonStyle's or component's body ("for every size"), or the view that sets an inherited
  value. The Landed line and the review name the place and what it covers ("(`contentMargin`, used 16 times)").
- The row's ⋯ offers the other places: "Change where it's set…", "Change the default…", "Change on `<file>:<line>`
  only…" for a shared constant, and "Only this use… (needs a rebuild)" where the style or component is used more than
  once.
- The panel never makes an edit that needs a rebuild. "Only this use…" prepares a request to Claude, and the panel says
  by Send that it needs a rebuild once Claude has changed it.
- "+ Add" goes: a view ends with one "Ask Claude…" for anything outside its property set. The old menu stays only when
  the property set doesn't arrive.
- Narrow panels (down to 301 pt): notes, the other-place field and side rows use the whole row, and Send stays on screen.

## 0.8.1 (7 Dec 2026)

- An app that crashes at launch with the environment reads built in (one popup app did, for a while) is built once more without
  them, and stays so for that project. Its inherited rows show "Default" and say the panel can't trace them; everything
  else works as in 0.8.0. Remove `envtaps.json` from the project's state folder to try the reads again.
- InjectionNext's start waits until its port is free before trying.

## 0.8.0 (6 Dec 2026)

Slice 7a: design-system-aware property sets, read side.

- Each kind of view (Text, Button, stacks, images, shapes and the rest) shows its full property set, grouped as Text,
  Layout, Appearance and Other, with the rows nothing sets folded under "More (N)".
- Each row says where its value comes from: the view's own line, a shared constant with its use count, a ButtonStyle,
  component or custom modifier, an ancestor (environment), or a default. A link selects the layer that sets it.
- Branches of a ternary and a style's values per variant show under the row.
- Custom modifiers on the selected line no longer hide the view: a click picks the call-site Text, and the selection line
  sent to Claude names the modifiers and where they're declared.
- "Ask Claude…" on any row prepares a request with the row's value, its origin and the places that share it.
- Rows on the selection's own line edit as in 0.7.1; the others are read-only in this version (7b adds writing).
- A syntax index of the app is built at start, so origins and counts answer without the language server.

Earlier versions: see the git history (`Plugin 0.7.1`, `Plugin 0.7.0`, …).
