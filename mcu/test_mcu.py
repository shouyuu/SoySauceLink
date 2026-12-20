#!/usr/bin/env python3
"""Tests for mcudevice.py with fake ports: what a DAW says to a Mackie Control surface, and what the surface says back."""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "studiopro-device")]
import make_device as md  # noqa: E402
import mcudevice  # noqa: E402

ok = 0


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


class FakePort:
    def __init__(self, name, on_message):
        self.name, self.on_message, self.sent = name, on_message, []

    def send(self, *messages):
        self.sent += [bytes(m) for m in messages]

    def close(self):
        pass


changes = []
logs = []
ports = {}


def make_port(name, on_message):
    ports[name] = FakePort(name, on_message)
    return ports[name]


def lcd(unit, at, text):
    ports["SoySauce MCU %d" % unit].on_message(b"\xF0\x00\x00\x66\x14\x12" + bytes([at]) + text.encode("latin1") + b"\xF7")


def say(unit, *message):
    ports["SoySauce MCU %d" % unit].on_message(bytes(message))


dev = mcudevice.McuDevice("CS18AI", lambda n, v: changes.append((n, v)), lambda *a: logs.append(a), units=2, make_port=make_port, bank="extender")
check(sorted(ports) == ["SoySauce MCU 1", "SoySauce MCU 2"], "one port pair per unit")

# names: 7 letters a strip, the first unit then the extender
lcd(1, 0, "TRACK1 TRACK2 TRACK3 TRACK4 TRACK5 TRACK6 TRACK7 TRACK8 ")
lcd(2, 0, "TRACK9 TRCK10 TRCK11 TRCK12 TRCK13 TRCK14 TRCK15 TRCK16 ")
check(dev.text("a_label[0]") == "TRACK1" and dev.text("a_label[8]") == "TRACK9" and dev.text("a_label[9]") == "TRCK10",
      "the second unit continues the numbering")
check(dev.text("a_num[0]") == "1" and dev.text("a_num[15]") == "16", "track numbers follow the strips")
check(dev.text("a_label[16]") == "Main" and dev.text("a_num[16]") == "1" and dev.text("o_label[0]") == "Main",
      "Main comes after the last track, in the all-channels bank and the outputs")

# a name shorter than the row: the tracks end where the names end
lcd(2, 0, "TRACK9 TRCK10                                          ")
check(dev.tracks == 10 and dev.text("a_label[10]") == "Main" and dev.text("a_label[11]") == "", "Main moves up when tracks end")
check(dev.text("a_label[16]") == "" or dev.text("a_label[16]") == "Main", "the old place is no longer a track")

# the first unit has names before the second does (and the tracks can shrink and grow again)
lcd(2, 0, " " * 56)
check(dev.tracks == 8 and dev.text("a_label[8]") == "Main", "with the second unit blank the tracks end at 8 and Main follows")
lcd(2, 0, "TRACK9 TRCK10 TRCK11 TRCK12 TRCK13 TRCK14 TRCK15 TRCK16 ")
check(dev.tracks == 16 and dev.text("a_label[8]") == "TRACK9" and dev.text("a_num[8]") == "9" and dev.text("a_label[16]") == "Main",
      "when the second unit's names come the numbers continue: a track never keeps the main fader's number")
lcd(2, 0, "TRACK9 TRCK10                                          ")

# a value shown over a name is not a rename
lcd(1, 0, "Gain   ")
check(dev.text("a_label[0]") == "TRACK1", "'Gain' over a name is ignored")
lcd(1, 0, "TRACK1 ")

# faders: position -> the bridge's value, 0 dB = 12816
say(1, 0xE0 | 2, 12816 & 0x7F, 12816 >> 7)
check(abs(dev.number("a_vol[2]") - mcudevice.UNITY_VALUE) < 1e-6, "0 dB comes as the unity value")
say(1, 0xE0 | 0, 127, 127)
check(abs(dev.number("a_vol[0]") - mcudevice.CONSOLE_TOP) < 1e-3, "the top of the DAW's fader is the console's top")
say(1, 0xE0 | 8, 0, 0)
check(dev.number("o_vol[0]") == 0.0, "the master fader is Main's volume")
check(abs(mcudevice.position_to_value(8000) - 0.496) < 0.01 and abs(mcudevice.position_to_value(4000) - 0.232) < 0.02,
      "-10 and -31 dB on the DAW stand where the console prints them")
check(mcudevice.value_to_position(mcudevice.CONSOLE_TOP) == 16383 == mcudevice.value_to_position(1.0),
      "the console's highest value reaches the DAW's +12 dB")
for v in (0.0, 0.3, mcudevice.UNITY_VALUE, 0.9, mcudevice.CONSOLE_TOP):
    check(abs(mcudevice.position_to_value(mcudevice.value_to_position(v)) - v) < 1e-3, "position and value agree at %.2f" % v)

# LEDs
say(1, 0x90, 0x10 + 1, 127)
say(2, 0x90, 0x08 + 0, 127)
say(1, 0x90, 0x18 + 3, 127)
say(1, 0x90, 0x00 + 7, 127)
check(dev.number("a_mute[1]") == 1.0 and dev.number("a_solo[8]") == 1.0 and dev.number("a_sel[3]") == 1.0 and dev.number("a_arm[7]") == 1.0,
      "mute, solo, select and arm LEDs land on the right strips, also on the extender")
say(1, 0x90, 0x10 + 1, 0)
check(dev.number("a_mute[1]") == 0.0, "an LED goes off")
say(1, 0x90, mcudevice.PLAY, 127)
check(dev.number("t_start") == 1.0, "the play LED is t_start")

# meters: channel pressure, strip in the high nibble
say(1, 0xD0, (2 << 4) | 12)
check(dev.levels[2 * 2] > 11000 and dev.levels[2 * 2] == dev.levels[2 * 2 + 1], "a full meter is near the top of the bridge's scale")
say(1, 0xD0, (2 << 4) | 0)
check(dev.levels[4] == 0, "an empty meter is zero")

# the bridge asks for things
ports["SoySauce MCU 1"].sent.clear()
dev.cc(md.CC_MUTE, 5, 127)
check(ports["SoySauce MCU 1"].sent[:2] == [bytes([0x90, 0x10 + 5, 0x7F]), bytes([0x90, 0x10 + 5, 0x00])], "mute on = press the button of that strip")
ports["SoySauce MCU 1"].sent.clear()
dev.cc(md.CC_MUTE, 5, 127)
check(ports["SoySauce MCU 1"].sent == [], "it does not press again before the DAW has answered")
dev.cc(md.CC_MUTE, 1, 0)
check(ports["SoySauce MCU 1"].sent == [], "no press when the LED already shows that state")
ports["SoySauce MCU 2"].sent.clear()
dev.cc(md.CC_SOLO, 9, 127)
check(ports["SoySauce MCU 2"].sent[0] == bytes([0x90, 0x08 + 1, 0x7F]), "strip 10 is on the second unit")

ports["SoySauce MCU 1"].sent.clear()
dev.touch(md.ACT_VOLUME, 3, True)
dev.set_value(md.ACT_VOLUME, 3, mcudevice.UNITY_VALUE)
dev.touch(md.ACT_VOLUME, 3, False)
sent = ports["SoySauce MCU 1"].sent
check(sent == [bytes([0x90, 0x68 + 3, 0x7F]), bytes([0xE3, 12816 & 0x7F, 12816 >> 7]), bytes([0x90, 0x68 + 3, 0x00])],
      "a touched fader: touch, one pitch bend, release")
ports["SoySauce MCU 1"].sent.clear()
dev.set_value(md.ACT_VOLUME, 4, 0.5)
sent = ports["SoySauce MCU 1"].sent
check(len(sent) == 3 and sent[0] == bytes([0x90, 0x68 + 4, 0x7F]) and sent[2] == bytes([0x90, 0x68 + 4, 0x00]) and sent[1][0] == 0xE4,
      "a move without a touch gets its own touch around it (the DAW takes no other)")
ports["SoySauce MCU 1"].sent.clear()
dev.set_value(md.ACT_VOLUME, dev.tracks, 0.4)          # the main fader
check(ports["SoySauce MCU 1"].sent[1][0] == 0xE8, "the main fader is the master fader of the first unit")

ports["SoySauce MCU 1"].sent.clear()
dev.pulse(md.ACT_TRANSPORT, md.TRANSPORT.index("start"))
check(ports["SoySauce MCU 1"].sent[0] == bytes([0x90, mcudevice.PLAY, 0x7F]), "play is the play button")

dev.pulse(md.ACT_TRANSPORT, md.TRANSPORT.index("returnToZero"))
check(ports["SoySauce MCU 1"].sent[-2:] == [bytes([0x90, mcudevice.REWIND, 0x7F]), bytes([0x90, mcudevice.REWIND, 0x00])],
      "return to zero is a tap on rewind")

n = len(logs)
dev.action(md.ACT_OPEN, md.ACT_REFRESH)
dev.pulse(md.ACT_MARKER, 0)
check(len(logs) == n + 2 and not dev.touched - {(md.ACT_VOLUME, 3)}, "what MCU cannot do is said once and does nothing")
dev.action(md.ACT_OPEN, md.ACT_REFRESH)
check(len(logs) == n + 2, "...once")

# a DAW that asks who is there
ports["SoySauce MCU 1"].sent.clear()
say(1, 0xF0, 0x00, 0x00, 0x66, 0x14, 0x00, 0xF7)
check(ports["SoySauce MCU 1"].sent[0][:6] == b"\xF0\x00\x00\x66\x14\x01", "a device query gets the connection query")

# resend says everything again
changes.clear()
dev.resend()
check(len(changes) > 30 and ("a_label[0]", "TRACK1") in changes, "resend repeats every report")
# LUNA's row of surfaces, as measured: one long surface in slot order, moved together by any unit's bank buttons
class FakeLuna:
    def __init__(self, device, tracks=40, at=0, lead=0):
        self.device, self.tracks, self.at, self.lead, self.presses = device, tracks, at, lead, []
        self.ignore, self.dark = 0, False                   # presses not taken; bank lights out until a press
        self.lock = threading.RLock()                       # the DAW says one whole thing at a time
        for unit in device.units:
            unit.port.send = lambda *messages, unit=unit: self.heard(unit, messages)

    def show(self):
        with self.lock:
            for unit in self.device.units:
                base = self.lead + self.at + 8 * unit.index
                cells = "".join(("TRACK%d" % (base + k + 1)).ljust(7) if base + k < self.tracks else " " * 7
                                for k in range(8))
                left = base > 0 and not self.dark
                self.device.on_midi(unit, bytes([0x90, 0x2E, 127 if left else 0]))
                self.device.on_midi(unit, b"\xF0\x00\x00\x66\x14\x12\x00" + cells.encode() + b"\xF7")

    def heard(self, unit, messages):
        for m in messages:
            if m[0] != 0x90 or m[2] != 0x7F or m[1] not in (0x2E, 0x2F):
                continue
            with self.lock:
                self.presses.append((unit.index, m[1]))
                if self.ignore:
                    self.ignore -= 1
                    continue
                to = max(0, min(max(0, self.tracks - 8), self.at + (8 if m[1] == 0x2F else -8)))
                if to == self.at:
                    continue                                # LUNA says nothing: there is nowhere to go
                self.at, self.dark = to, False
                self.show()


ports.clear()                                               # LUNA with "Show Main track": its output is the last strip
seen = {}
dev = mcudevice.McuDevice("CS18AI", lambda n, v: seen.__setitem__(n, v), lambda *a: logs.append(a), units=1,
                          make_port=make_port, wait=0.05, bank="extender")
unit, port = dev.units[0], dev.units[0].port
dev.on_midi(unit, bytes([0xE1, 12816 & 0x7F, 12816 >> 7]))  # its fader, before the names
cells = "".join(n.ljust(7) for n in ("TRACK", "Mantpt") + ("",) * 6)
dev.on_midi(unit, b"\xF0\x00\x00\x66\x14\x12\x00" + cells.encode() + b"\xF7")
check(dev.tracks == 1 and dev.text("a_label[1]") == "Main" and "Mantpt" not in [dev.text("a_label[%d]" % i) for i in range(8)],
      "LUNA's main output strip is the console's Main, not a track")
check(abs(float(seen["o_vol[0]"]) - mcudevice.UNITY_VALUE) < 1e-6, "Main starts where that fader is")
del port.sent[:]
dev.set_value(md.ACT_OUT, 0, 0.496)
check(any(m[0] == 0xE1 for m in port.sent) and not any(m[0] == 0xE8 for m in port.sent),
      "the console's Main fader moves the main output strip")
dev.on_midi(unit, bytes([0xE8, 0, 0]))
check(abs(float(seen["o_vol[0]"]) - mcudevice.UNITY_VALUE) < 1e-6, "the Mackie master fader is not believed meanwhile")


ports.clear()                                               # bar steps through LUNA's jog wheel
dev = mcudevice.McuDevice("CS18AI", lambda n, v: None, lambda *a: logs.append(a), units=1, make_port=make_port, wait=0.05)
unit = dev.units[0]
song = {"at": 1, "wheel": 94, "sent": []}                   # the playhead, and the wheel's own place


def timecode(bar, rest=" 1  000"):
    for i, c in enumerate(str(bar).rjust(3) + rest):
        dev.on_midi(unit, bytes([0xB0, 0x49 - i, ord(c) & 0x3F]))


def wheel(*messages):
    for m in messages:
        song["sent"].append(bytes(m))
        if m[:2] == b"\xB0\x3C":
            song["wheel"] = max(1, song["wheel"] + (-(m[2] & 0x3F) if m[2] & 0x40 else m[2]))
            song["at"] = song["wheel"]
            timecode(song["at"])


unit.port.send = wheel
timecode(1)
dev.step_bar(1)
check(song["at"] == 2 and dev.jog_at == 2, "one bar forward from the shown bar, wherever the wheel stood")
dev.step_bar(1)
dev.step_bar(-1)
check(song["at"] == 2, "forward and back")
song["at"] = 1
timecode(1)                                                 # the DAW went to the start; the wheel did not
dev.step_bar(1)
check(song["at"] == 2, "a step after going to the start is one bar, not a jump back to where the wheel was")
song["at"] = 40
timecode(40, " 3  000")
dev.step_bar(-1)
check(song["at"] == 40, "back from inside a bar goes to its start")
dev.step_bar(-1)
check(song["at"] == 39, "and from there one bar back")
timecode(1)
song["at"] = 1
dev.step_bar(-1)
check(song["at"] == 1, "not before the first bar")
released, start = threading.Event(), song["at"]
del song["sent"][:]
winding = threading.Thread(target=dev.wind, args=(1, released, lambda: True))
winding.start()
time.sleep(1.5)
released.set()
winding.join(2)
ticks = [m for m in song["sent"] if m[:2] == b"\xB0\x3C"]
check(not winding.is_alive() and len(ticks) >= 20 and all(m[2] == 1 for m in ticks),
      "held, the wheel streams single ticks and stops when let go (%d in 1.5 s)" % len(ticks))
check(song["at"] == start + len(ticks) == dev.jog_at, "and the device knows where the wheel stands afterwards")
dev.step_bar(-1)
check(song["at"] == start + len(ticks) - 1, "so the next tap is one bar from there")
# while playing, LUNA's wheel moves only the place a stop goes back to
luna = {"play": False, "at": 40, "wheel": 40}
told = []
dev.on_change = lambda n, v: told.append((n, v))


def playing_luna(*messages):
    for m in messages:
        song["sent"].append(bytes(m))
        if m[:2] == b"\xB0\x3C":
            luna["wheel"] = max(1, luna["wheel"] + (-(m[2] & 0x3F) if m[2] & 0x40 else m[2]))
            if not luna["play"]:
                luna["at"] = luna["wheel"]
                timecode(luna["at"])
        elif m[0] == 0x90 and m[2] and m[1] in (mcudevice.PLAY, mcudevice.STOP):
            luna["play"] = m[1] == mcudevice.PLAY
            if not luna["play"]:
                luna["at"] = luna["wheel"]                  # back to where it was started from
                timecode(luna["at"])
            dev.on_midi(unit, bytes([0x90, mcudevice.PLAY, 127 if luna["play"] else 0]))
            dev.on_midi(unit, bytes([0x90, mcudevice.STOP, 0 if luna["play"] else 127]))


unit.port.send = playing_luna
dev.jog_at = None
timecode(40)
dev.pulse(md.ACT_TRANSPORT, md.TRANSPORT.index("start"))
luna["at"] = 57                                             # it has played on
timecode(57, " 2  410")
del told[:]
dev.step_bar(1)
check(luna["play"] and luna["at"] == 58, "while playing, one bar forward stops, moves and plays on (%d)" % luna["at"])
dev.step_bar(-1)
check(luna["play"] and luna["at"] == 57, "and one bar back")
check(not any(n in ("t_start", "t_stop") for n, v in told), "the console is not told of the short stop %r" % told)
del song["sent"][:]
dev.step_bar(1, lambda: False)                              # the button is still held after the first bar
check(not luna["play"], "a held button leaves the song stopped after the first bar")
released = threading.Event()
winding = threading.Thread(target=dev.wind, args=(1, released, lambda: True))
winding.start()
time.sleep(0.3)
released.set()
winding.join(2)
keys = [m[1] for m in song["sent"] if m[0] == 0x90 and m[2] and m[1] in (mcudevice.PLAY, mcudevice.STOP)]
check(keys == [mcudevice.STOP, mcudevice.PLAY], "one stop and one play for the whole hold, with no start in between")
released = threading.Event()
winding = threading.Thread(target=dev.wind, args=(1, released, lambda: True))
winding.start()
time.sleep(1.0)
check(not luna["play"], "winding during a song stops it first")
released.set()
winding.join(2)
check(luna["play"] and luna["at"] > 70, "and plays on from where it was wound to (%d)" % luna["at"])
released = threading.Event()
winding = threading.Thread(target=dev.wind, args=(1, released, lambda: True))
winding.start()
time.sleep(0.5)
dev.pulse(md.ACT_TRANSPORT, md.TRANSPORT.index("stop"))     # the console's Stop while winding
released.set()
winding.join(2)
check(not luna["play"], "Stop pressed while winding stays stopped")

check(not any(m[0] == 0x90 and m[1] in (mcudevice.REWIND, mcudevice.FAST_FORWARD) for m in song["sent"]),
      "bar steps do not use LUNA's rewind and forward buttons, which jump to the start and the end")


ports.clear()
panned = {}
dev = mcudevice.McuDevice("CS18AI", lambda n, v: panned.__setitem__(n, v), lambda *a: logs.append(a), units=1,
                          make_port=make_port, wait=0.05, bank="daw")
unit = dev.units[0]
position = [0] * 8                                          # LUNA's pans, -100..100
STEPS = {1: 1, 2: 5, 3: 9, 4: 15}


def pans(*messages):
    for m in messages:
        if m[0] == 0xB0 and 0x10 <= m[1] <= 0x17:
            k, move = m[1] - 0x10, STEPS.get(m[2] & 0x3F, 23)
            position[k] = max(-100, min(100, position[k] + (-move if m[2] & 0x40 else move)))
        elif m[0] == 0x90 and 0x20 <= m[1] <= 0x27 and m[2]:
            position[m[1] - 0x20] = 0


def lcd():
    cells = "".join(("C" if v == 0 else "%d%s" % (abs(v), "R" if v > 0 else "L")).ljust(7) for v in position)
    dev.on_midi(unit, b"\xF0\x00\x00\x66\x14\x12\x38" + cells.encode() + b"\xF7")


unit.port.send = pans
lcd()
check(float(panned["a_pan[0]"]) == 0.5 and float(panned["a_pan[7]"]) == 0.5, "the pan shown under a name is reported")
for want in (0.75, 0.2, 1.0, 0.0, 0.53):
    dev.set_value(md.ACT_PAN, 2, want)
    check(position[2] == int(round((want - 0.5) * 200)), "turning the V-Pot lands exactly on %d" % round((want - 0.5) * 200))
lcd()
check(abs(float(panned["a_pan[2]"]) - 0.53) < 0.003, "and the display reports it back")
for want in (0.8, 0.85):                                    # the display still shows an old value in between
    dev.set_value(md.ACT_PAN, 4, want)
    dev.state["a_pan[4]"] = "0.5"
check(position[4] == 70, "a late display does not make the next turn overshoot")
dev.set_value(md.ACT_PAN, 4, 0.5)
check(position[4] == 0, "the console's centre pushes the V-Pot")
dev.on_midi(unit, bytes([0xD0, 0x0F]))
dev.on_midi(unit, bytes([0xD0, 0x0C]))
level = dev.levels[0]
dev.on_midi(unit, bytes([0xD0, 0x0F]))
check(level > 0 and dev.levels[0] == level and dev.levels[1] == level, "the overload-light-off message is not a level")
n = len(logs)
for value in (0x7F, 0x7F, 0x7F, 0x00, 0x00):
    unit.changed.clear()
    dev.on_midi(unit, bytes([0x90, mcudevice.BANK_RIGHT, value]))
check(len(logs) == n + 2 and unit.changed.is_set(), "a repeated bank light is logged once, and still counts as an answer")


def row(units, **kw):
    ports.clear()
    seen = []
    dev = mcudevice.McuDevice("CS18AI", lambda n, v: None, lambda *a: seen.append(a[2]), units=units,
                              make_port=make_port, wait=0.05)
    return dev, FakeLuna(dev, **kw), seen


def until(condition, limit=10.0):
    end = time.time() + limit
    while time.time() < end and not condition():
        time.sleep(0.05)
    time.sleep(0.15)


firsts = lambda dev, n: [dev.text("a_label[%d]" % (8 * i)) for i in range(n)]

dev, luna, seen = row(5, at=16)                             # an earlier run left the row two banks along
luna.dark = True                                            # and LUNA does not light the bank buttons to say so
luna.show()
until(lambda: dev.homed and not dev.homing)
check(luna.at == 0 and firsts(dev, 5) == ["TRACK1", "TRACK9", "TRACK17", "TRACK25", "TRACK33"],
      "the row of surfaces is taken to its start: tracks 1-40 in order")
check(dev.tracks == 40 and dev.text("a_label[40]") == "Main", "40 tracks, then Main")
check(all(note == 0x2E for _, note in luna.presses) and all(u == 0 for u, _ in luna.presses),
      "only bank left on the first unit is pressed: nothing is moved unit by unit")
n = len(luna.presses)
luna.at = 8
luna.show()                                                 # someone banks the row: the bank-left light comes on
until(lambda: luna.at == 0 and dev.homed and not dev.homing)
check(luna.at == 0 and dev.text("a_label[0]") == "TRACK1" and len(luna.presses) > n, "a moved row is brought back")
dev.on_midi(dev.units[0], b"\xF0\x00\x00\x66\x14\x12\x00" + b" " * 56 + b"\xF7")        # another window: no names
luna.at, luna.dark = 24, True
luna.show()
until(lambda: luna.at == 0 and dev.homed and not dev.homing)
check(luna.at == 0 and dev.text("a_label[0]") == "TRACK1", "after the names went away and came back it is looked at again")

dev, luna, seen = row(3, tracks=2)
luna.show()
until(lambda: dev.homed and not dev.homing)
check(dev.tracks == 2 and dev.text("a_label[2]") == "Main", "a session of 2 tracks has 2 strips and Main")

dev, luna, seen = row(2, tracks=40, at=16)
luna.ignore, luna.dark = 1, True                            # the first press is not taken
luna.show()
until(lambda: luna.at == 0 and dev.homed and not dev.homing)
check(luna.at == 0 and firsts(dev, 2) == ["TRACK1", "TRACK9"], "one press that is not taken does not end the move")

dev, luna, seen = row(2, tracks=40, lead=8)                 # another controller stands before ours in the row
luna.show()
until(lambda: dev.homed and not dev.homing)
n = len(luna.presses)
luna.show()
time.sleep(0.4)
check(dev.behind and len(luna.presses) == n and any("not first" in line for line in seen),
      "a controller before ours is said, and not fought over")

dev, luna, seen = row(2, tracks=40)
luna.show()
dev.on_midi(dev.units[1], b"\xF0\x00\x00\x66\x14\x12\x00" + "".join(("TRACK%d" % k).ljust(7) for k in range(1, 9)).encode() + b"\xF7")
until(lambda: dev.homed and not dev.homing)
dev.check_mirrored()
check(any("same tracks as unit 1" in line for line in seen), "a unit that only mirrors the first is said")
print("\nALL %d CHECKS PASSED" % ok)
