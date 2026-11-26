#!/bin/bash
# Double-click to start MERKUR. Close this window (or press Ctrl+C) to stop it.
# It restarts by itself when a code file changes, and open pages refresh on their own.
cd "$(dirname "$0")"
open_later() { sleep 1; open "http://localhost:${MERKUR_PORT:-8765}/budget"; }
open_later &
exec /usr/bin/env python3 -u -m merkur.reloader
