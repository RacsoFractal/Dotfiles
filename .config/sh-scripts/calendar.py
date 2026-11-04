#!/usr/bin/env python3
"""Standalone popup calendar. Lives until SIGTERM.

Single-instance and toggle are handled by
~/.config/sh-scripts/toggle-calendar.sh, which forks us and sends SIGTERM
when the user clicks the waybar clock again. This is the fallback path
when ~/.config/sh-scripts/calendar-daemon.py is not running.

The popup itself (layout, styling, selected-day marker) lives in
calendar_ui.py, shared with the daemon so the two cannot drift apart.
"""

import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from calendar_ui import (
    build_calendar_popup,
    fit_window,
    pin_label_width,
)


def main():
    win, cal, display_label, today = build_calendar_popup()

    # Show once to let the window find the size its content wants, then pin
    # that size as the default so a later hide()/show() comes back at the
    # right dimensions instead of collapsing to 1x1.
    win.show_all()
    pin_label_width(win, display_label)
    fit_window(win, display_label)
    # The calendar is realized now, so today's cell can be located.
    today.refresh()

    cal.grab_focus()
    Gtk.main()


if __name__ == "__main__":
    main()
