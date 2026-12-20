#!/usr/bin/env python3
"""Loopback test of cs18bridge.py: a fake console and a fake "PreSonus CS18AI" device.

The fake device behaves like studiopro-device/make_device.py as measured in Studio Pro.
"""
import json
import os
import queue
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "studiopro-device"), os.path.join(HERE, "..", "fakedaw")]

import coremidi  # noqa: E402
import fakedaw as fd  # noqa: E402
import make_device as md  # noqa: E402
import cs18bridge  # noqa: E402
import testkit  # noqa: E402
from testkit import Console, check, pe  # noqa: E402
from testkit import last_sync, marker_list, write_song  # noqa: E402

PORT = "CS18AI TEST"
RED, BLUE = 0xFF151599, 0xFF992A2A          # 0xAABBGGRR


def strip(label, num, typ="AudioTrack", inserts=()):
    return {"label": label, "num": num, "type": typ, "color": RED, "vol": 0.3 + (num % 5) * 0.1, "pan": 0.5,
            "mute": 0, "solo": 0, "sel": 0, "arm": 0, "auto": 0.0, "insall": 0, "sends": [], "inserts": list(inserts)}


def insert(name, *knobs):
    """knobs: (number, title, value)"""
    return {"name": name, "bypass": 0, "knobs": {n: [t, v] for n, t, v in knobs}}


class FakeDevice:
    def __init__(self):
        q = insert("Pro-Q 4 (8)", (2, "Band 1 Frequency", 0.3), (16, "Band Solo", 0.0))
        ds = insert("Pro-DS", (6, "Threshold", 0.4))
        chans = [strip("Kick Drum Sub Layer", 1, inserts=[q, ds]), strip("Addictive Keys", 2, inserts=[ds]),
                 strip("한글 트랙", 3), strip("Drum Bus", 4, "AudioGroup"), strip("Verb", 5, "AudioEffect")]
        self.main = strip("Main", 1, "AudioOutput")
        self.a = chans + [self.main, strip("Listen Bus", 2, "AudioOutput")]
        self.o = [strip("Phone", 3, "AudioOutput"), self.main]
        self.focus, self.open = chans[0], None
        self.aims, self.bends, self.values = {}, {}, {}     # carrier -> target, last bend; CC -> last value
        self.touches, self.actions, self.cache = [], [], {}
        self.shown = []                             # insert names as last connected
        self.inbox, self.lock, self.midi = queue.Queue(), threading.RLock(), None
        self.frozen = False                         # ignore values, as a DAW playing automation does

    def report(self, name, value):
        value = str(value)
        if self.cache.get(name) == value:
            return
        self.cache[name] = value
        text = "%s=%s" % (name, value)
        body = b"".join(bytes([(ord(c) >> 14) & 127, (ord(c) >> 7) & 127, ord(c) & 127]) for c in text)
        self.midi.send(bytes([0xF0] + md.SYSEX_HEADER) + body + b"\xF7")

    def redraw(self):
        for kind, strips, size in (("a", self.a, md.CHANNELS), ("o", self.o, md.OUTPUTS)):
            for i, c in enumerate(strips):
                for f, key in (("label", "label"), ("num", "num"), ("color", "color"), ("vol", "vol"),
                               ("pan", "pan"), ("mute", "mute"), ("solo", "solo"), ("sel", "sel"), ("arm", "arm"), ("auto", "auto")):
                    self.report("%s_%s[%d]" % (kind, f, i), c[key])
            for i in range(len(strips), len(strips) + 2):
                self.report("%s_label[%d]" % (kind, i), "")
        for prefix, typ in (("b", "AudioGroup"), ("f", "AudioEffect")):
            found = [c for c in self.a if c["type"] == typ]
            for i, c in enumerate(found):
                self.report("%s_label[%d]" % (prefix, i), c["label"])
                self.report("%s_num[%d]" % (prefix, i), c["num"])
        self.report("focus_label", self.focus["label"])
        self.report("focus_num", self.focus["num"])
        ins = self.shown
        for i in range(3):
            self.report("ins_name[%d]" % i, ins[i]["name"] if i < len(ins) else "")
            self.report("ins_bypass[%d]" % i, 0)          # Studio Pro does not report a slot's bypass
        self.report("fx_bypass", self.open["bypass"] if self.open else 0)
        self.report("fx_editor", self.open["name"] if self.open else "")
        self.report("insall", self.focus["insall"])
        self.redraw_sends()
        for n in (0, 2, 6, 16):
            title, value = (self.open["knobs"].get(n, ["", 0.0]) if self.open else ["", 0.0])
            self.report("p_title[%d]" % n, title)
            self.report("p_text[%d]" % n, "%.2f" % value if title else "")
            self.report("p_val[%d]" % n, value)

    def redraw_sends(self):
        for i, c in enumerate(self.a):
            for slot in range(len(c["sends"]) + 1 if c["sends"] else 0):
                k, x = i * md.SEND_SLOTS + slot, c["sends"][slot] if slot < len(c["sends"]) else None
                self.report("snd_port[%d]" % k, x["port"] if x else "")
                if x:
                    self.report("snd_level[%d]" % k, x["level"])
                    self.report("snd_mute[%d]" % k, x["mute"])

    def meter(self, strip, left, right):
        """One block of the device's meter report."""
        data = [0] * 64
        data[strip * 2], data[strip * 2 + 1] = left, right
        body = b"".join(bytes([v >> 7, v & 127]) for v in data)
        self.midi.send(bytes([0xF0] + md.METER_HEADER + [0]) + body + b"\xF7")

    def target(self, carrier):
        if self.aims[carrier][0] == "send":
            _, strip_index, slot, what = self.aims[carrier]
            return self.a[strip_index]["sends"][slot], "mute" if what else "level"
        channel, n = self.aims[carrier]
        if channel == md.ACT_VOLUME:
            return self.a[n], "vol"
        if channel == md.ACT_PAN:
            return self.a[n], "pan"
        if n >= md.OUT_KNOB:
            return self.open["knobs"].get(n - md.OUT_KNOB), 1
        return self.o[n], "vol"

    def handle(self, m):
        kind, ch = m[0] & 0xF0, m[0] & 0x0F
        if kind == 0xE0 and not self.frozen:
            v = (m[1] | (m[2] << 7)) / 16383.0
            if v != self.bends.get(ch) and ch in self.aims:     # a repeated value is ignored
                obj, key = self.target(ch)
                if obj is not None:
                    obj[key] = v
            self.bends[ch] = v
        elif kind == 0xB0:
            n, val = m[1], m[2]
            if (ch, n) in md.SEND_AIM:
                changed = self.values.get((ch, n)) != val
                self.values[ch, n] = val
                if changed and val:
                    code, strip_index = (val - 1) % 64, md.SEND_AIM.index((ch, n))
                    aim = ("send", strip_index, (code >> 2) & 7, code >> 5)
                    threading.Timer(0.02, self.aims.__setitem__,
                                    (md.CARRIERS - md.SEND_CARRIERS + (code & 3), aim)).start()
                return
            if ch in (md.ACT_VOLUME, md.ACT_PAN, md.ACT_OUT, md.ACT_OPEN):
                # a component action: looked at a moment later, and only if the value changed
                changed = self.values.get((ch, n)) != val
                self.values[ch, n] = val
                if changed and val:
                    threading.Timer(0.02, self.act, (ch, n, (val - 1) % 64)).start()
                return
            if ch in (md.CC_MUTE, md.CC_SOLO, md.CC_ARM):
                if self.values.get((ch, n)) == val:     # an unchanged value is ignored
                    return
                self.values[ch, n] = val
                self.a[n]["mute" if ch == md.CC_MUTE else "solo" if ch == md.CC_SOLO else "arm"] = int(val > 0)
            elif ch in (md.CC_SELECT, md.CC_OUT_SELECT) and val:
                chosen = (self.a if ch == md.CC_SELECT else self.o)[n]
                for c in self.a + self.o:
                    c["sel"] = 0
                chosen["sel"], self.focus = 1, chosen
            elif ch == md.RESEND_CHANNEL and n == md.RESEND_CC:
                self.cache.clear()
                self.shown = self.focus["inserts"]
            elif ch == md.CC_AUTO:
                self.a[n]["auto"] = round(val / 127.0 * 4) / 4.0
            elif ch == md.CC_OUT_MUTE and n >= md.OUT_AUTO:
                self.o[n - md.OUT_AUTO]["auto"] = round(val / 127.0 * 4) / 4.0
            elif ch == md.CC_MISC and n == md.MISC_INSERTS_ALL:
                self.focus["insall"] = int(val > 0)
            elif ch == md.CC_MISC and n == md.MISC_BYPASS:
                if self.open:
                    self.open["bypass"] = int(val > 0)
            elif ch == md.ACT_TOUCH:
                self.touches.append((self.aims.get(n), val > 0))
            elif ch == md.ACT_TRANSPORT:
                self.actions.append(("transport", md.TRANSPORT[n], val))
            elif val and ch == md.ACT_MARKER:
                self.actions.append(("marker", n))
        self.redraw()

    def act(self, ch, n, code):
        """What the component does when it sees the parameter."""
        with self.lock:
            if ch in (md.ACT_VOLUME, md.ACT_PAN, md.ACT_OUT):
                self.aims[code] = (ch, n)
            else:
                ins = self.focus["inserts"]
                if n == md.ACT_REFRESH:
                    self.shown = ins
                elif n < len(ins):
                    self.open = ins[n]
                self.redraw()

    def run(self):
        while True:
            msg = self.inbox.get()
            with self.lock:
                self.handle(msg)


def main():
    tmp = tempfile.mkdtemp(prefix="cs18dev_test_")
    log = os.path.join(tmp, "b.log")
    song, recent, names = (os.path.join(tmp, n) for n in ("Test.song", "recent.settings", "names.json"))
    with open(recent, "w") as f:
        f.write('<Url type="1" url="file://%s"/>' % song)
    with open(names, "w") as f:
        json.dump({"Pro-Q 4": "{Q}", "Pro-DS": "{D}"}, f)
    daw = FakeDevice()
    write_song(song, [c["label"] for c in daw.a[:5]], [("2", 8, "Start"), ("0", 64, "Drop")])
    daw.values.update({(md.ACT_OPEN, 0): 65, (md.ACT_VOLUME, 0): 65})     # left over from an earlier bridge
    disc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    disc.bind(("127.0.0.1", 0))
    disc.settimeout(5)
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "cs18bridge.py"), "--bind", "127.0.0.1",
                             "--announce-addr", "127.0.0.1", "--discovery-port", str(disc.getsockname()[1]),
                             "--port-name", PORT, "--daw", "studiopro", "--log", log, "--interval", "0.3", "--recent", recent],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                            env=dict(os.environ, CS18_PLUGIN_NAMES=names))
    try:
        port = None
        while port is None:
            pkt, _ = disc.recvfrom(2048)
            if pkt[6:8] == b"DA":
                port = struct.unpack("<H", pkt[4:6])[0]
        t0 = time.time()
        while daw.midi is None and time.time() - t0 < 5:
            try:
                daw.midi = coremidi.HostSide(PORT, daw.inbox.put)
            except OSError:
                time.sleep(0.1)
        check(daw.midi is not None, "one virtual port '%s'" % PORT)
        threading.Thread(target=daw.run, daemon=True).start()
        con = Console(port)
        meters = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        meters.bind(("127.0.0.1", 0))
        con.send("UM", struct.pack("<H", meters.getsockname()[1]))
        con.send("JM", fd.jm({"id": "Subscribe", "clientInternalName": "professorx"}))
        con.pump(0.5)
        frames = []

        def got(wait, *sends):
            con.take()
            for s in sends:
                con.send(*s)
            end = time.time() + wait
            while time.time() < end:
                con.send("KA", b"")
                con.pump(0.3)
            frames[:] = con.take()
            return con.pvs(frames)

        def pv(path, v):
            return ("PV", fd.pv(path, v))

        con.take()
        with daw.lock:
            daw.redraw()
        t0, tree = time.time(), None
        while tree is None and time.time() - t0 < 6:
            con.send("KA", b"")
            con.pump(0.5)
            found = last_sync(con.frames)
            if found and found["children"]["mixer"]["children"]["channel"].get("children"):
                tree = found
        check(tree is not None, "console gets the mixer without any paging")
        got(1.5)
        tree = last_sync(frames) or tree
        mixer = tree["children"]["mixer"]["children"]
        nodes = mixer["channel"]["children"]
        val = lambda i: nodes["ch%d" % i]["values"]
        check([val(i)["label"] for i in range(1, len(nodes) + 1)] ==
              ["Kick Drum Sub Layer", "Addictive Keys", "한글 트랙", "Drum Bus", "Verb"], "full names, also Korean")
        check([val(i)["type"] for i in (1, 4, 5)] == ["AudioTrack", "AudioGroup", "AudioEffect"], "types from banks")
        check([n["values"]["label"] for n in mixer["sub"]["children"].values()] == ["Phone"],
              "outputs other than Main in mixer/sub")
        c1, c2 = "mixer/channel/ch1", "mixer/channel/ch2"
        for path, v, obj, key in ((c1 + "/volume", 0.25, daw.a[0], "vol"), (c2 + "/volume", 0.8, daw.a[1], "vol"),
                                  (c1 + "/pan", 0.7, daw.a[0], "pan"), ("mixer/main/ch1/volume", 0.6, daw.main, "vol"),
                                  ("mixer/sub/ch1/volume", 0.4, daw.o[0], "vol")):
            others = [(c["vol"], c["pan"]) for c in daw.a + daw.o if c is not obj]
            got(0.8, ("PE", pe(path, True)), pv(path, v), ("PE", pe(path, False)))
            check(abs(obj[key] - v) < 0.001 and others == [(c["vol"], c["pan"]) for c in daw.a + daw.o if c is not obj],
                  "%s reaches only its parameter" % path)
        check(daw.touches[-2:] == [((md.ACT_OUT, 0), True), ((md.ACT_OUT, 0), False)], "touch and release")
        paths = ["mixer/channel/ch%d/volume" % i for i in (1, 2, 3, 4)]
        steps = [("PE", pe(x, True)) for x in paths]
        for k in range(1, 9):                       # four fingers moving together
            steps += [pv(x, 0.1 * j + 0.02 * k) for j, x in enumerate(paths, 1)]
        got(2.0, *(steps + [("PE", pe(x, False)) for x in paths]))
        check([round(daw.a[i]["vol"], 2) for i in range(4)] == [0.26, 0.36, 0.46, 0.56],
              "four faders at once each reach their own channel")
        got(0.8, pv(c1 + "/volume", 0.8))
        got(0.8, pv(c1 + "/volume", 0.8))
        check(abs(daw.a[0]["vol"] - 0.8) < 0.001, "the same value twice still arrives")
        with daw.lock:
            daw.a[1]["vol"] = 0.55
            daw.redraw()
        check(abs(got(1.0).get(c2 + "/volume", 0) - 0.55) < 0.001, "a fader moved in the DAW reaches the console")
        p = got(1.0, pv(c2 + "/mute", 1.0), pv(c2 + "/solo", 1.0))
        check(daw.a[1]["mute"] and daw.a[1]["solo"] and p.get("mixer/anySolo") == 1.0, "mute and solo")
        got(1.0, pv(c1 + "/selected", 1.0))
        p = got(1.2, pv(c2 + "/recordArmed", 1.0))
        check(daw.a[1]["arm"] == 1 and daw.a[0]["sel"] == 1, "Option + Select arms and leaves the selection")
        with daw.lock:
            daw.a[1]["arm"] = 0                     # disarmed in the DAW
            daw.redraw()
        check(got(1.2).get(c2 + "/recordArmed") == 0.0, "the console follows the DAW's arm state")
        got(1.2, pv(c2 + "/recordArmed", 1.0))
        check(daw.a[1]["arm"] == 1, "a track the DAW disarmed can be armed again")
        got(1.2, pv(c2 + "/recordArmed", 0.0))
        check(daw.a[1]["arm"] == 0, "and disarmed from the console")
        got(1.0, pv(c1 + "/selected", 1.0))
        p = got(1.2, pv(c2 + "/selected", 1.0))
        check(daw.a[1]["sel"] == 1 and p.get(c1 + "/selected") == 0.0 and p.get("mixer/focus/path") == c2,
              "Select moves the DAW's selection and puts the old light out")
        got(1.2, pv(c1 + "/selected", 1.0))
        tree = last_sync(frames) or last_sync(con.frames)
        got(1.0, pv(c2 + "/selected", 1.0))
        p = got(1.5, pv(c1 + "/selected", 1.0))
        con.take()
        t0, answered = time.time(), None
        con.send("PV", fd.pv(c1 + "/inserts/slot1/edit", 1.0))
        while answered is None and time.time() - t0 < 2.0:
            con.pump(0.02)
            if "surface/focusDeviceName" in con.pvs(con.frames):
                answered = time.time() - t0
        check(answered is not None and answered < 0.15, "the console is answered at once (%.2f s)" % (answered or 9))
        early = con.pvs(con.frames)
        p = dict(early, **got(2.0))
        q = daw.a[0]["inserts"][0]
        check(daw.open is q and p.get(c1 + "/inserts/slot1/edit") == 1.0
              and p.get("surface/focusDeviceName") == "Pro-Q 4 (8)", "opening an insert")
        check(p.get("controls/p2/title") == "Band 1 Frequency" and abs(p.get("controls/p2/value") - 0.3) < 0.001,
              "knob titles (full) and values")
        for slot in (2, 1, 2, 1):                   # a finger tapping around
            con.send(*pv(c1 + "/inserts/slot%d/edit" % slot, 1.0))
            con.pump(0.3)
        got(1.5)
        check(daw.open is q, "taps in quick succession end on the last one")
        got(1.0, ("PE", pe("controls/p2/value", True)), pv("controls/p2/value", 0.9),
            ("PE", pe("controls/p2/value", False)))
        check(abs(q["knobs"][2][1] - 0.9) < 0.001, "a console knob moves the parameter")
        got(1.0, pv("controls/p16/value", 1.0))
        check(q["knobs"][16][1] == 1.0, "a console button switches the parameter")
        burst = [pv("mixer/channel/ch%d/automationMode" % (i + 1), 0.75) for i in range(5)]
        burst += [pv("mixer/sub/ch1/automationMode", 0.75)]
        got(1.5, *burst)
        check([c["auto"] for c in daw.a[:5]] + [daw.o[0]["auto"]] == [0.75] * 6,
              "every channel of an automation burst changes mode")
        got(0.8, pv("mixer/channel/ch2/automationMode", 0.25))
        with daw.lock:
            daw.a[1]["auto"] = 0.5                  # changed in the DAW
            daw.redraw()
        p = got(1.5)
        check(p.get("mixer/channel/ch2/automationMode") == 0.5, "the console follows the DAW's automation mode")
        got(0.8, pv("mixer/channel/ch2/automationMode", 0.25))
        check(daw.a[1]["auto"] == 0.25, "a mode the console sent before is applied again")
        got(1.0, pv("mixer/channel/ch3/solo", 1.0), pv("mixer/channel/ch4/solo", 1.0))
        p = got(1.0, pv("mixer/anySolo", 0.0))
        check(not any(c["solo"] for c in daw.a) and p.get("mixer/channel/ch4/solo") == 0.0
              and p.get("mixer/anySolo") == 0.0, "Solo Clear clears every solo")
        got(1.0, ("PE", pe(c1 + "/selected", True)), pv(c1 + "/selected", 1.0))
        p = got(1.0, pv(c1 + "/inserts/bypassAll", 1.0))
        check(daw.a[0]["insall"] == 1 and p.get(c1 + "/inserts/bypassAll") == 1.0, "all inserts off")
        got(1.0, pv(c1 + "/inserts/bypassAll", 0.0))
        check(daw.a[0]["insall"] == 0, "and on again")
        with daw.lock:
            for i, level in ((0, 0.4), (1, 0.6)):
                daw.a[i]["sends"] = [{"port": "Verb", "level": level, "mute": 0},
                                     {"port": "Delay", "level": 0.2, "mute": 0}]
            daw.redraw()
        got(2.0)
        with daw.lock:
            daw.a[1]["sends"][0]["level"] = 0.7     # moved in the DAW
            daw.redraw()
        p = got(1.5)
        check(abs(p.get("mixer/channel/ch2/sends/slot1/level", 0) - 0.7) < 1e-6,
              "a send moved in the DAW moves on the console")
        s1, s2 = "mixer/channel/ch1/sends/slot1/level", "mixer/channel/ch2/sends/slot2/level"
        got(1.5, ("PE", pe(s1, True)), ("PE", pe(s2, True)), pv(s1, 0.8), pv(s2, 0.3), pv(s1, 0.85),
            ("PE", pe(s1, False)), ("PE", pe(s2, False)))
        check(abs(daw.a[0]["sends"][0]["level"] - 0.85) < 0.001 and abs(daw.a[1]["sends"][1]["level"] - 0.3) < 0.001
              and daw.a[0]["sends"][1]["level"] == 0.2 and daw.a[1]["sends"][0]["level"] == 0.7,
              "two send faders reach only their own sends")
        got(1.0, pv("mixer/channel/ch1/sends/slot2/bypass", 1.0))
        check(daw.a[0]["sends"][1]["mute"] == 1.0 and abs(daw.a[0]["sends"][1]["level"] - 0.2) < 0.001,
              "a send's power button mutes that send")
        p = got(2.0, pv(c1 + "/inserts/slot1/bypass", 1.0))
        check(q["bypass"] == 1 and p.get(c1 + "/inserts/slot1/bypass") == 1.0, "bypass of the open insert")
        other = daw.a[0]["inserts"][1]
        b1, b2 = c1 + "/inserts/slot1/bypass", c1 + "/inserts/slot2/bypass"
        p = got(1.5, pv(b2, 1.0))
        check(other["bypass"] == 1 and p.get(b2) == 1.0, "bypass of another insert")
        check(not any(k.endswith("/edit") or k == "surface/focusDeviceName" or k.startswith("controls/p") for k in p)
              and q["bypass"] == 1, "the console's plug-in screen is not switched for it")
        p = got(3.5)
        check(daw.open is q and abs(p.get("controls/p2/value", 0.9) - 0.9) < 0.001,
              "the DAW goes back to the open insert after a moment")
        con.take()
        for v in (0.0, 1.0, 0.0):                   # tapping faster than the DAW can switch
            con.send(*pv(b2, v))
            con.pump(0.15)
        got(2.0)
        check(other["bypass"] == 0, "only the last of quick taps counts")
        con.take()
        seen = []
        for v in (1.0, 0.0, 1.0, 0.0):
            con.send(*pv(b2, v))
            con.pump(0.12)
            seen += [con.pvs([f]).get(b2) for f in con.take() if b2 in con.pvs([f])]
            seen.append("tap %d" % v)
        con.pump(1.5)
        seen += [con.pvs([f]).get(b2) for f in con.take() if b2 in con.pvs([f])]
        last = [x for x in seen[seen.index("tap 0", len(seen) - 3) + 1:] if not isinstance(x, str)]
        check(other["bypass"] == 0 and all(x == 0.0 for x in last), "no older result turns the light back")
        got(1.0, pv(b2, 1.0))
        got(2.5, ("PE", pe("controls/p2/value", True)), pv("controls/p2/value", 0.6),
            ("PE", pe("controls/p2/value", False)))
        check(daw.open is q and abs(other["knobs"].get(2, ["", -1])[1] - (-1)) < 0.001,
              "a knob touched while away goes back first and leaves the other plug-in alone")
        got(1.0, ("PE", pe("controls/p2/value", True)), pv("controls/p2/value", 0.7),
            ("PE", pe("controls/p2/value", False)))
        check(abs(q["knobs"][2][1] - 0.7) < 0.001, "and works again once back")
        p = got(1.0, pv(b1, 0.0))
        check(q["bypass"] == 0 and p.get(b1) == 0.0, "bypass of the open insert off again")
        p = got(2.5, pv(c2 + "/selected", 1.0))
        check(daw.open is daw.a[1]["inserts"][0] and p.get("surface/focusDeviceName") == "Pro-DS",
              "the open plug-in follows Select")
        p = got(2.0, pv("mixer/channel/ch3/selected", 1.0))
        check(p.get("surface/focusDeviceName") == "" and p.get("controls/p6/title") == "",
              "a channel without inserts empties the plug-in screen")

        lit = cs18bridge.console_level
        check([lit(q) >> 8 for q in (12450, 9285, 6605, 4465, 408, 0)] == [0xFF, 0xC6, 0xAD, 0xA1, 0, 0],
              "channel levels reach the LED of the dB Studio Pro shows")
        check([lit(int(16383 * (db + 60) / 66.0) + 1, True) >> 8 for db in (0, -6, -20, -45)]
              == [0xFF, 0xCA, 0xAC, 0x98] and lit(0, True) == 0, "output levels use the Main meter's scale")
        meters.settimeout(1.0)
        with daw.lock:
            daw.meter(0, 9285, 0)                   # channel 1, left: -8 dB
        seen, end = None, time.time() + 3
        while time.time() < end:
            con.send("KA", b"")
            try:
                pkt = meters.recvfrom(4096)[0]
            except socket.timeout:
                continue
            if pkt[6:8] == b"MS":
                body = pkt[12:]
                count = struct.unpack("<H", body[6:8])[0]
                values = struct.unpack("<%dH" % count, body[8:8 + 2 * count])
                if values and values[0]:
                    seen = (values[0], values[1], body[8 + 2 * count])
                    break
        check(seen is not None and seen[0] >> 8 == 0xC6 and seen[1] == 0 and seen[2] == 5,
              "the DAW's level arrives at the console as a meter packet %s" % (seen,))
        with daw.lock:
            daw.meter(daw.a.index(daw.main), 13405, 13405)      # Main: -6 dB on its own scale
        top, end = None, time.time() + 3
        while time.time() < end:
            con.send("KA", b"")
            try:
                pkt = meters.recvfrom(4096)[0]
            except socket.timeout:
                continue
            if pkt[6:8] == b"MS":
                body = pkt[12:]
                count = struct.unpack("<H", body[6:8])[0]
                values = struct.unpack("<%dH" % count, body[8:8 + 2 * count])
                tail = body[8 + 2 * count:]
                segs = [struct.unpack("<HHH", tail[1 + 6 * i:7 + 6 * i]) for i in range(tail[0])]
                start, size = next((o, n) for i, o, n in segs if i == 3)
                if size and values[start]:
                    top = values[start]
                    break
        check(top is not None and top >> 8 == 0xCA, "Main reaches the console on the output scale %s" % (top,))
        with daw.lock:                              # channel 2 takes off 14.4 dB (a tenth of 144)
            slot = md.REDUCTION_AT + 1
            data = [0] * 64
            data[slot % 64] = 1638
            body = b"".join(bytes([v >> 7, v & 127]) for v in data)
            daw.midi.send(bytes([0xF0] + md.METER_HEADER + [slot // 64]) + body + b"\xF7")
        found, end = None, time.time() + 3
        while time.time() < end and not found:
            con.send("KA", b"")
            try:
                pkt = meters.recvfrom(4096)[0]
            except socket.timeout:
                continue
            if pkt[6:8] == b"MS" and pkt[12:16] == b"Redu":
                body = pkt[12:]
                count = struct.unpack("<H", body[6:8])[0]
                values = struct.unpack("<%dH" % count, body[8:8 + 2 * count])
                if any(values):
                    tail = body[8 + 2 * count:]
                    segs = [struct.unpack("<HHH", tail[1 + 6 * i:7 + 6 * i]) for i in range(tail[0])]
                    found = (count, values, segs)
        strips = sum(n for _, _, n in found[2]) if found else 0
        check(found is not None and found[1][1] == 7199 and sum(found[1]) == 7199
              and found[0] == strips == len(daw.a) + len(daw.o) - 1,
              "gain reduction: one value per strip, on the right one %s" % (found[0] if found else None,))

        daw.actions.clear()
        got(1.0, ("JM", fd.jm({"id": "InvokeCommand", "commandCategory": "Marker", "commandName": "Recall Marker 2"})),
            ("JM", fd.jm({"id": "InvokeCommand", "commandCategory": "Marker", "commandName": "Goto Next Marker"})))
        check(daw.actions == [("marker", 1), ("marker", md.MARKERS)], "marker recall and next marker")
        daw.actions.clear()
        got(1.0, pv("transport/start", 1.0), ("PE", pe("transport/rewind", True)), ("PE", pe("transport/rewind", False)))
        check(("transport", "start", 127) in daw.actions and ("marker", md.BAR_BACK) in daw.actions, "transport")
        check(daw.actions.count(("marker", md.BAR_BACK)) == 1, "Option + rewind is one bar back")
        daw.actions.clear()
        r = got(1.2, ("PE", pe("transport/fastForward", True)))
        check(daw.actions.count(("marker", md.BAR_FWD)) == 1 and ("transport", "fastForward", 127) in daw.actions
              and ("transport", "fastForward", 0) not in daw.actions and r.get("transport/fastForward") == 1.0,
              "held, one bar and then Studio Pro winds, with the button lit %r" % daw.actions)
        r = got(0.6, ("PE", pe("transport/fastForward", False)))
        check(daw.actions.count(("transport", "fastForward", 0)) == 1 and r.get("transport/fastForward") == 0.0,
              "let go, the winding stops and the light goes out")
        # the lights: a press that changes nothing in the DAW (stop while stopped) must not leave the console's light off
        r = got(1.5, pv("transport/stop", 1.0))
        r = got(0.1, pv("transport/stop", 0.0))
        check(r.get("transport/stop") == 1.0, "the light is corrected at once, before the DAW has answered")
        r = got(1.5, pv("transport/stop", 1.0))
        r = got(1.5, pv("transport/stop", 0.0))
        check(r.get("transport/stop") == 1.0 and r.get("transport/start") == 0.0,
              "the console's own flip of the stop light is corrected from the DAW's state %s" % {k: v for k, v in r.items() if k.startswith("transport")})
        daw.actions.clear()
        got(1.0, pv("transport/record", 1.0))       # the console sends 1, 0, 1, ... press by press
        got(1.0, pv("transport/record", 0.0))
        check(daw.actions.count(("transport", "record", 127)) == 2, "each press of record reaches the DAW")
        write_song(song, [c["label"] for c in daw.a[:5]], [("2", 8, "Start"), ("0", 64, "Drop"), ("3", 96, "End")])
        got(3.0)
        check([m[2] for m in marker_list(frames) or []] == ["Start", "Drop", "End"], "markers from the saved song")
        with daw.lock:
            daw.aims.clear()                        # as after a DAW restart
        got(0.8, pv(c1 + "/volume", 0.33))
        check(abs(daw.a[0]["vol"] - 0.33) < 0.001, "a fader still works after the DAW lost the aim")

        got(1.5, pv(c2 + "/selected", 1.0))
        got(1.5, pv(c1 + "/selected", 1.0))
        tree = last_sync(con.frames) or last_sync(frames) or tree
        with daw.lock:
            daw.a.insert(1, strip("New Track", 2))
            for n, c in enumerate(daw.a[:6]):
                c["num"] = n + 1
            daw.redraw()
        got(2.5)
        tree = last_sync(frames)
        chs = tree["children"]["mixer"]["children"]["channel"]["children"] if tree else {}
        names_of = lambda i: [v["values"]["deviceName"] for v in
                              chs["ch%d" % i]["children"]["inserts"].get("children", {}).values()]
        check(tree and names_of(2) == [] and names_of(1) == ["Pro-Q 4 (8)", "Pro-DS"],
              "insert lists do not move to the wrong track")
        check(tree and tree["children"]["mixer"]["children"]["channel"]["children"]["ch2"]["values"]["label"]
              == "New Track", "a new track reaches the console")
        with daw.lock:                              # other outputs listed between the tracks and Main
            plain = daw.a
            tracks = [c for c in plain if c["type"] != "AudioOutput"]
            daw.a = tracks + [c for c in daw.o if c is not daw.main] + [c for c in plain if c not in tracks]
            daw.redraw()
        got(2.5)
        mixer = (last_sync(frames) or tree)["children"]["mixer"]["children"]
        names_in = lambda group: [n["values"]["label"] for n in mixer[group].get("children", {}).values()]
        check("Phone" not in names_in("channel") and names_in("sub") == ["Phone"] and names_in("main") == ["Main"],
              "outputs in the strip list are not tracks %s" % names_in("channel"))
        with daw.lock:
            daw.a = plain
            daw.redraw()
        got(2.5)
        with daw.lock:                              # two tracks trade places
            daw.a[0], daw.a[1] = daw.a[1], daw.a[0]
            daw.a[0]["num"], daw.a[1]["num"] = daw.a[1]["num"], daw.a[0]["num"]
            for c in daw.a + daw.o:
                c["sel"] = 0
            daw.focus, daw.a[2]["sel"] = daw.a[2], 1        # the song comes up with track 3 selected
            daw.redraw()
        moved = sorted(k for k in got(2.5) if k.endswith(("/volume", "/pan")))
        check(last_sync(frames)["children"]["mixer"]["children"]["focus"]["values"]["path"] == "mixer/channel/ch3",
              "the console opens on the selected track, not on the first")
        check(not moved, "no value goes to the fader of another track while strips move %s" % (moved,))
        con.take()                                  # the DAW goes back right after the console lets go
        for step in (("PE", pe("mixer/channel/ch1/volume", True)), pv("mixer/channel/ch1/volume", 0.9),
                     ("PE", pe("mixer/channel/ch1/volume", False))):
            con.send(*step)
        time.sleep(0.2)
        with daw.lock:
            daw.a[0]["vol"] = 0.31
            daw.redraw()
        p = got(2.0)
        check(abs(p.get("mixer/channel/ch1/volume", -1) - 0.31) < 0.001,
              "a value the DAW sets right after a touch still reaches the console %s" % p.get("mixer/channel/ch1/volume"))
        for mode, value, expected in ((0.5, 0.91, 0), (0.0, 0.17, 1)):     # the check after letting go
            with daw.lock:
                daw.a[0]["auto"], daw.frozen = mode, True
                daw.redraw()
            got(1.0)
            seen = open(log, encoding="utf-8").read().count(" RETRY ")
            got(1.5, ("PE", pe("mixer/channel/ch1/volume", True)), pv("mixer/channel/ch1/volume", value),
                ("PE", pe("mixer/channel/ch1/volume", False)))
            sent = open(log, encoding="utf-8").read().count(" RETRY ") - seen
            check(sent == expected, "automation %s: the value is %s again %d" %
                  ("Touch" if mode else "off", "not pushed" if mode else "pushed", sent))
        with daw.lock:
            daw.a[0]["auto"] = 0.5                  # Touch: the DAW returns as soon as the fader is let go
            daw.redraw()
        got(1.0)
        got(0.1, ("PE", pe("mixer/channel/ch1/volume", True)), pv("mixer/channel/ch1/volume", 0.9),
            ("PE", pe("mixer/channel/ch1/volume", False)))
        with daw.lock:
            daw.a[0]["vol"] = 0.31
            daw.redraw()
        got(0.5)                                    # the console takes no value this soon after letting go
        p = got(1.5)
        check(abs(p.get("mixer/channel/ch1/volume", -1) - 0.31) < 0.001,
              "the DAW's value goes again once the console takes values %s" % p.get("mixer/channel/ch1/volume"))
        with daw.lock:
            daw.a[0]["vol"] = 0.62
            daw.redraw()
        got(1.0)
        got(0.1, ("PE", pe("mixer/channel/ch1/volume", True)), pv("mixer/channel/ch1/volume", 0.9),
            ("PE", pe("mixer/channel/ch1/volume", True)), ("PE", pe("mixer/channel/ch1/volume", False)))
        with daw.lock:
            daw.a[0]["vol"] = 0.44
            daw.redraw()
        got(1.6)
        p = got(0.4, ("PE", pe("mixer/channel/ch1/volume", False)))
        check(abs(p.get("mixer/channel/ch1/volume", -1) - 0.44) < 0.001,
              "a second release a second later is answered at once %s" % p.get("mixer/channel/ch1/volume"))
        with daw.lock:
            daw.frozen = False
        with daw.lock:                              # an insert added in the DAW, nothing else touched
            daw.shown = daw.focus["inserts"]
            daw.redraw()
        got(1.5)
        before = daw.focus["inserts"]
        with daw.lock:
            daw.focus["inserts"] = before + [insert("Gate")]
        got(3.0)
        found = last_sync(frames)
        listed = [n["values"]["deviceName"] for c in (found["children"]["mixer"]["children"]["channel"]["children"].values()
                  if found else []) for n in c.get("children", {}).get("inserts", {}).get("children", {}).values()]
        check("Gate" in listed, "an insert added in the DAW reaches the console by itself %s" % listed)
        with daw.lock:
            daw.focus["inserts"] = before
        got(2.0)
        with daw.lock:                              # the DAW has the plug-in in focus before the console asks
            daw.focus = next(c for c in daw.a if c["inserts"] and c["inserts"][0]["name"].startswith("Pro-Q"))
            daw.shown, daw.open = daw.focus["inserts"], daw.focus["inserts"][0]
            n = daw.a.index(daw.focus) + 1
            daw.redraw()
        got(1.5)
        p = got(3.0, pv("mixer/channel/ch%d/inserts/slot1/edit" % n, 1.0))
        check(abs(p.get("controls/p2/value", -1) - daw.open["knobs"][2][1]) < 0.001,
              "a plug-in the DAW already shows gets its knobs %s" % p.get("controls/p2/value"))
        with daw.lock:                              # a song without tracks: only Main and Listen remain
            daw.a = [daw.main, daw.a[-1]]
            daw.redraw()
        got(2.5)
        mixer = (last_sync(frames) or {"children": {"mixer": {"children": {}}}})["children"]["mixer"]["children"]
        check("main" in mixer and not mixer["channel"].get("children")
              and mixer["main"]["children"]["ch1"]["values"]["label"] == "Main",
              "no tracks: Main and Listen are not shown as channels")

        def drain(sock):
            out = []
            sock.settimeout(0.05)
            try:
                while True:
                    out.append(sock.recvfrom(4096)[0])
            except OSError:
                return out

        def heard(secs):                            # discovery packet types the bridge sends
            end, seen = time.time() + secs, set()
            while time.time() < end:
                seen.update(p[6:8] for p in drain(disc))
            return seen

        with daw.lock:                              # a level and a reduction that must not stay
            for slot, level in ((0, 9000), (md.REDUCTION_AT, 1638)):
                data = [0] * 64
                data[slot % 64] = level
                body = b"".join(bytes([v >> 7, v & 127]) for v in data)
                daw.midi.send(bytes([0xF0] + md.METER_HEADER + [slot // 64]) + body + b"\xF7")
        time.sleep(0.5)
        drain(meters)
        drain(disc)
        song_a, song_o = daw.a, daw.o
        with daw.lock:                              # the DAW quits: every strip empties
            daw.a, daw.o = [], []
            daw.redraw()
        seen = heard(1.0)
        last = {}
        for pkt in drain(meters):
            if pkt[6:8] == b"MS":
                count = struct.unpack("<H", pkt[18:20])[0]
                last[pkt[12:16]] = struct.unpack("<%dH" % count, pkt[20:20 + 2 * count])
        check(len(last) == 2 and all(v and not any(v) for v in last.values()),
              "the meters are sent empty when the DAW goes")
        seen |= heard(3.0)
        con.s.settimeout(1.0)
        try:
            while con.s.recv(65536):
                pass
            closed = True
        except OSError:
            closed = False
        drain(disc)
        check(b"DL" in seen and closed and b"DA" not in heard(1.0), "without a song the bridge leaves the console")
        with daw.lock:
            daw.a, daw.o = song_a, song_o
            daw.redraw()
        check(b"DA" in heard(3.0), "it comes back with the next song")
        con.s.close()
        # after a long run the status loop must still be there: it writes the status file the menu bar app shows and
        # watches the stop file (it once died on a mistake in a rarely run line, and the app said "waiting")
        import re as _re
        base = os.path.join(cs18bridge.LOCK_DIR, _re.sub(r"\W+", "_", PORT))
        with open(base + ".status") as f:
            age = time.time() - json.load(f)["time"]
        check(age < 3.0, "the status file is still written every second (%.1f s old)" % age)
        open(base + ".stop", "w").close()
        try:
            proc.wait(8)
            check(True, "the stop file ends the bridge")
            with open(log, encoding="utf-8", errors="replace") as f:
                written = f.read()
            check(written.startswith("---- 20") and "CS18AI disconnected after" in written
                  and "the console closed the connection" in written, "the log says the day and why a connection ended")
        except subprocess.TimeoutExpired:
            check(False, "the stop file ends the bridge")
        for ext in (".status", ".lock", ".id", ".stop"):                 # the test's own port name: leave nothing behind
            try:
                os.remove(base + ext)
            except OSError:
                pass
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        print("bridge log:", log)
    import fp16plug
    shipped = os.environ.pop("CS18_PLUGIN_NAMES", None)
    here = (fp16plug.SURFACE_DATA, fp16plug.NAMES)
    fp16plug.SURFACE_DATA, fp16plug.NAMES = "/nonexistent", "/nonexistent"       # only the shipped list
    names = fp16plug.load_plugin_names()
    fp16plug.SURFACE_DATA, fp16plug.NAMES = here
    if shipped:
        os.environ["CS18_PLUGIN_NAMES"] = shipped
    check(len(names) >= 70 and names.get("Compressor") == "{54F19B72-352C-4AA5-A2AF-67F86F30D6BE}",
          "Studio Pro's built-in plug-ins come with the bridge (%d names)" % len(names))
    check(fp16plug.full_name("Studio...", names) == "Studio...", "an ambiguous short name is left as it is")
    print("\nALL %d CHECKS PASSED" % testkit.ok)


if __name__ == "__main__":
    main()
