#!/bin/bash
# ecd — Environmental Compliance Database, rebuilt: Flask + waitress on 127.0.0.1:$PORT, launchd KeepAlive.
# Data: data/ecd.db (SQLite catalogue, read-only); files, text.db and thumbnails on the 8 TB drive.
cd /opt/services/ecd/app || exit 1
export PATH="/opt/homebrew/bin:/usr/bin:/bin"
export ECD_DB="/opt/services/ecd/data/ecd.db"
export ECD_DATA="/Volumes/8tb-ext/data/ecd"   # launchd starts this through extdrive-gate
exec /opt/services/ecd/venv/bin/waitress-serve --host=127.0.0.1 --port="${PORT:-8398}" --threads=8 app:app
