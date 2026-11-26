#!/bin/bash
# MERKUR demo: fake people and data, separate from your own data/ folder.
# Double-click in Finder, or run ./demo.command. Add --reset to rebuild the fake data from scratch.
cd "$(dirname "$0")"
export MERKUR_DATA="$PWD/demo-data" MERKUR_DEMO=1 MERKUR_PORT="${MERKUR_PORT:-8790}"
if [ "$1" = "--reset" ] || [ ! -f demo-data/merkur.db ]; then
  python3 -m merkur.demo --reset || exit 1
fi
(sleep 1.5; open "http://localhost:$MERKUR_PORT/login") &
exec python3 -m merkur.server
