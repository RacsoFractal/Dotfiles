#!/usr/bin/env bash
# Toggle the calendar popup.
#
# Fast path: if ~/.config/sh-scripts/calendar-daemon.py is running (started
# by hyprland autostart), send it SIGUSR1. That skips the Python + GTK
# startup cost on every click — the daemon already paid it once at login.
#
# Fallback path: if the daemon isn't running, fork the standalone calendar
# and use flock for single-instance. The standalone path retains the full
# previous behaviour and runs even without the autostart entry.
#
# Recovery: kill the daemon with `pkill -TERM -f calendar-daemon.py`.
# Stale standalone lock files: rm -f ${XDG_RUNTIME_DIR:-/tmp}/calendar-popup.lock

set -euo pipefail

# Fast path: signal the long-running daemon if it's up. The daemon writes
# its pid at startup; reading that file is the primary way to find it.
DAEMON_PIDFILE="${XDG_RUNTIME_DIR:-/tmp}/calendar-daemon.pid"
daemon_pid=""
if [[ -f "$DAEMON_PIDFILE" ]]; then
    daemon_pid="$(cat "$DAEMON_PIDFILE" 2>/dev/null || true)"
    if [[ -n "${daemon_pid:-}" ]] && kill -0 "$daemon_pid" 2>/dev/null; then
        kill -USR1 "$daemon_pid"
        exit 0
    fi
    # Stale pidfile — drop it and look again.
    rm -f "$DAEMON_PIDFILE"
fi

# Secondary lookup. The daemon imports GTK before it publishes its pidfile,
# so for the first second or so of its life it is running but not yet
# registered; without this the click would take the slow standalone path.
# The pattern is anchored to the full command line so it matches the python
# process itself and not the shell that may have launched it.
daemon_pid="$(pgrep -f '^python3 .*calendar-daemon\.py$' || true)"
if [[ -n "${daemon_pid:-}" ]]; then
    kill -USR1 "$daemon_pid"
    exit 0
fi

# Fallback: standalone path with flock-based single-instance.
PIDFILE="${XDG_RUNTIME_DIR:-/tmp}/calendar-popup.lock"

# FD 200 is held open for the lifetime of the script. The kernel keeps the
# flock as long as any fd points to the open file description, so the lock
# outlives this script's body but is released the moment it exits.
#
# Open in RDWR mode WITHOUT truncating. The previous lock holder wrote the
# calendar's pid there; truncating it before we know whether we got the
# lock would wipe the very thing we need to read in the toggle-off branch.
[[ -e "$PIDFILE" ]] || : > "$PIDFILE"
exec 200<> "$PIDFILE"

if ! flock -n 200; then
    # Lock held — toggle off: kill the calendar pid stored at the top of
    # the file. The kill is best-effort: the pid may already be gone.
    pid="$(awk 'NR==1 {print $1; exit}' "$PIDFILE" 2>/dev/null || true)"
    if [[ -n "${pid:-}" ]]; then
        kill "$pid" 2>/dev/null || true
    fi
    # Wait briefly for the previous invocation's cleanup so a rapid third
    # click finds a clean state. Bail out either way.
    for _ in $(seq 1 20); do
        flock -n 200 && break || sleep 0.05
    done
    exit 0
fi

# We hold the lock — launch the calendar and store its pid. We must NOT
# disown the python child: doing so removes it from this shell's job table
# and `wait` below would return immediately instead of blocking. Keeping it
# as a tracked child is the whole point of the `wait` — that is what holds
# the flock alive for as long as the calendar is up.
python3 ~/.config/sh-scripts/calendar.py &
cal_pid=$!
printf '%s\n' "$cal_pid" > "$PIDFILE"

# If anything kills this shell, propagate the signal to the python child
# (so it doesn't outlive its lock holder) and clean up the pidfile.
trap 'kill "$cal_pid" 2>/dev/null || true; rm -f "$PIDFILE"; exit 0' \
    TERM INT HUP

# Block until the calendar dies (next click kills it, or SIGTERM from
# elsewhere). Releasing fd 200 on exit drops the flock.
wait "$cal_pid" 2>/dev/null || true
rm -f "$PIDFILE"
exit 0
