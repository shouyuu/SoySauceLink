#!/usr/bin/env python3
"""Build the Windows programs with PyInstaller. Run it on Windows (PyInstaller cannot build for Windows elsewhere).

    py -3 tools\\build_windows.py

Needs Python 3.8 or newer and an internet connection for `pip install pyinstaller` the first time.
Result in dist\\windows:
    SoySauceLink.exe        the bridge without a console window (it is inside the setup program too)
    SoySauceLink-Setup.exe  the one file to hand out: install, uninstall, status and self-test, with a menu

The programs are not signed, so Windows SmartScreen says "unknown publisher" the first time (More info > Run anyway).
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "windows")
WORK = os.path.join(ROOT, "dist", "windows-build")
SEP = os.pathsep                                                  # PyInstaller's SRC;DEST separator
MODULES = ("cs18bridge", "fakedaw", "install", "winmidi", "winservice", "sysdirs", "filelock", "midiport", "midiparse",
           "ui", "consolename", "mcudevice", "wintray", "winsetup", "winabout", "buildinfo", "songmarkers", "fp16plug", "fp16_map", "win_selftest", "make_device")


def path(*parts):
    return os.path.join(ROOT, *parts)


def pyinstaller(*args):
    subprocess.run([sys.executable, "-m", "PyInstaller"] + list(args), check=True, cwd=ROOT)


def common():
    flags = ["--noconfirm", "--clean", "--onefile", "--distpath", OUT, "--workpath", WORK, "--specpath", WORK]
    for p in ("mcu", os.path.join("mcu", "studiopro-device"), "fakedaw", "tools"):
        flags += ["--paths", path(p)]
    for m in MODULES:
        flags += ["--hidden-import", m]
    return flags


def icon_file():
    """The window and exe icon (a .ico made from the app icon, with Pillow)."""
    from PIL import Image
    os.makedirs(WORK, exist_ok=True)
    ico = os.path.join(WORK, "app.ico")
    Image.open(path("mcu", "app-assets", "app-icon.png")).convert("RGBA").save(
        ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico


def stamp():
    """mcu/buildinfo.py: which build this is, for the log (the GitHub run number when there is one)."""
    run, sha = os.environ.get("GITHUB_RUN_NUMBER"), (os.environ.get("GITHUB_SHA") or "")[:7]
    build = ("run%s-%s" % (run, sha)) if run else time.strftime("local-%Y%m%d-%H%M")
    with open(path("mcu", "buildinfo.py"), "w", encoding="utf-8") as f:
        f.write('BUILD = "%s"\n' % build)
    return build


def main():
    print("build", stamp())
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "pyinstaller"], check=True)
    try:
        import pystray, PIL  # noqa: F401,E401
    except ImportError:                              # the tray icon
        subprocess.run([sys.executable, "-m", "pip", "install", "pystray", "pillow"], check=True)
    plugins = path("mcu", "builtin-plugins.json") + SEP + "."
    # 1. the bridge: no console window, so nothing flashes at login
    icon = path("mcu", "app-assets", "app-icon.png") + SEP + "."
    ico = icon_file()
    window_icons = ["--add-data", path("mcu", "app-assets", "icon-72.png") + SEP + ".",
                    "--add-data", path("mcu", "app-assets", "icon-144.png") + SEP + ".", "--add-data", ico + SEP + "."]
    pyinstaller(*common(), "--noconsole", "--icon", ico, "--name", "SoySauceLink", "--add-data", plugins, "--add-data", icon,
                "--hidden-import", "pystray._win32", "--collect-submodules", "pystray", path("soysauce.py"))
    # 2. the setup program: the setup window (no console; arguments borrow the caller's), with the bridge, the device files and the license inside
    pyinstaller(*common(), "--noconsole", "--icon", ico, "--name", "SoySauceLink-Setup", *window_icons,
                "--hidden-import", "tkinter", "--hidden-import", "tkinter.messagebox",
                "--add-data", os.path.join(OUT, "SoySauceLink.exe") + SEP + ".",
                "--add-data", path("mcu", "studiopro-device", "surface") + SEP + os.path.join("mcu", "studiopro-device", "surface"),
                "--add-data", plugins, "--add-data", icon,
                "--hidden-import", "pystray._win32", "--collect-submodules", "pystray",
                "--add-data", path("LICENSE") + SEP + ".", "--add-data", path("NOTICE.md") + SEP + ".",
                path("soysauce.py"))
    for name in ("SoySauceLink.exe", "SoySauceLink-Setup.exe"):
        f = os.path.join(OUT, name)
        print("%s  %s" % (f, ("%.1f MB" % (os.path.getsize(f) / 1e6)) if os.path.exists(f) else "MISSING"))


if __name__ == "__main__":
    main()
