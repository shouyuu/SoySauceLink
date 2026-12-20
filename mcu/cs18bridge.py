#!/usr/bin/env python3
"""CS18AI <-> Studio Pro through the "PreSonus CS18AI" surface device (one MIDI port).

The device (studiopro-device/make_device.py) reports the whole mixer, the selected
channel's inserts and the focused plug-in as SysEx "<control>=<value>", and takes
switches, actions and values as MIDI. This bridge keeps the console's tree in step
with that report; there is no bank paging and nothing to read at start-up.
"""
import _thread
import collections
import json
import os
import platform
import re
import signal
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "studiopro-device"), os.path.join(HERE, "..", "fakedaw")]

import consolename  # noqa: E402
import filelock  # noqa: E402
import midiport  # noqa: E402
import sysdirs  # noqa: E402
import fakedaw as fd  # noqa: E402
import fp16plug  # noqa: E402  (plug-in names)
import make_device as md  # noqa: E402  (the device's protocol)
import songmarkers  # noqa: E402

PORT = "CS18AI"
FIELD = re.compile(r"^(\w+?)(?:\[(\d+)\])?$")
TYPES = {"b": "AudioGroup", "f": "AudioEffect", "v": "AudioVCA"}
SWITCHES = {"mute": ("mute", md.CC_MUTE, md.CC_OUT_MUTE), "solo": ("solo", md.CC_SOLO, md.CC_OUT_SOLO),
            "selected": ("sel", md.CC_SELECT, md.CC_OUT_SELECT), "recordArmed": ("arm", md.CC_ARM, None)}
KEY_OF_FIELD = {"vol": "volume", "pan": "pan", "mute": "mute", "solo": "solo", "sel": "selected",
                "arm": "recordArmed", "auto": "automationMode"}
METER_HEADER = bytes([0xF0] + md.METER_HEADER)      # from the device: packed channel levels
METER_RATE = 1 / 30.0
# --meter-test: fixed levels on the first channels and Main, to read the console's scale
METER_PATTERN = (0x7000, 0x7800, 0x8400, 0x8E00, 0x9800, 0xA200, 0xAC00, 0xB600,
                 0xC000, 0xCA00, 0xD400, 0xDE00, 0xE800, 0xF000, 0xF800, 0xFFFF)     # channels 1-16
# The console lights its meter LEDs evenly over the packet's value (measured), and labels them
# as its "Level" meter: -72, -45, -20, -6, -2, OL at every other LED. (dB, value that reaches the LED)
METER_SCALE = ((-72.0, 0x7800), (-58.0, 0x8400), (-45.0, 0x9800), (-32.0, 0xA000), (-20.0, 0xAC00),
               (-12.0, 0xC000), (-6.0, 0xCA00), (-4.0, 0xDE00), (-2.0, 0xE800), (-1.0, 0xF800), (0.0, 0xFFFF))


# The device's level (0..16383) is the height of the bar in Studio Pro's own meter, not an amplitude.
# Channel meters are compressed towards the bottom (measured with known fader steps on a steady
# signal); output meters are linear in dB from -60 to +6. The first point of the channel scale is
# not measured: it only marks where the bar is taken to be below the console's lowest LED.
CHANNEL_SCALE = ((700, -72.0), (1052, -56.0), (1895, -47.0), (4465, -31.0), (6605, -19.5),
                 (9285, -8.0), (11810, -1.5), (12450, 0.0))


def meter_db(q, output=False):
    """dBFS shown by Studio Pro's meter for the device's level, or None below the console's scale."""
    if output:
        return q / 16383.0 * 66.0 - 60.0 if q > 0 else None
    if q < CHANNEL_SCALE[0][0]:
        return None
    for (a, low), (b, high) in zip(CHANNEL_SCALE, CHANNEL_SCALE[1:]):
        if q <= b:
            return low + (high - low) * (q - a) / float(b - a)
    return CHANNEL_SCALE[-1][1]


def console_level(q, output=False):
    """The device's level as the value that lights the console LED of the same dB."""
    db = meter_db(q, output)
    if db is None or db < METER_SCALE[0][0]:
        return 0
    db = min(0.0, db)
    for (low, a), (high, b) in zip(METER_SCALE, METER_SCALE[1:]):
        if db <= high:
            return int(a + (b - a) * (db - low) / (high - low))
    return METER_SCALE[-1][1]


# one place for every copy of the bridge (the source folder and the installed one)
LOCK_DIR = sysdirs.support_dir()
LOG_LIMIT = 5_000_000       # bytes; the log then moves to <name>.old

# what the log leaves out unless --trace: keep-alives, discovery queries, the values going back and
# forth and every step of a moving fader or knob
# a bar button still down this long after the press winds (taps measured 0.07-0.23 s), for this long at most
HOLD_DELAY, HOLD_LIMIT = 0.22, 60.0
CONTINUOUS = re.compile(r"(/volume|/pan|/level|controls/p\d+/value) = ")

AWAY_TIME = 2.0             # the DAW stays on a bypassed insert this long before going back
ECHO_HOLD = 0.6             # seconds the console owns a value after it sent it
# The console takes no value for a fader for about 1 s after letting it go, and a moved fader is often
# let go twice, the second time about 1 s later, after which it takes one at once. So after each
# release the DAW's is sent at all of these, and the fader goes back as soon as the console listens.
LET_GO = tuple(n / 10.0 + 0.05 for n in range(15))
SETTLE = 0.03               # a strip's values wait this long, so that a change of tracks shows first
LEAVE_AFTER = 2.0           # without a strip for this long, the DAW's song is gone
INSERT_SCAN = 1.0           # how often the inserts are asked for: the DAW does not say when one is added
AIM_TIME = 0.04             # the DAW connects a carrier a moment after it is asked to


def nearest_palette(r, g, b):
    """The console colors strips from Studio One's palette; snap to the closest entry.
    Colors are 0xAABBGGRR (red in the low byte), confirmed on hardware."""
    best, bd = 0xFFFFFFFF, None
    for c in fd.PALETTE:
        c &= 0xFFFFFFFF
        if not c:
            continue
        d = ((c & 255) - r) ** 2 + (((c >> 8) & 255) - g) ** 2 + (((c >> 16) & 255) - b) ** 2
        if bd is None or d < bd:
            best, bd = c, d
    return best

# Studio Pro's "reduction" is linear in dB (1 = none, 0 = 144 dB). The console's meters light one
# LED per 1000, 2 dB each. Values from 32768 up do not show.
REDUCTION_RANGE_DB = 144.0
REDUCTION_PER_DB = 500
REDUCTION_MAX = 32767


class Device:
    """The MIDI side: the last value of every control the DAW reported."""
    def __init__(self, port_name, on_change, log):
        self.state = {}
        self.on_change = on_change
        self.log = log
        self.lock = threading.RLock()               # one message group at a time
        self.flip = {}                              # (channel, number) -> the next action uses +64
        self.carriers = collections.OrderedDict()   # target -> [carrier, time aimed], oldest first
        self.touched = set()                        # targets a finger is on
        # strip * 2 + side, then one gain reduction per strip from md.REDUCTION_AT; 0..16383
        self.levels = [0] * (md.REDUCTION_AT + md.CHANNELS + md.OUTPUTS)
        self.port = midiport.VirtualPort(port_name, self.on_midi)

    def on_midi(self, msg):
        if msg[:4] == METER_HEADER:
            at = msg[4] * 64                        # block of 64 levels, two 7-bit bytes each
            for i in range(5, len(msg) - 2, 2):
                if at < len(self.levels):
                    self.levels[at] = (msg[i] << 7) | msg[i + 1]
                at += 1
            return
        if msg[:4] != bytes([0xF0] + md.SYSEX_HEADER):
            return
        body = msg[4:-1]
        text = "".join(chr((body[i] << 14) | (body[i + 1] << 7) | body[i + 2]) for i in range(0, len(body) - 2, 3))
        name, _, value = text.partition("=")
        if self.state.get(name) == value:
            return
        self.state[name] = value
        try:
            self.on_change(name, value)
        except Exception as e:                      # one bad report must not stop the port
            self.log("ERR", "--", "report %s=%s: %r" % (name, value, e))

    def send(self, *msgs):
        self.port.send(*msgs)

    def cc(self, channel, number, value):
        self.send(bytes([0xB0 | channel, number, value]))

    def action(self, channel, number, carrier=0):
        """One message; its value differs from the last one and names the carrier."""
        with self.lock:
            if (channel, number) not in self.flip:
                # the DAW still holds what an earlier bridge sent: make sure the value changes
                self.flip[channel, number] = False
                self.cc(channel, number, carrier + 1)
                time.sleep(AIM_TIME)
            flip = self.flip[channel, number] = not self.flip[channel, number]
            self.cc(channel, number, carrier + 1 + (64 if flip else 0))

    def step_bar(self, direction, tapped=None):
        self.pulse(md.ACT_MARKER, md.BAR_FWD if direction > 0 else md.BAR_BACK)

    def wind(self, direction, released, alive):
        """Studio Pro's own rewind / forward, held while the button is."""
        number = md.TRANSPORT.index("fastForward" if direction > 0 else "rewind")
        self.cc(md.ACT_TRANSPORT, number, 127)
        try:
            while alive() and not released.wait(0.2):
                pass
        finally:
            self.cc(md.ACT_TRANSPORT, number, 0)

    def pulse(self, channel, number):
        """For controls bound to a command."""
        self.cc(channel, number, 127)
        self.cc(channel, number, 0)

    def aim(self, target, again=False):
        """The carrier aimed at target = (action channel, number) or, for a send, (channel,
        number, (slot, what)); each finger keeps its own."""
        entry = self.carriers.get(target)
        if entry is None:
            first = md.CARRIERS - md.SEND_CARRIERS
            pool = range(first, md.CARRIERS) if len(target) == 3 else range(first)
            used = {c for c, _ in self.carriers.values()}
            free = [c for c in pool if c not in used]
            if not free:                            # take the one idle the longest
                mine = [t for t, (c, _) in self.carriers.items() if c in pool]
                old = next((t for t in mine if t not in self.touched), mine[0])
                free = [self.carriers.pop(old)[0]]
            entry = self.carriers[target] = [free[0], 0.0]
            again = True
        self.carriers.move_to_end(target)
        if again:
            code = entry[0]
            if len(target) == 3:
                slot, what = target[2]
                code = (entry[0] - (md.CARRIERS - md.SEND_CARRIERS)) + 4 * slot + 32 * what
            self.action(target[0], target[1], code)
            entry[1] = time.time()
        return entry

    def settle(self, entry):
        """Give the DAW time to connect a carrier that was just aimed."""
        wait = entry[1] + AIM_TIME - time.time()
        if wait > 0:
            time.sleep(wait)

    def bend(self, carrier, value):
        v = max(0, min(16383, int(round(value * 16383))))
        self.send(bytes([0xE0 | carrier, v & 0x7F, v >> 7]))

    def set_target(self, target, value):
        """Move a parameter (the DAW ignores a repeated value, so a neighbour goes first)."""
        with self.lock:
            # aimed again unless a finger holds it: the DAW may have re-connected the target
            entry = self.aim(target, again=target not in self.touched)
            self.settle(entry)
            self.bend(entry[0], value - 1 / 16383.0 if value > 0.5 else value + 1 / 16383.0)
            self.bend(entry[0], value)

    def set_value(self, channel, number, value):
        self.set_target((channel, number), value)

    def touch_target(self, target, on):
        with self.lock:
            if on:
                self.touched.add(target)
            entry = self.aim(target, again=on)
            self.settle(entry)
            self.cc(md.ACT_TOUCH, entry[0], 127 if on else 0)
            if not on:
                self.touched.discard(target)

    def touch(self, channel, number, on):
        self.touch_target((channel, number), on)

    def resend(self):
        """Ask the DAW for every value again (it only sends changes otherwise)."""
        self.state.clear()
        with self.lock:
            self.carriers.clear()
            self.touched.clear()
        self.cc(md.RESEND_CHANNEL, md.RESEND_CC, 127)

    def number(self, name, default=0.0):
        try:
            return float(self.state.get(name, ""))
        except ValueError:
            return default

    def text(self, name):
        return self.state.get(name, "")

    def close(self):
        self.port.close()


class CS18Bridge(fd.FakeDAW):
    """The UCNet side of a DAW (fakedaw), with the console's mixer mirroring the device's strips."""

    def log(self, direction, ty, summary, raw=b""):
        """The bridge runs for days when started at login: routine traffic is left out, and the
        log moves aside when it is large."""
        if not self.a.trace and (ty == "KA" or summary.startswith("echo") or direction.startswith("UDP<")
                                 or (direction == "DAW->CS" and ty in ("PV", "PS"))
                                 or (direction == "CS->DAW" and ty == "PV" and CONTINUOUS.search(summary))):
            return
        with self.lock:
            if self.log_f.tell() > LOG_LIMIT:
                self.log_f.close()
                os.replace(self.a.log, self.a.log + ".old")
                self.log_f = open(self.a.log, "a", encoding="utf-8")
        super().log(direction, ty, summary, raw)

    def demo_loop(self):
        """fakedaw moves its pretend faders here; the bridge has none."""

    def __init__(self, a):
        a.channels = ""                             # no pretend channels: the DAW's come later
        super().__init__(a)
        self.master = fd.UNITY
        self.focus = "mixer/channel/ch1"
        self.channels, self.subs, self.main_entry = [], [], None
        self.bar_held = {}                       # transport/rewind or fastForward -> set when let go
        self.listen_entry = None
        self.by_strip = {}                          # ("a"|"o", index) -> console path
        self.moved, self.moved_lock = {}, threading.Lock()  # strip values waiting to go out
        self.gone = False                           # left the console: the DAW has no song
        self.scanned, self.said = 0.0, ""           # last insert scan; last thing the device said
        self.inserts = {}                           # console path -> [insert name]
        self.opened = None                          # (path, slot) shown on the console
        self.bypass = {}                            # (path, slot) -> 0/1, as far as seen
        self.knobs = [("", "", 0.0)] * md.KNOBS
        self.info = {"focusDeviceName": "", "focusDeviceFolder": "", "focusComponentPath": "",
                     "focusComponentClass": "", "focusBypass": 0.0}
        self.held = {}                              # path -> time the console last wrote it
        self.playing = False
        self.ports = []
        self.structure = None
        self.timers = {}
        self.markers = []
        self.opening = False                        # the DAW's focus is moving: say nothing about it
        self.plug_lock = threading.RLock()          # one plug-in operation at a time
        self.switched = (0.0, None)                 # when the console last got a new plug-in, and the old one
        self.daw_focus = None                       # (path, slot) the DAW is known to have in focus
        self.wanted = None                          # the newest insert the console asked for
        self.asked = threading.Event()
        self.knob_cache = {}                        # (path, slot, name) -> knobs as last shown
        self.open_asked = False
        self.pending = collections.OrderedDict()    # (path, slot) -> bypass the console wants, newest tap
        self.last_tap = 0.0
        self.focus_changing = False
        self.names = fp16plug.load_plugin_names()
        if getattr(a, "daw", "studiopro") == "mcu":
            import mcudevice
            self.device = mcudevice.McuDevice(a.port_name, self.report, self.log, units=a.mcu_units, scale=CHANNEL_SCALE)
        else:
            self.device = Device(a.port_name, self.report, self.log)
        self.device.resend()                        # the DAW may be running already
        threading.Thread(target=self.plugin_loop, daemon=True).start()
        threading.Thread(target=self.meter_loop, daemon=True).start()
        threading.Thread(target=self.status_loop, daemon=True).start()
        if a.markers:
            threading.Thread(target=self.marker_loop, daemon=True).start()

    def later(self, what, delay, fn):
        """Run fn once the reports about `what` have settled."""
        old = self.timers.get(what)
        if old:
            old.cancel()
        t = self.timers[what] = threading.Timer(delay, fn)
        t.daemon = True
        t.start()

    # ------------------------------------------------------------ DAW -> console
    def report(self, name, value):
        m = FIELD.match(name)
        if not m:
            return
        base, index = m.group(1), None if m.group(2) is None else int(m.group(2))
        prefix, _, field = base.partition("_")
        if prefix in ("a", "o", "b", "f", "v") and index is not None:
            if field in ("label", "num", "color"):
                self.later("tree", 0.4, self.rebuild)
            elif field in KEY_OF_FIELD:
                self.strip_value(prefix, index, KEY_OF_FIELD[field], field)
        elif base in ("focus_label", "focus_num"):
            self.focus_changing = True
            self.later("inserts", 0.15, self.refresh_inserts)
        elif base == "ins_name":
            if not self.focus_changing:
                self.later("inserts", 0.3, self.read_inserts)
        elif prefix == "snd" and index is not None:
            self.send_report(field, *divmod(index, md.SEND_SLOTS))
        elif base == "insall":                      # the selected channel's "all inserts off"
            if self.focus:
                self.to_console(self.focus + "/inserts/bypassAll", self.device.number(name))
        elif base == "fx_editor":
            self.log("DEVICE", "--", "focused plug-in: %r" % value)
        elif base == "fx_bypass":                   # the only bypass state the DAW reports
            if self.opened and not self.opening:
                self.show_bypass()
        elif base in ("p_title", "p_text", "p_val"):
            self.later("knob%d" % index, 0.03, lambda: self.publish_knob(index))
        elif prefix == "t":
            val = self.device.number(name)
            if field == "start":
                self.playing = val >= 0.5
                self.to_console("transport/stop", 0.0 if self.playing else 1.0)
            if field in ("fastForward", "rewind"):
                self.log("DEVICE", "--", "transport %s = %s (the DAW's report)" % (field, val))
            if field != "returnToZero":
                self.to_console("transport/" + field, val)
        elif base == "dbg" and value:
            said = value.rsplit(" | ", 1)[0]       # the end is a time stamp: every scan would be new
            if said != self.said:
                self.said = said
                self.log("DEVICE", "--", value)

    def sends_of(self, e):
        """[{port, level, mute}] of a channel: the slots up to the first empty one."""
        out = []
        if e["kind"] != "a":
            return out
        for slot in range(md.SEND_SLOTS):
            k = e["strip"] * md.SEND_SLOTS + slot
            port = self.device.text("snd_port[%d]" % k)
            if not port:
                break
            out.append({"port": port, "level": self.device.number("snd_level[%d]" % k),
                        "mute": self.device.number("snd_mute[%d]" % k)})
        return out

    def send_report(self, field, strip, slot):
        if field == "port":                         # sends added, removed or re-routed
            self.later("tree", 0.4, self.rebuild)
            return
        path = self.by_strip.get(("a", strip))
        entry = self.entry_of(path + "/volume")[0] if path else None
        if entry is None or slot >= len(entry.get("sends", ())) or not self.same_track(entry, "a", strip):
            return
        val = self.device.number("snd_%s[%d]" % (field, strip * md.SEND_SLOTS + slot))
        entry["sends"][slot][field] = val
        out = "%s/sends/slot%d/%s" % (path, slot + 1, "level" if field == "level" else "bypass")
        if field == "level" and self.still_held(out, lambda: self.send_report(field, strip, slot)):
            return
        self.to_console(out, val)

    def still_held(self, path, later):
        """Whether the console moved this a moment ago, so it must not be pulled back now. What the
        DAW says meanwhile is sent after the hold: a fader let go in Touch mode goes back at once."""
        left = self.held.get(path, 0) + ECHO_HOLD - time.time()
        if left > 0:
            self.later("held " + path, left + 0.05, later)
        return left > 0

    def strip_value(self, kind, index, key, field):
        """A strip's value changed. It goes out a moment later: when tracks come, go or move,
        another track's values arrive in a strip together with its name."""
        with self.moved_lock:
            if not self.moved:
                self.later("values", SETTLE, self.send_values)
            self.moved[(kind, index, key)] = field

    def send_values(self):
        with self.moved_lock:
            moved, self.moved = self.moved, {}
        for (kind, index, key), field in moved.items():
            self.send_value(kind, index, key, field)

    def same_track(self, entry, kind, index):
        """Whether the strip still shows the track the console's entry was made from."""
        return (self.device.text("%s_label[%d]" % (kind, index)) == entry["label"]
                and self.device.text("%s_num[%d]" % (kind, index)) == entry["num"])

    def send_value(self, kind, index, key, field):
        path = self.by_strip.get((kind, index))
        if not path or (key == "pan" and kind == "o"):
            return
        entry, _ = self.entry_of(path + "/" + key)
        val = self.device.number("%s_%s[%d]" % (kind, field, index))
        if entry is None or not self.same_track(entry, kind, index):
            return                                  # the new tree will carry it
        if not self.a.console_arm:
            if key == "recordArmed":
                return                              # the console's arm light stands for selection
            if key == "selected":
                entry["recordArmed"] = val
                self.to_console(path + "/recordArmed", val)
        entry[key] = val
        if key in ("volume", "pan") and self.still_held(path + "/" + key,
                                                        lambda: self.send_value(kind, index, key, field)):
            return
        if key == "volume" and path == "mixer/main/ch1":
            self.master = val
        self.to_console(path + "/" + key, val)
        if key in ("mute", "solo"):
            every = self.channels + self.subs
            self.to_console("mixer/anyMute", 1.0 if any(e["mute"] >= 0.5 for e in every) else 0.0)
            self.to_console("mixer/anySolo", 1.0 if any(e["solo"] >= 0.5 for e in every) else 0.0)
        if key == "selected" and val >= 0.5:
            self.focus = path
            self.to_console_str("mixer/focus/path", path)

    def strips(self, kind, count):
        out = []
        for i in range(count):
            label = self.device.text("%s_label[%d]" % (kind, i))
            if not label:
                break
            out.append({"label": label, "num": self.device.text("%s_num[%d]" % (kind, i)), "strip": i, "kind": kind})
        return out

    def rebuild(self):
        """The strips changed: work out which is what, and send the tree if it differs."""
        full = self.strips("a", md.CHANNELS)
        if full or self.strips("o", md.OUTPUTS):
            self.arrive()
        elif self.channels or self.main_entry:      # the song was closed, or the DAW quit
            self.clear_meters()                     # while the console's strips are still these
            self.later("leave", LEAVE_AFTER, self.leave)
        # The tracks come first. What follows is numbered from 1 again (Main, Listen Bus) or is in the
        # output bank: Studio Pro may list the other outputs here too, before Main.
        outputs = self.strips("o", md.OUTPUTS)
        out = {(e["label"], e["num"]) for e in outputs}
        n, last = 0, 0
        while (n < len(full) and (full[n]["label"], full[n]["num"]) not in out and full[n]["num"].isdigit()
               and int(full[n]["num"]) > last):
            last = int(full[n]["num"])
            n += 1
        channels, tail = full[:n], full[n:]
        kinds = {}
        for prefix, size, _ in md.TYPED:
            for e in self.strips(prefix, size):
                kinds[(e["label"], e["num"])] = TYPES[prefix]
        for i, e in enumerate(channels):
            e["path"], e["type"] = "mixer/channel/ch%d" % (i + 1), kinds.get((e["label"], e["num"]), "AudioTrack")
        at = next((i for i, e in enumerate(tail) if e["num"] == "1" and (e["label"], e["num"]) in out), 0)
        main = tail[at] if tail else None
        if main:
            main["path"], main["type"] = "mixer/main/ch1", "AudioOutput"
        listen = tail[at + 1] if at + 1 < len(tail) else None
        if listen and (listen["label"], listen["num"]) in out:
            listen = None
        if listen:
            listen["path"], listen["type"] = "mixer/listen/ch1", "AudioListenBus"
        masters = {(e["label"], e["num"]) for e in (main, listen) if e}
        subs = [e for e in outputs if (e["label"], e["num"]) not in masters]
        for i, e in enumerate(subs):
            e["path"], e["type"] = "mixer/sub/ch%d" % (i + 1), "AudioOutput"
        for e in channels + subs + ([main] if main else []) + ([listen] if listen else []):
            self.fill(e)
        for e in channels:
            e["sends"] = self.sends_of(e)
        ports = [tuple(x["port"] for x in e["sends"]) for e in channels]
        structure = [(e["path"], e["label"], e["num"], e["type"], e["color"], e["stereo"])
                     for e in channels + subs + ([main] if main else [])]
        self.channels, self.subs, self.main_entry, self.listen_entry = channels, subs, main, listen
        self.by_strip = {(e["kind"], e["strip"]): e["path"]
                         for e in channels + subs + ([main] if main else [])}
        self.master = main["volume"] if main else self.master
        chosen = self.focus_channel() or next(      # a song opens with its own track selected
            (e["path"] for e in channels + ([main] if main else []) if e["selected"] >= 0.5), None)
        moved = chosen is not None and chosen != self.focus
        self.focus = chosen or self.focus
        if structure != self.structure:
            if self.structure is not None:
                self.inserts.clear()
                self.bypass.clear()
                self.pending.clear()
                self.knob_cache.clear()
                self.daw_focus = None
                if self.opened:
                    self.close_plugin()
            self.structure = structure
            self.say("%d channels (%d buses, %d FX), %d outputs from the DAW" % (
                len(channels), sum(e["type"] == "AudioGroup" for e in channels),
                sum(e["type"] == "AudioEffect" for e in channels), len(subs)))
            self.ports = ports
            self.log("BRIDGE", "--", "device strips: all=%s outputs=%s" % (
                [(e["label"], e["num"]) for e in full], [(e["label"], e["num"]) for e in self.strips("o", md.OUTPUTS)]))
            self.resync()
            self.later("inserts", 0.15, self.refresh_inserts)
        elif ports != self.ports:                   # sends added, removed or re-routed
            self.ports = ports
            self.resync()
        if moved:
            self.to_console_str("mixer/focus/path", chosen)

    def clear_meters(self):
        """The DAW sends no more levels: without this the console keeps the last ones."""
        self.device.levels[:] = [0] * len(self.device.levels)
        self.send_meters(self.meter_payload())
        self.send_meters(self.reduction_payload())

    def leave(self):
        """Go as Studio One does when it quits, so the console drops what it shows of the DAW."""
        self.gone = True
        self.say("the DAW has no song: leaving the console")
        for _ in range(4):
            self.announce("DL")
        self.cs_udp_port = None
        conn = self.conn
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def arrive(self):
        timer = self.timers.get("leave")
        if timer:
            timer.cancel()
        if self.gone:
            self.gone = False
            self.say("the DAW has a song again")
            self.announce("DA")

    def announce(self, ty="DA"):
        if not (self.gone and ty == "DA"):
            super().announce(ty)

    def fill(self, e):
        name = lambda field: "%s_%s[%d]" % (e["kind"], field, e["strip"])
        for field, key in KEY_OF_FIELD.items():
            e[key] = self.device.number(name(field), 0.5 if key == "pan" else 0.0)
        if not self.a.console_arm:
            e["recordArmed"] = e["selected"]
        e["stereo"] = self.device.number(name("stereo"), 1.0)
        argb = int(self.device.number(name("color"))) & 0xFFFFFFFF
        e["color"] = (nearest_palette(argb & 255, (argb >> 8) & 255, (argb >> 16) & 255)
                      if argb >> 24 else 0xFFFFFFFF)   # Studio Pro reports 0xAABBGGRR, as the console

    def path_of(self, label, num):
        for e in self.channels + self.subs + ([self.main_entry] if self.main_entry else []):
            if e["label"] == label and e["num"] == num:
                return e["path"]
        return None

    def focus_channel(self):
        return self.path_of(self.device.text("focus_label"), self.device.text("focus_num"))

    # ------------------------------------------------------------ inserts and the plug-in
    def refresh_inserts(self):
        self.device.action(md.ACT_OPEN, md.ACT_REFRESH)
        self.later("inserts", 0.35, self.read_inserts)

    def read_inserts(self):
        self.focus_changing = False
        chan = self.focus_channel()
        if not chan:
            return
        if chan != self.focus:                      # the name of the selected track came late
            self.focus = chan
            self.to_console_str("mixer/focus/path", chan)
        names = []
        for i in range(md.INSERTS):
            name = self.device.text("ins_name[%d]" % i)
            if not name:
                break
            names.append(name)
        if names != self.inserts.get(chan, []):
            self.inserts[chan] = names
            self.say("inserts of %s: %s" % (self.device.text("focus_label"), ", ".join(names) or "none"))
            self.resync()
        if self.opened and self.opened[0] != chan and not self.a.no_plugin_follow:
            if names:                               # keep the console's plug-in screen on the new channel
                self.open_plugin(chan, 0)
            else:
                self.close_plugin()

    def open_plugin(self, chan, slot):
        """Answer the console at once; the DAW follows in plugin_loop."""
        names = self.inserts.get(chan, [])
        if not 0 <= slot < len(names):
            self.log("SKIP", "PV", "%s/inserts/slot%d: the DAW does not show it" % (chan, slot + 1))
            return
        entry, _ = self.entry_of(chan + "/selected")
        if entry is None:
            return
        previous, self.opened = self.opened, (chan, slot)
        self.opening = True                         # until the DAW is there, its knobs are the old ones
        self.wanted, self.open_asked = (chan, slot), True
        self.to_console("%s/inserts/slot%d/edit" % (chan, slot + 1), 1.0)     # new first, as a DAW does
        if previous and previous != self.opened:
            self.switched = (time.time(), previous)
            self.to_console("%s/inserts/slot%d/edit" % (previous[0], previous[1] + 1), 0.0)
        name = names[slot]
        bypass = float(self.pending.get((chan, slot), self.bypass.get((chan, slot), 0.0)))
        self.info.update({"focusDeviceName": name, "focusDeviceFolder": "%s · Inserts" % entry["label"],
                          "focusComponentPath": "%s/inserts/slot%d" % (chan, slot + 1),
                          "focusComponentClass": self.names.get(re.sub(r" \(\d+\)$", "", name), ""),
                          "focusBypass": bypass})
        self.send_info()
        self.to_console("%s/inserts/slot%d/bypass" % (chan, slot + 1), bypass)
        self.knobs = list(self.knob_cache.get((chan, slot, name), [("", "", 0.0)] * md.KNOBS))
        for n in range(md.KNOBS):
            self.send_knob(n)
        self.asked.set()

    def away(self):
        """The console shows one plug-in while the DAW's focus is on another."""
        return self.opened is not None and self.daw_focus != self.opened

    def go_back(self):
        self.wanted, self.open_asked = self.opened, True
        self.asked.set()

    def plugin_loop(self):
        while not self.stop.is_set():
            woken = self.asked.wait(0.1)
            self.asked.clear()
            try:
                with self.plug_lock:
                    if woken and self.open_asked:
                        self.open_asked = False
                        self.bring_up()
                    if self.pending:
                        self.apply_bypasses()
                    if (time.time() - self.scanned > INSERT_SCAN and self.conn is not None and self.channels
                            and not (self.opening or self.pending or self.open_asked or self.focus_changing
                                     or self.device.touched)):       # not while a finger is on a control
                        self.scanned = time.time()
                        self.device.action(md.ACT_OPEN, md.ACT_REFRESH)
                    if self.away() and not self.pending and not self.open_asked \
                            and time.time() - self.last_tap > AWAY_TIME:
                        self.go_back()
            except Exception as e:                  # keep the thread alive
                self.opening = False
                self.log("ERR", "--", "plug-in: %r" % e)

    def apply_bypasses(self):
        """The DAW takes a bypass only for the plug-in in focus. Go to each insert the console
        tapped, without telling the console (a console told of a switch answers it); only the
        newest tap of an insert counts, and nothing older is reported back."""
        while self.pending and not self.open_asked and not self.stop.is_set():
            key = self.opened if self.opened in self.pending else next(iter(self.pending))
            chan, slot = key
            path = "%s/inserts/slot%d/bypass" % (chan, slot + 1)
            if chan != self.focus_channel():
                self.pending.pop(key)
                continue
            if self.daw_focus != key:
                same = self.plugin_kind(self.daw_focus) == self.plugin_kind(key)
                self.opening = True                 # knob reports are about another plug-in now
                self.daw_focus = None
                if not self.focus_insert(slot, step=0.05, settle=0.1) and not same:
                    self.pending.pop(key)
                    self.log("SKIP", "PV", "%s (cannot tell that the DAW's focus moved there)" % path)
                    self.bypass.pop(key, None)
                    self.to_console(path, 0.0)
                    continue
                self.daw_focus = key
            want = self.pending.pop(key)
            if (self.device.number("fx_bypass") >= 0.5) != want:
                self.device.cc(md.CC_MISC, md.MISC_BYPASS, 0 if want else 127)  # a change the DAW notices
                self.device.cc(md.CC_MISC, md.MISC_BYPASS, 127 if want else 0)
                deadline = time.time() + 1.0
                while (self.device.number("fx_bypass") >= 0.5) != want and time.time() < deadline:
                    time.sleep(0.02)
            if key not in self.pending:             # no newer tap: say how it ended
                state = 1.0 if self.device.number("fx_bypass") >= 0.5 else 0.0
                self.bypass[key] = state
                self.to_console(path, state)
                if key == self.opened:
                    self.info["focusBypass"] = state
                    self.to_console("surface/focusBypass", state)
        self.last_tap = time.time()
        if not self.away():
            self.opening = False

    def bring_up(self):
        """Open in the DAW what the console shows now; requests in between are dropped."""
        target = self.wanted
        if target is None or target != self.opened:
            self.opening = False
            return
        chan, slot = target
        if chan != self.focus_channel():
            self.select(chan)
            deadline = time.time() + 1.5
            while chan != self.focus_channel() and time.time() < deadline:
                time.sleep(0.03)
            time.sleep(0.1)                         # let the insert names arrive
        if chan != self.focus_channel():
            self.opening = False
            return
        if self.daw_focus != target and not self.confirm_focus(target):
            return
        self.daw_focus = target
        self.opening = False
        self.show_bypass()
        for n in range(md.KNOBS):
            self.publish_knob(n, force=True)
        for n, delay in enumerate((0.3, 1.2)):      # knobs the DAW connected after the first ones
            self.later("knobs%d" % n, delay, lambda: self.late_knobs(target))

    def late_knobs(self, target):
        if self.opened != target or self.opening:
            return
        self.device.action(md.ACT_OPEN, md.ACT_REFRESH)
        time.sleep(0.2)
        if self.opened == target and not self.opening:
            chan, slot = target
            names = self.inserts.get(chan, [])
            if slot < len(names):
                self.knob_cache[chan, slot, names[slot]] = list(self.knobs)

    def plugin_kind(self, place):
        names = self.inserts.get(place[0], []) if place else []
        return re.sub(r" \(\d+\)$", "", names[place[1]]) if place and place[1] < len(names) else None

    def confirm_focus(self, target):
        """Move the DAW to target = (path, slot) and make sure it arrived: until then its knobs
        belong to the previous plug-in, so the console shows none and its knobs do nothing."""
        chan, slot = target
        same = self.plugin_kind(self.daw_focus) == self.plugin_kind(target)    # they look alike
        self.daw_focus = None
        before = self.signature()
        sure = self.focus_insert(slot, step=0.05, settle=0.05, newest=target)
        t0 = time.time()
        while not sure and self.wanted == target and time.time() - t0 < 10.0 and not self.stop.is_set():
            time.sleep(0.25)
            self.device.action(md.ACT_OPEN, md.ACT_REFRESH)
            time.sleep(0.1)
            sure = self.signature() != before or (same and time.time() - t0 > 0.5)
        if self.wanted != target:                   # the console has moved on: do that one instead
            self.asked.set()
            return False
        if not sure:
            self.log("SKIP", "--", "%s/inserts/slot%d: its window did not take the focus (focused %r in %r, "
                     "knob 1 %r)" % (chan, slot + 1, self.device.text("fx_editor"), self.device.text("focus_label"),
                                     self.device.text("p_title[0]") or self.device.text("p_title[6]")))
            self.knobs = [("", "", 0.0)] * md.KNOBS
            for n in range(md.KNOBS):
                self.send_knob(n)
        return sure

    def show_bypass(self):
        chan, slot = self.opened
        state = 1.0 if self.device.number("fx_bypass") >= 0.5 else 0.0
        self.bypass[chan, slot] = self.info["focusBypass"] = state
        self.to_console("%s/inserts/slot%d/bypass" % (chan, slot + 1), state)
        self.to_console("surface/focusBypass", state)

    def signature(self):
        """Knob names and value texts of the plug-in the DAW has in focus."""
        return tuple(self.device.text("%s[%d]" % (field, n)) for field in ("p_title", "p_text")
                     for n in range(md.KNOBS))

    def focus_insert(self, slot, step=0.12, settle=0.25, newest=None):
        """Move the DAW's plug-in focus. True once the knob names show that it moved: plug-in
        windows take different times to open, and a bypass sent early hits the old one."""
        before = self.signature()
        self.device.action(md.ACT_OPEN, slot)
        deadline = time.time() + (1.5 if newest is None else 1.0)
        while time.time() < deadline:
            time.sleep(step)
            self.device.action(md.ACT_OPEN, md.ACT_REFRESH)
            time.sleep(step)
            if self.signature() != before:
                time.sleep(settle)
                return True
            if newest is not None and self.wanted != newest:
                break
        # nothing to compare: trust the long wait. Or the DAW had the plug-in in focus already.
        return not any(before) or self.editor_shows(slot)

    def editor_shows(self, slot):
        """Whether the DAW names the insert asked for as the plug-in in focus."""
        names = self.inserts.get(self.focus_channel(), [])
        shown = self.device.text("fx_editor")
        return slot < len(names) and bool(shown) and (shown == names[slot] or shown.endswith(" - " + names[slot]))

    def close_plugin(self):
        self.opened = self.wanted = None
        self.opening = self.open_asked = False
        self.info.update({"focusDeviceName": "", "focusDeviceFolder": "", "focusComponentPath": "",
                          "focusComponentClass": "", "focusBypass": 0.0})
        self.send_info()
        self.knobs = [("", "", 0.0)] * md.KNOBS
        for n in range(md.KNOBS):
            self.send_knob(n)

    def publish_knob(self, n, force=False):
        if not self.opened or self.opening:
            return
        title = self.device.text("p_title[%d]" % n)
        new = (title, self.device.text("p_text[%d]" % n) if title else "",
               self.device.number("p_val[%d]" % n) if title else 0.0)
        if time.time() - self.held.get("controls/p%d" % n, 0) < ECHO_HOLD:
            new = (new[0], new[1], self.knobs[n][2])
        if force or new != self.knobs[n]:
            self.knobs[n] = new
            self.send_knob(n)

    def send_knob(self, n):
        title, text, value = self.knobs[n]
        self.to_console_str("controls/p%d/title" % n, title)
        self.to_console_str("controls/p%d/text" % n, text)
        self.to_console("controls/p%d/value" % n, value)

    def send_info(self):
        self.to_console("surface/focusBypass", self.info["focusBypass"])
        self.to_console("surface/focusAutomationMode", 0.0)
        self.to_console_str("surface/focusPresetName", "")
        for key in ("focusDeviceName", "focusDeviceFolder", "focusComponentPath", "focusComponentClass"):
            self.to_console_str("surface/" + key, self.info[key])

    # ------------------------------------------------------------ the console's tree
    def sync_tree(self):
        tree = fd.build_sync(self.channels, self.a.title, [e["label"] for e in self.subs])
        children = tree["children"]
        mixer = children["mixer"]["children"]
        groups = (("channel", self.channels), ("sub", self.subs))
        for group, entries in groups:
            for i, e in enumerate(entries):
                v = mixer[group]["children"]["ch%d" % (i + 1)]["values"]
                v.update({key: e[key] for key in ("volume", "mute", "solo", "selected", "recordArmed",
                                                  "automationMode")})
                v["color"], v["stereo"] = e["color"], e["stereo"]
                if group == "channel":
                    v.update({"pan": e["pan"], "type": e["type"]})
                if e["num"].isdigit():
                    v["number"] = int(e["num"]) * 0.0001
        for i, e in enumerate(self.channels):
            sends = e.get("sends", ())
            mixer["channel"]["children"]["ch%d" % (i + 1)].setdefault("children", {})["sends"] = {
                "values": {"count": len(sends) * 0.001, "bypassAll": 0.0},
                "children": {"slot%d" % (k + 1): {"values": {
                    "port": x["port"], "level": x["level"], "pan": 0.5, "prefader": 0.0,
                    "bypass": x["mute"], "lockPan": 1.0, "showPan": 0.0}} for k, x in enumerate(sends)}}
        mixer["main"]["children"]["ch1"]["values"]["volume"] = self.master
        mixer["focus"]["values"]["path"] = self.focus
        for chan, names in self.inserts.items():
            _, group, ch = chan.split("/")
            node = mixer.get(group, {}).get("children", {}).get(ch)
            if node is None:
                continue
            node["children"]["inserts"] = {
                "values": {"count": len(names) * 0.001,
                           "bypassAll": self.device.number("insall") if chan == self.focus else 0.0},
                "children": {"slot%d" % (k + 1): {"states": {"dsplink": 1}, "values": {
                    "deviceName": name, "edit": 1.0 if self.opened == (chan, k) else 0.0,
                    "bypass": self.bypass.get((chan, k), 0.0),
                    "dsplink": 0.0}} for k, name in enumerate(names)}}
        controls = {"c%d" % i: {"values": {"value": 0.0, "text": "", "title": ""}} for i in range(28)}
        for n in range(md.KNOBS):
            title, text, value = self.knobs[n]
            controls["p%d" % n] = {"values": {"value": value, "text": text, "title": title}}
        children["controls"] = {"children": controls}
        children["surface"]["values"].update(self.info)
        return tree

    def say(self, text):
        self.log("BRIDGE", "--", text)
        print(">> " + text, flush=True)

    def to_console(self, path, value):
        if self.conn is not None:
            self.send(fd.frame("PV", fd.pv(path, value), fd.DAW, self.cs_tag))

    def to_console_str(self, path, text):
        if self.conn is not None:
            self.send(fd.frame("PS", fd.ps(path, text), fd.DAW, self.cs_tag))

    def resync(self):
        if self.conn is None:
            return
        self.send(fd.zm_frames(self.sync_tree(), fd.DAW, self.cs_tag), "Synchronize (names changed)")
        self.send_markers()                         # a new tree carries no marker list

    def on_subscribe(self):
        """The greeting, in the order Studio One sent it."""
        t = self.cs_tag
        sync = self.sync_tree()
        out = []
        out += fd.zm_frames(self.advise, fd.DAW, t)
        out += fd.zm_frames(fd.TIME_CONTEXT, fd.DAW, t)
        out += [fd.frame("TC", p, fd.DAW, t) for p in fd.EMPTY_TC]
        out += [fd.frame("BO", p, fd.DAW, t) for p in fd.EMPTY_BO]
        out += fd.zm_frames(sync, fd.DAW, t)
        out += [fd.frame("JM", fd.jm({"id": "SubscriptionReply"}), fd.DAW, t)]
        self.send(out)
        self.send_udp("MB", fd.UDP_MB_IDLE)
        self.send_udp("TC", fd.UDP_TC_IDLE)
        time.sleep(0.3)
        self.send(fd.zm_frames(self.sync_tree(), fd.DAW, t))
        self.send([fd.frame("PS", fd.ps("document/title", self.a.title), fd.DAW, t),
                   fd.frame("PV", fd.pv("document/active", 1.0), fd.DAW, t)])
        self.say("console subscribed")
        self.send_markers()
        if not self.channels:
            self.device.resend()
        self.later("silent", 4.0, self.warn_silent)

    def warn_silent(self):
        if not self.channels:
            self.say("nothing from the DAW yet: open a song, or restart Studio Pro "
                     "(device \"PreSonus CS18AI\", both ports %s)" % self.a.port_name)

    # ------------------------------------------------------------ console -> DAW
    def select(self, chan):
        entry, _ = self.entry_of(chan + "/selected")
        if entry is not None:
            cc = md.CC_SELECT if entry["kind"] == "a" else md.CC_OUT_SELECT
            self.device.cc(cc, entry["strip"], 127)

    def entry_of(self, path):
        parts = path.split("/")
        if len(parts) == 4 and parts[0] == "mixer" and parts[2].startswith("ch") and parts[2][2:].isdigit():
            i = int(parts[2][2:]) - 1
            group = {"channel": self.channels, "sub": self.subs,
                     "main": [self.main_entry] if self.main_entry else []}.get(parts[1], [])
            if 0 <= i < len(group):
                return group[i], parts[3]
        return None, None

    def echo(self, p):
        self.send(fd.frame("PV", p, fd.DAW, self.cs_tag), "echo " + fd.summarize("PV", p))

    def on_pv(self, p, raw):
        path, tail = fd.parse_path_value(p)
        if path is None or len(tail) < 6:
            return
        val = struct.unpack("<f", tail[2:6])[0]
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "controls" and parts[1].startswith("p"):
            n = int(parts[1][1:])
            self.echo(p)
            if self.away() and not self.open_asked:
                self.go_back()
            if self.opened and not self.opening and not self.away() and 0 <= n < md.KNOBS:
                self.held["controls/p%d" % n] = time.time()
                self.knobs[n] = (self.knobs[n][0], self.knobs[n][1], val)
                self.device.set_value(md.ACT_OUT, md.OUT_KNOB + n, val)
        elif len(parts) == 6 and parts[3] == "sends" and parts[5] in ("level", "bypass"):
            self.echo(p)
            found = self.send_target(path)
            if found is not None:
                target, entry, slot, what = found
                entry["sends"][slot]["mute" if what else "level"] = val
                self.held[path] = time.time()
                self.device.set_target(target, val)
        elif len(parts) == 6 and parts[0] == "mixer" and parts[3] == "inserts" and parts[4].startswith("slot"):
            chan, slot = "/".join(parts[:3]), int(parts[4][4:]) - 1
            self.echo(p)
            when, old = self.switched
            # the console's own answer to a switch comes in ~0.1 s; a finger takes longer
            if parts[5] == "edit" and val >= 0.5 and (chan, slot) == old and time.time() - when < 0.25:
                self.log("SKIP", "PV", "%s (the console answering the switch)" % path)
            elif parts[5] == "edit" and val >= 0.5:
                self.open_plugin(chan, slot)
            elif parts[5] == "edit" and self.opened == (chan, slot):
                self.opened = self.wanted = None
                self.opening = self.open_asked = False
            elif parts[5] == "bypass":
                self.pending[chan, slot] = val >= 0.5
                self.bypass[chan, slot] = 1.0 if val >= 0.5 else 0.0
                self.last_tap = time.time()
                self.asked.set()
        elif path == "mixer/anySolo":               # the console's Solo Clear
            self.echo(p)
            if val < 0.5:
                self.clear_solo()
        elif len(parts) == 5 and parts[0] == "mixer" and parts[3:] == ["inserts", "bypassAll"]:
            self.echo(p)
            self.all_inserts("/".join(parts[:3]), val >= 0.5)
        elif parts[0] == "mixer":
            entry, key = self.entry_of(path)
            if entry is None:
                self.log("SKIP", "PV", "%s = %.4f (not handled)" % (path, val))
                return
            self.echo(p)
            self.strip_to_daw(entry, key, val, path)
        elif parts[0] == "transport" and len(parts) == 2:
            self.transport(parts[1], val)
        else:
            self.log("SKIP", "PV", "%s = %.4f (not handled)" % (path, val))

    def strip_to_daw(self, entry, key, val, path):
        out = entry["kind"] == "o"
        if key in ("volume", "pan"):
            self.held[path] = time.time()
            entry[key] = val
            if key == "volume":
                if path == "mixer/main/ch1/volume":
                    self.master = val
                self.device.set_value(md.ACT_OUT if out else md.ACT_VOLUME, entry["strip"], val)
            elif not out:
                self.device.set_value(md.ACT_PAN, entry["strip"], val)
        elif key == "automationMode":
            was, entry[key] = entry.get(key, 0.0), val
            channel, number = ((md.CC_OUT_MUTE, md.OUT_AUTO + entry["strip"]) if out
                               else (md.CC_AUTO, entry["strip"]))
            for value in (was, val):            # the current mode first: an unchanged value is ignored
                self.device.cc(channel, number, int(round(value * 127)))
        elif key in SWITCHES:
            if key == "recordArmed" and not self.a.console_arm:
                key = "selected"                    # Select in the console's record-arm mode
            if key == "selected" and val < 0.5:     # pressing a lit Select: it stays selected
                if entry["selected"] >= 0.5:
                    self.to_console(path.rsplit("/", 1)[0] + "/selected", 1.0)
                    if not self.a.console_arm:
                        self.to_console(path.rsplit("/", 1)[0] + "/recordArmed", 1.0)
                return
            channel = SWITCHES[key][2 if out else 1]
            if channel is None:
                return
            if key != "selected":
                # the DAW ignores an unchanged value, and it may have changed the switch itself
                # (selecting another track disarms one): send what it shows first
                now = self.device.number("%s_%s[%d]" % (entry["kind"], SWITCHES[key][0], entry["strip"]))
                self.device.cc(channel, entry["strip"], 127 if now >= 0.5 else 0)
            self.device.cc(channel, entry["strip"], 127 if val >= 0.5 else 0)

    def clear_solo(self):
        for e in self.channels + self.subs:
            if e.get("solo", 0.0) >= 0.5:
                self.strip_to_daw(e, "solo", 0.0, e["path"] + "/solo")
                e["solo"] = 0.0
                self.to_console(e["path"] + "/solo", 0.0)

    def all_inserts(self, chan, off):
        """The console's power button beside the insert list. The device reaches the switch of the
        selected channel only, so another channel is selected first."""
        def apply():
            if self.focus != chan:
                return self.log("SKIP", "PV", "%s/inserts/bypassAll (the DAW did not select it)" % chan)
            now = self.device.number("insall")
            for value in (now >= 0.5, off):     # the current state first: an unchanged value is ignored
                self.device.cc(md.CC_MISC, md.MISC_INSERTS_ALL, 127 if value else 0)
        if self.focus == chan:
            apply()
        else:
            self.select(chan)
            self.later("insall", 0.4, apply)

    def send_target(self, path):
        """mixer/channel/chN/sends/slotM/level|bypass -> (device target, channel, slot, mute?)."""
        parts = path.split("/")
        entry = self.entry_of("/".join(parts[:3]) + "/volume")[0]
        if entry is None or entry["kind"] != "a" or not parts[4][4:].isdigit():
            return None
        slot, what = int(parts[4][4:]) - 1, int(parts[5] == "bypass")
        if not 0 <= slot < len(entry.get("sends", ())):
            return None
        channel, number = md.SEND_AIM[entry["strip"]]
        return (channel, number, (slot, what)), entry, slot, what

    def show_transport(self, playing=None):
        """The console flips a transport button's light on every press. The DAW only reports a change, so a press
        that changes nothing (stop while stopped, play while playing) would leave the light wrong: say what is true.
        Right after a press, playing is what the press asks for, so the light does not blink while the DAW answers."""
        playing = self.playing if playing is None else playing
        self.to_console("transport/start", 1.0 if playing else 0.0)
        self.to_console("transport/stop", 0.0 if playing else 1.0)
        for field in ("record", "loop"):
            if self.device.text("t_" + field) != "":
                self.to_console("transport/" + field, self.device.number("t_" + field))

    def transport(self, name, val):
        def act(command):
            self.device.pulse(md.ACT_TRANSPORT, md.TRANSPORT.index(command))
        if name in ("rewind", "fastForward"):
            return                                  # held buttons follow PE touch
        if name in ("start", "stop"):
            self.show_transport(name == "start")    # at once: what the press asks for
        self.later("transport light 1", 0.3, self.show_transport)       # then what the DAW says
        self.later("transport light 2", 1.0, self.show_transport)
        if name == "stop":                          # the console flips the value on every press
            act("stop" if self.playing else "returnToZero")
        elif name in ("returnToZero", "record", "loop"):
            act(name)                               # record and loop flip too: every press counts
        elif name in md.TRANSPORT and val >= 0.5:
            act(name)

    def bar_button(self, path, on):
        """The console sends rewind / fastForward for Option + the transport arrows: one bar when pressed, and it
        winds while held. Its button is lit for as long."""
        released = self.bar_held.pop(path, None)
        if released:
            released.set()
        self.to_console(path, 1.0 if on else 0.0)
        if not on:
            return
        released = self.bar_held[path] = threading.Event()
        direction = -1 if path.endswith("rewind") else 1

        def run():
            pressed = time.time()
            end = pressed + HOLD_LIMIT
            answer = []

            def tapped():               # asked once, HOLD_DELAY after the press: was the button let go by then?
                if not answer:
                    answer.append(released.wait(max(0.0, pressed + HOLD_DELAY - time.time())))
                return answer[0]

            self.device.step_bar(direction, tapped)
            if tapped():
                return
            # a release that never comes (the console gone) must not leave the song running away
            self.device.wind(direction, released, lambda: self.conn is not None and time.time() < end)

        threading.Thread(target=run, daemon=True).start()

    def on_pe(self, path, on):
        if path in ("transport/rewind", "transport/fastForward"):
            self.bar_button(path, on)
            return
        parts = path.split("/")
        if len(parts) == 6 and parts[3] == "sends" and parts[5] == "level":
            found = self.send_target(path)
            if found is not None:
                self.device.touch_target(found[0], on)
        elif parts[0] == "controls" and path.endswith("/value") and self.opened and not self.opening \
                and not self.away():
            self.device.touch(md.ACT_OUT, md.OUT_KNOB + int(parts[1][1:]), on)
        elif parts[0] == "mixer" and path.endswith("/volume"):
            entry, _ = self.entry_of(path)
            if entry is not None:
                self.device.touch(md.ACT_OUT if entry["kind"] == "o" else md.ACT_VOLUME, entry["strip"], on)
                if not on:
                    self.later(path, 0.3, lambda: self.verify(path))
                    for delay in LET_GO:
                        self.later("back %s %s" % (delay, path), delay, lambda: self.push_back(path))
                else:                               # touched again: nothing to do yet
                    for what in [path] + ["back %s %s" % (delay, path) for delay in LET_GO]:
                        if what in self.timers:
                            self.timers[what].cancel()

    def verify(self, path):
        """After a fader is let go: the DAW has to show where the console left it."""
        entry, _ = self.entry_of(path)
        if entry is None or time.time() - self.held.get(path, 0) > 5.0:
            return                                  # the console did not move it
        if entry["automationMode"] > 0.1:
            return                                  # the DAW goes back to its automation: let it
        out = entry["kind"] == "o"
        shown = self.device.number("%s_vol[%d]" % (entry["kind"], entry["strip"]), -1.0)
        if abs(shown - entry["volume"]) > 0.002:
            self.log("RETRY", "--", "%s: console %.4f, DAW %.4f" % (path, entry["volume"], shown))
            self.device.set_value(md.ACT_OUT if out else md.ACT_VOLUME, entry["strip"], entry["volume"])

    def push_back(self, path):
        """A fader on an automated track was let go: the DAW returns at once, but the console drops
        what arrives then, and a flat stretch of automation sends nothing later. So once more."""
        entry, _ = self.entry_of(path)
        if entry is None or entry["automationMode"] <= 0.1 \
                or not self.same_track(entry, entry["kind"], entry["strip"]):
            return
        shown = self.device.number("%s_vol[%d]" % (entry["kind"], entry["strip"]), -1.0)
        if shown >= 0:
            self.to_console(path, shown)

    # ------------------------------------------------------------ level meters
    def output_meter(self, entry):
        """Whether Studio Pro meters this strip on its output scale. Main and Listen come from
        the all-channels bank like any channel, so the strip's bank does not tell."""
        return entry["kind"] == "o" or entry is self.main_entry or entry is self.listen_entry

    def level_of(self, entry, side):
        """0..65535 for one side of a strip."""
        if self.a.meter_test:
            n = self.channels.index(entry) if entry in self.channels else None
            if entry is self.main_entry:
                return 0xC000
            return METER_PATTERN[n] if n is not None and n < len(METER_PATTERN) else 0
        slot = 2 * (entry["strip"] + (md.CHANNELS if entry["kind"] == "o" else 0)) + side
        return console_level(self.device.levels[slot], self.output_meter(entry))

    def reduction_of(self, entry):
        """Gain reduction of a strip as the console takes it: 500 per dB."""
        strip = entry["strip"] + (md.CHANNELS if entry["kind"] == "o" else 0)
        db = self.device.levels[md.REDUCTION_AT + strip] / 16383.0 * REDUCTION_RANGE_DB
        return min(REDUCTION_MAX, int(round(db * REDUCTION_PER_DB)))

    def strip_packet(self, name, values_of):
        """A console MS packet: values of the tree's channel, sub, main and listen strips."""
        main = [self.main_entry] if self.main_entry else []
        listen = [self.listen_entry] if self.listen_entry else []
        values, segments = [], [(0, 0, 0)]          # segment 0: hardware inputs, none here
        for ident, entries in enumerate((self.channels, self.subs, main, listen), 1):
            start = len(values)
            for e in entries:
                values += values_of(e)
            segments.append((ident, start, len(values) - start))
        body = name + bytes(2) + struct.pack("<H", len(values)) + struct.pack("<%dH" % len(values), *values)
        return body + bytes([len(segments)]) + b"".join(struct.pack("<HHH", *x) for x in segments)

    def meter_payload(self):
        """Levels: one value for a mono strip and two for a stereo one."""
        return self.strip_packet(bytes(4), lambda e: [self.level_of(e, side) for side in
                                                      ((0, 1) if e.get("stereo", 1.0) >= 0.5 else (0,))])

    def reduction_payload(self):
        """Gain reduction: one value per strip, mono or stereo."""
        return self.strip_packet(b"Redu", lambda e: [self.reduction_of(e)])

    def send_meters(self, payload):
        """Like send_udp, but not logged: thirty packets a second would fill the log."""
        if self.cs_udp_port and self.peer:
            raw = fd.frame("MS", payload, fd.DAW, self.cs_tag, udp_port=self.tcp_port)
            self.udp.sendto(raw, (self.peer[0], self.cs_udp_port))

    def log_levels(self, peak, since):
        """--meter-log: every strip with a level, as dBFS left/right, and for how long it has
        not changed (a level that stays put while nothing plays is one the DAW left behind)."""
        named = [(e["label"], self.output_meter(e), 2 * (e["strip"] + (md.CHANNELS if e["kind"] == "o" else 0)))
                 for e in self.channels + ([self.main_entry] if self.main_entry else [])]
        db = lambda q, out: "-inf" if meter_db(q, out) is None else "%.0f" % meter_db(q, out)
        rows = ["%d:%s %d/%d (%s/%sdB, same %.0fs)" % (
            i + 1, name.replace(" ", "_"), peak[slot], peak[slot + 1], db(peak[slot], out), db(peak[slot + 1], out),
            time.time() - max(since[slot], since[slot + 1]))
            for i, (name, out, slot) in enumerate(named) if peak[slot] or peak[slot + 1]]
        rows += ["%s reduces %d" % (e["label"].replace(" ", "_"), self.reduction_of(e))
                 for e in self.channels + ([self.main_entry] if self.main_entry else []) if self.reduction_of(e)]
        self.log("LEVEL", "--", "playing=%d %s" % (self.playing, "; ".join(rows) or "all silent"))

    def status_loop(self):
        """Once a second: whether the console and the DAW are there, for the menu bar app."""
        path = os.path.join(LOCK_DIR, "%s.status" % re.sub(r"\W+", "_", self.a.port_name))
        stop_file = os.path.join(LOCK_DIR, "%s.stop" % re.sub(r"\W+", "_", self.a.port_name))
        failed = False
        ticked = time.time()
        while True:
            gap, ticked = time.time() - ticked, time.time()
            if gap > 5.0:                               # one tick a second: the computer slept (or stood still)
                self.log("BRIDGE", "--", "the computer was asleep for about %d s" % gap)
            if os.path.exists(stop_file):               # "please leave": as Ctrl+C does, telling the console goodbye
                try:
                    os.remove(stop_file)
                except OSError:
                    pass
                _thread.interrupt_main()
            try:
                os.makedirs(LOCK_DIR, exist_ok=True)
                with open(path + ".tmp", "w") as f:
                    json.dump({"console": getattr(self, "conn", None) is not None,
                               "channels": len(self.channels), "time": time.time()}, f)
                os.replace(path + ".tmp", path)
                failed = False
            except OSError as e:
                if not failed:
                    self.log("ERR", "--", "status file: %r" % e)
                failed = True
            ticks = getattr(self, "status_ticks", 0) + 1
            self.status_ticks = ticks
            if ticks % 5 == 0:                          # Windows: what reached us from Studio Pro
                try:
                    stats = getattr(getattr(self.device, "port", None), "stats_line", None)
                    line = stats() if stats else None
                    if line:
                        self.log("MIDI", "--", line)
                except Exception as e:                  # this loop also keeps the status file and the stop file alive
                    self.log("ERR", "--", "midi stats: %r" % e)
            time.sleep(1.0)

    def meter_loop(self):
        quiet, calm, peak, logged = 0, 0, list(self.device.levels), time.time()
        last, since = list(self.device.levels), [time.time()] * len(self.device.levels)
        while not self.stop.is_set():
            time.sleep(METER_RATE)
            if self.a.meter_log and self.channels:  # also without a console
                for i, q in enumerate(self.device.levels):
                    if q != last[i]:
                        last[i], since[i] = q, time.time()
                peak = [max(x, y) for x, y in zip(peak, self.device.levels)]
                if time.time() - logged >= 2.0:
                    self.log_levels(peak, since)
                    peak, logged = list(self.device.levels), time.time()
            if self.conn is None or not self.channels:
                continue
            try:
                live = self.a.meter_test or any(self.device.levels)
                quiet = 0 if live else quiet + 1
                if quiet <= 3:                      # a few empty frames let the meters fall
                    self.send_meters(self.meter_payload())
                calm = 0 if any(self.device.levels[md.REDUCTION_AT:]) else calm + 1
                if calm <= 3:
                    self.send_meters(self.reduction_payload())
            except Exception as e:                  # the tracks may change while we look
                self.log("ERR", "--", "meters: %r" % e)

    # ------------------------------------------------------------ markers
    def on_command(self, obj):
        if obj.get("commandCategory") != "Marker":
            return
        name = obj.get("commandName", "")
        if name == "Goto Next Marker":
            self.device.pulse(md.ACT_MARKER, md.MARKERS)
        elif name == "Goto Previous Marker":
            self.device.pulse(md.ACT_MARKER, md.MARKERS + 1)
        elif name.startswith("Recall Marker ") and name[14:].isdigit() and 1 <= int(name[14:]) <= md.MARKERS:
            self.device.pulse(md.ACT_MARKER, int(name[14:]) - 1)

    def send_markers(self):
        if self.conn is not None and self.markers:
            self.send(fd.frame("BO", songmarkers.event_list(self.markers), fd.DAW, self.cs_tag), "BO markers")

    def marker_loop(self):
        key = None
        while not self.stop.is_set():
            time.sleep(3.0)
            try:
                labels = [e["label"] for e in self.channels]
                if not labels:
                    continue
                songs = songmarkers.recent_songs(self.a.recent)
                now = (labels, [(p, os.path.getmtime(p)) for p in songs])
                if now == key:                      # nothing was saved, opened or renamed
                    continue
                song = songmarkers.find_song(labels, self.a.recent)
                markers = songmarkers.read_markers(song) if song else []
                if markers != self.markers:
                    self.markers = markers
                    self.say("%d markers from %s" % (len(markers), os.path.basename(song or "no matching song")))
                    if self.conn is not None:
                        self.send(fd.frame("BO", songmarkers.event_list(markers), fd.DAW, self.cs_tag), "BO markers")
                key = now
            except Exception as e:                  # a song being saved, a missing file
                self.log("ERR", "--", "markers: %r" % e)

    def shutdown(self):
        super().shutdown()
        self.device.close()


def default_host_name():
    """What the console's DAW list shows for this bridge (mcu/consolename.py); --host-name sets it by hand."""
    return consolename.get()


def only_one(port_name, wait=False):
    """Two bridges make two MIDI ports of one name, and the DAW talks to only one of them."""
    os.makedirs(LOCK_DIR, exist_ok=True)
    lock = open(os.path.join(LOCK_DIR, "%s.lock" % re.sub(r"\W+", "_", port_name)), "a+")
    try:
        filelock.lock(lock, wait=False)
    except OSError:
        lock.seek(0)
        running = "another cs18bridge is already running on port '%s' (process %s)" % (
            port_name, lock.read().strip() or "?")
        if not wait:
            sys.exit(running + ": stop that one first")
        print(running + ": waiting for it to stop", flush=True)
        filelock.lock(lock, wait=True)
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    return lock                                     # held while the object lives


def own_id(port_name):
    """The DAW id of this installation, made once. Studio One keeps its id across restarts and the
    console comes back to it at once; a new id each start looks like another DAW."""
    path = os.path.join(LOCK_DIR, "%s.id" % re.sub(r"\W+", "_", port_name))
    try:
        with open(path) as f:
            known = f.read().strip()
        if re.fullmatch(r"[0-9a-z]{16}", known):
            return known
    except OSError:
        pass
    new = fd.random_id()
    os.makedirs(LOCK_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write(new)
    return new


def main(argv=None):
    ap = fd.make_parser("CS18AI to Studio Pro (the \"PreSonus CS18AI\" surface device)")
    ap.set_defaults(host_name=default_host_name(), title="CS18AI", log="cs18bridge.log")
    ap.add_argument("--no-markers", dest="markers", action="store_false",
                    help="do not read markers from the saved song")
    ap.add_argument("--daw", choices=("studiopro", "mcu"), default="studiopro",
                    help="how the DAW is reached: Studio Pro's device, or as a Mackie Control surface (LUNA)")
    ap.add_argument("--mcu-units", type=int, default=6, help="Mackie Control units, 8 tracks each (--daw mcu)")
    ap.add_argument("--wait", action="store_true",
                    help="wait while another bridge holds the port instead of exiting (used at login)")
    ap.add_argument("--port-name", default=PORT, help="virtual MIDI port (default %s)" % PORT)
    ap.add_argument("--meter-test", action="store_true",
                    help="send fixed levels instead of the DAW's, to check the console's meter scale")
    ap.add_argument("--meter-log", action="store_true", help="log the DAW's channel levels every 2 s")
    ap.add_argument("--recent", default=songmarkers.RECENT,
                    help="Studio Pro's recent documents file, used to find the open song")
    ap.add_argument("--select-only", dest="console_arm", action="store_false",
                    help="treat the console's arm signal (Option + Select, or Select in its arm mode) as Select")
    ap.add_argument("--no-plugin-follow", action="store_true",
                    help="keep the open plug-in on the console when another channel is selected")
    ap.add_argument("--verbose", action="store_true", help="print every frame, not only bridge events")
    ap.add_argument("--trace", action="store_true", help="log every frame, for looking into a problem")
    ap.set_defaults(daw=consolename.daw(), mcu_units=consolename.units())      # the settings; the options override them
    a = ap.parse_args(argv)
    if not a.verbose:
        a.quiet = True
    a.id = a.id or own_id(a.port_name)
    a.wiggle = False
    a.meters = False
    a.muted, a.soloed = [], []
    lock = only_one(a.port_name, a.wait)
    # launchd stops the job with SIGTERM: leave like Ctrl+C does, telling the console goodbye
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    # also when started with SIGINT ignored (a shell's background job): the stop file ends the bridge through it
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if hasattr(signal, "SIGBREAK"):                 # Windows: Ctrl+Break
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    b = CS18Bridge(a)
    print(midiport.describe(a.port_name), flush=True)
    b.run()


if __name__ == "__main__":
    main()
