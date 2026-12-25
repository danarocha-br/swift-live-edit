# Sample app ("Ordinary")

A small notes app for slice 10 (plan step 2), made the way Xcode 27 makes a new macOS app today. Every test that
could reach an app's real data runs here first: its data is its own and can be thrown away.

Unlike the stand-in (`../stand-in`), it was not shaped for Swift Live Edit. It has no `live-edit.json`, no data anchor
and no launch arguments. Slice 10's job is to run apps like this one.

## What it is

| | |
|---|---|
| Project | `Ordinary.xcodeproj`, one target, a synchronized folder (`Ordinary/`, no file listed by hand) |
| Packages | Two local ones: `Packages/Design` (the metric and the pin's mark) and `Packages/NoteViews` (a row's heading and the note editor), which depends on it |
| Sandbox | On, through the `ENABLE_APP_SANDBOX` build setting; no entitlements file |
| Signing | Automatic, no team: Xcode signs it to run locally |
| Scenes | A `WindowGroup` and a `Settings` window |
| Data | SwiftData, in the template's form: a `ModelContainer` stored property with no store path |
| Bundle id | `dev.live-edit.ordinary`, so its container, data and preferences belong to nobody else |
| Deployment | macOS 15 |

Views worth editing: `ContentView` (the split view), `NoteRow`, `NoteDetail`, `SettingsView`, and in the packages
`NoteHeading`, `NoteEditor` and `PinMark`. On an empty store the app adds three welcome notes
(`WelcomeNotes.swift`), so a new store is never blank.

## Its metric

`Packages/Design/…/NoteMetrics.swift` holds the note views' measures. Slice 11 step 9a added it for the gate to try.
`NoteHeading` and `NoteEditor` read it, and `ContentView` copies `gap` into a stored `static let`, so a new value
reaches that copy only when `ContentView.swift` reloads too.

The metric and its readers are in packages so the panel can edit it: without a build server SourceKit-LSP can't place
a name declared in the app target. There are two packages because the helper warms SourceKit-LSP with a name one
package declares and another reads. Keep `PinMark` in `Design`: Swift Live Edit puts its runtime in a package that has a
view, and the warm-up looks for names that package declares.

## Build and open

```bash
xcodebuild -project Ordinary.xcodeproj -scheme Ordinary -configuration Debug \
  -derivedDataPath "$TMPDIR/ordinary-dd" build
```

The app is `$TMPDIR/ordinary-dd/Build/Products/Debug/Ordinary.app`. Opened plainly, it keeps its store in its
container: `~/Library/Containers/dev.live-edit.ordinary/Data/Library/Application Support/default.store`.

## Its "real" data

```bash
./data.sh make --app "$TMPDIR/ordinary-dd/Build/Products/Debug/Ordinary.app"   # opens it once; 3 notes
./data.sh status
./data.sh remove
```

`make` opens the app for a moment and closes it once its store holds the welcome notes; running it again starts
the store afresh. It refuses while an app called Ordinary is running. It reads from the app's signature whether
it's sandboxed, and from its resources whether it uses Core Data:

| Build | Store |
|---|---|
| Sandboxed (the plain build) | `~/Library/Containers/dev.live-edit.ordinary/Data/Library/Application Support/default.store` |
| `core-data` | `…/Application Support/Ordinary/Ordinary.sqlite`, in the container or the shared folder |
| `sandbox-off` | `~/Library/Application Support/default.store`, the shared folder |

macOS makes the container on the first launch and doesn't let a script delete it, so `remove` deletes the store
files inside it and leaves the container.

**The shared folder.** Every unsandboxed SwiftData app with no store path keeps its store at
`~/Library/Application Support/default.store`, Flipbook (plan 10 step 14) among them. So:

- `make` refuses if a store is there that isn't the script's own, and doesn't open the app: the app would open
  that other app's store.
- **Remove the `sandbox-off` store as soon as its test is done.** While it's there, another unsandboxed
  SwiftData app would open it.

**What counts as the script's own.** The stand-in's marker rule, made safe for a shared folder: the store's
folder holds the marker file, and the store has only the sample app's tables (`ZNOTE`, and Core Data's and
SwiftData's own). A marker alone isn't enough, and neither are the tables. The marker is written only after the
app has made its store. `make` deletes, `remove` deletes and `status` counts only such a store; of any other,
`status` names the file and reads nothing more. Preferences are left as they are.

## Variants

`tests/helper/sample_app.py` makes them from this source, in a scratch folder; none is kept as a copy. An edit
names the exact text it replaces, and a file replaced whole is checked first for what it replaces, so a change
here that breaks a variant fails its test.

| Variant | What changes |
|---|---|
| `sandbox-off` | `ENABLE_APP_SANDBOX = NO`, and no `ENABLE_USER_SELECTED_FILES` |
| `core-data` | A Core Data model and `NSPersistentContainer` in place of SwiftData; the same views and welcome notes |
| `two-windows` | A second `Window` scene |
| `app-group` | The store in an App Group container, in the code and the entitlements. It doesn't build without a development team (it needs a provisioning profile), so it's only read |
| `document-group` | A `DocumentGroup` in place of the `WindowGroup` |
| `menu-bar-only` | Only a `MenuBarExtra` (and `LSUIElement`); no `Settings` either |
| `custom-panel` | No window scene; an app delegate opens an `NSPanel` on the App's own container |
| `ios-only` | The app builds for iOS alone (step 10's no-Mac-app refusal) |
| `own-main` | An extension gives the App its own `static func main()` |
| `menu-bar-panel` | `menu-bar-only` with a panel of the app's own, Maccy's shape |
| `local-package` | A local package with a preview `@main` App and a `main.swift` tool |

`LIVE_EDIT_BUILD_SAMPLE=1 python3 -m unittest tests.helper.test_sample_app` also builds the app and each variant
but `app-group` and `ios-only` (a few minutes).
