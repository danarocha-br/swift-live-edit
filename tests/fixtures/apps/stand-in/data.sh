#!/bin/bash
# Makes, inspects and removes the stand-in's "real" data folder.
#
#   ./data.sh make   [--folder NAME]   create the folder and a small seed database
#   ./data.sh status [--folder NAME]   show what is there (reads only the stand-in folder)
#   ./data.sh remove [--folder NAME]   delete the folder this script made
#
# The folder is ~/Library/Application Support/<NAME>. The default NAME is the one the app is built to use.
# A different NAME must also start with "live-edit-stand-in", so the script cannot be pointed at another
# app's folder. `remove` only deletes a folder that holds this script's marker file.
set -euo pipefail

DEFAULT_FOLDER="live-edit-stand-in"
MARKER=".live-edit-stand-in-marker"
DB="stand-in.sqlite"

command=${1:-}
[ $# -gt 0 ] && shift
folder="$DEFAULT_FOLDER"
while [ $# -gt 0 ]; do
  case "$1" in
    --folder) folder=${2:-}; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ ! "$folder" =~ ^live-edit-stand-in[A-Za-z0-9._-]*$ || "$folder" == *..* ]]; then
  echo "refused: --folder must be a plain name starting with live-edit-stand-in (got '$folder')" >&2
  exit 2
fi
dir="$HOME/Library/Application Support/$folder"

case "$command" in
  make)
    if [ -e "$dir" ] && [ ! -f "$dir/$MARKER" ]; then
      echo "refused: $dir exists and was not made by this script" >&2
      exit 1
    fi
    mkdir -p "$dir"
    chmod 700 "$dir"
    touch "$dir/$MARKER"
    rm -f "$dir/$DB" "$dir/$DB-wal" "$dir/$DB-shm"
    sqlite3 "$dir/$DB" <<'SQL'
CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL);
INSERT INTO notes (text) VALUES
  ('Seed note one'),
  ('Seed note two'),
  ('Seed note three');
SQL
    mkdir -p "$dir/Backups"
    echo "made $dir ($(sqlite3 "$dir/$DB" 'SELECT count(*) FROM notes') notes)"
    ;;
  status)
    if [ ! -d "$dir" ]; then echo "absent: $dir"; exit 0; fi
    echo "present: $dir"
    ls -la "$dir"
    [ -f "$dir/$DB" ] && echo "notes: $(sqlite3 -readonly "$dir/$DB" 'SELECT count(*) FROM notes')"
    ;;
  remove)
    if [ ! -e "$dir" ]; then echo "already absent: $dir"; exit 0; fi
    if [ ! -f "$dir/$MARKER" ]; then
      echo "refused: $dir has no marker, so this script did not make it" >&2
      exit 1
    fi
    rm -rf "$dir"
    echo "removed $dir"
    ;;
  *)
    echo "usage: $0 make|status|remove [--folder NAME]" >&2
    exit 2
    ;;
esac
