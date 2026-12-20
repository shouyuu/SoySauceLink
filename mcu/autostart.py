#!/usr/bin/env python3
"""Start cs18bridge.py at login (a LaunchAgent of the current user, no sudo).

    python3 autostart.py install | uninstall | restart | status

install copies the bridge to the internal disk and runs that copy, so run it again after
changing the code. The bridge runs as a child of "SoySauce Link.app" (the menu bar app, built
from app.m into ~/Applications), which is what
macOS asks about: local network, and removable volumes for songs on an external disk.
"""
import hashlib
import json
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time

LABEL = "online.soysaucestudio.link"
HERE = os.path.dirname(os.path.abspath(__file__))
PLIST = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % LABEL)
PROJECT = os.path.dirname(HERE)
# A copy on the internal disk: macOS does not let an agent's Python open scripts on a removable disk.
SUPPORT = os.path.expanduser("~/Library/Application Support/SoySauce Link")
APP = os.path.join(SUPPORT, "app")                  # the copied code
BUNDLE = os.path.expanduser("~/Applications/SoySauce Link.app")     # where it can be opened again
LAUNCHER = os.path.join(BUNDLE, "Contents", "MacOS", "SoySauceLink")
LOGS = os.path.expanduser("~/Library/Logs/SoySauce Link")
OUTPUT = os.path.join(LOGS, "agent.log")            # start-up errors, events
LOG = os.path.join(LOGS, "cs18bridge.log")
STATUS = os.path.join(SUPPORT, "CS18AI.status")     # the bridge's connections, for the menu bar
ICONS = os.path.join(SUPPORT, "icons")             # menu bar icons, outside the signed app
MENU_ICONS = ["menu-%s%s.png" % (state, scale) for state in ("on", "waiting", "off-dark", "off-light")
              for scale in ("", "@2x")]
FILES = ("mcu/cs18bridge.py", "mcu/coremidi.py", "mcu/songmarkers.py", "mcu/fp16plug.py",
         "mcu/midiport.py", "mcu/midiparse.py", "mcu/winmidi.py", "mcu/winservice.py", "mcu/sysdirs.py", "mcu/filelock.py", "mcu/ui.py", "mcu/wintray.py", "mcu/consolename.py", "mcu/mcudevice.py",
         "mcu/studiopro-device/make_device.py", "fakedaw/fakedaw.py",
         "tools/fp16_map.py",                        # the menu bar app adds Studio Pro's files with these
         "mcu/studiopro-device/surface/CS18AI.device", "mcu/studiopro-device/surface/CS18AI.surface.xml",
         "mcu/studiopro-device/surface/CS18AIComponent.js", "mcu/studiopro-device/surface/CS18AIDevice.js",
         "mcu/builtin-plugins.json",                 # Studio Pro's own plug-in names
         "install.py", "mcu/autostart.py")           # the last two let the installed copy uninstall itself
OPTIONAL = ("captures/plugin-names.json",)          # names of this computer's plug-ins
# the permission windows in the system's language (English is in Info.plist)
PERMISSION_TEXT = {
    "ko": ("SoySauce Link가 네트워크의 콘솔과 통신합니다.", "SoySauce Link가 이 디스크의 곡에서 마커를 읽습니다."),
    "ja": ("SoySauce Link がネットワーク上のコンソールと通信します。",
           "SoySauce Link がこのディスクの曲からマーカーを読み込みます。"),
}


def bundle_info():
    return {
        "CFBundleIdentifier": LABEL,
        "CFBundleName": "SoySauce Link",
        "CFBundleExecutable": "SoySauceLink",
        "CFBundleIconFile": "AppIcon",
        "CFBundleDevelopmentRegion": "en",
        "CFBundleLocalizations": ["en", "ko", "ja"],
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.1.1",
        "LSUIElement": True,                        # menu bar only, no Dock icon
        "NSLocalNetworkUsageDescription": "SoySauce Link talks to the console on your network.",
        "NSRemovableVolumesUsageDescription": "SoySauce Link reads markers from songs on this disk.",
        "SSLArguments": ["-u", os.path.join(APP, "mcu", "cs18bridge.py"), "--wait", "--log", LOG],
        "SSLOutput": OUTPUT,
        "SSLStatus": STATUS,
        "SSLSettings": os.path.join(SUPPORT, "settings.json"),      # the name shown on the console (mcu/consolename.py)
        "SSLLog": LOG,
        "SSLIcons": ICONS,
    }


def bundle_sources():
    return [os.path.join(HERE, "app.m"), os.path.join(HERE, "app-assets", "AppIcon.icns")]


def bundle_stamp():
    h = hashlib.sha256(json.dumps([bundle_info(), PERMISSION_TEXT], sort_keys=True).encode())
    for path in bundle_sources():
        with open(path, "rb") as f:
            h.update(f.read())
    return h.hexdigest()


def bundle_outdated():
    try:
        with open(os.path.join(BUNDLE, "Contents", "Resources", "stamp")) as f:
            return f.read() != bundle_stamp() or not os.path.exists(LAUNCHER)
    except OSError:
        return True


def build_bundle():
    """Build the app unless it is already what the sources give: a rebuilt program is a new
    program to macOS, which would ask for the permissions again."""
    if not bundle_outdated():
        return False
    resources = os.path.join(BUNDLE, "Contents", "Resources")
    shutil.rmtree(BUNDLE, ignore_errors=True)
    os.makedirs(os.path.dirname(LAUNCHER))
    os.makedirs(resources)
    subprocess.run(["/usr/bin/clang", "-fobjc-arc", "-O2", "-Wall", "-Wno-deprecated-declarations",
                    "-framework", "Cocoa", "-o", LAUNCHER, os.path.join(HERE, "app.m")], check=True)
    shutil.copyfile(os.path.join(HERE, "app-assets", "AppIcon.icns"), os.path.join(resources, "AppIcon.icns"))
    for language, (network, volumes) in PERMISSION_TEXT.items():
        os.makedirs(os.path.join(resources, language + ".lproj"))
        with open(os.path.join(resources, language + ".lproj", "InfoPlist.strings"), "w", encoding="utf-8") as f:
            f.write('"NSLocalNetworkUsageDescription" = "%s";\n"NSRemovableVolumesUsageDescription" = "%s";\n'
                    % (network, volumes))
    with open(os.path.join(BUNDLE, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump(bundle_info(), f)
    with open(os.path.join(resources, "stamp"), "w") as f:
        f.write(bundle_stamp())
    subprocess.run(["codesign", "--force", "--sign", "-", BUNDLE], check=True, capture_output=True)
    return True


def agent():
    return {
        "Label": LABEL,
        "ProgramArguments": [LAUNCHER],
        "AssociatedBundleIdentifiers": [LABEL],     # listed as the app in Login Items
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},     # back after a crash, not after Quit
        "ThrottleInterval": 10,
        "ProcessType": "Interactive",               # not throttled like a background job
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": OUTPUT,
        "StandardErrorPath": OUTPUT,
    }


def sources():
    return [f for f in FILES + OPTIONAL if f in FILES or os.path.exists(os.path.join(PROJECT, f))]


def outdated():
    """The files whose installed copy differs from the source."""
    def read(path):
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError:
            return None
    return [f for f in sources() if read(os.path.join(PROJECT, f)) != read(os.path.join(APP, f))]


def copy_app():
    shutil.rmtree(APP, ignore_errors=True)
    for f in sources():
        os.makedirs(os.path.dirname(os.path.join(APP, f)), exist_ok=True)
        shutil.copyfile(os.path.join(PROJECT, f), os.path.join(APP, f))


def launchctl(*args):
    return subprocess.run(("launchctl",) + args, capture_output=True, text=True)


def domain():
    return "gui/%d" % os.getuid()


def loaded():
    return launchctl("print", "%s/%s" % (domain(), LABEL)).returncode == 0


def running_apps():
    """Process ids of the menu bar app, however it was started (launchd, or opened from the Finder)."""
    r = subprocess.run(["pgrep", "-f", "SoySauce Link.app/Contents/MacOS/SoySauceLink$"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def stop():
    if loaded():
        launchctl("bootout", "%s/%s" % (domain(), LABEL))
        for _ in range(50):                         # bootout returns before the job is gone
            if not loaded():
                break
            time.sleep(0.1)
    # a copy that launchd does not manage would stay, and the new one would leave because one is there already
    for pid in running_apps():
        try:
            os.kill(pid, signal.SIGTERM)            # the app stops its bridge, which says goodbye to the console
        except OSError:
            pass
    for _ in range(60):
        if not running_apps():
            break
        time.sleep(0.1)


def install():
    if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode:
        sys.exit("Apple's Python is missing: run xcode-select --install first")
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    stop()
    build_bundle()
    os.makedirs(ICONS, exist_ok=True)
    for f in MENU_ICONS:
        shutil.copyfile(os.path.join(HERE, "app-assets", f), os.path.join(ICONS, f))
    copy_app()
    with open(PLIST, "wb") as f:
        plistlib.dump(agent(), f)
    done = launchctl("bootstrap", domain(), PLIST)
    if done.returncode:
        sys.exit("launchctl bootstrap failed: %s" % done.stderr.strip())
    print("installed: %s\nprogram: %s\nlog: %s" % (PLIST, APP, LOG))


def uninstall():
    stop()
    if os.path.exists(PLIST):
        os.remove(PLIST)
    shutil.rmtree(APP, ignore_errors=True)
    shutil.rmtree(BUNDLE, ignore_errors=True)
    print("removed: %s, %s and %s (logs stay in %s)" % (PLIST, APP, BUNDLE, LOGS))


def restart():
    done = launchctl("kickstart", "-k", "%s/%s" % (domain(), LABEL))
    if done.returncode:
        sys.exit("not installed or not loaded: %s" % done.stderr.strip())
    print("restarted")


def status():
    if os.path.isdir(BUNDLE) and bundle_outdated():
        print("the app differs from the source: run install")
    if os.path.isdir(APP) and outdated():
        print("the installed copy differs from the source (%s): run install" % ", ".join(outdated()))
    info = launchctl("print", "%s/%s" % (domain(), LABEL))
    if info.returncode:
        print("not loaded")
        return
    wanted = ("state =", "pid =", "runs =", "last exit code =")
    for line in info.stdout.splitlines():
        if line.strip().startswith(wanted) and line.startswith("\t") and not line.startswith("\t\t"):
            print(line.strip())


if __name__ == "__main__":
    commands = {"install": install, "uninstall": uninstall, "restart": restart, "status": status}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__.strip())
    commands[sys.argv[1]]()
