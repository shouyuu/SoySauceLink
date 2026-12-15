"""Run the bridge at login on Windows, without administrator rights: the current user's Run key.

    start / stop / install_program / register / unregister / status

The bridge is copied to %LOCALAPPDATA%\\SoySauceLink\\app and started with pythonw.exe (no console window) when the
user logs in. Stopping asks it to leave by putting a stop file in its folder, so it tells the console goodbye;
only if it does not leave in a few seconds is the process ended.
"""
import os
import re
import shutil
import subprocess
import sys
import time

import sysdirs

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "SoySauce Link"
PORT = "CS18AI"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def app_dir():
    return os.path.join(sysdirs.support_dir(), "app")


def log_file():
    return os.path.join(sysdirs.log_dir(), "cs18bridge.log")


FROZEN = getattr(sys, "frozen", False)             # running as the .exe built by tools/build_windows.py
BRIDGE_EXE = "SoySauceLink.exe"                     # the bridge without a console window, inside the setup .exe
SETUP_EXE = "SoySauceLink-Setup.exe"


def interpreter():
    """pythonw.exe next to the running python.exe if there is one: no console window."""
    if FROZEN:
        return os.path.join(app_dir(), BRIDGE_EXE)
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return pyw if os.path.exists(pyw) else exe


def command(python=None, app=None, log=None):
    """The command line of the bridge as the Run key and the starter use it."""
    if FROZEN:
        return '"%s" --wait --log "%s"' % (python or interpreter(), log or log_file())
    return '"%s" -u "%s" --wait --log "%s"' % (
        python or interpreter(), os.path.join(app or app_dir(), "mcu", "cs18bridge.py"), log or log_file())


def _safe(name):
    return re.sub(r"\W+", "_", name)


def lock_file():
    return os.path.join(sysdirs.support_dir(), "%s.lock" % _safe(PORT))


def stop_file():
    return os.path.join(sysdirs.support_dir(), "%s.stop" % _safe(PORT))


def status_file():
    return os.path.join(sysdirs.support_dir(), "%s.status" % _safe(PORT))


def program_files(project):
    import autostart
    return [f for f in autostart.FILES + autostart.OPTIONAL if f in autostart.FILES or os.path.exists(os.path.join(project, f))]


def install_program(project):
    """Copy the program to the support folder; returns the folder. As an .exe: the bridge .exe that is inside the
    setup .exe, and a copy of the setup .exe for uninstalling."""
    dest = app_dir()
    shutil.rmtree(dest, ignore_errors=True)
    if FROZEN:
        os.makedirs(dest, exist_ok=True)
        replace_file(os.path.join(project, BRIDGE_EXE), os.path.join(dest, BRIDGE_EXE))
        if os.path.abspath(sys.executable).lower() != os.path.abspath(os.path.join(sysdirs.support_dir(), SETUP_EXE)).lower():
            replace_file(sys.executable, os.path.join(sysdirs.support_dir(), SETUP_EXE))
        os.makedirs(sysdirs.log_dir(), exist_ok=True)
        return dest
    for f in program_files(project):
        target = os.path.join(dest, *f.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(project, *f.split("/")), target)
    os.makedirs(sysdirs.log_dir(), exist_ok=True)
    return dest


def register():
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())


def unregister():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
    except OSError:
        pass


def registered():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, VALUE)[0]
    except OSError:
        return None


def pid():
    """The process id the running bridge wrote into its lock file, or None."""
    try:
        text = open(lock_file(), encoding="utf-8", errors="replace").read().strip("\0 \r\n")
        return int(text) if text.isdigit() else None
    except OSError:
        return None


def running():
    p = pid()
    if not p:
        return False
    out = subprocess.run(["tasklist", "/FI", "PID eq %d" % p, "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return ('"%d"' % p) in out


def start():
    if running():
        return False
    subprocess.Popen(command(), creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def image_running():
    """Is any process running the bridge .exe? A one-file .exe is two processes of the same file: the one whose id
    is in the lock file, and the loader around it, which can outlive it for a moment and keeps the file locked."""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % BRIDGE_EXE, "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return BRIDGE_EXE.lower() in out.lower()


def kill_image():
    subprocess.run(["taskkill", "/F", "/T", "/IM", BRIDGE_EXE], capture_output=True)


def stop(wait=6.0):
    """Ask the bridge to leave; end it if it has not left after wait seconds. Returns when its files can be replaced."""
    if running():
        p = pid()
        os.makedirs(sysdirs.support_dir(), exist_ok=True)
        open(stop_file(), "w").close()
        end = time.time() + wait
        while time.time() < end and running():
            time.sleep(0.2)
        if running():
            subprocess.run(["taskkill", "/PID", str(p), "/T", "/F"], capture_output=True)
        try:
            os.remove(stop_file())
        except OSError:
            pass
    if FROZEN and image_running():
        end = time.time() + 3.0
        while time.time() < end and image_running():
            time.sleep(0.2)
        if image_running():
            kill_image()
            end = time.time() + 3.0
            while time.time() < end and image_running():
                time.sleep(0.2)


def replace_file(src, dst):
    """Copy over a file that a program that has just ended (or a virus scanner) may still hold: try again for a while,
    end stragglers, and move the old file aside (Windows lets a running .exe be renamed, not overwritten)."""
    last = None
    for attempt in range(30):
        try:
            if os.path.exists(dst):
                try:
                    os.replace(dst, dst + ".old")
                except OSError:
                    pass
            shutil.copyfile(src, dst)
            try:
                os.remove(dst + ".old")
            except OSError:
                pass
            return
        except PermissionError as e:
            last = e
            if attempt == 5 and FROZEN:
                kill_image()
            time.sleep(0.4)
    raise last


def write_uninstaller(project_script):
    """A double-click .bat in the support folder that runs this program's uninstall."""
    path = os.path.join(sysdirs.support_dir(), "Uninstall SoySauce Link.bat")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        if FROZEN:
            f.write('@echo off\n"%s" uninstall\npause\n' % os.path.join(sysdirs.support_dir(), SETUP_EXE))
        else:
            f.write('@echo off\n"%s" "%s" uninstall\npause\n' % (sys.executable, project_script))
    return path


def status():
    r = registered()
    print("%-22s %s" % ("starts at login", "yes" if r else "no"))
    print("%-22s %s" % ("running", "yes (pid %s)" % pid() if running() else "no"))
    print("%-22s %s" % ("program copy", app_dir() if os.path.isdir(app_dir()) else "missing"))
    try:
        print("%-22s %s" % ("status file", open(status_file(), encoding="utf-8").read().strip()))
    except OSError:
        pass
