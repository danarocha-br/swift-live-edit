# Stand-in app

A tiny SwiftUI macOS app for the data-safety tests of the Swift Live Edit plugin (plan step 6, acceptance A14).
It exists so the kill path (`real-file-open`) can be proven on an app whose "real" data nobody cares about.
It has one window: a list of notes read from a SQLite file, and a field to add one.

`live-edit.json` here is in the shape step 4's config reader accepts (`helper/config.py` reads it with no refusal).

## What mirrors what

The app has one data-file anchor, `StandIn/DatabaseFile.swift`, shaped for the `dataRedirect` template: an
`enum DatabaseFile: String` whose cases are file names, a `static var current`, and a one-line computed `var url: URL {`
under Application Support (arguments `real` / `rawValue`). The database is in WAL mode; the lock and `Backups/` sit beside it.

Scan matches: the string with the folder name
beside a `/` (case 1 and 2) and the `.real` file name (case 3) are all in `DatabaseFile.swift`.

## Build

```bash
xcodebuild -project StandIn.xcodeproj -scheme StandIn -configuration Debug \
  -derivedDataPath "$TMPDIR/stand-in-dd" build
```

The app is `$TMPDIR/stand-in-dd/Build/Products/Debug/StandIn.app`. The project is hand-written (no generator needed),
ad-hoc signed, not sandboxed, macOS 14+.

## Its stand-in data

The "real" folder is `~/Library/Application Support/live-edit-stand-in/`, holding `stand-in.sqlite` (3 seed notes),
`stand-in.lock` (made by the app) and `Backups/`.

```bash
./data.sh make      # create the folder and the seed database (re-running resets the database)
./data.sh status    # list what is there
./data.sh remove    # delete the folder
```

Safety: `--folder NAME` is accepted only for names starting with `live-edit-stand-in` (a scratch name for A14 or a
parallel run). `make` refuses a folder it did not create, and `remove` only deletes a folder holding its marker file.
It never looks at any other folder.

Run it plain, with no plugin: it opens `stand-in.sqlite` in that folder.

```bash
./data.sh make
"$TMPDIR/stand-in-dd/Build/Products/Debug/StandIn.app/Contents/MacOS/StandIn" &
lsof -nP -p $! -Fn | grep live-edit-stand-in    # the database and the lock
```

## How step 6 uses it (kill-path proof)

1. `./data.sh make`, and set `data.folder` in `live-edit.json` to the folder name (default `live-edit-stand-in`, or a scratch
   name under the rule above; the app's own path in `DatabaseFile.swift` must then carry the same name).
2. Plain build (no `dataRedirect` line): launched by the plugin's launcher, it opens the stand-in's real file at once.
   The check after launch (`lsof -nP -p <pid> -Fn` every 250 ms) must see it, send SIGKILL within 250 ms, and report `real-file-open`.
3. Redirected build (the tagged copy with the `dataRedirect` line, from step 4): the plugin sets `LIVE_EDIT_DATA_DIR` to a private
   folder, the app opens `stand-in.sqlite` there, and nothing under the real folder is opened. No kill.
4. Fail-closed: the redirected binary launched with no `LIVE_EDIT_DATA_DIR` prints the redirect line and exits 78 with no data file open.
5. `./data.sh remove`.

Steps 3 and 4 need step 4's generator and template. Step 2 needs only this fixture and step 6's `datacheck.py`.
The other four entry-point templates (reload, window attach, hold, root id) have no anchors in this app yet; add them when the
pick and reload are tried on it.

## Test hooks (slice 3)

- WAL: the app opens its database in WAL.
- `standin-write-loop`: a file of that name beside the database (in whatever folder the app was pointed at) makes the app
  write a note every 50 ms, so a test can kill it mid-write. Nothing else reads it.
