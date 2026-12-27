#!/usr/bin/env python3
"""Keep the dedicated compact Waybar on the personal Lenovo monitor only.

When the manifest description is connected (and not mirroring), the rendered
Lenovo config/style runs on that output with the same shim environment this
helper inherited from waybar-launch.sh, so workspace clicks work. On any other
source or when the monitor is absent, only the dedicated bar is stopped.

Ownership is tracked with two pid files under XDG_RUNTIME_DIR: a pid is only
ever signalled while its /proc cmdline still matches ours, so no unrelated
process is touched and no duplicate helper or bar can survive a launcher run.
"""
import json
import os
import signal
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
MANIFEST = os.path.join(HOME, ".config/hypr/monitors/lenovo.conf")
CONFIG_SRC = os.path.join(HOME, ".config/waybar/lenovo/config.jsonc")
STYLE = os.path.join(HOME, ".config/waybar/lenovo/style.css")
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
HELPER_PID = os.path.join(RUNTIME, "lenovo-waybar-helper.pid")
BAR_PID = os.path.join(RUNTIME, "lenovo-waybar.pid")
CONFIG_DST = os.path.join(RUNTIME, "lenovo-waybar-config.jsonc")
PLACEHOLDER = "__LENOVO_OUTPUT__"
BAR_CMDLINE_NEEDLE = "lenovo-waybar-config.jsonc"
POLL_SECONDS = 2.0


def read_pid(path):
    try:
        with open(path) as handle:
            pid = int(handle.read().strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 1 and pid != os.getpid() else None


def cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return handle.read().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return None


def owns(pid, needle):
    return pid is not None and needle in (cmdline(pid) or "")


def stop_pid(path, needle):
    pid = read_pid(path)
    if owns(pid, needle):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(20):
            if not owns(pid, needle):
                break
            time.sleep(0.05)
        if owns(pid, needle):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        os.unlink(path)
    except OSError:
        pass


def write_pid(path, pid):
    try:
        with open(path, "w") as handle:
            handle.write(str(pid))
    except OSError:
        pass


def manifest_description():
    try:
        with open(MANIFEST) as handle:
            for line in handle:
                if line.startswith("description="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def connected_output(description):
    if not description:
        return None
    try:
        result = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True, text=True, timeout=5,
        )
        monitors = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    for monitor in monitors:
        if (monitor.get("description") == description
                and not monitor.get("disabled")
                and monitor.get("mirrorOf", "none") == "none"):
            return monitor.get("name")
    return None


def ensure_bar(output):
    try:
        with open(CONFIG_SRC) as handle:
            rendered = handle.read().replace(PLACEHOLDER, output)
    except OSError:
        return
    try:
        with open(CONFIG_DST) as handle:
            current = handle.read()
    except OSError:
        current = None
    if current != rendered:
        stop_pid(BAR_PID, BAR_CMDLINE_NEEDLE)
        try:
            with open(CONFIG_DST, "w") as handle:
                handle.write(rendered)
        except OSError:
            return
    if owns(read_pid(BAR_PID), BAR_CMDLINE_NEEDLE):
        return
    try:
        with open(os.devnull, "w") as devnull:
            proc = subprocess.Popen(
                ["waybar", "-c", CONFIG_DST, "-s", STYLE],
                stdout=devnull, stderr=devnull,
            )
    except OSError:
        return
    write_pid(BAR_PID, proc.pid)


def shutdown(signum=None, frame=None):
    stop_pid(BAR_PID, BAR_CMDLINE_NEEDLE)
    for path in (HELPER_PID, BAR_PID):
        try:
            os.unlink(path)
        except OSError:
            pass
    sys.exit(0)


def main():
    previous = read_pid(HELPER_PID)
    if owns(previous, "lenovo-waybar.py"):
        return 0
    # A leftover bar from a previous instance belongs to a dead shim; start clean.
    stop_pid(BAR_PID, BAR_CMDLINE_NEEDLE)
    write_pid(HELPER_PID, os.getpid())
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        while True:
            output = connected_output(manifest_description())
            if output:
                ensure_bar(output)
            else:
                stop_pid(BAR_PID, BAR_CMDLINE_NEEDLE)
            time.sleep(POLL_SECONDS)
    finally:
        shutdown()


if __name__ == "__main__":
    sys.exit(main())
