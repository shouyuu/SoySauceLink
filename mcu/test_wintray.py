#!/usr/bin/env python3
"""Tests for wintray.py with stand-ins for pystray and Pillow (runs on any computer)."""
import json
import os
import sys
import tempfile
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ui  # noqa: E402
import wintray  # noqa: E402

ok = 0


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


tmp = tempfile.mkdtemp()
status = os.path.join(tmp, "x.status")
check(wintray.read_status(status) is None, "no status file: unavailable")
json.dump({"console": True, "channels": 33, "time": time.time()}, open(status, "w"))
info = wintray.read_status(status)
check("33" in wintray.status_text(info), "connected with the channel count: %s" % wintray.status_text(info))
json.dump({"console": False, "channels": 0, "time": time.time()}, open(status, "w"))
check(wintray.status_text(wintray.read_status(status)) == ui.t("콘솔을 기다리는 중", "Waiting for the console"), "waiting for the console")
json.dump({"console": True, "channels": 3, "time": time.time() - 60}, open(status, "w"))
check(wintray.read_status(status) is None, "an old status (bridge gone) counts as unavailable")

# pystray stand-in: the real one draws the icon; here run() just calls setup like pystray does
events = {"icons": [], "titles": []}


class Icon:
    def __init__(self, name, image, title, menu):
        self.name, self.icon, self.title, self.menu, self.visible = name, image, title, menu, False
        self.stopped = False
        events["last"] = self

    def run(self, setup=None):
        if setup:
            setup(self)

    def update_menu(self):
        events["titles"].append(self.title)

    def stop(self):
        self.visible = False
        self.stopped = True


class MenuItem:
    def __init__(self, text, action, enabled=True):
        self.text, self.action, self.enabled = text, action, enabled


class Menu:
    SEPARATOR = "-"

    def __init__(self, *items):
        self.items = items


sys.modules["pystray"] = types.SimpleNamespace(Icon=Icon, Menu=Menu, MenuItem=MenuItem)
wintray.make_image = lambda connected: "connected" if connected else "waiting"
wintray.POLL = 0.05
json.dump({"console": True, "channels": 5, "time": time.time()}, open(status, "w"))
quit_calls = []
icon = wintray.start(os.path.join(tmp, "x.log"), status, lambda: quit_calls.append(1))
end = time.time() + 2
while time.time() < end and not events["titles"]:
    time.sleep(0.02)
check(icon is not None and icon.icon == "connected" and "5" in icon.title, "the icon shows the connected state and tooltip: %s" % icon.title)
labels = [i.text for i in icon.menu.items if isinstance(i, MenuItem)]
check(len(labels) == 7 and "SoySauce Link" in labels[0] and callable(labels[1]) and "5" in labels[1](None) and wintray.consolename.get() in labels[2],
      "menu: build, status line, console name, open log, open folder, about, quit")
quit_item = icon.menu.items[-1]
quit_item.action(icon, quit_item)
check(icon.stopped and quit_calls == [1], "Quit stops the icon and asks the bridge to leave")

# no pystray: the bridge runs on without an icon
del sys.modules["pystray"]
sys.modules["pystray"] = None
check(wintray.start("a", "b", lambda: None) is None, "without pystray start() returns None and does not raise")
print("\nALL %d CHECKS PASSED" % ok)
