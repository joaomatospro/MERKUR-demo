"""Runs the MERKUR server and restarts it by itself whenever a code file changes.

start.command uses this, so after editing a file you just save it: no need to close the
window and start again. Standard library only.

The server is stopped the way Ctrl+C stops it. The database is safe: every change is
an SQLite transaction, so a restart can never leave half a write behind.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent  # the merkur/ package: code and static files
WATCH = {".py", ".css", ".js", ".svg", ".html", ".webmanifest"}


def snapshot():
    files = {}
    for p in HERE.rglob("*"):
        if p.suffix in WATCH and "__pycache__" not in p.parts:
            try:
                files[p] = p.stat().st_mtime_ns
            except OSError:  # deleted while we looked
                pass
    return files


def start():
    env = dict(os.environ, MERKUR_RELOAD="1")
    return subprocess.Popen([sys.executable, "-u", "-m", "merkur.server"], cwd=str(HERE.parent), env=env)


def stop(proc):
    if proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)  # the server treats it like Ctrl+C
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def quit_now(signum, frame):
    raise KeyboardInterrupt  # window closed or told to stop: stop the server first


def main():
    signal.signal(signal.SIGTERM, quit_now)
    signal.signal(signal.SIGHUP, quit_now)
    print("Auto-reload is on: save a file and MERKUR restarts by itself.")
    before = snapshot()
    proc = start()
    told = False
    try:
        while True:
            time.sleep(1)
            now = snapshot()
            if now != before:
                time.sleep(0.3)  # let the editor finish writing
                now = snapshot()
                changed = {p for p in set(now) | set(before) if now.get(p) != before.get(p)}
                before = now
                names = ", ".join(sorted(str(p.relative_to(HERE)) for p in changed)[:5])
                print(f"\nChanged: {names}. Restarting MERKUR...")
                stop(proc)
                proc = start()
                told = False
            elif proc.poll() is not None and not told:
                told = True
                print("\nMERKUR stopped because of an error (see above). Fix the file and save it: "
                      "it starts again by itself.")
    except KeyboardInterrupt:
        stop(proc)
        print("\nStopped.")


if __name__ == "__main__":
    main()
