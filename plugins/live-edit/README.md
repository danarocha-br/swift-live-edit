# Swift Live Edit

Requirements and install steps are in the repository's top-level README.

A Claude Code plugin for macOS SwiftUI apps. Run `/swift-live-edit:run` in your app's folder:
the plugin builds a tagged Debug copy of the app outside the repository, launches it on a private copy of the app's data,
and opens an inspector page in the Browser pane. Option-click a view in the real window, change a value by hand,
and it reloads through InjectionNext while the edit is written into the right Swift file as a one-line change.
What the plugin needs to know about your app is in `live-edit.json` at the project's root; with none there, `run` works
one out.

Status: 0.16.0 (24 Dec 2026): v1 (the core loop, Claude turns, the data copy, stop and uninstall, the full Design panel,
and Review, Undo and Done), the property set of each kind of view, with where each value comes from, written in place,
the floating-card look of the panel, the "In the app" tile (pictures off by default), and ordinary SwiftUI apps run from a
short config on a private home folder, which `/swift-live-edit:run` works out and writes after your yes. See `CHANGELOG.md`; the
look is written down in `DESIGN.md`.

## Your app's first run

With no `live-edit.json` in the folder, `/swift-live-edit:run` reads your Xcode project and your code, and then:

1. Asks what it can't tell from them, one question at a time: for example which window, or where the database is.
2. Shows what a run would do (the window you edit, the database it copies, what starts empty, what is shared with your real
   app), then the `live-edit.json` it would write, and asks "Write this `live-edit.json` and start?"
3. Writes the file only on your yes. It stays uncommitted: commit it yourself if you want to keep it with the project.

Working it out never opens your app's data and writes nothing in your folder. When the app can't run, it says why and what
to change, and writes nothing.

The first run downloads swift-syntax (Apple's Swift parsing library) and builds Swift Live Edit's own code reader with it. This needs
the network and takes about five minutes, with little sign of progress; later runs reuse the build.

When a later `/swift-live-edit:run` is refused because the file no longer matches your code (a renamed window, scheme or project,
or a moved line), Claude shows what would change and asks "Update `live-edit.json` like this and start again?" Nothing
changes without your yes. Not every failed start can be repaired this way.

A file written by hand still works. Some hand-written files have `dataRedirect` entries: lines that Swift Live Edit changes in its
own copy of your code so the app opens the copy of your data. An app with them stays on them: `run` never removes one or
moves the app to a private home folder. A repair can update the line an entry points at.

## What runs in your Claude sessions

While the plugin is enabled, its hooks run in **every** Claude Code session, not only in your app's folder:

- **When a session starts** (`SessionStart`): in your app's folder, with Swift Live Edit running, it tells Claude how requests from
  the inspector page arrive, and gives Swift Live Edit what it needs to send them to that session.
- **When you send a message** (`UserPromptSubmit`): in the session that opened the inspector, it can add which view is
  selected, that the page has closed, or a request the page couldn't send, and it holds the app's reload of files changed
  while Claude works.
- **Before Claude edits a file** (`PreToolUse` on Edit, Write, MultiEdit and NotebookEdit): it refuses an edit to Swift Live Edit's
  tagged copy of your code and names the real file.
- **When Claude finishes** (`Stop`, and `StopFailure` when a turn ends in an error): in the session that opened the
  inspector, it reloads the held files, which can take up to three minutes, and after a compile error it can ask Claude for
  one more try.

Apart from that refusal, which works in any session, they change nothing you'd see in other sessions. While Swift Live Edit is
running, its log notes their folder, session id and similar details, but not your prompts or Claude's replies.

## Which apps work

Tried so far: the sample app in `tests/fixtures/apps/ordinary`, two real apps with hand-written files (a large app and
Maccy), and one open-source app nobody prepared for Swift Live Edit (FocusPulse, an MIT focus timer), which went from a
fresh clone to edits on screen with one yes in a real Claude Code session. The sample app and FocusPulse run on a private
home folder, which is where `run` puts a new app's data; FocusPulse had no database yet, so it started empty. Working out
the file is covered by tests and by real sessions on the sample app (a no, a failed first start, two windows, a renamed
window and its repair, an iCloud app); the refusals by tests. On a private home folder, only SwiftData has run, not Core
Data or SQLite. The first open-source app tried, Flipbook, didn't build at all on Xcode 27, Swift Live Edit or not: its own
package declares a test target with no sources.

### What works

- A SwiftUI Mac app built from an Xcode project (`.xcodeproj`), sandboxed or not.
- Its window is a `WindowGroup` or a `Window` in the `@main` App. For a window or panel the app makes itself, Claude reads
  the code and adds two `entryPoints` to the file.
- Its data is a SwiftData, Core Data or SQLite (GRDB too) database in Application Support, at most one folder deep. An app
  that keeps no data files works too: a run then makes no copy and doesn't keep the app away from your files.

### What doesn't, and why

`run` refuses these by name when it works out the file, says what to change and writes nothing. An app that keeps no data
files is still refused for an App Group its code uses, but isn't checked for the other data ones. A hand-written file with
`dataRedirect` entries isn't checked for most of them.

- **No Xcode project** (a Swift package alone): Swift Live Edit builds your app from its Xcode project.
- **No app for the Mac** (iOS only, for example): Swift Live Edit edits SwiftUI Mac apps.
- **No `@main` SwiftUI App struct** (an app that starts from AppKit, for example), or an App with its own
  `static func main()`: the check that keeps a run off your real data goes in that struct, and your own `main()` could open
  data before it.
- **A document app** (`DocumentGroup`): a run can't keep the files you open off the real ones.
- **Only a menu bar item** (`MenuBarExtra`) and no window or panel of its own: there's no window Swift Live Edit can edit in.
- **Data in an App Group folder:** the private home folder doesn't move it, so a run could change the real file.
- **A database outside your home folder** (the temporary folder, the Mac's folders, a written-out path), for the same
  reason.
- **A database `live-edit.json` can't name:** in Documents or Caches, or more than one folder deep in Application Support.
- **Code that asks for your real home folder** (`getpwuid`, `getpwnam`) or writes out a `/Users/…` path: the private home
  folder can't move it.

### Limits while it runs

- **One window.** You edit one window: the app's only one, or the one you pick. A second window, the Settings window and
  `MenuBarExtra` windows can't be inspected.
- **A scheme only you have** (in a gitignored `xcuserdata` folder) isn't copied, so the start fails. Share the scheme in
  Xcode. Not tried.
- **Paths Swift Live Edit can't see.** It reads your app's code and its local packages. It can't see a path built at run time, or
  one built in a package fetched from a URL, a library that ships without source or code linked in from elsewhere by a
  symlink, and such a path could reach your real files. The check after launch watches only your database's folder (only
  the database's own files when it sits directly in Application Support), and stops the app only after one was opened.
  If source is linked in by a symlink from outside the folders it reads, move the file into the project. A local package
  whose target the app links, with its sources at the root of your project, makes Swift Live Edit read the whole project and
  ignore its `exclude`, so a database kept in a folder you excluded (a demo, say) can be refused too. Move the package's
  sources into a folder of their own.
- **A second database, with `dataRedirect` entries.** The entries move only the files they name. A start refuses another
  database in your home folder when the code says where it is (Application Support, Documents, Caches and the like), and
  names the line. A database whose place is built while the app runs (from a parameter, from another file, or with
  `deletingLastPathComponent()`) still passes a start: Swift Live Edit can't tell it from the data file the entry moves, and
  refusing it would refuse apps that run today. If your app opens more than one database like that, check where each one
  is before you start. `/swift-live-edit:run` asks about such a database when it works out a file, but a start can't ask.
- **Two ways to keep a store off disk are still refused on purpose,** with `dataRedirect` entries:
  `persistentStoreDescriptions = [NSPersistentStoreDescription(url: …/dev/null)]` for Core Data, and `type =
  NSInMemoryStoreType`. They don't touch a file, but Swift Live Edit can't prove that from the code, so a start refuses them and
  names the line. Two forms it accepts: SwiftData with `isStoredInMemoryOnly: true` written out, and Core Data with
  `container.persistentStoreDescriptions.first!.url` set to `/dev/null`, in the same function right after the container is
  made and outside any `if`.
- **A renamed database whose old file is still there** isn't noticed. The config keeps naming the old file, and the app
  keeps running on a copy of that one. Change `data.file` (and `data.folder`, if it moved) in `live-edit.json`.
- **A database that is gone, with `dataRedirect` entries,** is only reported: `run` tells you in chat that the start
  found no database where the file says, but never replaces an entry or moves the app to a private home folder. Put the
  file back, or fix the entry yourself.
- **No repair for `redirect-uncovered`.** A start refused for a path in your code that no entry covers can't be repaired
  by `run`. It needs a new entry and new code where the app opens that path: ask Claude to add them, then start again.
- **A build error can name the wrong file.** `xcodebuild` builds Swift Live Edit's tagged copy of your app, so an error line can
  show the path of the copy (under `~/.claude/plugins/data/`) rather than your project's. The path inside the project is the
  same: read the line by the part after the copy's root. The one failed start tried in a real session showed the project's
  own file; other errors weren't checked.
- **App Group settings.** The check doesn't catch `UserDefaults(suiteName:)` with an App Group, so don't count on those
  settings being a copy. Not tried.
- **Copies stay on your Mac.** Erasing data in your app doesn't erase them. `/swift-live-edit:uninstall` removes them, asking
  first about the safety copies. They're in `~/.claude/plugins/data/` and `~/Library/Application Support/swift-live-edit/`; see
  "Your data" below.

## Your data

- **Copy mode (the default).** At the first Run for an app and data location, the plugin makes a checked copy of the app's
  data file (`data.folder` / `data.file` in `live-edit.json`) and runs the app on it. Your real data isn't changed: while the
  installed app is open the copy is SQLite's online backup through a read-only connection; while it is closed, a plain file
  copy under a shared lock. Nothing is ever written beside the real file. The page says "Running on a copy of your data…" only
  after it has seen the app open the copy. `Refresh copy` makes a new one.
- **A private home folder.** An app with a database whose file `run` wrote gets a home folder of its own inside the copies
  folder. Only the database is copied there. Other files the app keeps start empty.
- **Files your database points to are the real ones.** Files the app remembers, or that you open in it, are your real ones:
  what the app does to them, it does to the real files.
- **iCloud.** A copy can't protect data that syncs, so the first start waits until you press `Start anyway` on the inspector
  page. `/swift-live-edit:run` opens that page for you, and `/swift-live-edit:inspector` opens it too. Claude never presses the button.
  Not tried on an app that syncs.
- **Real data, on request.** "Use real data…" runs the app on its
  real file until you go back (`Back to copy`), after a checked safety copy. The last 3 safety copies per data file are kept.
  A change to the app's data code, or a branch that changes it, switches back to the copy first. Real data isn't offered for
  an app on a private home folder, or for a sandboxed app.
- **Shared with your real app.** The build uses the same bundle id as the installed app. An unsandboxed app shares its
  settings (UserDefaults), the Keychain and any permission you granted it with the real app. A sandboxed app shares the
  Keychain and starts with default settings. A copy can't protect what's shared.

**The two folders.**
- The copies folder: `~/.claude/plugins/data/<plugin id>/copies/` (the working copy of each app and data location). It can
  be remade from your real data.
- The safety folder: `~/Library/Application Support/swift-live-edit/apps/<clone id>/safety/` (the last 3 safety copies, made
  before each real-data run). It can't be remade.

**Erasing data in your app doesn't erase the plugin's copies.** `Refresh copy` replaces the copy of your database. Other files
the app wrote in its private home folder stay. The working and safety copies stay
until `/swift-live-edit:uninstall`, which removes the working copies and asks before deleting the safety copies. Run it before
`claude plugin uninstall swift-live-edit` (see "Uninstalling"). To delete the copies by hand, delete the two folders above.

## The Design panel

Selecting a view lists every value it holds, one row per value, with what its source allows (spec 6.2):

- **Tokens** (`Space.s4`, `.textMuted`): only other tokens of the same family, never a free number. Colours list their own
  group first, with a swatch in the current appearance. "Change this token…" asks Claude, showing the token's value and uses.
- **Numbers** written in the code: a free number you can type or drag (where the override reaches it), with "use `Space.s4`"
  when a token has that value, or the two nearest tokens and the mark "hardcoded". The panel never converts by itself.
- **Fonts:** size, weight and the app's font helpers (a large app's `.ui` and `.display`); a font change reloads the view.
- **`frame`:** a written width or height is a free number; `.infinity` shows as "Fill"; with no `frame`, the measured size.
- **Metrics** (`static let inset: CGFloat = 4` in a type that isn't a token type): the edit lands on the declaration, with
  "used N times"; every file that reads it reloads with it. The panel shows the new value first, but a value read in
  several files reloads them one after another: InjectionNext compiles, links and loads one file at a time (on a large app,
  about 1 to 3.5 s a file, up to 6.4 s while other builds run).
- **Ternaries, arithmetic and calls:** one row per leaf; the branch on screen says "showing now"; arithmetic shows its result.
  The mark is per place in code, not per copy, so when the copies of a view (the rows of a list) show different sides, the
  row says "differs between copies".
- **Text:** a literal or `String(localized: "…")` is a text field; an interpolated text edits its literal parts only.
- Everything else is read-only with the reason, folded under "Not editable here". "Ask Claude…" at the end of the rows
  prepares a request to Claude for anything outside the property set, which you can edit before you send it.

**The property set (0.8.0, written in 0.9.0).** A Text, a Button, a stack and the other kinds show the same rows every
time (Font, Size, Weight, Line height, Padding, Colour and so on), grouped as Text, Layout, Appearance and Other,
whether or not this view's own line sets them. Under each row a line says where its value comes from: this view's line,
a shared constant ("used 12"), a ButtonStyle or component ("In `CompactButtonStyle`"), a custom modifier ("Set by
`typeStyle()`"), an ancestor ("Inherited"), or a default. A link on that line selects the layer that sets it. Rows
nothing sets are folded under "More (N)". A row nothing sets is written in place (the modifier is added on the selected
view), and "Reset to default" removes it. A value set elsewhere is written where it comes from, and the row says where
before you type; the row's ⋯ offers the other places, and "Ask Claude…" prepares a request naming the value, where it
comes from and every place that shares it. The panel never makes an edit that needs a rebuild: "Only this use…" (a new
parameter) goes to Claude, and the panel says so by Send.

A click inside a component (a design-system view) picks the component as used on the screen. What counts as a component
comes from `components` in `live-edit.json` (module or folder names), else from spec 9.10's rules (another module, a
folder named Components, UI, Shared…, or a view used from 3 files); the page names the rule. `tokens` in the config names
the token types when the syntax guess isn't right.

Following a value back to where it's set stops at a component made through its own init (such as a large app's
`OptionsRow`), and the row says why.

Only one window can be inspected in this version; an ⌥-click in another window says so.

**The first pick after a start (0.13.0).** The panel's rows ask the project's name tools, which pay a one-time cost the
first time. After `start`, Rebuild or a relaunch, Swift Live Edit pays it in the background, so a pick from about 20 s after
`start` shows its rows in 1 to 2 s (on a large app, load 7.6 to 12.1). A pick sooner than that still waits for part of it: 9 to
20 s on a large app, against about 25 s before.

**In the app (0.11.0).** Under the selection, a folding tile gives the view's size and position in points. It can also show
a picture of the view's part of the window with the view ringed, but **pictures are off by default**: on a large app a picture
cost the app's main thread a median 52 ms and up to 759 ms, past the bar of 50 ms (median) and 100 ms (worst). An app's
`live-edit.json` can set `"pictures": true` to turn them on, for measuring. While the view is scrolled out of sight the
tile says so. The Before/After shots on Changes are not affected by the setting.

## Review, Undo and Done

The Review view lists what this session changed, before anything is committed:

- **Files changed**, each with its +/− counts and the session's own edit lines: a hand edit as "`<label>` `<before>` →
  `<after>` at `<file>:<line>`, by hand", a Claude turn as one line per hunk, "by Claude". A request that changes two files
  (such as "Only this use…") is one step with both. "Show diff" gives the raw diff.
- **"Changed, but not by an edit in this session"**: files that differ from the last commit for another reason (a script,
  an edit before the run). They are never committed unless you tick them by name.
- **Before and after images** for each screen that was on view when a change landed; other screens are named, to open live.
  Under an edit of a component's file, "N other places use this" shows when it has been counted.
- **Undo last step** goes back one step (a hand edit, a batch or a whole Claude turn). It is refused when a file of that
  step changed since, or while Claude is working on it. Undo never touches your index, HEAD or branch: its snapshots live in
  one private ref, removed at Done and by uninstall.
- **Done…** lists the session's files, ticked, on the worktree's current branch. Commit sends Claude a request to commit
  exactly those files as one commit, with a message in the repo's own style; nothing is pushed. If the session can't take
  requests from the page (a Terminal `claude`), the request goes along with your next message in the chat, or you can copy
  it in. Once the commit holds exactly the ticked files, the review, its images and the undo history are deleted; if it
  doesn't, nothing is cleaned. Images and the review record are kept outside the repository.

## Sandboxed apps

An app whose data lives in its container (`data.base: "container"`) runs from an unsandboxed copy, which can't read the
container's settings, so it runs with the app's default settings. For that reason real data isn't offered for such an app.

## The page link and Rebuild

The link to the inspector page works once. Opened by Claude in the Browser pane it is valid for two minutes; a link Claude
shows in chat for you to click is valid for ten. While Claude is working on a request, the page's Rebuild and `Refresh copy`
buttons are disabled so they can't pull the app out from under the turn; Claude's own rebuild command stays available to
Claude inside its turn.

On Rebuild, and on a start that has to close the copy already running, the app gets its own quit event and up to 30
seconds. If it is still open, nothing is rebuilt and Claude asks you in chat whether to force it closed; only your yes does
(TERM to that copy, never another app). The page's Rebuild never forces: it says the app didn't close, and you can close it
yourself and try again.

The page's **Changes** tab holds **Undo last step**. The page shows a Rebuild button only when a change needs one; to rebuild
any time, run `/swift-live-edit:rebuild`. The page keeps its key only while it stays open: after a reload, ask Claude to reopen
it.

## Stopping

`/swift-live-edit:stop` closes, in this order, the app (by its own quit event, so it can show its own dialog), InjectionNext,
SourceKit-LSP and the helper. It first lets any edit still on its way reach its file; it asks only if one couldn't. It waits up
to 30 seconds for the app; if it is still open, it asks you in chat whether to force it closed, and does so only on your yes
(never with no answer). Until then nothing else is stopped. A real-data run ends with it; the next Run is on the copy. Your
edits stay in the files, uncommitted. The helper also stops on its own after an hour with no app and no page.

## Uninstalling

Run `/swift-live-edit:uninstall` first, then `claude plugin uninstall swift-live-edit`. The plugin's skill is gone once the plugin is
uninstalled, so the other order leaves the safety copies, the tagged copies and the pinned tools on disk until you reinstall
and run `/swift-live-edit:uninstall`.
