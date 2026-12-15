#!/usr/bin/env python3
"""Copy the console knob layout into the FaderPort 16 plug-in mapping.

The standalone bridge reads plug-in parameters through the FaderPort 16 edit view, which
shows only mapped parameters. This tool takes every knob assignment of the UCNET Remote
surface data (factory and user, user wins) and writes it for the FaderPort 16:
p0..p15 -> fader[0..15], p16..p24 -> selectButton[0..8]. Strip N of the edit view is then
console knob p(N-1).

Blocks it replaces are kept in a manifest, and --restore puts the file back.
Studio Pro must be closed: it rewrites the file when it quits.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mcu"))
import sysdirs  # noqa: E402

DATA = sysdirs.surface_data_dir()
SOURCES = ("PreSonus UCNET Remote.factory.surfacedata", "PreSonus UCNET Remote.surfacedata")
TARGET = "PreSonus FaderPort 16.surfacedata"
MANIFEST = os.path.join(HERE, "..", "captures", "fp16-map.json")
BLOCK = re.compile(r'\t<SurfaceDeviceAssignment deviceID="(\{[^}]+\})"(?: friendlyName="([^"]*)")?'
                   r'(?:\s*/>\n|[^>]*(?<!/)>.*?\t</SurfaceDeviceAssignment>\n)', re.S)
KNOB = re.compile(r'<Association key="p(\d+)\.value" value="([^"]*)"')


def read(path):
    text = open(path, "rb").read().decode("utf-8")
    bom = "﻿" if text.startswith("﻿") else ""
    return bom, text.lstrip("﻿")


def knob_layouts(data_dir):
    """{class ID: (name, {knob number: parameter path})}"""
    out = {}
    # Studio One 7's own copy comes first so Studio Pro's folder wins; only for the real folder, not a test folder
    dirs = (sysdirs.studio_one_surface_dirs() if data_dir == sysdirs.surface_data_dir() else []) + [data_dir]
    for fn, d in [(fn, d) for d in dirs for fn in SOURCES]:
        path = os.path.join(d, fn)
        if not os.path.exists(path):
            continue
        for m in BLOCK.finditer(read(path)[1].replace("\r\n", "\n")):
            knobs = {int(n): v for n, v in KNOB.findall(m.group(0)) if int(n) <= 24}
            if knobs:
                name, have = out.get(m.group(1), (None, {}))
                out[m.group(1)] = (m.group(2) or name or "", {**have, **knobs})
    return out


def block(cid, name, knobs):
    lines = ['\t<SurfaceDeviceAssignment deviceID="%s" friendlyName="%s">' % (cid, name),
             '\t\t<List x:id="pages">', "\t\t\t<SurfaceAssignmentPage>"]
    for n, value in sorted(knobs.items()):
        key = "fader[%d]" % n if n < 16 else "selectButton[%d]" % (n - 16)
        lines.append('\t\t\t\t<Association key="%s" value="%s"/>' % (key, value))
    lines += ["\t\t\t</SurfaceAssignmentPage>", "\t\t</List>", "\t</SurfaceDeviceAssignment>"]
    return "\n".join(lines) + "\n"


def apply(text, layouts, manifest):
    """Replace or add one block per layout; manifest keeps the first original of each."""
    have = {m.group(1): m.group(0) for m in BLOCK.finditer(text)}
    added = []
    for cid, (name, knobs) in layouts.items():
        new = block(cid, name, knobs)
        old = have.get(cid)
        manifest.setdefault(cid, old)
        if old is None:
            added.append(new)
        elif old != new:
            text = text.replace(old, new, 1)
    if added:
        end = text.rindex("</SurfaceData>")
        text = text[:end] + "".join(added) + text[end:]
    return text


def restore(text, manifest):
    have = {m.group(1): m.group(0) for m in BLOCK.finditer(text)}
    for cid, original in manifest.items():
        if cid in have:
            text = text.replace(have[cid], original or "", 1)
    return text


def write_cs18ai(data_dir, dry_run):
    """The "PreSonus CS18AI" device: its knob strips are called p0..p24, as on the console."""
    sys.path.insert(0, os.path.join(HERE, "..", "mcu", "studiopro-device"))
    from make_device import CLASS_ID
    layouts = knob_layouts(data_dir)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<SurfaceData surfaceID="%s" revision="8">\n' % CLASS_ID
    for cid, (name, knobs) in layouts.items():
        text += "\n".join(['\t<SurfaceDeviceAssignment deviceID="%s" friendlyName="%s">' % (cid, name),
                           '\t\t<List x:id="pages">', "\t\t\t<SurfaceAssignmentPage>"]
                          + ['\t\t\t\t<Association key="p%d" value="%s"/>' % (n, v) for n, v in sorted(knobs.items())]
                          + ["\t\t\t</SurfaceAssignmentPage>", "\t\t</List>", "\t</SurfaceDeviceAssignment>"]) + "\n"
    text += "</SurfaceData>\n"
    target = os.path.join(data_dir, "PreSonus CS18AI.surfacedata")
    print("%d plug-ins, %d assignments" % (len(layouts), sum(len(k) for _, k in layouts.values())))
    if dry_run:
        return
    if os.path.exists(target):
        shutil.copy2(target, "%s.before-%s" % (target, time.strftime("%Y%m%d-%H%M%S")))
    with open(target, "wb") as f:
        f.write(("\ufeff" + text).encode("utf-8"))
    print("written: " + target)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=DATA, help="Studio Pro surface data folder")
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cs18ai", action="store_true", help='write the mapping of the "PreSonus CS18AI" device')
    args = ap.parse_args()
    new_file = args.cs18ai and not os.path.exists(os.path.join(args.data, "PreSonus CS18AI.surfacedata"))
    if not args.dry_run and not new_file and args.data == DATA and sysdirs.studio_pro_running():
        sys.exit("Quit Studio Pro first: it rewrites this file when it quits.")
    if args.cs18ai:
        write_cs18ai(args.data, args.dry_run)
        return
    target = os.path.join(args.data, TARGET)
    bom, text = read(target)
    manifest = json.load(open(args.manifest)) if os.path.exists(args.manifest) else {}
    if args.restore:
        new, manifest = restore(text, manifest), {}
        print("restored the original blocks")
    else:
        layouts = knob_layouts(args.data)
        new = apply(text, layouts, manifest)
        print("%d plug-ins, %d assignments" % (len(layouts), sum(len(k) for _, k in layouts.values())))
    if args.dry_run or new == text:
        print("dry run, nothing written" if args.dry_run else "no change")
        return
    backup = "%s.before-fp16map-%s" % (target, time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(target, backup)
    with open(target, "wb") as f:
        f.write((bom + new).encode("utf-8"))
    with open(args.manifest, "w") as f:
        json.dump(manifest, f, indent=1)
    print("written; backup: " + backup)


if __name__ == "__main__":
    main()
