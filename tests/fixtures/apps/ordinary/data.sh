#!/bin/bash
# Makes, inspects and removes the sample app's "real" data.
#
#   ./data.sh make --app PATH   open the built app once, so it makes its store with its three welcome notes
#   ./data.sh status            show what is there
#   ./data.sh remove            delete what this script made
#
# Where the data goes depends on the build, and `make` reads it from the app's signature:
#   sandboxed (the plain build)    ~/Library/Containers/dev.live-edit.ordinary/Data/Library/Application Support/
#   not sandboxed (a test variant) ~/Library/Application Support/, a folder every unsandboxed SwiftData app with
#                                  no store path shares (Flipbook, plan 10 step 14, keeps its store there)
# The store is default.store (SwiftData) or Ordinary/Ordinary.sqlite (the core-data variant: NSPersistentContainer's
# own folder), with its -wal and -shm. The marker sits beside the store.
#
# The marker-file rule of ../stand-in/data.sh, made safe for a shared folder: a store is this script's only if
# its folder holds the marker AND its tables are the sample app's (ZNOTE and Core Data's own, nothing else).
# The marker is written only once such a store exists. `make` refuses any other store, and never opens the app
# while one is there; `remove` deletes only this script's stores; `status` reads table names and the note count
# of this script's stores only. The container itself stays: macOS doesn't let a script delete it.
set -euo pipefail

BUNDLE_ID="dev.live-edit.ordinary"
BOXED_DIR="$HOME/Library/Containers/$BUNDLE_ID/Data/Library/Application Support"
SHARED_DIR="$HOME/Library/Application Support"
MARKER=".live-edit-ordinary-marker"
STORES=(default.store Ordinary/Ordinary.sqlite)
OUR_TABLES=" ZNOTE Z_METADATA Z_MODELCACHE Z_PRIMARYKEY ACHANGE ATRANSACTION ATRANSACTIONSTRING "  # SwiftData keeps history in the A* tables
WAIT_S=30

usage() {
  echo "usage: $0 make --app PATH/Ordinary.app | status | remove" >&2
  exit 2
}

refuse() { # what was found, then what to do
  echo "refused: $1" >&2
  echo "  $2" >&2
  exit 1
}

command=${1:-}
[ $# -gt 0 ] && shift
app=""
while [ $# -gt 0 ]; do
  case "$1" in
    --app) [ $# -ge 2 ] || usage; app=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done

store_there() { [ -e "$1" ] || [ -e "$1-wal" ] || [ -e "$1-shm" ]; }

delete_store() { rm -f "$1" "$1-wal" "$1-shm"; }

ours() { # the marker beside it, and only the sample app's tables (reads their names, nothing else)
  local tables name
  [ -f "$(dirname "$1")/$MARKER" ] || return 1
  tables=$(sqlite3 -readonly "$1" "SELECT name FROM sqlite_master WHERE type = 'table'" 2>/dev/null) || return 1
  [[ " $(echo $tables) " == *" ZNOTE "* ]] || return 1
  for name in $tables; do
    [[ "$OUR_TABLES" == *" $name "* || "$name" == sqlite_* ]] || return 1
  done
}

count_notes() {
  sqlite3 -readonly "$1" 'SELECT count(*) FROM ZNOTE' 2>/dev/null || echo 0
}

case "$command" in
  make)
    [ -n "$app" ] || usage
    [ -f "$app/Contents/Info.plist" ] ||
      refuse "$app is not an app bundle" "build the sample app first (README.md, Build and open)"
    id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null || true)
    [ "$id" = "$BUNDLE_ID" ] ||
      refuse "$app has bundle id '$id', not $BUNDLE_ID" "give the path of a build of the sample app or a variant"
    exe="$app/Contents/MacOS/$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")"
    signature=$(codesign -d --entitlements - --xml "$app" 2>/dev/null) ||
      refuse "$app has no signature to read the sandbox from" "build it again with xcodebuild, which signs it"
    if [[ "$signature" == *"com.apple.security.app-sandbox</key><true/>"* ]]; then
      kind="sandboxed"; dir="$BOXED_DIR"
      not_ours="the app was opened some other way; delete that store yourself if it holds nothing you want"
    else
      kind="not sandboxed"; dir="$SHARED_DIR"
      not_ours="another unsandboxed SwiftData app keeps its data there and this build would open it; leave it, and use the sandboxed build"
    fi
    if [ -d "$app/Contents/Resources/Ordinary.momd" ]; then store="$dir/Ordinary/Ordinary.sqlite"; else store="$dir/default.store"; fi
    marker="$(dirname "$store")/$MARKER"
    if pgrep -xq Ordinary; then
      refuse "an app called Ordinary is running" "quit it, then run make again"
    fi
    if store_there "$store"; then
      ours "$store" || refuse "$store exists and this script didn't make it" "$not_ours"
      delete_store "$store"  # re-running starts the store afresh
    fi
    "$exe" >/dev/null 2>&1 &
    pid=$!
    notes=0
    for _ in $(seq 1 $((WAIT_S * 4))); do
      if [ -f "$store" ]; then notes=$(count_notes "$store"); [ "$notes" -gt 0 ] && break; fi
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.25
    done
    kill -TERM "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    if [ "$notes" -eq 0 ]; then
      echo "failed: the app made no notes in $store within ${WAIT_S}s" >&2
      echo "  no marker was written; if the store is there, look at it and delete it yourself" >&2
      exit 1
    fi
    touch "$marker"
    if ! ours "$store"; then
      rm -f "$marker"
      echo "failed: $store has tables the sample app doesn't make; it is left as it is" >&2
      exit 1
    fi
    echo "made $store ($kind, $notes notes)"
    ;;
  status)
    found=0
    for dir in "$BOXED_DIR" "$SHARED_DIR"; do
      for name in "${STORES[@]}"; do
        store="$dir/$name"
        store_there "$store" || continue
        found=1
        if ours "$store"; then
          echo "$store: made by this script, $(count_notes "$store") notes"
        else
          echo "$store: not made by this script; not read"
        fi
      done
    done
    [ "$found" -eq 1 ] || echo "no store of the sample app's"
    ;;
  remove)
    left=0
    for dir in "$BOXED_DIR" "$SHARED_DIR"; do
      for name in "${STORES[@]}"; do
        store="$dir/$name"
        store_there "$store" || continue
        if ours "$store"; then
          delete_store "$store"
          echo "removed $store and its side files"
        else
          echo "left $store: this script didn't make it" >&2
          left=1
        fi
        rm -f "$(dirname "$store")/$MARKER"  # it only ever stood for the store just removed
      done
      rmdir "$dir/Ordinary" 2>/dev/null || true  # the core-data variant's folder, once empty
    done
    [ "$left" -eq 0 ] || exit 1
    ;;
  *)
    usage
    ;;
esac
