#!/usr/bin/env python3
"""Recolor an Xcursor theme, detecting its palette automatically.

Unlike recolor-cursors.py (which is hard-wired to the clay-cursors palette),
this script works out the source palette from the theme's own binaries, so it
can be pointed at any Xcursor theme.

How it works
------------
An .xcur file is a container: a 16-byte header, a table of contents of 12-byte
entries, then the chunks themselves. An image chunk is:

    +0   chunk header size (36)
    +4   chunk type (0xfffd0002 = image)
    +8   nominal size (24, 28, 32, 48, 64, 128, ...)
    +12  version
    +16  width
    +20  height
    +24  hotspot x
    +28  hotspot y
    +32  frame delay (ms)
    +36  pixels: width * height * 4 bytes, BGRA, *premultiplied* alpha

Because the pixels are premultiplied, a naive hex replacement in a hex editor
is wrong: a solid #FAF9F5 pixel is stored as f4 f8 f9 ff, and low-alpha edge
pixels carry only a couple of bits of colour each. So the recolouring is done
in straight (unpremultiplied) colour space and the result is re-premultiplied.

Only the pixel payload of each chunk is rewritten. Everything else - sizes,
hotspots, delays, file names, symlinks - is preserved byte for byte.

Palette detection
-----------------
The theme is scanned and its colours are counted. Then:

  body   = the most common colour (the large fill area)
  dark   = the most common colour that is far away from body (the outline)
  accent = colours that sit far away from *both* body and dark and off the
           body->dark line (busy-state decorations)

If no accent is found the theme is two-coloured, and --accent is applied
across the mid-tone band as a smooth three-stop ramp:

    body  --(t=0)-->  accent  --(t=0.5)-->  dark  --(t=1)-->

where t is the position of a pixel along the body->dark line. That keeps the
antialiasing intact while giving the accent a band to live in. Pass --no-accent
for a plain two-colour result.

Usage
-----
    recolor-cursors-auto.py SRC DST --name NAME
                             [--body HEX] [--dark HEX] [--accent HEX]
                             [--no-accent] [--inherits THEME] [--map SRC=DST]
                             [--preview FILE]

SRC is an existing theme directory (with cursors/ inside), DST is the theme
directory to create. --name is the human readable name written to
index.theme, so the theme is identifiable later.
"""

import argparse
import os
import shutil
import struct
import sys

from PIL import Image

XCURSOR_IMAGE_CHUNK = 0xFFFD0002
CHUNK_HEADER_SIZE = 36

# A colour is an "accent" candidate when it is at least this far (in RGB units)
# from the body->dark line. Two-colour themes stay well under it; themes with
# a real decoration colour sit well over it.
ACCENT_LINE_DISTANCE = 45.0
# A colour must carry at least this share of all pixels to be considered.
MIN_SHARE = 0.003
# Pixels further than this from the body->dark line are treated as off-ramp
# and recoloured from the nearest anchor instead.
RAMP_TOLERANCE = 12.0


# --------------------------------------------------------------------------- #
# Xcursor container
# --------------------------------------------------------------------------- #

def read_chunks(data):
    """Yield the image chunks of an Xcursor file as dicts."""
    if data[:4] != b"Xcur":
        return []
    ntoc = struct.unpack("<I", data[12:16])[0]
    chunks = []
    for i in range(ntoc):
        off = 16 + i * 12
        ctype, _subtype, pos = struct.unpack("<III", data[off:off + 12])
        if ctype != XCURSOR_IMAGE_CHUNK:
            continue
        (_hsz, _ctype, nominal, _ver,
         width, height, xhot, yhot, delay) = struct.unpack("<IIIIIIIII", data[pos:pos + CHUNK_HEADER_SIZE])
        pstart = pos + CHUNK_HEADER_SIZE
        plen = width * height * 4
        chunks.append({
            "nominal": nominal, "width": width, "height": height,
            "xhot": xhot, "yhot": yhot, "delay": delay,
            "poff": pstart, "plen": plen,
        })
    return chunks


def to_straight(stored):
    """Unpremultiply a stored RGBA tuple into straight RGBA."""
    r, g, b, a = stored
    if a == 0:
        return (0, 0, 0, 0)
    if a == 255:
        return (r, g, b, 255)
    return (min(255, (r * 255 + a // 2) // a),
            min(255, (g * 255 + a // 2) // a),
            min(255, (b * 255 + a // 2) // a), a)


def to_premultiplied(straight):
    """Premultiply a straight RGBA tuple into a stored RGBA tuple."""
    r, g, b, a = straight
    if a == 0:
        return (0, 0, 0, 0)
    if a == 255:
        return (r, g, b, 255)
    return ((r * a) // 255, (g * a) // 255, (b * a) // 255, a)


# The .xcur payload stores each pixel as a 32-bit ARGB value, which on a
# little-endian machine is laid out in the file as the bytes B, G, R, A.
# libXcursor - the library Hyprland actually uses - unpacks it the same way.
# PIL's "RGBA" mode expects R, G, B, A, so the red and blue channels have to
# be swapped on the way in and on the way out.

def load_rgba(raw, width, height):
    """Load raw BGBA bytes from an .xcur chunk into a PIL image of true RGBA."""
    img = Image.frombytes("RGBA", (width, height), raw)
    r, g, b, a = img.split()
    return Image.merge("RGBA", (b, g, r, a))


def save_rgba(img):
    """Serialise a true-RGBA PIL image back into raw BGRA bytes."""
    r, g, b, a = img.split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


def iter_real_files(cursors_dir):
    """Yield the regular files of a cursors/ directory (skipping symlinks)."""
    for name in sorted(os.listdir(cursors_dir)):
        path = os.path.join(cursors_dir, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        yield name, path


# --------------------------------------------------------------------------- #
# Palette detection
# --------------------------------------------------------------------------- #

def scan_theme(cursors_dir):
    """Count the straight colours used by a theme. Returns (counts, stored)."""
    counts = {}
    stored = {}
    for _name, path in iter_real_files(cursors_dir):
        data = open(path, "rb").read()
        if data[:4] != b"Xcur":
            continue
        for chunk in read_chunks(data):
            px = data[chunk["poff"]:chunk["poff"] + chunk["plen"]]
            img = load_rgba(px, chunk["width"], chunk["height"])
            for count, colour in img.getcolors(maxcolors=1 << 22):
                if colour[3] == 0:
                    # Fully transparent pixels carry no colour. They must not
                    # be counted, or the empty canvas of the large animated
                    # cursors would dominate the palette detection.
                    continue
                stored[colour] = stored.get(colour, 0) + count
                straight = to_straight(colour)
                counts[straight[:3]] = counts.get(straight[:3], 0) + count
    return counts, stored


def dist(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5


def luminance(colour):
    """Perceived brightness, 0-255."""
    return 0.299 * colour[0] + 0.587 * colour[1] + 0.114 * colour[2]


def detect_anchors(counts):
    """Work out the body / dark / accent colours of a theme.

    body = the main fill, dark = the outline. The two are told apart by
    luminance rather than by pixel count, because which of them covers more
    pixels depends on the theme: in a theme with a dark core and a light
    halo the core is the larger of the two.
    """
    total = sum(counts.values())
    if not total:
        raise SystemExit("no pixels found in the theme")

    first = max(counts, key=counts.get)

    # The second major colour: the most common one that is genuinely a
    # different colour from the first (not one of the antialiasing blends).
    candidates = [(c, n) for c, n in counts.items()
                  if n >= total * MIN_SHARE and dist(c, first) > 60.0]
    if not candidates:
        raise SystemExit("could not find a second colour in this theme")
    second = max(candidates, key=lambda cn: cn[1])[0]

    # Whichever of the two is darker is the outline, the lighter one is the
    # body. (In a Breeze-style theme the fill is a light shape with a dark
    # outline; in a dark-core theme the core is the dark one. Either way the
    # darker of the two dominant colours is the outline.)
    if luminance(first) <= luminance(second):
        body, dark = second, first
    else:
        body, dark = first, second

    # The accent: colours that are far from body, far from dark, and off the
    # body->dark line.
    line = tuple(dark[i] - body[i] for i in range(3))
    denom = sum(v * v for v in line)
    accents = []
    for colour, n in counts.items():
        if n < total * MIN_SHARE:
            continue
        if dist(colour, body) < 40.0 or dist(colour, dark) < 40.0:
            continue
        if denom:
            t = sum((colour[i] - body[i]) * line[i] for i in range(3)) / denom
            on_line = tuple(body[i] + t * line[i] for i in range(3))
            if dist(colour, on_line) >= ACCENT_LINE_DISTANCE:
                accents.append(colour)

    accents.sort(key=lambda c: -counts[c])
    return body, dark, accents


# --------------------------------------------------------------------------- #
# Recolouring
# --------------------------------------------------------------------------- #

def make_lut(stored_counts, anchor_targets, ramp=None):
    """Build a {stored BGRA: stored BGRA} lookup table for one theme.

    anchor_targets maps each detected source colour to its target colour.
    ramp, when given, is (body_src, dark_src, body_t, accent_t, dark_t) and
    puts the accent across the mid-tone band of a two-coloured theme.
    """
    if ramp:
        body_src, dark_src, body_t, accent_t, dark_t = ramp
        line = tuple(dark_src[i] - body_src[i] for i in range(3))
        denom = sum(v * v for v in line) or 1
    else:
        line = denom = None

    lut = {}
    for stored, _count in stored_counts.items():
        straight = to_straight(stored)
        if straight[3] == 0:
            lut[stored] = stored
            continue
        p = straight[:3]

        target = None
        if ramp and denom:
            t = sum((p[i] - body_src[i]) * line[i] for i in range(3)) / denom
            on_line = tuple(body_src[i] + t * line[i] for i in range(3))
            if dist(p, on_line) <= RAMP_TOLERANCE:
                if t < 0.5:
                    f = t / 0.5
                    target = tuple(body_t[i] + (accent_t[i] - body_t[i]) * f for i in range(3))
                else:
                    f = (t - 0.5) / 0.5
                    target = tuple(accent_t[i] + (dark_t[i] - accent_t[i]) * f for i in range(3))
                # Scale by the source->target ratio so the original shading
                # and antialiasing survive.
                scaled = []
                for i in range(3):
                    if on_line[i] <= 0:
                        scaled.append(target[i])
                    else:
                        scaled.append(min(255.0, target[i] * p[i] / on_line[i]))
                target = tuple(scaled)

        if target is None:
            # Nearest anchor, scaled by the ratio.
            nearest = min(anchor_targets, key=lambda s: dist(p, s))
            nt = anchor_targets[nearest]
            scaled = []
            for i in range(3):
                if nearest[i] <= 0:
                    scaled.append(nt[i])
                else:
                    scaled.append(min(255.0, nt[i] * p[i] / nearest[i]))
            target = tuple(scaled)

        lut[stored] = to_premultiplied((int(round(target[0])), int(round(target[1])),
                                        int(round(target[2])), straight[3]))
    return lut


def recolor_file(path, lut):
    """Rewrite the pixels of one cursor file. Returns the number of pixels."""
    data = bytearray(open(path, "rb").read())
    if data[:4] != b"Xcur":
        return 0
    touched = 0
    for chunk in read_chunks(data):
        px = bytes(data[chunk["poff"]:chunk["poff"] + chunk["plen"]])
        img = load_rgba(px, chunk["width"], chunk["height"])
        flat = img.get_flattened_data()
        mapped = [lut.get(p, p) for p in flat]
        out = Image.new("RGBA", (chunk["width"], chunk["height"]))
        out.putdata(mapped)
        data[chunk["poff"]:chunk["poff"] + chunk["plen"]] = save_rgba(out)
        touched += chunk["width"] * chunk["height"]
    open(path, "wb").write(bytes(data))
    return touched


# --------------------------------------------------------------------------- #
# Preview
# --------------------------------------------------------------------------- #

def render_cursor(cursors_dir, name, nominal):
    path = os.path.join(cursors_dir, name)
    if os.path.islink(path):
        path = os.path.join(cursors_dir, os.readlink(path))
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    chunks = [c for c in read_chunks(data) if c["nominal"] == nominal]
    if not chunks:
        return None
    # Some themes ship an oversized canvas for a given nominal size (the
    # Korkhon spinner is 256x256 at nominal 32). Prefer the chunk whose
    # pixel size matches the nominal size, which is the normal case.
    exact = [c for c in chunks if c["width"] == nominal]
    chunk = exact[0] if exact else chunks[0]
    px = data[chunk["poff"]:chunk["poff"] + chunk["plen"]]
    return load_rgba(px, chunk["width"], chunk["height"])


def fit_cell(img, cell):
    """Crop to the visible artwork and scale it to fit a cell."""
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
    w, h = img.size
    if w == 0 or h == 0:
        return img
    scale = min(cell / w, cell / h)
    return img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)


def write_preview(before_dir, after_dir, out_path, names, nominal):
    cell = 48
    gap = 8
    tiles = []
    for name in names:
        b = render_cursor(before_dir, name, nominal)
        a = render_cursor(after_dir, name, nominal)
        if b is None or a is None:
            continue
        tiles.append((fit_cell(b, cell), fit_cell(a, cell)))
    if not tiles:
        return
    width = cell * len(tiles)
    height = cell * 2 + gap
    canvas = Image.new("RGBA", (width, height), (35, 35, 42, 255))
    for i, (b, a) in enumerate(tiles):
        for row, img in enumerate((b, a)):
            x = i * cell + (cell - img.width) // 2
            y = row * (cell + gap) + (cell - img.height) // 2
            canvas.paste(img, (x, y), img)
    canvas = canvas.resize((width * 3, height * 3), Image.NEAREST)
    canvas.save(out_path)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def parse_hex(value):
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) != 6:
        raise argparse.ArgumentTypeError(f"not a hex colour: {value}")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def main():
    parser = argparse.ArgumentParser(
        description="Recolor an Xcursor theme, detecting its palette automatically.")
    parser.add_argument("src", help="existing theme directory")
    parser.add_argument("dst", help="theme directory to create")
    parser.add_argument("--name", help="display name written to index.theme")
    parser.add_argument("--body", help="colour for the main fill")
    parser.add_argument("--dark", help="colour for the outline")
    parser.add_argument("--accent", help="colour for the decorations / mid band")
    parser.add_argument("--no-accent", action="store_true",
                        help="two-colour result: ignore --accent")
    parser.add_argument("--inherits", help="theme name to inherit missing cursors from")
    parser.add_argument("--map", action="append", metavar="SRC=DST",
                        help="exact colour override, repeatable")
    parser.add_argument("--preview", metavar="FILE", help="write a before/after PNG")
    parser.add_argument("--preview-cursors", default="default,pointer,wait,progress,text,crosshair",
                        help="comma separated cursor names for the preview")
    args = parser.parse_args()

    src_cursors = os.path.join(args.src, "cursors")
    if not os.path.isdir(src_cursors):
        raise SystemExit(f"{src_cursors} not found")

    counts, stored = scan_theme(src_cursors)
    body, dark, accents = detect_anchors(counts)
    total = sum(counts.values())

    print(f"detected palette from {args.src}")
    print(f"  body   #{body[0]:02X}{body[1]:02X}{body[2]:02X}  "
          f"({100 * counts[body] / total:.1f}% of pixels)")
    print(f"  dark   #{dark[0]:02X}{dark[1]:02X}{dark[2]:02X}  "
          f"({100 * counts[dark] / total:.1f}% of pixels)")
    if accents:
        for a in accents:
            print(f"  accent #{a[0]:02X}{a[1]:02X}{a[2]:02X}  "
                  f"({100 * counts[a] / total:.1f}% of pixels)")
    else:
        print("  accent (none found - this is a two-coloured theme)")

    body_t = parse_hex(args.body) if args.body else body
    dark_t = parse_hex(args.dark) if args.dark else dark
    accent_t = parse_hex(args.accent) if args.accent else None

    # Each detected source colour gets its own target. Without --accent the
    # accent families keep their own colours.
    anchor_targets = {body: body_t, dark: dark_t}
    for a in accents:
        anchor_targets[a] = accent_t if accent_t else a

    # A two-coloured theme has no accent of its own, so the accent colour is
    # spread across the mid-tone band as a smooth three-stop ramp instead.
    ramp = None
    if not accents and accent_t and not args.no_accent:
        ramp = (body, dark, body_t, accent_t, dark_t)
        print(f"  -> --accent {args.accent} applied across the mid-tone band "
              f"(smooth body->accent->dark ramp)")
    elif not accents and args.no_accent:
        print("  -> --no-accent: plain two-colour result")

    lut = make_lut(stored, anchor_targets, ramp)

    # --map overrides are exact colour swaps and are applied last, so they
    # win over --body / --dark / --accent.
    for pair in args.map or []:
        if "=" not in pair:
            raise SystemExit(f"--map expects SRC=DST, got {pair!r}")
        src_hex, dst_hex = pair.split("=", 1)
        src_rgb = parse_hex(src_hex)
        dst_rgb = parse_hex(dst_hex)
        for stored_key in list(lut):
            straight = to_straight(stored_key)
            if straight[:3] == src_rgb and straight[3]:
                lut[stored_key] = to_premultiplied(
                    (dst_rgb[0], dst_rgb[1], dst_rgb[2], straight[3]))
        print(f"  -> --map {src_hex} => {dst_hex}")

    dst_cursors = os.path.join(args.dst, "cursors")
    if os.path.exists(args.dst):
        shutil.rmtree(args.dst)
    os.makedirs(dst_cursors)

    files = 0
    pixels = 0
    for name, path in iter_real_files(src_cursors):
        shutil.copyfile(path, os.path.join(dst_cursors, name))
        pixels += recolor_file(os.path.join(dst_cursors, name), lut)
        files += 1

    # Symlinks are recreated as symlinks. Materialising them would copy the
    # large animated cursors many times over.
    links = 0
    for name in sorted(os.listdir(src_cursors)):
        src_path = os.path.join(src_cursors, name)
        if not os.path.islink(src_path):
            continue
        target = os.readlink(src_path)
        dst_path = os.path.join(dst_cursors, name)
        if os.path.lexists(dst_path):
            os.remove(dst_path)
        os.symlink(target, dst_path)
        links += 1

    display_name = args.name or os.path.basename(args.dst.rstrip("/"))
    with open(os.path.join(args.dst, "index.theme"), "w") as fh:
        fh.write("[Icon Theme]\n")
        fh.write(f"Name={display_name}\n")
        fh.write("Comment=Recolored Xcursor theme\n")
        if args.inherits:
            fh.write(f"Inherits={args.inherits}\n")

    print(f"\nrecolored {pixels:,} pixels across {files} cursors (+{links} aliases)")
    print(f"theme name : {display_name}")
    print(f"directory  : {args.dst}")
    print(f"apply with : hyprctl setcursor \"{os.path.basename(args.dst.rstrip('/'))}\" 24")
    if args.inherits:
        print(f"             (inherits missing cursors from '{args.inherits}')")

    if args.preview:
        names = [n for n in args.preview_cursors.split(",") if n]
        nominal = 32
        write_preview(src_cursors, dst_cursors, args.preview, names, nominal)
        print(f"preview    : {args.preview}")


if __name__ == "__main__":
    main()
