#!/usr/bin/env bash
# Launch the two Profile 11 Chromium apps in a defined order.
#
# autostart.lua used to fire these back to back; both target the same
# ~/.config/chromium singleton, so the loser of the startup race exited
# silently and its window never appeared (WhatsApp at login). This script
# serializes them: the first launch creates the browser process, the second is
# started only after the first app's window actually exists.
#
# The commands come from hypr/modules/variables.lua so that file stays the
# single source of truth. Every step is timestamped into ~/.local/state
# (survives logout, unlike XDG_RUNTIME_DIR), and every wait is bounded so the
# Hyprland startup path can never block on this script.
set -u

VARS_FILE="$HOME/.config/hypr/modules/variables.lua"
LOG_DIR="$HOME/.local/state"
LOG="$LOG_DIR/chromium-apps-launch.log"
CMD_LOG="$LOG_DIR/chromium-apps-launch.cmd.log"

# The readiness condition is the first app's window existing in hyprctl -
# that is the actual deliverable, and a mapped window proves the browser
# process is up and serving the singleton (socket checks alone can pass
# before the window is up). 0.25s keeps hyprctl quiet; a cold Chromium start
# at login gets 20s, then we proceed and log the timeout rather than hang.
READINESS_TRIES=80   # 80 x 0.25s = 20s for the first app window
WINDOW_TRIES=60      # 60 x 0.25s = 15s for the second app window, per attempt
GRACE_TRIES=4        # 4 x 0.25s = 1s grace to catch an instantly-dying launch

# Window classes embed profile and URL slug, same as the rules in
# hypr/modules/windows.lua (whatsapp -> ws 9, spotify -> ws 10).
WHATSAPP_CLASS='^chrome-web\.whatsapp\.com__.*-Profile_11$'
MUSIC_CLASS='^chrome-open\.spotify\.com__.*-Profile_11$'

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$LOG"
}

read_var() {
    lua -e "local v = dofile('$VARS_FILE'); local s = v['$1']; if type(s) == 'string' then io.write(s) end" 2>>"$LOG"
}

window_open() {
    hyprctl clients -j 2>/dev/null | jq -e --arg re "$1" \
        '[.[] | select(.class | test($re))] | length > 0' >/dev/null 2>&1
}

wait_for_window() {
    # $1 = class regex, $2 = number of 0.25s tries
    local i
    for i in $(seq 1 "$2"); do
        window_open "$1" && return 0
        sleep 0.25
    done
    return 1
}

singleton_info() {
    local sock="$HOME/.config/chromium/SingletonSocket" target
    if [ -L "$sock" ]; then
        target="$(readlink "$sock")"
        if [ -S "$target" ]; then
            echo "SingletonSocket -> $target (live socket)"
        else
            echo "SingletonSocket -> $target (NOT a socket)"
        fi
    else
        echo "SingletonSocket absent"
    fi
}

launch() {
    # $1 = label, $2 = command
    log "launch[$1]: starting: $2"
    bash -c "$2" >>"$CMD_LOG" 2>&1 &
    local pid=$!
    log "launch[$1]: spawned pid $pid (output -> $CMD_LOG)"

    # Catch an instant failure. A browser that takes over the singleton keeps
    # running; one that hands off to an existing browser exits 0 - both fine.
    local i
    for i in $(seq 1 "$GRACE_TRIES"); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.25
    done
    if kill -0 "$pid" 2>/dev/null; then
        log "launch[$1]: pid $pid alive after 1s grace (browser process up)"
    else
        wait "$pid"
        local rc=$?
        if [ "$rc" -eq 0 ]; then
            log "launch[$1]: pid $pid exited 0 (handed off to existing browser)"
        else
            log "launch[$1]: ERROR pid $pid exited early with code $rc"
        fi
    fi
}

mkdir -p "$LOG_DIR"
log "==== start (pid $$) ===="
log "readiness probe: $(singleton_info)"

whatsApp_cmd="$(read_var whatsApp)"
rc=$?
if [ "$rc" -ne 0 ] || [ -z "$whatsApp_cmd" ]; then
    log "FATAL: cannot read vars.whatsApp from $VARS_FILE (rc=$rc)"
    exit 1
fi
music_cmd="$(read_var music)"
rc=$?
if [ "$rc" -ne 0 ] || [ -z "$music_cmd" ]; then
    log "FATAL: cannot read vars.music from $VARS_FILE (rc=$rc)"
    exit 1
fi

# First launch creates the browser process; wait for its window before the
# second launch can race the singleton.
launch "whatsApp" "$whatsApp_cmd"
log "readiness: waiting up to $((READINESS_TRIES / 4))s for first app window"
if wait_for_window "$WHATSAPP_CLASS" "$READINESS_TRIES"; then
    log "readiness: OK - first app window present ($(singleton_info))"
else
    log "readiness: TIMEOUT after $((READINESS_TRIES / 4))s - proceeding anyway ($(singleton_info))"
fi

launch "music" "$music_cmd"
log "music: waiting up to $((WINDOW_TRIES / 4))s for second app window"
if wait_for_window "$MUSIC_CLASS" "$WINDOW_TRIES"; then
    log "music: window appeared on first attempt"
else
    log "music: window missing after $((WINDOW_TRIES / 4))s - retrying once"
    launch "music-retry" "$music_cmd"
    if wait_for_window "$MUSIC_CLASS" "$WINDOW_TRIES"; then
        log "music: window appeared after retry"
    else
        log "music: FAILED - no window after retry, giving up (bounded)"
    fi
fi

if window_open "$WHATSAPP_CLASS"; then whats="present"; else whats="ABSENT"; fi
if window_open "$MUSIC_CLASS"; then mus="present"; else mus="ABSENT"; fi
log "final: whatsApp window $whats, music window $mus ($(singleton_info))"
log "==== done ===="
exit 0
