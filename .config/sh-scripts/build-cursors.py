#!/usr/bin/env python3
"""Rebuild an Xcursor theme from its SVG sources.

This is the "manual" counterpart to recolor-cursors.py: edit the SVGs in
cursors_scalable/ with any text editor, then re-run this to regenerate the
binary cursors/ directory.

Layout of a source theme (as shipped by clay-cursors):

    <theme>/
        index.theme
        cursors/                 <- generated binaries (what Hyprland reads)
        cursors_scalable/<name>/
            metadata.json        <- frames: filename, delay, hotspot, nominal_size
            *.svg                <- the artwork

Build rules, verified against the shipped clay-cursors binaries
(0 mismatches over 873 image chunks):

    * every source SVG is 32x32 and represents nominal_size 24
    * the binary embeds three sizes, nominal 24 / 36 / 48, rendered at
      32 / 48 / 64 px, i.e. pixel_dim = svg_dim * nominal / 24
    * hotspot_px = round(metadata_hotspot * nominal / 24)
    * animated cursors repeat the same frame list once per nominal size,
      all frames of size 24 first, then 36, then 48
    * the "delay" of a frame comes from metadata.json (0 for still cursors)

Xcursor files store BGRA with *premultiplied* alpha, so the rendered PNG is
premultiplied on the way in.

Usage:
    build-cursors.py --scalable <theme>/cursors_scalable --dst <theme>
                      [--reference <theme>]   # for the alias symlinks
"""

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

from PIL import Image

NOMINAL_SIZES = (24, 36, 48)
XCURSOR_IMAGE_CHUNK = 0xFFFD0002
CHUNK_HEADER_SIZE = 36


def svg_intrinsic_size(path):
    """Return (width, height) from the <svg> tag."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        head = fh.read(4096)
    start = head.find("<svg")
    end = head.find(">", start)
    tag = head[start:end]
    width = height = 32.0
    for key, name in (("width", "w"), ("height", "h")):
        idx = tag.find(key + "=")
        if idx != -1:
            raw = tag[idx + len(key) + 2:]
            raw = raw.split('"')[0].split("'")[0]
            try:
                value = float(raw)
            except ValueError:
                continue
            if name == "w":
                width = value
            else:
                height = value
    return width, height


def render_svg(svg_path, width, height):
    """Render an SVG to premultiplied BGRA bytes."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        png_path = tmp.name
    try:
        subprocess.run(
            ["rsvg-convert", "-w", str(width), "-h", str(height), "-o", png_path, svg_path],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        img = Image.open(png_path).convert("RGBA")
    finally:
        os.unlink(png_path)

    if img.size != (width, height):
        img = img.resize((width, height), Image.LANCZOS)

    out = bytearray()
    raw = img.tobytes()  # RGBA, row-major
    for i in range(0, len(raw), 4):
        r, g, b, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
        out += bytes((b * a // 255, g * a // 255, r * a // 255, a))
    return bytes(out)


def pack_xcursor(chunks):
    """chunks: list of (nominal, width, height, xhot, yhot, delay, bgra)."""
    toc = []
    body = bytearray()
    base = 16 + 12 * len(chunks)
    for nominal, w, h, xh, yh, delay, pixels in chunks:
        toc.append((XCURSOR_IMAGE_CHUNK, nominal, base + len(body)))
        body += struct.pack("<IIIIIIIII", CHUNK_HEADER_SIZE, XCURSOR_IMAGE_CHUNK,
                            nominal, 1, w, h, xh, yh, delay)
        body += pixels

    out = bytearray(struct.pack("<4sIII", b"Xcur", 16, 0x00010000, len(toc)))
    for ctype, subtype, pos in toc:
        out += struct.pack("<III", ctype, subtype, pos)
    out += body
    return bytes(out)


def build_cursor(scalable_dir, name, cache):
    """Build one .xcur binary from the SVG sources of <name>."""
    src = os.path.join(scalable_dir, name)
    meta_path = os.path.join(src, "metadata.json")
    if not os.path.exists(meta_path):
        return None

    frames = json.load(open(meta_path))
    if not frames:
        return None

    # Intrinsic size of the artwork (all clay SVGs are 32x32).
    base_w, base_h = None, None
    for frame in frames:
        fpath = os.path.join(src, frame["filename"])
        if not os.path.exists(fpath):
            continue
        base_w, base_h = svg_intrinsic_size(fpath)
        break
    if base_w is None:
        return None

    chunks = []
    for nominal in NOMINAL_SIZES:
        scale = nominal / 24.0
        width = round(base_w * scale)
        height = round(base_h * scale)
        for frame in frames:
            fpath = os.path.join(src, frame["filename"])
            if not os.path.exists(fpath):
                continue
            key = (fpath, width, height)
            if key not in cache:
                cache[key] = render_svg(fpath, width, height)
            delay = int(frame.get("delay", 0) or 0)
            xhot = round(frame.get("hotspot_x", 0) * scale)
            yhot = round(frame.get("hotspot_y", 0) * scale)
            chunks.append((nominal, width, height, xhot, yhot, delay, cache[key]))

    if not chunks:
        return None
    return pack_xcursor(chunks)


def main():
    parser = argparse.ArgumentParser(description="Rebuild an Xcursor theme from SVG sources.")
    parser.add_argument("--scalable", required=True, help="path to cursors_scalable/")
    parser.add_argument("--dst", required=True, help="theme directory to write")
    parser.add_argument("--reference", help="theme to copy the alias symlinks from")
    args = parser.parse_args()

    if not os.path.isdir(args.scalable):
        raise SystemExit(f"{args.scalable} not found")

    dst_cursors = os.path.join(args.dst, "cursors")
    if os.path.exists(dst_cursors):
        shutil.rmtree(dst_cursors)
    os.makedirs(dst_cursors)

    cache = {}
    names = sorted(os.listdir(args.scalable))
    built = 0

    for name in names:
        data = build_cursor(args.scalable, name, cache)
        if data is None:
            continue
        with open(os.path.join(dst_cursors, name), "wb") as fh:
            fh.write(data)
        built += 1

    # Recreate the alias symlinks (left_ptr -> default, and the hashed
    # Xcursor-theme names) from the reference theme.
    links = 0
    if args.reference:
        ref = os.path.join(args.reference, "cursors")
        for name in sorted(os.listdir(ref)):
            src = os.path.join(ref, name)
            if not os.path.islink(src):
                continue
            target = os.readlink(src)
            dst = os.path.join(dst_cursors, name)
            if os.path.lexists(dst):
                os.remove(dst)
            os.symlink(target, dst)
            links += 1

    with open(os.path.join(args.dst, "index.theme"), "w") as fh:
        fh.write(
            "[Icon Theme]\n"
            f"Name={os.path.basename(args.dst)}\n"
            "Comment=Built from SVG sources\n"
            "Inherits=breeze_cursors\n"
        )

    print(f"built {built} cursors + {links} aliases -> {args.dst}")
    print(f"apply with: hyprctl setcursor {os.path.basename(args.dst)} 24")


if __name__ == "__main__":
    main()
