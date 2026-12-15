"""Plug-ins on the console through a second FaderPort 16 that stays in plug-in mode.

The mixer FaderPort never changes mode. This one only shows the inserts of the channel
selected in the DAW (overview) or the mapped parameters of one plug-in (edit view):
  overview   strip line 0 = channel name (strip 1), line 1 = insert name; Select opens it
  edit view  line 1 = button parameter, line 2 = fader parameter, line 3 = value text,
             fader = value, Select LED = button state, strip 16 line 0 = "Page n/m"
Strip N is console knob p(N-1), Select 1-9 are p16-p24 (see tools/fp16_map.py).

All methods except on_console_pv / on_console_pe / on_midi run on the bridge's worker thread.
"""
import json
import os
import re
import threading
import time

import fakedaw as fd
import sysdirs

HERE = os.path.dirname(os.path.abspath(__file__))
SURFACE_DATA = sysdirs.surface_data_dir()
NAMES = os.path.join(HERE, "..", "captures", "plugin-names.json")      # this computer's own plug-ins (optional)
BUILTIN = os.path.join(HERE, "builtin-plugins.json")                    # Studio Pro's own plug-ins, shipped

BYPASS, PLUG = 0x03, 0x2B
SELECT = [0x18 + i for i in range(8)] + [0x07] + [0x21 + i for i in range(7)]
TOUCH = [0x68 + i for i in range(16)]
SYSEX = b"\xF0\x00\x01\x06\x16"
FADERS, KNOBS = 16, 25          # p0..p15 = faders, p16..p24 = Select buttons
QUIET = 0.15                    # the DAW has finished redrawing
HOLD = 1.0                      # seconds the console owns a knob after moving it


def squash(text):
    return "".join(text.split()).lower()


def abbreviates(short, full):
    """True if the DAW's shortened text can stand for the full one."""
    a, b = squash(short.replace("..", "")), squash(full)
    if not a or not b or a[0] != b[0]:
        return False
    rest = iter(b)
    return all(ch in rest for ch in a)


def load_plugin_names():
    """{plug-in name: class ID}: Studio Pro's built-in plug-ins, then the FaderPort mappings, then the optional list
    of this computer's plug-ins."""
    names = {}
    if os.environ.get("CS18_PLUGIN_NAMES"):         # tests: only this list
        with open(os.environ["CS18_PLUGIN_NAMES"], encoding="utf-8") as f:
            return json.load(f)
    try:
        with open(BUILTIN, encoding="utf-8") as f:
            names.update(json.load(f))
    except (OSError, ValueError):
        pass
    for fn in ("PreSonus FaderPort 16.factory.surfacedata", "PreSonus FaderPort 16.surfacedata"):
        try:
            with open(os.path.join(SURFACE_DATA, fn), encoding="utf-8-sig") as f:
                for cid, name in re.findall(r'deviceID="(\{[^}]+\})" friendlyName="([^"]+)"', f.read()):
                    names[name.replace("&amp;", "&")] = cid
        except OSError:
            pass
    try:
        with open(NAMES, encoding="utf-8") as f:
            names.update(json.load(f))
    except (OSError, ValueError):
        pass
    return names


def full_name(short, names):
    """The DAW cuts insert names to 10 characters; find the installed plug-in it stands for."""
    m = re.match(r"^(.*?)\s*(?:\((\d*)\)?)?$", short)
    base, number = m.group(1), m.group(2)
    suffix = " (%s)" % number if number else ""
    for name in names:
        if squash(name) == squash(base):
            return name + suffix
    if len(short) >= 8:                             # only long names get shortened
        found = sorted((n for n in names if abbreviates(base, n)), key=len)
        if found and all(squash(n).startswith(squash(found[0])) for n in found):
            return found[0] + suffix
    return short


class PlugDevice:
    """MIDI state of the second FaderPort."""
    def __init__(self, port_name, log):
        self.log = log
        self.lines = [["", "", "", ""] for _ in range(16)]
        self.faders = [0.0] * 16
        self.leds = {}
        self.seen = False
        self.changed = 0.0          # time of the last display / fader / LED change
        self.dirty = False
        self.name = port_name
        import coremidi                              # only this unused class needs it (macOS)
        self.port = coremidi.VirtualPort(port_name, self.on_midi)

    def on_midi(self, msg):
        st = msg[0]
        self.seen = True
        if msg[:5] == SYSEX and len(msg) > 9 and msg[5] == 0x12 and msg[6] < 16 and msg[7] < 4:
            text = bytes(msg[9:-1]).decode("latin1").strip()
            if self.lines[msg[6]][msg[7]] == text:
                return
            self.lines[msg[6]][msg[7]] = text
        elif st & 0xF0 == 0xE0 and len(msg) == 3:
            self.faders[st & 0x0F] = (msg[1] | msg[2] << 7) / 16383.0
        elif st == 0x90 and len(msg) == 3:
            if self.leds.get(msg[1]) == bool(msg[2]):
                return
            self.leds[msg[1]] = bool(msg[2])
        else:
            return
        self.changed, self.dirty = time.time(), True

    def send(self, *msgs):
        self.log("MIDI>PLUG", "--", " ".join(m.hex() for m in msgs))
        self.port.send(*msgs)

    def press(self, note):
        self.send(bytes([0x90, note, 0x7F]), bytes([0x90, note, 0x00]))

    def wait_quiet(self, min_wait=0.25, limit=2.5):
        t0 = time.time()
        time.sleep(min_wait)
        while time.time() - self.changed < QUIET and time.time() - t0 < limit:
            time.sleep(0.02)

    def editing(self):
        return self.lines[15][0].startswith("Page")

    def overview(self):
        """Show the inserts of the DAW's selected channel. False = could not get there."""
        for _ in range(3):
            if self.leds.get(PLUG) and not self.editing():
                return True
            self.press(PLUG)
            self.wait_quiet()
        return bool(self.leds.get(PLUG)) and not self.editing()

    def inserts(self):
        out = []
        for row in self.lines:
            if not row[1]:
                break
            out.append(row[1])
        return out

    def open(self, slot):
        """From the overview into the edit view of one insert (the DAW opens its window)."""
        self.press(SELECT[slot])
        t0 = time.time()
        while not self.editing() and time.time() - t0 < 1.5:
            time.sleep(0.05)
        if not self.editing():                      # the window took the focus late
            self.press(PLUG)
        self.wait_quiet(0.3)
        return self.editing()


class PlugControl:
    """The console side: insert lists, the open plug-in, its knobs and bypass."""
    def __init__(self, bridge, port_name, follow=True):
        self.bridge = bridge
        self.follow = follow
        self.dev = PlugDevice(port_name, bridge.log)
        self.names = load_plugin_names()
        self.inserts = {}           # channel path -> [insert name]
        self.bypass = {}            # (channel path, slot) -> 0/1, as far as seen
        self.opened = None          # (channel path, slot) shown on the console
        self.moved = {}             # knob -> time the console last moved it
        self.knobs = [("", 0.0, "")] * KNOBS
        self.info = {"focusDeviceName": "", "focusDeviceFolder": "", "focusComponentPath": "",
                     "focusComponentClass": "", "focusBypass": 0.0}

    # ------------------------------------------------------------ console -> bridge (TCP thread)
    def on_console_pv(self, path, val):
        """True if the path belongs to plug-ins; the caller has to echo it."""
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "controls" and parts[1].startswith("p"):
            self.bridge.post("knob", int(parts[1][1:]), val)
            return True
        if len(parts) == 6 and parts[0] == "mixer" and parts[3] == "inserts" and parts[4].startswith("slot"):
            chan, slot = "/".join(parts[:3]), int(parts[4][4:]) - 1
            if parts[5] == "edit":
                if val >= 0.5:
                    self.bridge.post("open", chan, slot)
                elif self.opened == (chan, slot):
                    self.opened = None
                return True
            if parts[5] == "bypass":
                self.bridge.post("bypass", chan, slot, val)
                return True
        return False

    def on_console_pe(self, path, on):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "controls" and parts[1].startswith("p"):
            self.bridge.post("ptouch", int(parts[1][1:]), on)

    # ------------------------------------------------------------ worker
    def label_of(self, chan):
        entry, _ = self.bridge.entry_of(chan + "/inserts")
        return entry["label"] if entry else ""

    def read_list(self, chan):
        """Read the inserts of chan, which has to be the DAW's selected channel."""
        if not self.dev.seen or not self.dev.overview():
            return None
        label = self.label_of(chan)
        for attempt in range(2):
            shown = self.dev.lines[0][0]
            if shown and (abbreviates(shown, label) or abbreviates(label, shown)):
                break
            if attempt:
                self.bridge.log("SKIP", "PV", "inserts of %s: the DAW shows '%s'" % (chan, shown))
                return None
            self.dev.wait_quiet(0.5)
        names = [full_name(n, self.names) for n in self.dev.inserts()]
        if names != self.inserts.get(chan, []):
            self.inserts[chan] = names
            self.bridge.say("inserts of %s: %s" % (label, ", ".join(names) or "none"))
            self.bridge.resync()                    # new nodes need the whole tree
        return names

    def focus(self, chan):
        """The selected channel changed, on the console or in the DAW."""
        if self.opened and self.opened[0] == chan:
            return
        names = self.read_list(chan)
        if names is None or not self.opened or not self.follow:
            return
        if names:                                   # keep the console's plug-in screen on the new channel
            self.open(chan, 0)
        else:
            self.close()

    def close(self):
        self.opened = None
        self.info.update({"focusDeviceName": "", "focusDeviceFolder": "", "focusComponentPath": "",
                          "focusComponentClass": "", "focusBypass": 0.0})
        self.knobs = [("", 0.0, "")] * KNOBS
        self.send_info()
        for n in range(KNOBS):
            self.send_knob(n)

    def open(self, chan, slot):
        if not self.dev.seen:
            self.bridge.say("plug-ins need a second FaderPort 16 in the DAW on '%s'" % self.dev.name)
            return False
        label = self.label_of(chan)
        if not self.dev.overview() or not abbreviates(self.dev.lines[0][0], label):
            self.bridge.select_in_daw(chan)
            self.dev.wait_quiet(0.4)
        names = self.read_list(chan)
        if names is None or not 0 <= slot < len(names) or not self.dev.open(slot):
            self.bridge.log("SKIP", "PV", "%s/inserts/slot%d: the DAW did not open it" % (chan, slot + 1))
            return False
        previous, self.opened = self.opened, (chan, slot)
        if previous and previous != self.opened:
            self.bridge.to_console("%s/inserts/slot%d/edit" % (previous[0], previous[1] + 1), 0.0)
        self.bridge.to_console("%s/inserts/slot%d/edit" % (chan, slot + 1), 1.0)
        state = 1.0 if self.dev.leds.get(BYPASS) else 0.0
        self.bypass[self.opened] = state
        name = names[slot]
        self.info.update({"focusDeviceName": name, "focusDeviceFolder": "%s · Inserts" % label,
                          "focusComponentPath": "%s/inserts/slot%d" % (chan, slot + 1),
                          "focusComponentClass": self.names.get(re.sub(r" \(\d+\)$", "", name), ""),
                          "focusBypass": state})
        self.send_info()
        self.bridge.to_console("%s/inserts/slot%d/bypass" % (chan, slot + 1), state)
        self.moved.clear()
        self.publish(force=True)
        self.dev.dirty = False
        return True

    def knob(self, n, val):
        if not self.opened or not self.dev.editing() or not 0 <= n < KNOBS:
            return
        title, _, text = self.knobs[n]
        if n < FADERS:
            v = max(0, min(16383, int(round(val * 16383))))
            self.dev.send(bytes([0xE0 | n, v & 0x7F, v >> 7]))
            self.dev.faders[n] = val
            self.moved[n] = time.time()
        elif bool(self.dev.leds.get(SELECT[n - FADERS])) != (val >= 0.5):
            self.dev.press(SELECT[n - FADERS])
        self.knobs[n] = (title, val, text)

    def touch(self, n, on):
        if self.opened and self.dev.editing() and 0 <= n < FADERS:
            self.dev.send(bytes([0x90, TOUCH[n], 0x7F if on else 0x00]))

    def set_bypass(self, chan, slot, val):
        previous = self.opened
        if previous != (chan, slot) and not self.open(chan, slot):
            return
        if bool(self.dev.leds.get(BYPASS)) != (val >= 0.5):
            self.dev.press(BYPASS)
            self.dev.wait_quiet()
        self.publish_bypass()
        if previous and previous != (chan, slot):
            self.open(*previous)

    def publish_bypass(self):
        chan, slot = self.opened
        state = 1.0 if self.dev.leds.get(BYPASS) else 0.0
        self.bypass[self.opened] = self.info["focusBypass"] = state
        self.bridge.to_console("%s/inserts/slot%d/bypass" % (chan, slot + 1), state)
        self.bridge.to_console("surface/focusBypass", state)

    def read_knob(self, n):
        row = self.dev.lines[n if n < FADERS else n - FADERS]
        if n < FADERS:
            return (row[2], self.dev.faders[n] if row[2] else 0.0, row[3] if row[2] else "")
        on = 1.0 if self.dev.leds.get(SELECT[n - FADERS]) else 0.0
        return (row[1], on if row[1] else 0.0, "")

    def publish(self, force=False):
        """Send the console what the edit view shows now."""
        now = time.time()
        for n in range(KNOBS):
            title, value, text = self.read_knob(n)
            old = self.knobs[n]
            if now - self.moved.get(n, 0.0) < HOLD:
                value = old[1]
            self.knobs[n] = (title, value, text)
            if force or (title, round(value, 3), text) != (old[0], round(old[1], 3), old[2]):
                self.send_knob(n)

    def send_knob(self, n):
        title, value, text = self.knobs[n]
        self.bridge.to_console_str("controls/p%d/title" % n, title)
        self.bridge.to_console_str("controls/p%d/text" % n, text)
        self.bridge.to_console("controls/p%d/value" % n, value)

    def send_info(self):
        self.bridge.to_console("surface/focusBypass", self.info["focusBypass"])
        self.bridge.to_console("surface/focusAutomationMode", 0.0)
        self.bridge.to_console_str("surface/focusPresetName", "")
        for key in ("focusDeviceName", "focusDeviceFolder", "focusComponentPath", "focusComponentClass"):
            self.bridge.to_console_str("surface/" + key, self.info[key])

    def settle(self):
        """Pass on changes made in the DAW to the open plug-in."""
        if not self.dev.dirty or time.time() - self.dev.changed < 0.06:
            return
        self.dev.dirty = False
        if not self.opened or not self.dev.editing():
            return
        self.publish()
        if (1.0 if self.dev.leds.get(BYPASS) else 0.0) != self.bypass.get(self.opened):
            self.publish_bypass()

    # ------------------------------------------------------------ tree
    def decorate(self, tree):
        """Put insert lists, knobs and the open plug-in into a Synchronize tree."""
        children = tree["children"]
        mixer = children["mixer"]["children"]
        for chan, names in self.inserts.items():
            _, group, ch = chan.split("/")
            node = mixer.get(group, {}).get("children", {}).get(ch)
            if node is None:
                continue
            slots = {}
            for k, name in enumerate(names):
                slots["slot%d" % (k + 1)] = {"states": {"dsplink": 1}, "values": {
                    "deviceName": name, "edit": 1.0 if self.opened == (chan, k) else 0.0,
                    "bypass": self.bypass.get((chan, k), 0.0), "dsplink": 0.0}}
            node["children"]["inserts"] = {"values": {"count": len(names) * 0.001, "bypassAll": 0.0},
                                           "children": slots}
        controls = {"c%d" % i: {"values": {"value": 0.0, "text": "", "title": ""}} for i in range(28)}
        for n in range(KNOBS):
            title, value, text = self.knobs[n]
            controls["p%d" % n] = {"values": {"value": value, "text": text, "title": title}}
        children["controls"] = {"children": controls}
        children["surface"]["values"].update(self.info)

    def shutdown(self):
        self.dev.port.close()
