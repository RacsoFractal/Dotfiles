#!/usr/bin/env python3
"""Shared calendar popup: layout, styling and today's highlight.

Used by both calendar-daemon.py (the long-running daemon) and calendar.py
(the standalone fallback), so the two can never drift apart.

Gtk.Calendar has no concept of "today": it only ever paints a background
for the *selected* day, and it offers no hook to style one day differently
from its neighbours. To give today its own, quieter background we paint the
cell ourselves.

The cell is found by rendering the calendar into an off-screen Cairo
surface and locating the pixels GTK painted in the selection background
colour, which yields the size of a day cell and the position of the
selected one. From the date arithmetic that gives the whole grid, and
hence today's cell. Nothing about Gtk.Calendar's internal layout is
hard-coded, and the cost is about 4ms - only paid when the selection or
the displayed month changes.
"""

import datetime

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk


# Type design follows the hierarchy used by the established calendar apps
# (macOS Calendar, Google Calendar, GNOME Calendar, Windows 11): the
# current month/year is the dominant element, sized a step above the day
# grid and set in a semibold/bold humanist sans; the "MONTH" / "YEAR"
# control labels are deliberately subordinate — smaller, letter-spaced and
# dimmed — so they read as control captions rather than content.
CSS = b"""
calendar {
    font-size: 24px;
    padding: 6px;
}
button {
    min-width: 38px;
    min-height: 30px;
    padding: 4px 12px;
    font-family: "Noto Sans";
    font-size: 26px;
    font-weight: 600;
}
/* the current month + year, e.g. "November 2026" */
#cal-current {
    font-family: "Noto Sans";
    font-size: 32px;
    font-weight: 400;
}
/* the "MONTH" / "YEAR" control captions.
   Tracking is applied via a Pango attribute, not CSS: GTK3's parser
   silently ignores the letter-spacing property. */
#cal-navlabel {
    font-family: "Noto Sans";
    font-size: 17px;
    font-weight: 700;
}
"""


MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


# Tracking (letter spacing) applied to the "MONTH" / "YEAR" captions, in
# Pango units (1024 = 1pt). GTK3's CSS parser silently ignores
# `letter-spacing`, so it has to be done through Pango attributes.
NAV_LABEL_TRACKING = 1536  # ~1.5pt


# Today's own background. Distinct from the pink of the selected day, but
# deliberately quieter: it should read as "today", not as "chosen".
TODAY_BACKGROUND = "rgba(255, 255, 255, 0.10)"
TODAY_BORDER = "rgba(255, 255, 255, 0.22)"


# How far a pixel may differ from the selection colour and still count as
# part of the selected cell. The fill is anti-aliased, so its edge pixels
# are blends; without a tolerance the cell measures one pixel short and
# the error accumulates across the columns.
FILL_TOLERANCE = 80


# Guards against re-entering the calendar's "draw" handler while we render
# it off-screen to find the selected cell.
_LOCATING = {"busy": False}



def pango_attr_list_new_letter_spacing(units):
    """Build a PangoAttrList that adds tracking to the text of a label."""
    from gi.repository import Pango

    attrs = Pango.AttrList()
    attrs.insert(Pango.attr_letter_spacing_new(units))
    return attrs


def _today():
    """(year, month, day) of today, month 1-based to match Gtk.Calendar."""
    t = datetime.date.today()
    return (t.year, t.month, t.day)


def _week_start_candidates():
    """Possible first-day-of-week values.

    Gtk.Calendar derives it from the locale (_NL_TIME_FIRST_WEEKDAY and
    _NL_TIME_WEEK_1STDAY). Python 3.14 no longer exposes those constants,
    so rather than guessing we try every value and let grid_geometry()
    pick the one that produces a grid consistent with the widget.
    """
    return list(range(7))


def _cell_index(year, month, day, week_start):
    """Linear index of a day in Gtk.Calendar's 6x7 grid.

    Mirrors calendar_compute_days() in gtkcalendar.c: the first cells of
    the grid hold the days of the previous month, so the 1st of the month
    sits at index `first_day` (not first_day - 1).
    """
    # isoweekday(): 1 = Monday ... 7 = Sunday, same as GDateTime.
    weekday_of_first = datetime.date(year, month, 1).isoweekday()
    first_day = (weekday_of_first + 7 - week_start) % 7
    if first_day == 0:
        first_day = 7
    return first_day + (day - 1)


def grid_geometry(cal):
    """Geometry of the calendar's day grid.

    Returns (x0, y0, cell_width, cell_height) where (x0, y0) is the top
    left corner of the first day column, or None when it cannot be
    determined.

    The selected day's cell gives the cell size and its position, and the
    date arithmetic gives its index in the grid; the two together pin the
    origin of the grid down.
    """
    rect = locate_selected_cell(cal)
    if rect is None:
        return None
    sel_x, sel_y, cell_w, cell_h = rect
    if cell_w <= 0 or cell_h <= 0:
        return None

    widget_w = cal.get_allocated_width()
    widget_h = cal.get_allocated_height()
    year, month, day = cal.get_date()
    month += 1  # Gtk.Calendar counts months from zero

    for week_start in _week_start_candidates():
        row, col = divmod(_cell_index(year, month, day, week_start), 7)
        x0 = sel_x - col * cell_w
        y0 = sel_y - row * cell_h
        # The grid has to fit in the widget, and the week-number column
        # sits to the left of the first day column.
        if (0 < x0 and x0 + 7 * cell_w <= widget_w
                and 0 <= y0 and y0 + 6 * cell_h <= widget_h):
            return (x0, y0, cell_w, cell_h, week_start)
    return None


def today_cell(cal, geometry=None):
    """Pixel rect of today's cell, or None if today is not displayed.

    `geometry` may be passed in to reuse a previously resolved grid; it
    only depends on the calendar's size, not on which day is selected.
    """
    if geometry is None:
        geometry = grid_geometry(cal)
    if geometry is None:
        return None
    x0, y0, cell_w, cell_h, week_start = geometry

    year, month, _day = cal.get_date()
    month += 1
    today = _today()
    if (today[0], today[1]) != (year, month):
        return None

    row, col = divmod(
        _cell_index(today[0], today[1], today[2], week_start), 7
    )
    return (x0 + col * cell_w, y0 + row * cell_h, cell_w, cell_h)


class TodayHighlight:
    """Gives today its own, quieter, background.

    Gtk.Calendar only ever paints a cell background for the *selected*
    day, and it has no concept of "today" at all - so the only way to
    mark today is to paint the cell ourselves.

    The cell is located off-screen (which needs the calendar to be
    rendered, and that would recurse back into this handler), so the
    result is cached.

    The grid geometry - where the day columns start and how wide a cell
    is - depends on the calendar's size and the locale, not on which day
    happens to be selected. It is therefore resolved once and kept, and
    only recomputed when the allocation changes. Re-deriving it on every
    selection change would let small measurement errors shift the whole
    grid, and today's box would appear to move with the selection.
    """

    def __init__(self, cal):
        self.cal = cal
        self._rect = None
        self._geom = None
        self._pending = None
        cal.connect_after("draw", self._on_draw)
        cal.connect("day-selected", self._on_day_selected)
        cal.connect("month-changed", self._on_month_changed)
        cal.connect("size-allocate", self._on_size_allocate)

    def _on_size_allocate(self, cal, *_args):
        # The layout changed, so the grid geometry has to be resolved again.
        self._geom = None
        self._schedule()

    def _on_day_selected(self, cal, *_args):
        self._schedule()

    def _on_month_changed(self, cal, *_args):
        self._schedule()

    def _schedule(self):
        if self._pending is None:
            self._pending = GLib.idle_add(self._recompute)

    def refresh(self):
        """Recompute today's cell right away.

        Call this once the calendar has been realized - before that the
        widget has no allocation and cannot be measured.
        """
        self._recompute()

    def _recompute(self):
        self._pending = None
        if self._geom is None:
            self._geom = grid_geometry(self.cal)
        self._rect = today_cell(self.cal, self._geom)
        self.cal.queue_draw()
        return False

    def _on_draw(self, cal, cr):
        if _LOCATING["busy"]:
            # We are inside the off-screen render that locates the cell;
            # painting now would tint the very pixels we are looking for.
            return False
        rect = self._rect
        if rect is None:
            return False
        x, y, w, h = rect
        radius = 4.0
        cr.set_source_rgba(*_rgba(TODAY_BACKGROUND))
        _rounded_rect_path(cr, x + 1, y + 1, w - 2, h - 2, radius)
        cr.fill_preserve()
        cr.set_source_rgba(*_rgba(TODAY_BORDER))
        cr.set_line_width(1.0)
        cr.stroke()
        return False


def _rgba(value):
    """Parse an "rgba(r, g, b, a)" string into floats."""
    parts = [p.strip() for p in value.strip("rgba()").split(",")]
    return tuple(float(p) for p in parts)


def _rounded_rect_path(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5707963, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, 1.5707963)
    cr.arc(x + r, y + h - r, r, 1.5707963, 3.1415926)
    cr.arc(x + r, y + r, r, 3.1415926, 4.7123889)
    cr.close_path()


def _selection_backgrounds(cal):
    """The colours GTK may paint the selected day's cell with.

    The focused and unfocused (backdrop) states use different colours, and
    which one applies depends on whether the compositor has focus on the
    popup, so both are looked for.
    """
    ctx = cal.get_style_context()
    out = []
    for state in (
        Gtk.StateFlags.SELECTED,
        Gtk.StateFlags(int(Gtk.StateFlags.SELECTED)
                       | int(Gtk.StateFlags.BACKDROP)),
    ):
        rgba = ctx.get_background_color(state)
        out.append(
            (
                int(rgba.red * 255 + 0.5),
                int(rgba.green * 255 + 0.5),
                int(rgba.blue * 255 + 0.5),
            )
        )
    return out


def _close_mask(channel, reference, tolerance):
    """Bytes mask: 1 where a channel is within `tolerance` of `reference`."""
    table = bytes(
        1 if abs(i - reference) <= tolerance else 0 for i in range(256)
    )
    return channel.translate(table)


def _selection_mask(data, width, refs):
    """A bytes mask of the pixels that belong to a selected day's fill."""
    combined = 0
    for (r, g, b) in refs:
        # Cairo's ARGB32 is native endian, so on little endian machines the
        # bytes are B, G, R, A.
        rm = _close_mask(data[2::4], r, FILL_TOLERANCE)
        gm = _close_mask(data[1::4], g, FILL_TOLERANCE)
        bm = _close_mask(data[0::4], b, FILL_TOLERANCE)
        combined |= (int.from_bytes(rm, "big")
                     & int.from_bytes(gm, "big")
                     & int.from_bytes(bm, "big"))
    return combined.to_bytes(len(data) // 4, "big")


def _longest_ones(row):
    """Longest run of 0x01 bytes: (start index, length)."""
    best_len = 0
    best_start = -1
    start = 0
    while True:
        i = row.find(1, start)
        if i < 0:
            break
        j = i
        while row[j] == 1:
            j += 1
        if j - i > best_len:
            best_len = j - i
            best_start = i
        start = j
    return best_start, best_len


def locate_selected_cell(cal):
    """Pixel rect of the cell Gtk.Calendar painted as selected.

    Returns (x, y, width, height) in widget coordinates, or None when the
    selected cell cannot be located.

    The fill is anti-aliased, so the pixels along its edges are blends
    rather than the pure selection colour. They are matched with a small
    tolerance, which is what makes the cell's width come out right: an
    exact match is one pixel short, and that error would accumulate over
    the columns and drag the grid sideways.
    """
    # Rendering the calendar re-enters its own "draw" handler, which would
    # otherwise recurse into this function for ever.
    if _LOCATING["busy"]:
        return None

    width = cal.get_allocated_width()
    height = cal.get_allocated_height()
    if width <= 0 or height <= 0:
        return None

    refs = _selection_backgrounds(cal)
    if not refs:
        return None

    _LOCATING["busy"] = True
    try:
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        context = cairo.Context(surface)
        cal.draw(context)
        surface.flush()
        data = surface.get_data().tobytes()
    finally:
        _LOCATING["busy"] = False

    stride = surface.get_stride()
    if stride != width * 4:
        return None

    mask = _selection_mask(data, width, refs)

    best_len = 0
    rows = []
    for y in range(height):
        row = mask[y * width:(y + 1) * width]
        x, length = _longest_ones(row)
        if length < 20:
            continue
        rows.append((y, x, length))
        if length > best_len:
            best_len = length

    if best_len < 20:
        return None

    # The widest rows span the full cell; the rounded corners make the
    # first and last rows a little shorter.
    keep = [r for r in rows if r[2] >= best_len - 2]
    if not keep:
        return None
    x0 = min(r[1] for r in keep)
    y0 = keep[0][0]
    y1 = keep[-1][0]
    # The width comes from the longest run and the height from the span of
    # the rows: those are the two dimensions Gtk.Calendar lays out with.
    return (x0, y0, best_len, y1 - y0 + 1)


def build_calendar_popup(provider=None):
    """Build the calendar popup window.

    Returns (window, calendar, current_view_label, today_highlight).
    """
    win = Gtk.Window()
    win.set_title("Calendar")
    win.set_decorated(False)
    win.set_resizable(False)
    win.set_position(Gtk.WindowPosition.CENTER)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
    # The window is not resizable, and a non-resizable window with no
    # explicit size is re-allocated as 1x1 after the first hide() and never
    # re-negotiates on the next show — which shows up as a tiny blank
    # window. The caller pins the size the content actually wants via
    # set_default_size() once the tree is built, so the window always
    # matches its content and still comes back correctly on every show.

    # GTK3 style providers attached to a widget's context do NOT cascade to
    # that widget's children, so each widget that needs styling gets the
    # provider on its own context. The provider is shared across window
    # rebuilds — parsing the CSS again each time is pure overhead.
    if provider is None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)

    def styled(widget):
        widget.get_style_context().add_provider(
            provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        return widget

    cal = styled(Gtk.Calendar())
    cal.set_property("show-week-numbers", True)
    cal.set_property("show-day-names", True)
    cal.set_property("show-heading", False)

    def make_nav_group(title_text, back_handler, forward_handler):
        """A boxed group: H-centered title on the top edge, "< >" buttons below."""
        frame = Gtk.Frame()
        frame.set_label_align(0.5, 0.5)  # center the title horizontally on the edge

        title_label = styled(Gtk.Label(label=title_text.upper()))
        title_label.set_xalign(0.5)
        title_label.set_name("cal-navlabel")
        # Dim it so the caption stays subordinate to the current month/year.
        title_label.set_opacity(0.65)
        # GTK3's CSS has no working letter-spacing, so track the caption
        # with a Pango attribute instead.
        title_label.set_attributes(
            pango_attr_list_new_letter_spacing(NAV_LABEL_TRACKING)
        )
        frame.set_label_widget(title_label)

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        inner.set_margin_top(4)
        inner.set_margin_bottom(4)
        inner.set_margin_start(4)
        inner.set_margin_end(4)
        back = styled(Gtk.Button(label="<"))
        back.connect("clicked", back_handler)
        inner.pack_start(back, True, True, 0)
        forward = styled(Gtk.Button(label=">"))
        forward.connect("clicked", forward_handler)
        inner.pack_start(forward, True, True, 0)

        frame.add(inner)
        return frame

    def shift_month(delta):
        def handler(_btn):
            y, m, _d = cal.get_date()
            m2 = m + delta
            if m2 < 0:
                cal.select_month(11, y - 1)
            elif m2 > 11:
                cal.select_month(0, y + 1)
            else:
                cal.select_month(m2, y)
            cal.grab_focus()
        return handler

    def shift_year(delta):
        def handler(_btn):
            y, m, _d = cal.get_date()
            cal.select_month(m, y + delta)
            cal.grab_focus()
        return handler

    month_group = make_nav_group("Month", shift_month(-1), shift_month(1))
    year_group = make_nav_group("Year", shift_year(-1), shift_year(1))

    # Inset the outer boxes from the window edges so they are not flush
    # against the border.
    year_group.set_margin_start(16)
    year_group.set_margin_top(16)
    month_group.set_margin_end(16)
    month_group.set_margin_top(16)

    # Middle of the top row: the current "<Month> <YYYY>" string,
    # H-centered in the available space.
    display_label = styled(Gtk.Label())
    display_label.set_xalign(0.5)
    display_label.set_yalign(0.5)
    display_label.set_margin_start(24)
    display_label.set_margin_end(24)
    display_label.set_name("cal-current")

    def update_display(*_args):
        y, m, _d = cal.get_date()
        display_label.set_text(f"{MONTH_NAMES[m]} {y}")

    cal.connect("month-changed", update_display)
    cal.connect("day-selected", update_display)

    # Generous spacing so the three elements of the nav row breathe: the
    # YEAR box, the current month/year, and the MONTH box.
    top_hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
    top_hbox.pack_start(year_group, False, False, 0)
    top_hbox.pack_start(display_label, True, True, 0)  # H-centered in middle
    top_hbox.pack_end(month_group, False, False, 0)

    # Today gets its own background, painted from the calendar's "draw"
    # signal.
    today_highlight = TodayHighlight(cal)

    vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    vbox.pack_start(top_hbox, False, False, 0)
    vbox.pack_start(cal, True, True, 0)
    win.add(vbox)

    def on_key_press(widget, event):
        if event.keyval == Gdk.KEY_Escape:
            win.hide()
            return True
        return False

    win.connect("key-press-event", on_key_press)
    cal.connect("key-press-event", on_key_press)

    # A compositor close (SUPER+C) tears down the XDG surface while GTK
    # still believes the window is alive, leaving a blank rectangle. Turn
    # the close into a hide so the window stays usable.
    win.connect("delete-event", lambda w, _e: (w.hide(), True)[1])

    update_display()

    return win, cal, display_label, today_highlight


def pin_label_width(win, display_label):
    """Pin the month label to the width of the widest "<Month> <Year>" string.

    Without this the window would resize by up to ~114px between a short
    month name (July) and a long one (September). Measured here because a
    label can only report its text width once it has been realized.
    """
    original = display_label.get_text()
    widest = 0
    for name in MONTH_NAMES:
        display_label.set_text(f"{name} 2026")
        widest = max(widest, display_label.get_preferred_width()[1])
    display_label.set_text(original)
    display_label.set_size_request(widest, -1)

    # Let the new size request propagate before measuring the window.
    win.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()


def fit_window(win, display_label):
    """Pin the window to the size its content wants.

    The measured size is stored as the window's default size, which is what
    makes a later hide()/show() cycle come back at the right dimensions
    instead of collapsing to 1x1.
    """
    width, height = win.get_size()
    win.set_default_size(width, height)
