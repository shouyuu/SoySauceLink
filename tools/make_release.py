#!/usr/bin/env python3
"""Build the folder (and zip) that goes to GitHub, from an allow list, and check it for private values.

    python3 tools/make_release.py [--out DIR] [--version 1.0.1] [--no-zip]

Only the files named below are copied: nothing else in the working folder can leak into a release.
After copying, every text file is searched for addresses, user names, disk paths and e-mail addresses
of the author's machine; the build fails if any is found. LICENSE has to exist before a release is made
(the license is the owner's decision, so this script never writes one).
"""
import argparse
import os
import re
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (source, destination); a folder is copied whole, without caches and logs
ALLOW = [
    ("install.py", "install.py"),
    ("soysauce.py", "soysauce.py"),
    (".github/workflows/windows-exe.yml", ".github/workflows/windows-exe.yml"),
    ("tools/build_windows.py", "tools/build_windows.py"),
    ("LICENSE", "LICENSE"),
    ("NOTICE.md", "NOTICE.md"),
    ("README.md", "README.md"),
    ("README.ko.md", "README.ko.md"),
    ("mcu/README.md", "mcu/README.md"),
    ("mcu/README.ko.md", "mcu/README.ko.md"),
    ("mcu/app-assets", "mcu/app-assets"),
    ("mcu/app.m", "mcu/app.m"),
    ("mcu/autostart.py", "mcu/autostart.py"),
    ("mcu/coremidi.py", "mcu/coremidi.py"),
    ("mcu/midiport.py", "mcu/midiport.py"),
    ("mcu/midiparse.py", "mcu/midiparse.py"),
    ("mcu/winmidi.py", "mcu/winmidi.py"),
    ("mcu/winservice.py", "mcu/winservice.py"),
    ("mcu/test_windows_flow.py", "mcu/test_windows_flow.py"),
    ("mcu/sysdirs.py", "mcu/sysdirs.py"),
    ("mcu/ui.py", "mcu/ui.py"),
    ("mcu/consolename.py", "mcu/consolename.py"),
    ("mcu/mcudevice.py", "mcu/mcudevice.py"),
    ("mcu/test_mcu.py", "mcu/test_mcu.py"),
    ("tools/mcu_sniff.py", "tools/mcu_sniff.py"),
    ("tools/midi_listen.py", "tools/midi_listen.py"),
    ("mcu/winsetup.py", "mcu/winsetup.py"),
    ("mcu/winabout.py", "mcu/winabout.py"),
    ("mcu/setup-app/setup.m", "mcu/setup-app/setup.m"),
    ("mcu/test_events.py", "mcu/test_events.py"),
    ("mcu/wintray.py", "mcu/wintray.py"),
    ("mcu/filelock.py", "mcu/filelock.py"),
    ("mcu/test_winmidi.py", "mcu/test_winmidi.py"),
    ("mcu/test_wintray.py", "mcu/test_wintray.py"),
    ("mcu/cs18bridge.py", "mcu/cs18bridge.py"),
    ("mcu/fp16plug.py", "mcu/fp16plug.py"),
    ("mcu/builtin-plugins.json", "mcu/builtin-plugins.json"),
    ("mcu/songmarkers.py", "mcu/songmarkers.py"),
    ("mcu/test_cs18.py", "mcu/test_cs18.py"),
    ("mcu/testkit.py", "mcu/testkit.py"),
    ("mcu/studiopro-device", "mcu/studiopro-device"),
    ("fakedaw", "fakedaw"),
    ("tools/capture.sh", "tools/capture.sh"),
    ("tools/make_builtin_plugins.py", "tools/make_builtin_plugins.py"),
    ("tools/win_selftest.py", "tools/win_selftest.py"),
    ("tools/make_release.py", "tools/make_release.py"),
    ("tools/make_dmg.py", "tools/make_dmg.py"),
    ("tools/colordemo.py", "tools/colordemo.py"),
    ("tools/fp16_map.py", "tools/fp16_map.py"),
    ("tools/scan_all.py", "tools/scan_all.py"),
    ("tools/ucnet_dump.py", "tools/ucnet_dump.py"),
    ("tools/vst3scan/build.sh", "tools/vst3scan/build.sh"),
    ("tools/vst3scan/vst3scan.cpp", "tools/vst3scan/vst3scan.cpp"),
    ("docs/how-it-works.md", "docs/how-it-works.md"),
    ("docs/how-it-works.ko.md", "docs/how-it-works.ko.md"),
    ("docs/protocol-notes.md", "docs/protocol-notes.md"),
]
SKIP_NAMES = {"__pycache__", ".DS_Store"}
SKIP_SUFFIX = (".log", ".lock", ".pyc", ".old")
TEXT_SUFFIX = (".py", ".m", ".md", ".sh", ".js", ".xml", ".json", ".txt", ".cpp", ".device", ".plist", ".swift")

# values of the author's machine and network that must not appear in a release
PRIVATE = [
    (re.compile(r"\b192\.168\.\d+\.\d+\b"), "LAN address"),
    (re.compile(r"\b100\.\d+\.\d+\.\d+\b"), "address"),
    (re.compile(r"/Users/[A-Za-z0-9_.-]+"), "home folder"),
    (re.compile(r"/Volumes/(?!SoySauce Link)[A-Za-z0-9_][A-Za-z0-9_. -]*"), "disk path"),   # the image's own name is fine
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "e-mail address"),
]
# names of the author's accounts and machines are kept out of the repository: one regular expression per line in
# tools/private-patterns.txt (not part of any release). Without the file only the general patterns above are checked.
_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "private-patterns.txt")
if os.path.exists(_LOCAL):
    for _line in open(_LOCAL, encoding="utf-8").read().splitlines():
        if _line.strip() and not _line.startswith("#"):
            PRIVATE.append((re.compile(_line.strip(), re.I), "machine or account name"))
else:
    print("note: tools/private-patterns.txt not found, account and machine names are not checked")
# the project's own address-like examples and the test fixture are fine
ALLOWED = {
    "fakedaw/test_replay.py": {"LAN address"},                  # hosts inside the cap7 capture
    "tools/ucnet_dump.py": {"LAN address"},
}


def copy_tree(src, dst):
    if os.path.isdir(src):
        for name in sorted(os.listdir(src)):
            if name in SKIP_NAMES or name.endswith(SKIP_SUFFIX):
                continue
            copy_tree(os.path.join(src, name), os.path.join(dst, name))
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def scan(out):
    problems = []
    for base, _, files in os.walk(out):
        for name in files:
            if not name.endswith(TEXT_SUFFIX):
                continue
            path = os.path.join(base, name)
            rel = os.path.relpath(path, out)
            try:
                text = open(path, encoding="utf-8").read()
            except UnicodeDecodeError:
                continue
            for pattern, what in PRIVATE:
                if what in ALLOWED.get(rel, ()):
                    continue
                for m in pattern.finditer(text):
                    line = text.count("\n", 0, m.start()) + 1
                    problems.append("%s:%d  %s  %r" % (rel, line, what, m.group(0)))
    return problems


def build(out_root, version="1.1.0", allow_missing_license=False):
    """Copy the allow list into <out_root>/SoySauceLink-<version> and return that folder. Exits on any problem."""
    missing = [s for s, _ in ALLOW if not os.path.exists(os.path.join(ROOT, s))]
    if missing == ["LICENSE"] and allow_missing_license:
        missing = []
    if missing:
        sys.exit("missing: " + ", ".join(missing) + (" (the license is the owner's decision)" if "LICENSE" in missing else ""))
    out = os.path.join(out_root, "SoySauceLink-%s" % version)
    shutil.rmtree(out, ignore_errors=True)
    for src, dst in ALLOW:
        if os.path.exists(os.path.join(ROOT, src)):
            copy_tree(os.path.join(ROOT, src), os.path.join(out, dst))
    problems = scan(out)
    if problems:
        print("\n".join(problems))
        shutil.rmtree(out, ignore_errors=True)
        sys.exit("%d private values found: nothing was built" % len(problems))
    return out


def main():
    ap = argparse.ArgumentParser(description="Build the GitHub release folder")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--version", default="1.1.0")
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--allow-missing-license", action="store_true", help="for a trial build only")
    args = ap.parse_args()
    out = build(args.out, args.version, args.allow_missing_license)
    files = sum(len(f) for _, _, f in os.walk(out))
    print("%s: %d files" % (out, files))
    if not args.no_zip:
        zpath = out + ".zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for base, _, names in os.walk(out):
                for n in sorted(names):
                    full = os.path.join(base, n)
                    z.write(full, os.path.relpath(full, args.out))
        print(zpath)


if __name__ == "__main__":
    main()
