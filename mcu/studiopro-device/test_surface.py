#!/usr/bin/env python3
"""Every message cs18bridge.py sends must have an input control in the generated surface."""
import os
import re
import sys
import xml.dom.minidom

import make_device as md

HERE = os.path.dirname(os.path.abspath(__file__))


def inputs(path):
    """{(status, address, channel): control name} of the receiving controls."""
    out, used = {}, set()
    doc = xml.dom.minidom.parse(path)
    for control in doc.getElementsByTagName("Control"):
        for m in control.getElementsByTagName("MidiMessage"):
            status, address = m.getAttribute("status"), m.getAttribute("address")
            if status.startswith("#"):
                byte = int(status[1:], 16)
                key = (byte & 0xF0, int(address[1:], 16) if address else 0,
                       int(m.getAttribute("channel") or byte & 0x0F))
            else:
                key = (0xB0, int(address), int(m.getAttribute("channel") or 0))
            out[key] = control.getAttribute("name")
    for tag in ("Value", "Touch", "Toggle", "Push", "Command"):
        for e in doc.getElementsByTagName(tag):
            used.add(e.getAttribute("control"))
    return out, used


def main():
    found, used = inputs(os.path.join(HERE, "surface", "CS18AI.surface.xml"))
    need = {}
    for c in range(md.CARRIERS):
        need["carrier %d" % c] = (0xE0, 0, c)
        need["touch %d" % c] = (0xB0, c, md.ACT_TOUCH)
    for i in range(md.CHANNELS):
        for name, ch in (("mute", md.CC_MUTE), ("solo", md.CC_SOLO), ("select", md.CC_SELECT), ("arm", md.CC_ARM),
                         ("aim volume", md.ACT_VOLUME), ("aim pan", md.ACT_PAN)):
            need["%s %d" % (name, i)] = (0xB0, i, ch)
    for i in range(md.OUTPUTS):
        for name, ch in (("out mute", md.CC_OUT_MUTE), ("out solo", md.CC_OUT_SOLO),
                         ("out select", md.CC_OUT_SELECT), ("aim out volume", md.ACT_OUT)):
            need["%s %d" % (name, i)] = (0xB0, i, ch)
    for n in range(md.KNOBS):
        need["aim knob %d" % n] = (0xB0, md.OUT_KNOB + n, md.ACT_OUT)
    for i in range(md.INSERTS):
        need["open %d" % i] = (0xB0, i, md.ACT_OPEN)
        need["bypass on %d" % i] = (0xB0, md.BYPASS_ON + i, md.ACT_OPEN)
        need["bypass off %d" % i] = (0xB0, md.BYPASS_OFF + i, md.ACT_OPEN)
    need["refresh"] = (0xB0, md.ACT_REFRESH, md.ACT_OPEN)
    for i in range(md.CHANNELS):
        need["automation %d" % i] = (0xB0, i, md.CC_AUTO)
    for i in range(md.OUTPUTS):
        need["out automation %d" % i] = (0xB0, md.OUT_AUTO + i, md.CC_OUT_MUTE)
    need["all inserts off"] = (0xB0, md.MISC_INSERTS_ALL, md.CC_MISC)
    for i, (ch, number) in enumerate(md.SEND_AIM):
        need["aim send %d" % i] = (0xB0, number, ch)
    taken = {}
    for what, key in need.items():
        taken.setdefault(key, []).append(what)
    shared = [v for v in taken.values() if len(v) > 1]
    if shared or (0xB0, md.RESEND_CC, md.RESEND_CHANNEL) in taken:
        print("FAIL: two messages share one address: %s" % (shared[:3] or "the resend request"))
        sys.exit(1)
    for i in range(md.MARKERS + 2):
        need["marker %d" % i] = (0xB0, i, md.ACT_MARKER)
    for i, name in enumerate(md.TRANSPORT):
        need["transport %s" % name] = (0xB0, i, md.ACT_TRANSPORT)
    missing = [what for what, key in need.items() if key not in found]
    unbound = [name for name in found.values() if name not in used]
    for label, items in (("no input control", missing), ("control not bound to anything", unbound)):
        if items:
            print("FAIL: %s: %d, e.g. %s" % (label, len(items), ", ".join(items[:4])))
    if not missing and not unbound:
        print("ok   all %d messages have a bound input control" % len(need))
    sys.exit(1 if missing or unbound else 0)


if __name__ == "__main__":
    main()
