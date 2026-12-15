"""The notification-area (system tray) icon of the Windows bridge: its state, the log, and Quit.

pystray draws it and Pillow makes the picture from the app icon. Without them (or on any failure) the bridge simply
runs without an icon: start() never raises.
"""
import json
import os
import subprocess
import sys
import threading
import time

import consolename
import sysdirs
import ui

POLL = 2.0
DOT_CONNECTED = (46, 204, 113, 255)
DOT_WAITING = (240, 170, 40, 255)


def read_status(path):
    """The bridge writes {"console": bool, "channels": n, "time": t} every second. None when it is not running."""
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
        return info if time.time() - info.get("time", 0) < 5 else None
    except (OSError, ValueError):
        return None


def status_text(info):
    t = ui.t
    if info is None:
        return t("브리지 상태를 읽을 수 없음", "Bridge status unavailable")
    if info.get("console"):
        return t("콘솔 연결됨, 채널 %d개" % info.get("channels", 0), "Console connected, %d channels" % info.get("channels", 0))
    return t("콘솔을 기다리는 중", "Waiting for the console")


def icon_path():
    base = getattr(sys, "_MEIPASS", None) or os.path.join(os.path.dirname(os.path.abspath(__file__)))
    for p in (os.path.join(base, "app-icon.png"), os.path.join(base, "app-assets", "app-icon.png"),
              os.path.join(base, "mcu", "app-assets", "app-icon.png")):
        if os.path.exists(p):
            return p
    return None


def make_image(connected):
    from PIL import Image, ImageDraw
    path = icon_path()
    img = (Image.open(path).convert("RGBA").resize((64, 64), Image.LANCZOS) if path
           else Image.new("RGBA", (64, 64), (60, 40, 30, 255)))
    d = ImageDraw.Draw(img)
    d.ellipse((38, 38, 62, 62), fill=(255, 255, 255, 255))                      # a ring so the dot shows on any icon
    d.ellipse((42, 42, 58, 58), fill=DOT_CONNECTED if connected else DOT_WAITING)
    return img


def start(log_path, status_path, on_quit):
    """Show the icon in a background thread. on_quit() runs when the user chooses Quit."""
    try:
        import pystray
        t = ui.t
        state = {"info": None}

        def quit_(icon, item):
            icon.stop()
            on_quit()

        def open_log(icon, item):
            if os.path.exists(log_path):
                os.startfile(log_path)

        def open_folder(icon, item):
            os.startfile(os.path.dirname(log_path))

        def open_about(icon, item):
            """The information window is tkinter: its own process, started from the setup program kept next to the program."""
            setup = os.path.join(sysdirs.support_dir(), "SoySauceLink-Setup.exe")
            if getattr(sys, "frozen", False) and os.path.exists(setup):
                command = [setup, "--about"]
            else:
                root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                command = [sys.executable, os.path.join(root, "soysauce.py"), "--about"]
            subprocess.Popen(command, close_fds=True)

        menu = pystray.Menu(
            pystray.MenuItem(lambda item: status_text(state["info"]), None, enabled=False),
            pystray.MenuItem(t("콘솔 표시 이름: ", "On the console: ") + consolename.get(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("로그 열기", "Open log"), open_log),
            pystray.MenuItem(t("로그 폴더 열기", "Open log folder"), open_folder),
            pystray.MenuItem(t("SoySauce Link 정보", "About SoySauce Link"), open_about),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("종료", "Quit"), quit_))
        try:
            import buildinfo
            build = buildinfo.BUILD
        except ImportError:
            build = "source"
        menu = pystray.Menu(pystray.MenuItem("SoySauce Link " + build, None, enabled=False), *menu.items)
        icon = pystray.Icon("SoySauceLink", make_image(False), "SoySauce Link", menu)

        def poll(icon):
            icon.visible = True
            shown = None
            while icon.visible:
                info = read_status(status_path)
                state["info"] = info
                key = (info is not None and bool(info.get("console")), status_text(info))
                if key != shown:
                    shown = key
                    icon.icon = make_image(key[0])
                    icon.title = "SoySauce Link: " + key[1]
                    icon.update_menu()
                time.sleep(POLL)

        threading.Thread(target=icon.run, kwargs={"setup": poll}, name="tray", daemon=True).start()
        return icon
    except Exception as e:                            # no pystray, no Pillow, no desktop: run without the icon
        print("tray icon unavailable: %r" % e, flush=True)
        return None
