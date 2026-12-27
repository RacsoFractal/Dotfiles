#!/usr/bin/env bash
# Launch Waybar behind the Hyprland IPC shim.
#
# Under a hyprland.lua config Hyprland reads socket1 `dispatch` payloads as Lua,
# but Waybar still sends the old dispatcher syntax, so workspace clicks are
# rejected. hypr-ipc-shim.py translates them; this points Waybar at it and
# leaves every other Hyprland client on the real socket.
#
# Before the main bar starts, the small lenovo-waybar.py helper is launched to
# own the dedicated Lenovo bar on HDMI hotplug; it inherits the shim signature
# so its workspace clicks work too.
set -u

SCRIPTS="$HOME/.config/sh-scripts"
SHIM="$SCRIPTS/hypr-ipc-shim.py"
RUNTIME="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
STATE="$RUNTIME/hypr-waybar-shim.his"
MAIN_RUNTIME="$RUNTIME/waybar-laptop.jsonc"
HELPER="$SCRIPTS/lenovo-waybar.py"
HELPER_PID="$RUNTIME/lenovo-waybar-helper.pid"

python3 - "$HOME/.config/waybar/config" "$MAIN_RUNTIME" <<'PY'
import json
import sys

with open(sys.argv[1]) as source:
    config = json.load(source)
config["output"] = "eDP-1"
with open(sys.argv[2], "w") as destination:
    json.dump(config, destination, indent=2)
PY

pkill -x waybar 2>/dev/null
pkill -f "$SHIM" 2>/dev/null
rm -f "$STATE"

# Stop a previous helper only while its pid still is lenovo-waybar.py.
if [ -f "$HELPER_PID" ]; then
    old_helper="$(cat "$HELPER_PID" 2>/dev/null || true)"
    if [ -n "$old_helper" ] && tr '\0' ' ' < "/proc/$old_helper/cmdline" 2>/dev/null | grep -q "lenovo-waybar.py"; then
        kill "$old_helper" 2>/dev/null
    fi
    rm -f "$HELPER_PID"
fi

# HYPR_SHIM_REAL_HIS survives being re-invoked from Waybar's own environment,
# where HYPRLAND_INSTANCE_SIGNATURE already points at the shim.
REAL_HIS="${HYPR_SHIM_REAL_HIS:-${HYPRLAND_INSTANCE_SIGNATURE:-}}"
if [ -z "$REAL_HIS" ]; then
    echo "waybar-launch: Hyprland signature missing, starting Waybar unshimmed" >&2
    "$HELPER" >/dev/null 2>&1 &
    exec waybar -c "$MAIN_RUNTIME" -s "$HOME/.config/waybar/style.css"
fi
export HYPR_SHIM_REAL_HIS="$REAL_HIS"

"$SHIM" >/dev/null &

# Wait for the proxy to publish its signature and bind, before Waybar's first
# IPC call. Two seconds is generous; the shim binds in milliseconds.
shim_his=""
for _ in $(seq 1 40); do
    if [ -s "$STATE" ]; then
        shim_his="$(cat "$STATE")"
        [ -S "$RUNTIME/hypr/$shim_his/.socket.sock" ] && break
        shim_his=""
    fi
    sleep 0.05
done

if [ -n "$shim_his" ]; then
    export HYPRLAND_INSTANCE_SIGNATURE="$shim_his"
    "$HELPER" >/dev/null 2>&1 &
    exec env HYPRLAND_INSTANCE_SIGNATURE="$shim_his" waybar -c "$MAIN_RUNTIME" -s "$HOME/.config/waybar/style.css"
fi

"$HELPER" >/dev/null 2>&1 &
echo "waybar-launch: shim never came up, starting Waybar unshimmed" >&2
exec waybar -c "$MAIN_RUNTIME" -s "$HOME/.config/waybar/style.css"
