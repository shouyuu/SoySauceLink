#!/usr/bin/env python3
"""Look at what a DAW says to a Mackie Control (MCU) surface. macOS only (it makes virtual MIDI ports).

    python3 tools/mcu_sniff.py [--units 2] [--log mcu-sniff.log]

It makes one virtual MIDI port pair per unit ("SoySauce MCU 1", "SoySauce MCU 2", ...) that looks like a Mackie
Control, answers the connection handshake, and writes everything the DAW sends (faders, buttons, lights, names,
meters) to the log and the screen. In the DAW, add a Mackie Control surface that uses these ports, open a session and
work in it: move faders, mute, solo, select, play, stop, rename a track.

Commands can also be put in a file (--cmd, default mcu-sniff.cmd next to the log), one per line, and are run within
a second; the file is emptied after that. This is how the tests were scripted:
  fader U S V      move fader S (1-8, or m for the master) of unit U to V (0-16383), with a touch before and after
  bend U S V       the same without the touch
  vpot U S N       turn V-Pot S by N ticks (negative: the other way)
  press U NAME     press and release a button: mute 3, solo 1, rec 2, select 4, play, stop, bank right, ... or 0xNN
  hold U NAME on|off     press or release without the other half (touch, rewind, fast forward)
  wait SECONDS     pause
  note TEXT        a line in the log
Press Return in this window to send a test to the DAW and watch what it does with it:
  1 move fader 1 to about 3/4, with a touch      2 toggle mute of strip 1      3 toggle solo of strip 1
  4 select strip 1                                5 Play                        6 Stop
  7 Bank right                                    8 Bank left                   9 move the master fader
Stop with Ctrl+C: a summary of the kinds of message it saw is printed.
"""
import argparse
import collections
import os
import random
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mcu"))
import midiport  # noqa: E402

BUTTONS = {0x2E: "bank left", 0x2F: "bank right", 0x30: "channel left", 0x31: "channel right", 0x32: "flip",
           0x33: "global view", 0x34: "name/value", 0x35: "smpte/beats", 0x46: "shift", 0x47: "option", 0x48: "control",
           0x49: "alt", 0x4A: "read/off", 0x4B: "write", 0x4C: "trim", 0x4D: "touch", 0x4E: "latch", 0x4F: "group",
           0x54: "marker", 0x56: "cycle", 0x59: "click", 0x5A: "solo (all)", 0x5B: "rewind", 0x5C: "fast forward",
           0x5D: "stop", 0x5E: "play", 0x5F: "record", 0x28: "assign track", 0x29: "assign send", 0x2A: "assign pan",
           0x2B: "assign plug-in", 0x2C: "assign eq", 0x2D: "assign instrument", 0x70: "master touch"}
KINDS = ("rec", "solo", "mute", "select", "v-select")


def note_name(n):
    if n < 0x28:
        return "%s %d" % (KINDS[n // 8], n % 8 + 1)
    if 0x68 <= n <= 0x6F:
        return "fader touch %d" % (n - 0x68 + 1)
    return BUTTONS.get(n, "note 0x%02X" % n)


class Unit:
    def __init__(self, sniffer, index, name):
        self.s, self.index, self.name = sniffer, index, name
        self.lcd = bytearray(b" " * 112)
        self.port = midiport.VirtualPort(name, self.on_message)

    def on_message(self, m):
        self.s.seen(self, bytes(m))

    def send(self, *msgs):
        self.port.send(*msgs)


class Sniffer:
    def __init__(self, a):
        self.t0 = time.time()
        self.log_f = open(a.log, "w", encoding="utf-8")
        self.counts = collections.Counter()
        self.lock = threading.Lock()
        self.units = [Unit(self, i, "SoySauce MCU %d" % (i + 1)) for i in range(a.units)]
        self.say("ports: " + ", ".join(u.name for u in self.units) + "   log: " + os.path.abspath(a.log))

    def say(self, text, screen=True):
        line = "%8.3f  %s" % (time.time() - self.t0, text)
        with self.lock:
            self.log_f.write(line + "\n")
            self.log_f.flush()
            if screen:
                print(line, flush=True)

    def seen(self, unit, m):
        u = unit.index + 1
        hexs = m.hex(" ")
        s = m[0]
        if s == 0xF0:
            self.sysex(unit, m)
            return
        kind = s & 0xF0
        self.counts[{0x80: "note off", 0x90: "note on", 0xB0: "cc", 0xD0: "pressure", 0xE0: "pitch bend"}.get(kind, "other 0x%02X" % kind)] += 1
        if kind in (0x90, 0x80) and len(m) >= 3:
            self.say("U%d %s %s (vel %d)" % (u, "ON " if kind == 0x90 and m[2] else "off", note_name(m[1]), m[2]))
        elif kind == 0xE0 and len(m) >= 3:
            v = m[1] | (m[2] << 7)
            self.say("U%d fader %s = %d (%.4f)" % (u, "master" if s & 15 == 8 else (s & 15) + 1, v, v / 16383.0), screen=self.counts["pitch bend"] % 8 == 1)
        elif kind == 0xB0 and len(m) >= 3:
            what = "v-pot ring %d" % (m[1] - 0x30 + 1) if 0x30 <= m[1] <= 0x37 else "digit/cc 0x%02X" % m[1]
            self.say("U%d %s = 0x%02X" % (u, what, m[2]), screen=not (0x40 <= m[1] <= 0x4B))
        elif kind == 0xD0 and len(m) >= 2:
            self.say("U%d meter ch %d level %d" % (u, m[1] >> 4, m[1] & 15), screen=self.counts["pressure"] % 20 == 1)
        else:
            self.say("U%d %s" % (u, hexs))

    def sysex(self, unit, m):
        u = unit.index + 1
        if len(m) >= 7 and m[1:4] == b"\x00\x00\x66":
            dev, cmd = m[4], m[5]
            self.counts["sysex 0x%02X" % cmd] += 1
            if cmd == 0x12 and len(m) >= 8:               # LCD text
                at, text = m[6], m[7:-1]
                unit.lcd[at:at + len(text)] = text.ljust(len(text))[: 112 - at]
                top, bottom = bytes(unit.lcd[:56]).decode("latin1"), bytes(unit.lcd[56:]).decode("latin1")
                self.say("U%d LCD at %d: %r" % (u, at, text.decode("latin1")), screen=False)
                self.say("U%d names  |%s|" % (u, "|".join(top[i:i + 7] for i in range(0, 56, 7))))
                self.say("U%d values |%s|" % (u, "|".join(bottom[i:i + 7] for i in range(0, 56, 7))), screen=False)
                return
            if cmd == 0x00:                               # the DAW asks who is there
                challenge = bytes(random.randrange(1, 120) for _ in range(4))
                self.say("U%d device query -> connection query (serial SOYSAUC, challenge %s)" % (u, challenge.hex()))
                unit.send(b"\xF0\x00\x00\x66" + bytes([dev, 0x01]) + b"SOYSAUC" + challenge + b"\xF7")
                return
            if cmd == 0x02:                               # the DAW's answer to the challenge
                self.say("U%d host reply %s -> confirmation" % (u, m.hex(" ")))
                unit.send(b"\xF0\x00\x00\x66" + bytes([dev, 0x03]) + b"SOYSAUC" + b"\xF7")
                return
            self.say("U%d sysex cmd 0x%02X: %s" % (u, cmd, m.hex(" ")))
        else:
            self.counts["sysex other"] += 1
            self.say("U%d sysex %s" % (u, m.hex(" ")))

    def button_note(self, text):
        """'mute 3' -> note number; also 'play', 'bank right', '0x5E'."""
        text = text.strip().lower()
        if text.startswith("0x"):
            return int(text, 16)
        for base, kind in ((0x00, "rec"), (0x08, "solo"), (0x10, "mute"), (0x18, "select"), (0x20, "v-select")):
            if text.startswith(kind + " ") and text.split()[-1].isdigit():
                return base + int(text.split()[-1]) - 1
        for note, name in BUTTONS.items():
            if name == text:
                return note
        raise ValueError("unknown button %r" % text)

    def command(self, line):
        parts = line.split()
        if not parts:
            return
        unit = lambda: self.units[int(parts[1]) - 1]
        what = parts[0].lower()
        if what == "wait":
            time.sleep(float(parts[1]))
        elif what == "note":
            self.say("---- " + " ".join(parts[1:]))
        elif what == "fader":
            u, strip, value = unit(), parts[2], int(parts[3])
            index = 8 if strip == "m" else int(strip) - 1
            touch = 0x70 if strip == "m" else 0x68 + index
            u.send(bytes([0x90, touch, 0x7F]))
            time.sleep(0.05)
            u.send(bytes([0xE0 | index, value & 0x7F, value >> 7]))
            time.sleep(0.15)
            u.send(bytes([0x90, touch, 0x00]))
            self.say("sent: unit %s fader %s -> %d (touch before and after)" % (parts[1], strip, value))
        elif what == "bend":                              # a fader move without any touch
            u, strip, value = unit(), parts[2], int(parts[3])
            u.send(bytes([0xE0 | (8 if strip == "m" else int(strip) - 1), value & 0x7F, value >> 7]))
            self.say("sent: unit %s fader %s -> %d (no touch)" % (parts[1], strip, value))
        elif what == "vpot":                              # V-Pot turn: positive clockwise ticks, negative counter-clockwise
            n = int(parts[3])
            unit().send(bytes([0xB0, 0x10 + int(parts[2]) - 1, (abs(n) & 0x3F) | (0x40 if n < 0 else 0)]))
            self.say("sent: unit %s v-pot %s turn %d" % (parts[1], parts[2], n))
        elif what == "press":
            note = self.button_note(" ".join(parts[2:]))
            u = unit()
            u.send(bytes([0x90, note, 0x7F]))
            time.sleep(0.06)
            u.send(bytes([0x90, note, 0x00]))
            self.say("sent: unit %s press %s (0x%02X)" % (parts[1], " ".join(parts[2:]), note))
        elif what == "hold":
            note = self.button_note(" ".join(parts[2:-1]))
            unit().send(bytes([0x90, note, 0x7F if parts[-1] == "on" else 0x00]))
            self.say("sent: unit %s hold %s %s" % (parts[1], " ".join(parts[2:-1]), parts[-1]))
        else:
            self.say("unknown command: " + line)

    def watch_file(self, path):
        while True:
            time.sleep(0.4)
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.read().splitlines()
                if not lines:
                    continue
                open(path, "w").close()
            except OSError:
                continue
            for line in lines:
                try:
                    self.command(line)
                except Exception as e:
                    self.say("command failed: %s: %r" % (line, e))

    def test(self, n):
        u = self.units[0]
        press = lambda note: (u.send(bytes([0x90, note, 0x7F])), time.sleep(0.05), u.send(bytes([0x90, note, 0x00])))
        if n == 1:
            u.send(bytes([0x90, 0x68, 0x7F]))
            u.send(bytes([0xE0, 0x7F & 12000, 12000 >> 7]))
            time.sleep(0.2)
            u.send(bytes([0x90, 0x68, 0x00]))
            self.say("sent: touch, fader 1 to 12000, release")
        elif n == 2:
            press(0x10)
            self.say("sent: mute strip 1")
        elif n == 3:
            press(0x08)
            self.say("sent: solo strip 1")
        elif n == 4:
            press(0x18)
            self.say("sent: select strip 1")
        elif n == 5:
            press(0x5E)
            self.say("sent: play")
        elif n == 6:
            press(0x5D)
            self.say("sent: stop")
        elif n == 7:
            press(0x2F)
            self.say("sent: bank right")
        elif n == 8:
            press(0x2E)
            self.say("sent: bank left")
        elif n == 9:
            u.send(bytes([0xE8, 0x7F & 12000, 12000 >> 7]))
            self.say("sent: master fader to 12000")

    def summary(self):
        self.say("--- what the DAW sent: " + ", ".join("%s x%d" % kv for kv in sorted(self.counts.items())))


def main():
    ap = argparse.ArgumentParser(description="Record what a DAW sends to a Mackie Control surface")
    ap.add_argument("--units", type=int, default=1, help="how many surfaces (MCU, then extenders)")
    ap.add_argument("--log", default="mcu-sniff.log")
    ap.add_argument("--cmd", default=None, help="file of commands to run (default: <log>.cmd)")
    a = ap.parse_args()
    if sys.platform != "darwin":
        sys.exit("macOS only")
    s = Sniffer(a)

    def keys():
        for line in sys.stdin:
            if line.strip().isdigit():
                s.test(int(line.strip()))

    threading.Thread(target=keys, daemon=True).start()
    cmd = a.cmd or os.path.splitext(a.log)[0] + ".cmd"
    open(cmd, "a").close()
    threading.Thread(target=s.watch_file, args=(cmd,), daemon=True).start()
    s.say("commands: write lines into %s" % os.path.abspath(cmd))
    print("Add a Mackie Control in the DAW with these ports. Return after a number sends a test. Ctrl+C stops.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        s.summary()


if __name__ == "__main__":
    main()
