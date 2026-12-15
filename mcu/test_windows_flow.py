#!/usr/bin/env python3
"""The Windows install and uninstall flow, run on any computer with the platform, folders and Windows calls faked.
Run twice: from source, and as the packaged .exe (SOY_FROZEN=1: the shipped files are in a bundle folder).

It checks that the right files go to the right Windows-style folders, in the right order, and that uninstall takes
them away. It cannot check what the real Windows calls do: that is tools/win_selftest.py, run on Windows.
"""
import argparse
import filecmp
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import uuid
import xml.dom.minidom  # noqa: F401  (imported before sys.platform is changed: these look at it when they load)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ok = 0


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


os.environ["SOY_NONINTERACTIVE"] = "1"          # never wait for a keypress
PACKED = os.environ.get("SOY_FROZEN") == "1"
tmp = tempfile.mkdtemp()
os.environ.update(APPDATA=os.path.join(tmp, "AppData", "Roaming"), LOCALAPPDATA=os.path.join(tmp, "AppData", "Local"),
                  HOME=tmp, LANG="en_US.UTF-8")
sys.path[:0] = [os.path.join(ROOT, "mcu", "studiopro-device"), os.path.join(ROOT, "mcu"), os.path.join(ROOT, "fakedaw"), ROOT]
sys.platform = "win32"
if PACKED:
    bundle = os.path.join(tmp, "bundle")                          # what PyInstaller unpacks next to the setup program
    shutil.copytree(os.path.join(ROOT, "mcu", "studiopro-device", "surface"), os.path.join(bundle, "mcu", "studiopro-device", "surface"))
    shutil.copytree(os.path.join(ROOT, "tools"), os.path.join(bundle, "tools"), ignore=shutil.ignore_patterns("__pycache__", "vst3scan"))
    with open(os.path.join(bundle, "SoySauceLink.exe"), "wb") as f:
        f.write(b"MZ fake bridge exe")
    sys.frozen, sys._MEIPASS = True, bundle
import sysdirs  # noqa: E402
import winservice  # noqa: E402
import winmidi  # noqa: E402
import install  # noqa: E402

registry, started, said = {}, [], []
winreg = types.ModuleType("winreg")
winreg.HKEY_CURRENT_USER, winreg.REG_SZ, winreg.KEY_SET_VALUE = 1, 1, 2


class Key:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


winreg.CreateKey = lambda root, path: Key()
winreg.OpenKey = lambda root, path, res=0, access=0: Key()
winreg.SetValueEx = lambda k, name, r, t, v: registry.__setitem__(name, v)
winreg.QueryValueEx = lambda k, name: (registry[name], 1) if name in registry else (_ for _ in ()).throw(OSError())
winreg.DeleteValue = lambda k, name: registry.pop(name)
sys.modules["winreg"] = winreg
sys.modules["msvcrt"] = types.SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=lambda *a: None)
winservice.subprocess = types.SimpleNamespace(
    Popen=lambda cmd, **kw: started.append(cmd), run=lambda *a, **k: types.SimpleNamespace(stdout="", returncode=0),
    DEVNULL=subprocess.DEVNULL)
sysdirs.studio_pro_running = lambda: False
install.studio_pro_running = lambda: False

check(sysdirs.studio_pro_dir().endswith(os.path.join("AppData", "Roaming", "Fender", "Studio Pro 8")),
      "the Studio Pro folder is under %APPDATA%")
check(sysdirs.support_dir().endswith(os.path.join("AppData", "Local", "SoySauceLink")), "the program folder is under %LOCALAPPDATA%")
check(sysdirs.log_dir().startswith(sysdirs.support_dir()), "the logs are inside it")

# no loopMIDI ports: install stops and says what to do
winmidi.list_ports = lambda api=None: (["Microsoft GS Wavetable Synth"], [])
try:
    install.main(["install"])
    check(False, "install stops when the loopMIDI ports are missing")
except SystemExit as e:
    check("loopMIDI" in str(e) and "CS18AI to DAW" in str(e) and "CS18AI from DAW" in str(e),
          "without the loopMIDI ports install says which two to create")
check(not os.path.exists(sysdirs.user_devices_dir()), "nothing was written before that check")

# no ports, a person at the keyboard, loopMIDI not installed: install offers winget, the ports are made, install goes on
import ui  # noqa: E402
answers = []
asked = []
state = {"installed": False}


def fake_ask(prompt):
    asked.append(prompt)
    if "loopMIDI" in prompt:                                         # install it now?
        return "y"
    winmidi.list_ports = lambda api=None: (["CS18AI to DAW"], ["CS18AI from DAW"])     # the user made the ports
    return ""                                                        # Enter: check again


ran = []
install.run_visible = lambda cmd: ran.append(cmd) or types.SimpleNamespace(returncode=0)
install.which = lambda name: "C:\\winget.exe"
install.loopmidi_exe = lambda: "C:\\loopMIDI.exe" if ran else None
launched = []
real_popen = install.subprocess.Popen
install.subprocess.Popen = lambda cmd, **kw: launched.append(cmd)
real_run = install.run
install.run = lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout="", stderr="")
ui.interactive = lambda: True
ui.ask = fake_ask
winmidi.list_ports = lambda api=None: ([], [])
os.makedirs(sysdirs.surface_data_dir(), exist_ok=True)
install.main(["install", "--no-device-entry"])
check(len(ran) == 1 and "TobiasErichsen.loopMIDI" in ran[0] and ran[0][0].endswith("winget.exe"), "loopMIDI is installed with winget after yes")
check(launched == [["C:\\loopMIDI.exe"]], "loopMIDI is started so the ports can be made")
check(len(asked) == 2, "it asks once to install and once to check again")
check(os.path.exists(os.path.join(sysdirs.user_devices_dir(), "CS18AI.device")), "after the ports exist the install goes on")
ui.interactive = lambda: False
install.subprocess.Popen = real_popen
install.run = real_run
shutil.rmtree(sysdirs.user_devices_dir(), ignore_errors=True)
winmidi.list_ports = lambda api=None: ([], [])
import webbrowser as _wb  # noqa: E402
opened = []
ran.clear()                                                          # loopMIDI is not installed again
install.which = lambda name: None
install.open_page = lambda url: opened.append(url)
ui.interactive = lambda: True
asked.clear()
ui.ask = lambda prompt: (asked.append(prompt), "y" if "loopMIDI" in prompt and len(asked) == 1 else "q")[1]
try:
    install.main(["install", "--no-device-entry"])
except SystemExit:
    pass
check(opened and "loopmidi" in opened[0], "without winget the download page is opened")
ui.interactive = lambda: False

# a locked bridge .exe (the loader of the one that just stopped, a virus scanner): the copy tries again
if PACKED:
    real_shutil, failures = winservice.shutil, []

    class FlakyShutil:
        def __getattr__(self, name):
            return getattr(real_shutil, name)

        def copyfile(self, src, dst):
            if dst.endswith("SoySauceLink.exe") and len(failures) < 2:
                failures.append(dst)
                raise PermissionError(13, "Permission denied", dst)
            return real_shutil.copyfile(src, dst)
    winservice.shutil = FlakyShutil()
    real_sleep = winservice.time.sleep
    winservice.time.sleep = lambda x: None

# with the ports: a full install
started.clear()                                                      # the scenarios above started it too
winmidi.list_ports = lambda api=None: (["CS18AI to DAW"], ["CS18AI from DAW"])
os.makedirs(sysdirs.surface_data_dir(), exist_ok=True)
winmidi.list_ports = lambda api=None: (["CS18AI to DAW"], ["CS18AI from DAW"])
install.main(["install"])
devices = sysdirs.user_devices_dir()
check(all(filecmp.cmp(os.path.join(install.SURFACE_SRC, n), os.path.join(devices, n), shallow=False) for n in install.DEVICE_FILES),
      "the 4 device files are in Studio Pro's User Devices folder")
check(os.path.exists(os.path.join(sysdirs.surface_data_dir(), install.MAPPING)), "the knob mapping is written")
app = os.path.join(sysdirs.support_dir(), "app", "mcu")
if PACKED:
    check(open(os.path.join(sysdirs.support_dir(), "app", "SoySauceLink.exe"), "rb").read() == b"MZ fake bridge exe",
          "the bridge .exe from inside the setup program is copied")
    check(os.path.exists(os.path.join(sysdirs.support_dir(), "SoySauceLink-Setup.exe")), "the setup program keeps a copy of itself for uninstall")
    value = registry.get("SoySauce Link", "")
    check(value == '"%s" --wait --log "%s"' % (os.path.join(sysdirs.support_dir(), "app", "SoySauceLink.exe"), winservice.log_file()),
          "the Run key starts the bridge .exe: %s" % value[-70:])
    bat = open(os.path.join(sysdirs.support_dir(), "Uninstall SoySauce Link.bat")).read()
    check("SoySauceLink-Setup.exe" in bat and "uninstall" in bat, "the double-click uninstaller runs the setup copy")
else:
    check(all(os.path.exists(os.path.join(app, f)) for f in ("cs18bridge.py", "winmidi.py", "midiport.py", "sysdirs.py", "filelock.py",
                                                             "builtin-plugins.json", "winservice.py")),
          "the program, with the Windows modules and the built-in plug-in list, is copied")
    check(os.path.exists(os.path.join(sysdirs.support_dir(), "app", "install.py")), "a copy of the installer is kept for uninstall")
    value = registry.get("SoySauce Link", "")
    check("pythonw" in value.lower() or "python" in value.lower(), "the Run key holds the start command")
    check(value.endswith('--wait --log "%s"' % winservice.log_file()) and "cs18bridge.py" in value, "...with --wait and the log path: %s" % value[-60:])
check(len(started) == 1 and started[0] == value, "the bridge is started once, with the same command")
if PACKED:
    winservice.shutil = real_shutil
    winservice.time.sleep = real_sleep
    check(len(failures) == 2 and os.path.exists(os.path.join(sysdirs.support_dir(), "app", "SoySauceLink.exe")),
          "a locked bridge .exe is retried and the copy goes through")
check(os.path.exists(os.path.join(sysdirs.support_dir(), "Uninstall SoySauce Link.bat")), "a double-click uninstaller is made")

# the stop file and the lock file names are the ones the bridge uses
import cs18bridge  # noqa: E402
check(winservice.stop_file() == os.path.join(cs18bridge.LOCK_DIR, "CS18AI.stop"), "the stop file is where the bridge looks for it")
check(winservice.lock_file() == os.path.join(cs18bridge.LOCK_DIR, "CS18AI.lock"), "the lock file is where the bridge writes its process id")

# uninstall
if PACKED:                                                         # run by the setup copy that lives in the program folder
    setup_copy = os.path.join(sysdirs.support_dir(), "SoySauceLink-Setup.exe")
    sys.executable = setup_copy
    delayed = []
    install.subprocess = types.SimpleNamespace(Popen=lambda cmd, **kw: delayed.append(cmd), run=subprocess.run)
install.main(["uninstall", "--yes"])
if PACKED:
    check(os.path.exists(setup_copy) and not os.path.exists(os.path.join(sysdirs.support_dir(), "app")),
          "the running setup copy stays and everything else in its folder goes")
    check(len(delayed) == 1 and "rmdir" in delayed[0], "the folder itself is removed after the setup program has ended")
    shutil.rmtree(sysdirs.support_dir(), ignore_errors=True)
check(not os.path.exists(os.path.join(devices, "CS18AI.device")), "uninstall removes the device files")
check(not os.path.exists(os.path.join(sysdirs.surface_data_dir(), install.MAPPING)), "...and the knob mapping")
check("SoySauce Link" not in registry, "...and the Run key")
if not PACKED:
    check(not os.path.exists(sysdirs.support_dir()), "...and the program folder and logs")
shutil.rmtree(tmp, ignore_errors=True)
print("\nALL %d CHECKS PASSED" % ok)
if not PACKED:
    print("\n--- as the packaged .exe")
    r = subprocess.run([sys.executable, os.path.abspath(__file__)], env=dict(os.environ, SOY_FROZEN="1"))
    sys.exit(r.returncode)
