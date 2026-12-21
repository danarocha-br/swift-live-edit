# Swift Live Edit

A [Claude Code](https://claude.com/claude-code) plugin for macOS SwiftUI apps. Run `/swift-live-edit:run` in your project: the
plugin builds a tagged **Debug** copy of your app outside your repository, launches it on a private copy of its data, and
opens an inspector page next to it. Option-click a view in the real window, change a value by hand, and the app reloads
(through [InjectionNext](https://github.com/johnno1962/InjectionNext)) while the edit is written into the right Swift
file as a one-line change.

The plugin's id is `swift-live-edit` (its commands are `/swift-live-edit:run`, `/swift-live-edit:stop`, `/swift-live-edit:rebuild`,
`/swift-live-edit:uninstall`). This repository, `swift-live-edit`, is its marketplace. Full documentation of the panel, your
data, Review/Undo/Done and uninstalling is in [`plugins/live-edit/README.md`](plugins/live-edit/README.md); the history
of changes is in [`plugins/live-edit/CHANGELOG.md`](plugins/live-edit/CHANGELOG.md).

**Upgrading from the older `live-edit` plugin:** stop it first (`/live-edit:stop`) and uninstall it with
`claude plugin uninstall live-edit --keep-data`. Without `--keep-data`, Claude Code deletes that plugin's data folder, with its
working copies of your app's data and their backups. Don't run `/live-edit:uninstall`: it removes the old plugin's data and offers to
delete its safety copies. `/swift-live-edit:uninstall` later removes the kept working copies along with its own; run it with
`--dry-run` to see them first. The first Swift Live Edit command then moves `~/Library/Application Support/live-edit/` (safety copies included) to `.../swift-live-edit/`. It moves nothing
while the old helper or app is running, or when both folders hold files.

## Requirements

- **A Mac on Apple silicon with Xcode 26 or later.** It was built and tested on macOS 27 with Xcode 27; CI runs on a macOS 26
  runner. Xcode 26 is the lowest that works: the runtime that goes into your app uses the macOS 26 SDK, and the generator's
  tests need Swift 6.2.
  - Font sizes in the panel need macOS 26 or later; on an older macOS the panel says so and shows no points.
- **A SwiftUI macOS app** that builds in Xcode (`xcodebuild`) in the **Debug** configuration. Release builds, iOS and other
  platforms are not supported.
- **Claude Code**, with the plugin installed as below.

## Install

In Claude Code:

```
/plugin marketplace add danarocha-br/swift-live-edit
/plugin install swift-live-edit@swift-live-edit
```

Then, in your app's project folder, run `/swift-live-edit:run`. With no `live-edit.json` there, it reads your Xcode project and
your code, asks what it can't tell, shows what a run would do and the file, and writes it only on your yes. Read
[which apps work, and which don't](plugins/live-edit/README.md#which-apps-work) before you try it.

To remove it, run `/swift-live-edit:uninstall` first, then `/plugin uninstall swift-live-edit` (the other order leaves its files on
disk).

## What gets downloaded: InjectionNext

Swift Live Edit reloads your edits with InjectionNext, an MIT-licensed tool by John Holdsworth. **It is not part of this
repository.** On your first Run, Claude asks you in chat, naming the exact URL (the author's GitHub release page), the
file size and the licence, and downloads it **only if you say yes**. The file is checked against a pinned size and
sha256, unpacked into `~/Library/Application Support/swift-live-edit/InjectionNext/<version>/`, and run from there. The pinned
version is 2.0.2RC6, a pre-release. If you say no, Swift Live Edit can't run. `/swift-live-edit:uninstall` removes it.

## The first Run takes a while

The first Run builds the generator from source and fetches swift-syntax, then sets up and builds your app's tagged copy:
expect **several minutes** (about two minutes for the app's setup alone, on top of the generator build and your app's own
first build). Later Runs take under a minute for setup.

## Things to know before you try it

- **Debug builds only.** The tagged copy is a Debug build of your app; it is never a Release build and nothing is shipped
  from it.
- **It edits your source and runs your tools.** Edits land in your real Swift files in your working tree (uncommitted; you
  review, undo or commit them from the Review view). The plugin runs `xcodebuild` and `git` in your project.
- **Some things are shared with your installed app.** The tagged copy uses the same bundle id, so the data copy does *not*
  protect these: for an unsandboxed app, its settings (UserDefaults), the Keychain and granted permissions; for a sandboxed
  one, the Keychain, and it starts with default settings. Files your database points to are your real ones too.
- **It keeps copies of your database,** and erasing data in your app doesn't erase them. Where they are and how to remove
  them: [Your data](plugins/live-edit/README.md#your-data).
- **One window** can be inspected: the app's only one, or the one you pick.

## Layout

| Path | What |
| -- | -- |
| `plugins/live-edit/` | the plugin: skills, helper (Python), inspector page, runtime and generator (Swift) |
| `tests/` | the Python suite (`python -m unittest discover -s tests -t .`) and test fixtures |
| `plugins/live-edit/generator/` | the Swift generator package (`swift test`) |
| `docs/adr/` | architecture decision records |
| `PRODUCT.md`, `DESIGN.md`, `CONTEXT.md` | what it is for, how the panel looks, the project's terms |

## Licence

MIT, see [`LICENSE`](LICENSE). Third-party software is listed in [`THIRD-PARTY.md`](THIRD-PARTY.md).
