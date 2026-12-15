"""Where things live, on macOS and on Windows.

support_dir: this program's own files (the program copy, its id, status and lock files)
log_dir:     the logs
studio_pro_dir and below: Studio Pro 8's per-user folders

The Windows locations follow Windows conventions; the Studio Pro folder there is %APPDATA%\\Fender\\Studio Pro 8 and
is to be confirmed on a Windows computer (Studio Pro: Help > Open Settings Folder).
"""
import os
import sys


def is_windows():
    return sys.platform == "win32"


def _appdata(name, fallback):
    return os.environ.get(name) or os.path.join(os.path.expanduser("~"), *fallback)


def studio_pro_running():
    """Whether Fender Studio Pro is running (it rewrites its settings files when it quits)."""
    import subprocess
    if is_windows():
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        return "studio pro" in out.lower()
    r = subprocess.run(["pgrep", "-f", r"Studio Pro[^/]*\.app/Contents/MacOS/"], capture_output=True, text=True)
    return bool(r.stdout.strip())


def support_dir():
    if is_windows():
        return os.path.join(_appdata("LOCALAPPDATA", ("AppData", "Local")), "SoySauceLink")
    return os.path.expanduser("~/Library/Application Support/SoySauce Link")


def log_dir():
    if is_windows():
        return os.path.join(support_dir(), "Logs")
    return os.path.expanduser("~/Library/Logs/SoySauce Link")


def studio_pro_dir():
    if is_windows():
        return os.path.join(_appdata("APPDATA", ("AppData", "Roaming")), "Fender", "Studio Pro 8")
    return os.path.expanduser("~/Library/Application Support/Fender/Studio Pro 8")


def studio_one_surface_dirs():
    """Studio One 7's surface data folder(s), if installed: Studio One 7 creates the console's knob layout
    (PreSonus UCNET Remote), which Studio Pro 8 does not have by itself."""
    if is_windows():
        base = _appdata("APPDATA", ("AppData", "Roaming"))
        names = ("Studio One 7", "Studio One 8")
        root = os.path.join(base, "PreSonus")
    else:
        root = os.path.expanduser("~/Library/Application Support/PreSonus")
        names = ("Studio One 7", "Studio One 8")
    return [os.path.join(root, n, "Surface Data[1]") for n in names if os.path.isdir(os.path.join(root, n, "Surface Data[1]"))]


def user_devices_dir():
    return os.path.join(studio_pro_dir(), "User Devices")


def surface_data_dir():
    return os.path.join(studio_pro_dir(), "Surface Data[1]")


def music_devices_file():
    return os.path.join(studio_pro_dir(), "MusicDevices.settings")


def recent_documents_file():
    return os.path.join(studio_pro_dir(), "RecentDocuments.settings")
