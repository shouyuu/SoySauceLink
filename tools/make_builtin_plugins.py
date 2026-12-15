#!/usr/bin/env python3
"""Write mcu/builtin-plugins.json: the names and class IDs of Studio Pro's own plug-ins.

    python3 tools/make_builtin_plugins.py [--data FOLDER] [--out FILE]

Studio Pro ships the list inside its "PreSonus FaderPort 16.factory.surfacedata". The bridge needs the full
names to restore the names Studio Pro cuts to 10 characters in the insert list. The file is shipped with the bridge
so it does not depend on that surface data file being there. Run this again after a Studio Pro update that adds
plug-ins. Placeholder entries (class IDs made of one repeated digit) are left out.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.expanduser("~/Library/Application Support/Fender/Studio Pro 8/Surface Data[1]")
SOURCE = "PreSonus FaderPort 16.factory.surfacedata"


def main():
    ap = argparse.ArgumentParser(description="Write the built-in plug-in list")
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--out", default=os.path.join(HERE, "..", "mcu", "builtin-plugins.json"))
    args = ap.parse_args()
    path = os.path.join(args.data, SOURCE)
    try:
        text = open(path, encoding="utf-8-sig").read()
    except OSError as e:
        sys.exit("cannot read %s: %s" % (path, e))
    names = {}
    for cid, name in re.findall(r'deviceID="(\{[^}]+\})" friendlyName="([^"]+)"', text):
        digits = set(cid.strip("{}").replace("-", ""))
        if len(digits) > 1:                              # {11111111-1111-...} and the like are not plug-ins
            names[name.replace("&amp;", "&")] = cid
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(names.items())), f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("%d plug-ins -> %s" % (len(names), os.path.abspath(args.out)))


if __name__ == "__main__":
    main()
