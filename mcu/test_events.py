#!/usr/bin/env python3
"""Tests for the event stream the setup windows read (install.py <command> --json)."""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = 0


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


# the DAW chosen on this computer must not decide what the tests see: every child gets an empty home
_home = tempfile.mkdtemp(prefix="soy_events_")
os.environ.update(HOME=_home, APPDATA=_home, LOCALAPPDATA=_home)


def events(*args, env=None):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "install.py")] + list(args) + ["--json"], capture_output=True, text=True,
                       env=dict(os.environ, SOY_NONINTERACTIVE="1", **(env or {})), stdin=subprocess.DEVNULL, timeout=60)
    lines = [json.loads(line) for line in r.stdout.splitlines()]          # every line must be JSON
    return lines, r


lines, r = events("install", "--dry-run", "--no-device-entry")
kinds = [e["t"] for e in lines]
check(kinds[-1] == "result" and lines[-1]["code"] == 0, "install ends with a result event, code 0")
steps = [e for e in lines if e["t"] == "step"]
check([(e["i"], e["n"]) for e in steps] == [(1, 4), (2, 4), (3, 4), (4, 4)], "four steps in order")
check(kinds.count("done") == 4 and all(kinds[i + 1] == "done" for i, k in enumerate(kinds) if k == "step"), "every step is followed by its result")
check(all(set(e) >= {"t"} for e in lines) and r.stderr == "", "nothing but events on stdout, nothing on stderr")

lines, r = events("status")
check(lines[0]["t"] == "state" and isinstance(lines[0]["installed"], bool), "status starts with the installed state")

lines, r = events("check")
check(lines[-1]["t"] == "result" and any(e["t"] == "line" and e.get("id") for e in lines), "check lists the checks with ids")

lines, r = events("install", "--devices-dir", "/nonexistent-soy/x", "--no-device-entry", "--surface-data", "/nonexistent-soy/y", "--dry-run")
check(lines[-1]["t"] == "result", "a dry run into a missing folder still ends with a result")

# a failed check is an error event, and nothing is asked
env = {"SOY_FAKE_STUDIO_PRO": "1"}
code = r"""
import sys, json
sys.path.insert(0, %r); sys.path.insert(0, %r)
import install, ui
install.studio_pro_running = lambda: True
ui.use_events()
sys.exit(ui.guarded(install.main, ["install"]))
""" % (ROOT, os.path.join(ROOT, "mcu"))
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
lines = [json.loads(line) for line in r.stdout.splitlines()]
check(any(e["t"] == "line" and e["state"] == "bad" and e["id"] == "studio_pro" for e in lines), "Studio Pro running is a bad line with its id")
check(lines[-2]["t"] == "error" and lines[-1] == {"code": 1, "t": "result"}, "...then an error and result 1, without waiting for an answer")
# the name the console's DAW list shows: a default per system, a name of one's own, stored in the support folder
import tempfile
home = tempfile.mkdtemp()
code = """
import sys
sys.path.insert(0, %r); sys.path.insert(0, %r)
import consolename
print(consolename.get())
print(consolename.save("  Studio \\t two  "))
print(consolename.get())
print(consolename.save("x" * 80)[:3], len(consolename.get()))
print(consolename.save(""))
print(consolename.get())
print(repr(consolename.clean("a\\nb\\x00c")))
""" % (os.path.join(ROOT, "mcu"), ROOT)
env = dict(os.environ, HOME=home, APPDATA=home, LOCALAPPDATA=home)       # never touch the real settings
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
out = r.stdout.splitlines()
default = "SoySauce Windows" if sys.platform == "win32" else "SoySauce Mac"
check(out[0] == default, "the default name tells the system: %s" % out[0])
check(out[1] == "Studio two" and out[2] == "Studio two", "a name of one's own is cleaned and remembered: %s" % out[2])
check(out[3] == "xxx 30", "a very long name is cut to 30 letters")
check(out[4] == default and out[5] == default, "an empty name goes back to the default")
check(out[6] == "'a b c'", "control characters become spaces")

# install --name stores it (into temporary folders only), and status reports it
tmp_dirs = [os.path.join(home, d) for d in ("devices", "surface", "music.settings")]
r = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "install", "--no-service", "--no-device-entry", "--name", "Laptop",
                    "--devices-dir", tmp_dirs[0], "--surface-data", tmp_dirs[1], "--music-devices", tmp_dirs[2], "--json"],
                   capture_output=True, text=True, env=dict(env, SOY_NONINTERACTIVE="1"), stdin=subprocess.DEVNULL, timeout=60)
lines = [json.loads(line) for line in r.stdout.splitlines()]
check(lines[-1] == {"code": 0, "t": "result"}, "install --name runs through")
left = [e for e in lines if e["t"] == "numbered"]
check(left and any("Laptop" in item for item in left[0]["items"]), "the remaining tasks name the entry to choose on the console")
r = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "status", "--json", "--devices-dir", tmp_dirs[0], "--surface-data", tmp_dirs[1], "--music-devices", tmp_dirs[2]],
                   capture_output=True, text=True, env=dict(env, SOY_NONINTERACTIVE="1"), stdin=subprocess.DEVNULL, timeout=60)
state = json.loads(r.stdout.splitlines()[0])
check(state["t"] == "state" and state["name"] == "Laptop" and state["default_name"] == default, "status reports the name and the default")
# choosing LUNA: the Studio Pro steps are skipped, the setting is kept and the bridge's default follows
if sys.platform == "win32":
    r = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "install", "--daw", "mcu", "--no-service", "--json"],
                       capture_output=True, text=True, env=dict(env, SOY_NONINTERACTIVE="1"), stdin=subprocess.DEVNULL, timeout=60)
    lines = [json.loads(line) for line in r.stdout.splitlines()]
    check(any(e["t"] == "error" for e in lines) and lines[-1]["code"] != 0, "LUNA is refused on Windows")
else:
    r = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "install", "--daw", "mcu", "--mcu-units", "4", "--no-service",
                        "--name", "SoySauce Mac", "--json"], capture_output=True, text=True,
                       env=dict(env, SOY_NONINTERACTIVE="1"), stdin=subprocess.DEVNULL, timeout=60)
    lines = [json.loads(line) for line in r.stdout.splitlines()]
    states = [e["state"] for e in lines if e["t"] == "done"]
    check(lines[-1] == {"code": 0, "t": "result"} and states == ["skip", "skip", "skip", "skip"], "for LUNA no Studio Pro file is touched")
    left = [e for e in lines if e["t"] == "numbered"][0]["items"]
    check(any("SoySauce MCU 4" in item for item in left) and any("SoySauce LUNA" in item for item in left),
          "the remaining tasks name the four surfaces and the console entry (a default name follows the DAW)")
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import consolename as c; print(c.daw(), c.units(), c.get()); c.save_daw('studiopro'); print(c.daw(), c.get())" % os.path.join(ROOT, "mcu")],
                       capture_output=True, text=True, env=env, timeout=60)
    check(r.stdout.splitlines() == ["mcu 4 SoySauce LUNA", "studiopro SoySauce Mac" if sys.platform != "win32" else "studiopro SoySauce Windows"],
          "the choice is stored and switching back restores the Studio Pro defaults: %s" % r.stdout.split())
print("\nALL %d CHECKS PASSED" % ok)
