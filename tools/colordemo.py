#!/usr/bin/env python3
"""Show strip colors on the CS18AI: a fake DAW with 64 channels (layers A-D), one color per channel.

The console takes the DAW's track colors. This program announces itself as a DAW named "ColorDemo", so
every color can be looked at on the real LEDs, layer by layer.

Pages (switch with the console's transport keys, Fast Forward = next, Rewind = previous):
  1  the first 64 colors of the Studio One palette
  2  the last 64 colors (ends with white and "no color")
  3  purple candidates that are not in the palette (hue by column, brightness by row)
  4  brightness ladders: four hues, dark to bright, 16 steps per layer

Strip labels: P<n> is the palette index, c<n> a custom color. The table of every strip is printed in the
terminal and written to colordemo.txt.

Usage:  python3 colordemo.py [--page N] [--bind IP]
Turn the bridge off first (the menu bar app's "Turn Bridge Off"), then pick "ColorDemo" on the console.
Ctrl+C ends it.
"""
import colorsys
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "fakedaw"))
import fakedaw as fd  # noqa: E402

PAGES = 4


def rgb(r, g, b):
    """The console's color value: 0xAABBGGRR."""
    return 0xFF000000 | (b << 16) | (g << 8) | r


def hsv(h, s, v):
    r, g, b = colorsys.hsv_to_rgb(h / 360.0, s, v)
    return rgb(round(r * 255), round(g * 255), round(b * 255))


def page_colors(page):
    """-> [(label, color, note)] for 64 strips."""
    out = []
    if page in (1, 2):
        base = 0 if page == 1 else 64
        for i in range(64):
            c = fd.PALETTE[base + i] & 0xFFFFFFFF
            out.append(("P%d" % (base + i), c, "palette %d  %08x" % (base + i, c)))
    elif page == 3:
        hues = (255, 265, 275, 285, 295, 305, 315, 325)       # two hues per layer
        levels = ((1.0, 0.35), (1.0, 0.5), (1.0, 0.65), (1.0, 0.8),
                  (0.8, 0.35), (0.8, 0.5), (0.8, 0.65), (0.8, 0.8))     # (saturation, value)
        for i in range(64):
            layer, k = divmod(i, 16)
            h = hues[layer * 2 + k // 8]
            s, v = levels[k % 8]
            out.append(("c%d" % (i + 1), hsv(h, s, v), "hue %d sat %.1f val %.2f" % (h, s, v)))
    else:
        hues = (275, 235, 305, 195)                           # purple, blue, magenta, cyan: one per layer
        for i in range(64):
            layer, k = divmod(i, 16)
            v = 0.12 + 0.88 * k / 15
            out.append(("c%d" % (i + 1), hsv(hues[layer], 1.0, v), "hue %d val %.2f" % (hues[layer], v)))
    return out


class ColorDemo(fd.FakeDAW):
    def __init__(self, a, page):
        super().__init__(a)
        self.page = page
        self.apply_page(announce=False)

    def apply_page(self, announce=True):
        colors = page_colors(self.page)
        self.channels = [{"label": lab, "color": col, "volume": fd.UNITY, "mute": 0.0, "solo": 0.0}
                         for lab, col, _ in colors]
        rows = ["page %d" % self.page]
        for i, (lab, col, note) in enumerate(colors):
            rows.append("%s%02d  %-5s %s  #%02x%02x%02x" % ("ABCD"[i // 16], i % 16 + 1, lab, note,
                                                           col & 255, (col >> 8) & 255, (col >> 16) & 255))
        text = "\n".join(rows)
        with open(os.path.join(HERE, "colordemo.txt"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("\n" + text, flush=True)
        if announce and self.conn is not None:
            self.send(fd.zm_frames(fd.build_sync(self.channels, self.a.title, self.subs), fd.DAW, self.cs_tag))

    def on_pv(self, p, raw):
        path, tail = fd.parse_path_value(p)
        if path in ("transport/fastForward", "transport/rewind") and len(tail) >= 6:
            import struct
            if struct.unpack("<f", tail[2:6])[0] >= 0.5:
                step = 1 if path.endswith("fastForward") else -1
                self.page = (self.page - 1 + step) % PAGES + 1
                threading.Thread(target=self.apply_page, daemon=True).start()
            return
        super().on_pv(p, raw)


def main():
    ap = fd.make_parser("Show the strip colors on the CS18AI")
    ap.add_argument("--page", type=int, default=1, choices=range(1, PAGES + 1))
    a = ap.parse_args()
    a.id = a.id or fd.random_id()
    a.host_name = "ColorDemo"
    a.title = "ColorDemo"
    a.log = os.path.join(HERE, "colordemo.log")
    ColorDemo(a, a.page).run()


if __name__ == "__main__":
    main()
