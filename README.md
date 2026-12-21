# Swift Live Edit



https://github.com/user-attachments/assets/c20919c3-1b2d-44a7-a014-c890282aa940



**Click a view in your running Mac app, change its values, and the change is written into your Swift source.**

A [Claude Code](https://claude.com/claude-code) plugin for macOS SwiftUI apps. It saves you the round of editing a
number, rebuilding and clicking back to the screen you were on.

1. Run `/swift-live-edit:run` in your app's project. It builds a tagged **Debug** copy of your app, launches it on a private
   copy of its data, and opens an inspector page next to it.
2. Option-click a view in the app. The panel lists the values it holds.
3. Change one. The app reloads, and your Swift file gets a one-line edit, uncommitted.

## Install

In Claude Code:

```
/plugin marketplace add danarocha-br/swift-live-edit
/plugin install swift-live-edit@swift-live-edit
```

Then run `/swift-live-edit:run` in your app's folder. The first time, it:

- reads your Xcode project and code, and asks what it can't tell;
- shows what a run would do and the `live-edit.json` it would write, and writes it only on your yes;
- asks before downloading [InjectionNext](#what-gets-downloaded), which does the reloading;
- takes **several minutes**, to build its own tools and your app. Later runs set up in under a minute.



https://github.com/user-attachments/assets/baafaabb-8366-49d2-a90f-9408660fed2a



## What you can change

- **Design tokens** (`Space.s4`, `.textMuted`): swap one for another of the same family.
- **Numbers, frames and fonts:** type or drag. A hardcoded number shows the nearest tokens.
- **Text:** edit a literal or a localized string in place.
- **Where a value comes from:** each row says whether it's set on this line, by a shared constant, a style, a component
  or a parent view, and how many places use it.
- **Anything else:** **Ask Claude…** prepares a request you can edit before you send it.

Nothing is committed for you. The **Changes** tab lists every edit, with before and after images of the screens you had
open. Undo a step, or choose **Done…** to have Claude commit exactly the files you tick.

## Commands

| Command | What it does |
| -- | -- |
| `/swift-live-edit:run` | builds, launches and opens the inspector |
| `/swift-live-edit:rebuild` | rebuilds and relaunches, for changes a reload can't apply |
| `/swift-live-edit:stop` | closes the app and everything started with it; your edits stay |
| `/swift-live-edit:uninstall` | removes what it made on your Mac, asking first about the safety copies of your data |

## Will it work with your app?

You need:

- a Mac on Apple silicon with **Xcode 26 or later** (built and tested on macOS 27 with Xcode 27; CI runs on macOS 26).
  Font sizes in the panel need macOS 26;
- **Python 3.11 or later** as `python3` on your `PATH`. macOS's own `/usr/bin/python3` is older; `brew install python`
  gets a newer one;
- a **SwiftUI Mac app** built from an Xcode project, in the **Debug** configuration. Release builds, iOS and other
  platforms aren't supported.

Some apps are refused, such as document apps and menu bar apps with no window. When yours is, you're told why before
anything is built. See [which apps work, and which don't](plugins/live-edit/README.md#which-apps-work).

## Before you try it

- **It edits your source and runs your tools.** Edits land in your working tree, and it runs `xcodebuild` and `git` in your
  project.
- **Some things are shared with your installed app.** The Debug copy has the same bundle id, so the data copy does *not*
  protect these: for an unsandboxed app, its settings (UserDefaults), the Keychain and granted permissions; for a sandboxed
  one, the Keychain, and it starts with default settings. Files your database points to are your real ones too.
- **It keeps copies of your database,** and erasing data in your app doesn't erase them. See
  [Your data](plugins/live-edit/README.md#your-data) for where they are and how to remove them.
- **One window** can be inspected: the app's only one, or the one you pick.
- **Its hooks run in every Claude Code session.** They run when a session starts, when you send a
  message, before Claude edits a file and when Claude finishes. Apart from refusing an edit to its own copy of your code, they
  change nothing you'd see outside your app's session. See [what each one does](plugins/live-edit/README.md#what-runs-in-your-claude-sessions).

## What gets downloaded

Reloading uses [InjectionNext](https://github.com/johnno1962/InjectionNext), an MIT-licensed tool by John Holdsworth. **It
is not part of this repository.** On your first run, Claude shows you the exact URL (the author's GitHub release page), the
file size and the licence, and downloads it **only if you say yes**. The file is checked against a pinned size and sha256,
then unpacked and run from `~/Library/Application Support/swift-live-edit/InjectionNext/<version>/`. The pinned version is
2.0.2RC6, a pre-release. Without it, Swift Live Edit can't run.

The first run also downloads swift-syntax (Apple's Swift parsing library) and builds the code
reader with it. This needs the network and takes about five minutes; later runs reuse the build.

## Uninstall

Run `/swift-live-edit:uninstall` first, then `/plugin uninstall swift-live-edit`. The other order leaves its files on your
disk.

<details>
<summary><b>Upgrading from the older <code>live-edit</code> plugin</b></summary>

1. Stop it with `/live-edit:stop`.
2. Uninstall it with `claude plugin uninstall live-edit --keep-data`. **Without `--keep-data`, Claude Code deletes its data
   folder, including its working copies of your app's data and their backups.**
3. Don't run `/live-edit:uninstall`: it removes the old plugin's data and offers to delete its safety copies.

The first Swift Live Edit command then moves `~/Library/Application Support/live-edit/`, safety copies included, to
`.../swift-live-edit/`. It moves nothing while the old helper or app is running, or when both folders hold files.
`/swift-live-edit:uninstall` later removes the kept working copies too; run it with `--dry-run` to see them first.

</details>

## More

- [The full guide](plugins/live-edit/README.md): the panel, your data, Review, Undo and Done.
- [What changed](plugins/live-edit/CHANGELOG.md) in each release.

| Path | What |
| -- | -- |
| `plugins/live-edit/` | the plugin: skills, helper (Python), inspector page, runtime and generator (Swift) |
| `tests/` | the Python suite (`python -m unittest discover -s tests -t .`) and test fixtures |
| `plugins/live-edit/generator/` | the Swift generator package (`swift test`) |
| `docs/adr/` | architecture decision records |
| `DESIGN.md` | how the panel looks: its colours and components, checked by `tools/design-check` |

## Licence

MIT, see [`LICENSE`](LICENSE). Third-party software is listed in [`THIRD-PARTY.md`](THIRD-PARTY.md).
