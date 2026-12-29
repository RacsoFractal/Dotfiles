#!/usr/bin/env python3
"""Recolor an Xcursor theme.

Xcursor files are read/written in place at the byte level: the file layout is
left untouched and only the pixel payload of each image chunk is rewritten, so
every cursor keeps its exact size, hotspot, delay and name (including the
hashed legacy names and the symlinked aliases).

Pixel payload format: BGRA, *premultiplied* alpha, native (little) endian.
Colours are therefore unpremultiplied before matching and re-premultiplied
afterwards.

Usage:
    recolor-cursors.py SRC DST [--body HEX] [--accent HEX] [--dark HEX]
                                [--map SRC_HEX=DST_HEX]...

SRC is a theme directory containing cursors/ (e.g. ~/.icons/clay-cursors).
DST is the theme directory to create.

The name of the theme that hyprctl wants is the *directory* name of DST.
"""

import argparse
import os
import shutil
import struct
import sys

# Source palette of the Clay theme, split into slots. A slot is recolored as
# a unit so the cursor keeps its internal colour hierarchy.
SLOTS = {
    "body": ["#FAF9F5"],
    "accent": ["#D97757", "#D4A27F", "#788C5D", "#B5473A"],
    "dark": ["#1F1E1D", "#141413", "#0C0C0C", "#0A0A0A", "#070707", "#000000"],
}

XCURSOR_IMAGE_CHUNK = 0xFFFD0002
CHUNK_HEADER_SIZE = 36  # size field + type + nominal + version + w/h/hotspot/delay


def parse_hex(value):
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) != 6:
        raise argparse.ArgumentTypeError(f"not a hex colour: {value}")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def build_map(args):
    """Return {source_rgb: target_rgb}."""
    mapping = {}
    for slot, sources in SLOTS.items():
        target = getattr(args, slot)
        if target is None:
            continue
        target_rgb = parse_hex(target)
        for source in sources:
            mapping[parse_hex(source)] = target_rgb

    for pair in args.map or []:
        if "=" not in pair:
            raise SystemExit(f"--map expects SRC=DST, got {pair!r}")
        src, dst = pair.split("=", 1)
        mapping[parse_hex(src)] = parse_hex(dst)

    return mapping


def recolor_pixels(payload, width, height, mapping):
    """Recolor a BGRA premultiplied pixel buffer in place."""
    if not mapping:
        return 0

    src_colors = list(mapping.keys())
    hits = 0

    for i in range(width * height):
        off = i * 4
        b, g, r, a = payload[off], payload[off + 1], payload[off + 2], payload[off + 3]
        if a == 0:
            continue

        # Unpremultiply to straight RGB.
        if a == 255:
            sr, sg, sb = r, g, b
        else:
            sr = min(255, (r * 255 + a // 2) // a)
            sg = min(255, (g * 255 + a // 2) // a)
            sb = min(255, (b * 255 + a // 2) // a)

        # Nearest palette anchor.
        best = None
        best_d = None
        for sc in src_colors:
            d = (sr - sc[0]) ** 2 + (sg - sc[1]) ** 2 + (sb - sc[2]) ** 2
            if best_d is None or d < best_d:
                best_d = d
                best = sc
        if best is None:
            continue

        tr, tg, tb = mapping[best]

        # Scale the pixel by the source->target ratio. This preserves the
        # shading and the antialiasing of the original artwork.
        def scale(straight, target, source):
            if source == 0:
                return target
            return min(255, (straight * target + source // 2) // source)

        nr = scale(sr, tr, best[0])
        ng = scale(sg, tg, best[1])
        nb = scale(sb, tb, best[2])

        # Repremultiply.
        if a == 255:
            pr, pg, pb = nr, ng, nb
        else:
            pr = (nr * a + 127) // 255
            pg = (ng * a + 127) // 255
            pb = (nb * a + 127) // 255

        payload[off] = pb
        payload[off + 1] = pg
        payload[off + 2] = pr
        hits += 1

    return hits


def recolor_file(path, mapping):
    with open(path, "rb") as fh:
        data = bytearray(fh.read())

    if data[:4] != b"Xcur":
        raise ValueError("not an Xcursor file")

    ntoc = struct.unpack("<I", data[12:16])[0]
    touched = 0

    for i in range(ntoc):
        off = 16 + i * 12
        ctype, _subtype, pos = struct.unpack("<III", data[off:off + 12])
        if ctype != XCURSOR_IMAGE_CHUNK:
            continue

        header = struct.unpack("<IIIIIIIII", data[pos:pos + CHUNK_HEADER_SIZE])
        _size, _type, _nominal, _version, width, height, _xh, _yh, _delay = header

        pstart = pos + CHUNK_HEADER_SIZE
        plen = width * height * 4
        pixels = bytearray(data[pstart:pstart + plen])
        if len(pixels) != plen:
            raise ValueError("truncated image chunk")

        touched += recolor_pixels(pixels, width, height, mapping)
        data[pstart:pstart + plen] = pixels

    with open(path, "wb") as fh:
        fh.write(data)

    return touched


def main():
    parser = argparse.ArgumentParser(description="Recolor an Xcursor theme.")
    parser.add_argument("src", help="source theme directory")
    parser.add_argument("dst", help="destination theme directory")
    parser.add_argument("--body", help="recolour the light body colour")
    parser.add_argument("--accent", help="recolour the accent colours")
    parser.add_argument("--dark", help="recolour the outline / dark colours")
    parser.add_argument("--map", action="append", metavar="SRC=DST",
                        help="exact colour override, repeatable")
    args = parser.parse_args()

    src_cursors = os.path.join(args.src, "cursors")
    if not os.path.isdir(src_cursors):
        raise SystemExit(f"{src_cursors} not found")

    mapping = build_map(args)
    if not mapping:
        raise SystemExit("nothing to do: pass --body / --accent / --dark / --map")

    dst_cursors = os.path.join(args.dst, "cursors")
    if os.path.exists(args.dst):
        shutil.rmtree(args.dst)
    os.makedirs(dst_cursors)

    files = 0
    pixels = 0
    for name in sorted(os.listdir(src_cursors)):
        src_path = os.path.join(src_cursors, name)
        if not os.path.isfile(src_path):
            continue
        dst_path = os.path.join(dst_cursors, name)
        # Symlinked aliases are materialised as regular files.
        shutil.copyfile(src_path, dst_path, follow_symlinks=True)
        try:
            pixels += recolor_file(dst_path, mapping)
        except ValueError as exc:
            print(f"  skip {name}: {exc}", file=sys.stderr)
            os.remove(dst_path)
            continue
        files += 1

    with open(os.path.join(args.dst, "index.theme"), "w") as fh:
        fh.write(
            "[Icon Theme]\n"
            f"Name={os.path.basename(args.dst)}\n"
            "Comment=Recolored Xcursor theme\n"
            "Inherits=breeze_cursors\n"
        )

    print(f"recolored {pixels} pixels across {files} cursors -> {args.dst}")
    print(f"apply with: hyprctl setcursor {os.path.basename(args.dst)} 24")


if __name__ == "__main__":
    main()
