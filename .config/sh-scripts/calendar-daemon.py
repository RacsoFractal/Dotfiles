#!/usr/bin/env python3
"""Pre-forked calendar daemon. Started once at hyprland autostart.

Receives SIGUSR1 from the waybar clock's on-click to toggle the calendar
window. Eliminating the Python + GTK startup from the click path removes
the perceptible click-to-show delay.

Signals:
    SIGUSR1 — toggle the calendar window's visibility
    SIGTERM — exit cleanly

The popup itself (layout, styling, selected-day marker) lives in
calendar_ui.py, shared with the standalone fallback so the two cannot
drift apart.
"""

import atexit
import os
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, GLibUnix, Gtk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from calendar_ui import CSS, build_calendar_popup, fit_window, pin_label_width


def _cleanup_pidfile(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def main() -> None:
    pidfile = os.path.join(
        os.environ.get("XDG_RUNTIME_DIR", "/tmp"),
        "calendar-daemon.pid",
    )
    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(lambda: _cleanup_pidfile(pidfile))

    # The popup window is owned here. A compositor close (SUPER+C ->
    # Hyprland "closewindow") tears the XDG surface down out from under
    # GTK: GTK keeps reporting the window as visible, but the surface is
    # gone, so a later show_all() renders an empty rectangle.
    #
    # The delete-event handler records that this happened, and the window is
    # rebuilt on the next open — but only then. Rebuilding on every open
    # would cost ~300ms of visible latency; hiding and re-showing the same
    # window is near-instant, so the normal path stays fast.
    state = {"win": None, "cal": None, "wm_closed": False}

    # One provider for the lifetime of the daemon; rebuilt windows reuse it.
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)

    def make_window():
        win, cal, display_label, today = build_calendar_popup(provider)

        # Turn a compositor close into a hide. Returning True stops GTK
        # from destroying the widget tree, so the popup stays usable.
        def on_delete(w, _event):
            # Hyprland tears the surface down regardless of what we do
            # here, so the window has to be rebuilt before it can be shown
            # again.
            state["wm_closed"] = True
            w.hide()
            return True

        win.connect("delete-event", on_delete)

        state["win"], state["cal"] = win, cal
        return win, cal, display_label, today

    def warm_and_fit(win, display_label, today):
        """Map the window once, pin the month label's width, then pin the
        window to the size its content wants.

        The map creates the Wayland surface, so the compositor round-trip
        is paid here instead of on the user's first click.
        """
        win.show_all()
        pin_label_width(win, display_label)
        fit_window(win, display_label)
        # The calendar is realized now, so today's cell can be located.
        today.refresh()
        win.hide()

    def toggle():
        win = state["win"]
        if win is not None and win.get_visible():
            win.hide()
            return True

        if win is None or state["wm_closed"]:
            if win is not None:
                # The compositor killed the surface; that window is dead.
                win.destroy()
                state["win"] = None
            state["wm_closed"] = False
            win, cal, display_label, today = make_window()
            # Warm the new surface up the same way as at startup.
            warm_and_fit(win, display_label, today)
        else:
            cal = state["cal"]

        win.show_all()
        cal.grab_focus()  # so arrow keys work the moment it appears
        return True

    def quit_app():
        win = state["win"]
        if win is not None:
            win.destroy()
        Gtk.main_quit()
        return False

    # Build one up front so the very first toggle is as fast as the rest.
    win, cal, display_label, today = make_window()

    # Warm-up: map and unmap once, in the same main-loop iteration, so the
    # Wayland surface exists and the compositor round-trip is already paid
    # before the user ever clicks. Without this the first open of a session
    # costs ~150ms while every later one costs ~1ms. The same pass pins the
    # window to the size its content wants.
    warm_and_fit(win, display_label, today)

    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, toggle)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, quit_app)




    Gtk.main()


if __name__ == "__main__":
    main()
