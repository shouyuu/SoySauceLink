"""A Mackie Control (MCU) surface for a DAW, in the place of the Studio Pro device (macOS first, LUNA first).

The bridge talks to its DAW through a "device": the last value of every control the DAW reported (a_label[3],
a_vol[3], a_mute[3], t_start ... as in mcu/studiopro-device/make_device.py) and a few ways to act on it. McuDevice
keeps that interface and fills the reports from what a DAW sends to an MCU surface, and turns the bridge's actions
into what an MCU surface sends to a DAW. What this DAW says was measured with tools/mcu_sniff.py and LUNA:

  one virtual port pair per unit ("SoySauce MCU 1" ...), 8 strips each. LUNA lays all surfaces that have neither
           "Focus Module" nor "Extender" ticked side by side, in the order of its slots, as one long surface: the first
           shows tracks 1-8, the next 9-16 and so on, and a bank button on any of them moves the whole row. So the
           device moves nothing into place itself. It only takes the row to its start (bank left on the first unit until
           nothing answers: LUNA remembers where a row stood and leaves the bank lights dark after setting it up), when
           the names first come, come back, or the row has been moved. Another controller in the row takes eight of
           the tracks, so it must have Focus Module ticked or sit after these. bank="daw" leaves the row where it is.
           No handshake is asked for.
  strips   LCD name (7 letters, upper case; while a fader is touched the cell shows "Gain" or "Pan" for a moment),
           fader = pitch bend (0 dB = 12816 of 16383, +12 dB = 16383), LEDs = notes (rec, solo, mute, select).
  faders   only moves between a touch (note 0x68 + strip) on and off are taken; LUNA answers with its own pitch bend.
  buttons  press = note on 127, then 0; they toggle, and LUNA answers with the LED.
  meters   channel pressure, high nibble strip, low nibble 0..12 (14 sets the overload light, 15 clears it). LUNA
           lets the levels fall by itself.
  bars     the console's Option + rewind / forward (rewind, fastForward) step one bar, and wind while held. Over MCU that is the jog wheel
           (CC 0x3C, value = bars, 0x40 + for back), which keeps a place of its own: going to the start or playing does
           not move it. The time display (CC 0x40 rightmost .. 0x49) says where the song is, so the wheel is turned by
           the difference. A tap on LUNA's rewind goes to the start, on forward to the end.
           While LUNA plays the wheel does not move the song: it is stopped, moved and started again.
  pan      shown under the name ("C", "25R", "100L"), turned with the V-Pot: 1, 2, 3, 4 and 5 or more ticks move it
           1, 5, 9, 15 and 23 of 100; pushing the V-Pot centres it.

What MCU cannot say is left out, and what the bridge asks for of it does nothing: inserts, plug-in knobs, sends,
markers, colours, gain reduction.
"""
import collections
import re
import threading
import time

import make_device as md
import midiport

PLAY, STOP, RECORD, REWIND, FAST_FORWARD, CYCLE = 0x5E, 0x5D, 0x5F, 0x5B, 0x5C, 0x56
TRANSPORT_NOTE = {"start": PLAY, "stop": STOP, "record": RECORD, "loop": CYCLE, "rewind": REWIND, "fastForward": FAST_FORWARD,
                  "returnToZero": REWIND}                     # LUNA: a tap on rewind goes to the start
LED_NOTE = {0x00: "arm", 0x08: "solo", 0x10: "mute", 0x18: "sel"}           # + strip 0..7
TRANSIENT = {"GAIN", "PAN"}                                                  # shown in the name cell while touched
# LUNA's fader (the surface's own taper): (position 0..16383, dB), measured
FADER_DB = ((0, -140.0), (100, -119.0), (300, -69.0), (600, -57.7), (1000, -54.2), (1500, -49.9), (2000, -45.3), (2500, -40.7),
            (3000, -37.3), (3500, -34.2), (4000, -31.0), (5000, -24.0), (6000, -18.3), (7000, -14.3), (8000, -10.3), (9000, -8.3),
            (10000, -6.6), (11000, -4.7), (12000, -2.1), (12400, -1.1), (12816, 0.0), (13200, 1.0), (13600, 2.0), (14000, 3.0),
            (14500, 4.3), (15000, 6.0), (15500, 8.2), (16000, 10.4), (16383, 12.0))
UNITY_POSITION = 12816
UNITY_VALUE = 0.7600051164627075            # the console's value for 0 dB (fakedaw.UNITY)
# the console's own fader: (value, dB at the printed marks), measured on the CS18AI (2026-12-19); 0 dB is Studio One's.
# Its top (8 bits, so 255/256 and not 1.0) is printed +10 but stands for the DAW's +12: the whole fader is reachable,
# and everything up to the +5 mark stays where it is printed.
CONSOLE_TOP = 255 / 256.0
CONSOLE_DB = ((0.0, -140.0), (0.006, -60.0), (0.059, -50.0), (0.113, -40.0), (0.232, -30.0), (0.363, -20.0), (0.496, -10.0),
              (0.625, -5.0), (UNITY_VALUE, 0.0), (0.910, 5.0), (CONSOLE_TOP, 12.0))
# MCU meter level -> dBFS, the usual Mackie legend (not measured on LUNA: compare by eye)
METER_DB = (None, -50.0, -40.0, -30.0, -24.0, -20.0, -16.0, -13.0, -10.0, -7.0, -4.0, -2.0, 0.0)
# V-Pot ticks and how far they move LUNA's pan (-100..100), measured: (ticks, units), the largest first
PAN_STEPS = ((5, 23), (4, 15), (3, 9), (2, 5), (1, 1))
MAIN_STRIP = "MANTPT"                       # "Main Output" in 7 letters: LUNA's "Show Main track" adds it at the end
JOG = 0x3C
# winding is a stream of single wheel ticks, as a turned wheel sends them (a P1-Nano: one about every 30 ms): the
# seconds between ticks at the start, the shortest they get, and how much shorter each one is than the last
WIND_FIRST, WIND_FASTEST, WIND_STEP = 0.045, 0.032, 0.9
HOME_SETTLE = 7.0                           # LUNA takes no bank button, or takes it wrongly, while setting surfaces up
PORT_GAP = 5.0                              # LUNA misses ports that come back at once after a restart of the bridge
PAN_SETTLE = 1.0                            # seconds after turning in which the display is not believed yet
PAN_TEXT = re.compile(r"^(?:C|(\d{1,3})([LR]))$")


def position_to_value(position):
    """The surface's fader position -> the console's value 0..1 that stands for the same dB."""
    return interpolate(tuple((d, v) for v, d in CONSOLE_DB), interpolate(FADER_DB, max(0, min(16383, position))))


def value_to_position(value):
    db = interpolate(CONSOLE_DB, max(0.0, min(1.0, value)))
    return int(round(interpolate(tuple((d, p) for p, d in FADER_DB), db)))


def interpolate(table, x):
    """Piecewise linear lookup in a sorted table of (x, y)."""
    if x <= table[0][0]:
        return table[0][1]
    for (a, ya), (b, yb) in zip(table, table[1:]):
        if x <= b:
            return ya + (yb - ya) * (x - a) / float(b - a)
    return table[-1][1]


BANK_LEFT, BANK_RIGHT = 0x2E, 0x2F


class Unit:
    def __init__(self, index, port):
        self.answers = 0                # messages from the DAW, meters not counted: a bank that moved is answered
        self.first_in = 0.0             # when the DAW first said anything to this unit
        self.index = index
        self.port = port
        self.lcd = bytearray(b" " * 112)
        self.leds = {}                  # note -> on, as the DAW last said
        self.last_in = 0.0              # when the DAW last said anything to this unit
        self.changed = threading.Event()


class McuDevice:
    """Same interface as cs18bridge.Device."""
    def __init__(self, port_name, on_change, log, units=6, scale=None, make_port=None, base="SoySauce MCU", bank="home",
                 wait=0.5):
        self.state = {}
        self.on_change = on_change
        self.log = log
        self.lock = threading.RLock()
        self.pan_aim = {}                               # strip -> (pan last asked for, when)
        self.touched = set()
        self.levels = [0] * (md.REDUCTION_AT + md.CHANNELS + md.OUTPUTS)
        self.scale = scale or ((700, -72.0), (12450, 0.0))      # (device level, dBFS) of the bridge's channel meters
        self.names = {}                                           # strip -> the last real name (not "Gain")
        self.tracks = 0                                           # strips with a name: the main fader comes after them
        self.pending = {}                                         # (key, strip) -> the state a press has asked for
        self.master = 0.0
        self.main_strip = None                                    # the strip that is the DAW's main output, if it shows one
        self.faders = {}                                          # strip -> the value its fader last had
        self.digits = [" "] * 10                                  # the DAW's time display: bars 3, beats 2, sub 2, ticks 3
        self.time_said = 0.0                                      # when it last changed
        self.jog_at = None                                        # the bar the DAW's jog wheel stands at, if known
        self.jog_lock = threading.Lock()
        self.restarting = False                                   # stopped by us to move: not told to the console
        self.asked = 0.0                                          # when the console last pressed a transport button
        self.halted = None                                        # since when a held button keeps the song stopped
        self.homed = False                                        # the row of surfaces stands at its start
        self.homing = False                                       # it is being taken there: names are not read
        self.behind = False                                       # something else is before these surfaces in the row
        self.settle = HOME_SETTLE if make_port is None else 0.0
        self.notes_said = set()
        self.bank = bank
        self.wait = wait                                          # how long a bank press is given to show
        if make_port is None:
            time.sleep(PORT_GAP)                                  # measured: 1 s was too short, 5 s was enough
            make_port = midiport.VirtualPort
        self.units = [Unit(u, None) for u in range(units)]
        for unit in self.units:
            unit.port = make_port("%s %d" % (base, unit.index + 1), lambda m, unit=unit: self.on_midi(unit, bytes(m)))

    # ------------------------------------------------------------ from the DAW
    def report(self, name, value):
        value = str(value)
        if self.state.get(name) == value:
            return
        self.state[name] = value
        try:
            self.on_change(name, value)
        except Exception as e:
            self.log("ERR", "--", "report %s=%s: %r" % (name, value, e))

    def switch(self, key, strip, on):
        self.pending.pop((key, strip), None)
        self.report("a_%s[%d]" % (key, strip), "1.0" if on else "0.0")

    def on_midi(self, unit, m):
        if not m:
            return
        unit.first_in = unit.first_in or time.time()
        s = m[0]
        kind = s & 0xF0
        k = s & 0x0F
        base = unit.index * 8
        if kind not in (0xD0, 0xB0):        # meters and the time display stream on by themselves while playing
            unit.answers += 1
            unit.last_in = time.time()
        if s == 0xB0 and len(m) >= 3 and 0x40 <= m[1] <= 0x49:    # one digit of the time display
            if unit.index == 0:
                c = m[2] & 0x3F
                self.digits[0x49 - m[1]] = chr(c if c >= 0x20 else c + 0x40)
                self.time_said = time.monotonic()
        elif kind == 0xE0 and len(m) >= 3:                         # fader position
            position = m[1] | (m[2] << 7)
            if k == 8:
                if unit.index == 0 and self.main_strip is None:
                    self.master = position_to_value(position)
                    self.report("o_vol[0]", repr(self.master))
                    self.mirror_main()
            elif k < 8:
                value = self.faders[base + k] = position_to_value(position)
                if base + k == self.main_strip:
                    self.master = value
                    self.report("o_vol[0]", repr(value))
                self.report("a_vol[%d]" % (base + k), repr(value))
        elif kind in (0x90, 0x80) and len(m) >= 3:                 # an LED
            on = kind == 0x90 and m[2] >= 0x40
            note = m[1]
            moved = unit.index == 0 and note == BANK_LEFT and on and unit.leds.get(note) is False
            said = unit.leds.get(note)
            unit.leds[note] = on
            if note in (BANK_LEFT, BANK_RIGHT):
                unit.changed.set()                                # every one: it answers a bank press
            if note in (BANK_LEFT, BANK_RIGHT) and said is not on:  # LUNA repeats them: log changes only
                self.log("MCU", "--", "unit %d bank %s light %s" % (unit.index + 1, "left" if note == BANK_LEFT else "right", "on" if on else "off"))
            if moved and self.homed and not self.homing and not self.behind:
                self.homed = False                                # the row was moved: back to the start
                self.read_names(unit)
            if note < 0x20 and note & 0x07 < 8:
                self.switch(LED_NOTE[note & 0x18], base + (note & 0x07), on)
            elif (unit.index == 0 and note in (PLAY, STOP, RECORD, CYCLE, REWIND, FAST_FORWARD)
                    and not (self.restarting and note in (PLAY, STOP))):
                name = {PLAY: "start", STOP: "stop", RECORD: "record", CYCLE: "loop", REWIND: "rewind", FAST_FORWARD: "fastForward"}[note]
                self.report("t_%s" % name, "1.0" if on else "0.0")
        elif kind == 0xD0 and len(m) >= 2:                         # a meter
            strip, level = (m[1] >> 4) & 7, m[1] & 0x0F
            self.set_meter(base + strip, level)
        elif s == 0xF0:
            self.on_sysex(unit, m)

    def on_sysex(self, unit, m):
        if len(m) < 7 or m[1:4] != b"\x00\x00\x66":
            return
        device, command = m[4], m[5]
        if command == 0x12 and len(m) >= 8:                        # the LCD
            at, text = m[6], m[7:-1]
            unit.lcd[at:at + len(text)] = text[: 112 - at]
            unit.changed.set()
            self.read_names(unit)
        elif command == 0x00:                                      # a DAW that asks who is there (Logic does)
            unit.port.send(b"\xF0\x00\x00\x66" + bytes([device, 0x01]) + b"SOYSAUC" + bytes([0x11, 0x22, 0x33, 0x44]) + b"\xF7")
        elif command == 0x02:
            unit.port.send(b"\xF0\x00\x00\x66" + bytes([device, 0x03]) + b"SOYSAUC\xF7")

    def read_pans(self, unit):
        bottom = bytes(unit.lcd[56:]).decode("latin1")
        for k in range(8):
            m = PAN_TEXT.match(bottom[k * 7:(k + 1) * 7].strip())
            if not m:
                continue                                          # a level or another value is shown there
            units = 0 if not m.group(1) else int(m.group(1)) * (1 if m.group(2) == "R" else -1)
            self.report("a_pan[%d]" % (unit.index * 8 + k), repr(units / 200.0 + 0.5))

    def read_names(self, unit):
        top = bytes(unit.lcd[:56]).decode("latin1")
        if top != getattr(unit, "shown", None):
            unit.shown = top
            self.log("MCU", "--", "unit %d names |%s|%s" % (unit.index + 1, "|".join(top[i:i + 7] for i in range(0, 56, 7)),
                                                         " (moving to the start)" if self.homing else ""))
        if self.homing:
            return
        if not top.strip():
            if unit.index == 0:
                self.homed = self.behind = False                  # nothing on show (another window): look again after
        elif not self.homed and self.bank == "home":
            self.homing = True
            threading.Thread(target=self.go_home, daemon=True).start()
            return
        self.read_pans(unit)
        for k in range(8):
            strip = unit.index * 8 + k
            cell = top[k * 7:(k + 1) * 7].strip()
            if cell.upper() in TRANSIENT and strip in self.names:
                continue                                          # a value is being shown over the name
            self.names[strip] = cell
        self.publish_names()

    def press_and_wait(self, unit, note):
        unit.changed.clear()
        self.press(unit, note)
        unit.changed.wait(self.wait)
        time.sleep(0.05)

    def quiet(self, unit, seconds=0.4, limit=6.0):
        """Wait until the DAW has said nothing to this unit for a moment (it sends a burst when it sets a surface up
        and takes no button meanwhile)."""
        end = time.time() + limit
        while time.time() < end and time.time() - unit.last_in < seconds:
            time.sleep(0.05)

    def go_home(self):
        """Bank left on the first unit until nothing on any unit answers: the row is at its start."""
        first = self.units[0]
        try:
            heard = [u.first_in for u in self.units if u.first_in]
            while heard and time.time() < min(heard) + self.settle:       # the DAW is still setting surfaces up
                time.sleep(0.2)
            self.quiet(first)
            silent = 0
            for _ in range(30):
                before = sum(u.answers for u in self.units)
                self.press_and_wait(first, BANK_LEFT)
                if sum(u.answers for u in self.units) != before:
                    silent = 0
                    continue
                silent += 1
                if silent >= 2:                                   # one silence may be a press that was not taken
                    break
                time.sleep(self.wait)
            self.homed = True
            self.behind = bool(first.leds.get(BANK_LEFT))
            if self.behind:
                self.log("MCU", "--", "SoySauce MCU 1 is not first in the DAW's row of surfaces: tick Focus Module for "
                                      "other controllers, or put them after the SoySauce ones")
            self.log("MCU", "--", "the surfaces are at the start")
        except Exception as e:
            self.log("ERR", "--", "moving to the start: %r" % e)
        finally:
            self.homing = False
        for unit in self.units:
            if unit.first_in:
                self.read_names(unit)
        self.check_mirrored()

    def check_mirrored(self):
        cells = lambda u: [bytes(u.lcd[k * 7:(k + 1) * 7]).strip() for k in range(8)]
        for unit in self.units[1:]:
            if all(cells(unit)) and cells(unit) == cells(self.units[0]):
                self.log("MCU", "--", "unit %d shows the same tracks as unit 1: untick Focus Module and Extender for "
                                      "the SoySauce surfaces in the DAW" % (unit.index + 1))

    def publish_names(self):
        count = 0
        total = len(self.units) * 8
        while count < total and self.names.get(count):
            count += 1
        self.main_strip = None
        if count and self.names[count - 1].upper() == MAIN_STRIP:     # it is the console's Main, not one more track
            count -= 1
            self.main_strip = count
            self.master = self.faders.get(count, self.master)
            self.report("o_vol[0]", repr(self.master))
        self.tracks = count
        for strip in range(total):
            if strip == count:
                continue                                          # the main fader's place, set below
            name = self.names.get(strip, "") if strip < count else ""
            self.report("a_label[%d]" % strip, name)
            self.report("a_num[%d]" % strip, str(strip + 1) if name else "")
        self.mirror_main()

    def mirror_main(self):
        """The bridge finds Main after the tracks, in the all-channels bank, and in the outputs bank."""
        if not self.units:
            return
        n = self.tracks
        if n < md.CHANNELS:
            self.report("a_label[%d]" % n, "Main")
            self.report("a_num[%d]" % n, "1")
            self.report("a_vol[%d]" % n, repr(self.master))
        self.report("o_label[0]", "Main")
        self.report("o_num[0]", "1")

    def set_meter(self, strip, level):
        if level == 0x0F:                                         # "overload light off": not a level
            return
        db = METER_DB[min(level, 12)]
        q = 0 if db is None else int(round(interpolate(tuple((d, q) for q, d in self.scale), db)))
        for side in (0, 1):
            slot = strip * 2 + side
            if slot < len(self.levels):
                self.levels[slot] = max(0, min(16383, q))

    # ------------------------------------------------------------ to the DAW
    def send(self, unit, *msgs):
        unit.port.send(*msgs)

    def locate(self, strip):
        """(unit, k) of a strip, or None. The main fader comes after the last track."""
        if strip == self.tracks and self.main_strip is None:
            return self.units[0], 8                               # no main strip in sight: the Mackie master fader
        if strip < len(self.units) * 8:
            return self.units[strip // 8], strip % 8
        return None

    def press(self, unit, note):
        self.send(unit, bytes([0x90, note, 0x7F]))
        time.sleep(0.03)
        self.send(unit, bytes([0x90, note, 0x00]))

    def set_state(self, key, strip, on):
        """A button that toggles: press it only when the DAW is not there yet."""
        there = self.pending.get((key, strip), self.state.get("a_%s[%d]" % (key, strip)) == "1.0")
        if there == on:
            return
        found = self.locate(strip)
        base = {"arm": 0x00, "solo": 0x08, "mute": 0x10, "sel": 0x18}[key]
        if found is None or found[1] >= 8:
            return
        self.pending[(key, strip)] = on
        self.press(found[0], base + found[1])

    def bar(self):
        """The bar the DAW's time display shows, or None (not shown yet, or it shows minutes and seconds)."""
        text = "".join(self.digits[:3]).strip()
        return int(text) if text.isdigit() and int(text) > 0 else None

    def jog(self, bars):
        while bars:
            n = max(-63, min(63, bars))
            self.send(self.units[0], bytes([0xB0, JOG, n if n > 0 else 0x40 | -n]))
            bars -= n

    def wait_for_time(self, since, limit=0.4):
        end = time.monotonic() + limit
        while time.monotonic() < end and not (self.time_said > since and time.monotonic() - self.time_said > 0.06):
            time.sleep(0.01)

    def halt(self):
        """Stop, so that the wheel moves the song: while LUNA plays, the wheel only moves where a stop would go back
        to. Returns when, for resume()."""
        since = time.monotonic()
        self.restarting = True
        self.press(self.units[0], STOP)
        self.units[0].leds[PLAY] = False                          # the light follows a moment later
        self.wait_for_time(since)
        self.jog_at = self.bar()                                  # LUNA goes back to the wheel's place on stop
        return since

    def resume(self, since):
        """Play again after halt(), unless the console has asked for something itself meanwhile."""
        if self.asked <= since:
            self.press(self.units[0], PLAY)
            end = time.monotonic() + 0.3
            while time.monotonic() < end and not self.units[0].leds.get(PLAY):
                time.sleep(0.01)
            self.units[0].leds[PLAY] = True
        self.restarting = False

    def step_bar(self, direction, tapped=None):
        """One bar. While playing, the song is stopped for it and started again, unless tapped() says the button is
        still held: then wind() takes the stopped song on and starts it when the button is let go."""
        with self.jog_lock:
            here = self.bar()
            if here is None:
                self.log("BAR", "--", "no time display yet: the wheel %+d" % direction)
                self.jog(direction)                               # nothing to go by: one step of the wheel
                self.jog_at = None
                return
            inside = "".join(self.digits[3:]).replace(" ", "") not in ("1000", "")
            playing = bool(self.units[0].leds.get(PLAY))
            # back from inside a bar is that bar's start, as a DAW's own "previous bar" does
            target = max(1, here if direction < 0 and inside and not playing else here + direction)
            if playing:
                since = self.halt()
            move = direction if self.jog_at is None else target - self.jog_at
            since = time.monotonic()
            if move:
                self.jog(move)
            else:                                                 # the wheel is there already: off and back again
                self.jog(direction)
                self.jog(-direction)
            self.wait_for_time(since)
            got = self.bar()
            if got is not None and got != target:
                since = time.monotonic()
                self.jog(target - got)                            # the wheel stood elsewhere
                self.wait_for_time(since)
            self.jog_at = target
            self.log("BAR", "--", "bar %d -> %d (wheel %+d), shows %s" % (here, target, move, self.bar()))
            if playing:
                if tapped is None or tapped():
                    self.resume(since)
                else:
                    self.halted = since

    def wind(self, direction, released, alive):
        """Tick the wheel one bar at a time, faster and faster, until the button is let go."""
        with self.jog_lock:
            since, self.halted = self.halted, None                # stopped by step_bar already
            if since is None and self.units[0].leds.get(PLAY):
                since = self.halt()
        gap = WIND_FIRST
        due = time.monotonic()
        try:
            while True:
                due = max(due + gap, time.monotonic())            # by the clock: the sending does not slow it
                if not alive() or released.wait(due - time.monotonic()):
                    break
                with self.jog_lock:
                    self.jog(direction)
                    if self.jog_at is not None:
                        self.jog_at = max(1, self.jog_at + direction)
                gap = max(WIND_FASTEST, gap * WIND_STEP)
        finally:
            if since is not None:
                with self.jog_lock:
                    self.resume(since)

    def cc(self, channel, number, value):
        on = value >= 64
        keys = {md.CC_MUTE: "mute", md.CC_SOLO: "solo", md.CC_SELECT: "sel", md.CC_ARM: "arm"}
        if channel in keys:
            self.set_state(keys[channel], number, on)
        elif channel == md.ACT_TRANSPORT:                          # a held button: rewind, fast forward
            name = md.TRANSPORT[number] if number < len(md.TRANSPORT) else ""
            if name in TRANSPORT_NOTE:
                self.send(self.units[0], bytes([0x90, TRANSPORT_NOTE[name], 0x7F if on else 0x00]))
        else:
            self.not_supported("cc %d %d" % (channel, number))

    def not_supported(self, what):
        if what not in self.notes_said:
            self.notes_said.add(what)
            self.log("MCU", "--", "not available over MCU: %s" % what)

    def action(self, channel, number, carrier=0):
        self.not_supported("action %d %d" % (channel, number))

    def pulse(self, channel, number):
        if channel == md.ACT_TRANSPORT:
            self.asked, self.restarting = time.monotonic(), False
            name = md.TRANSPORT[number] if number < len(md.TRANSPORT) else ""
            if name in TRANSPORT_NOTE:
                self.press(self.units[0], TRANSPORT_NOTE[name])
                return
        self.not_supported("pulse %d %d" % (channel, number))

    def fader_target(self, channel, number):
        """(unit, k) of a fader the bridge means, or None: strips of the all-channels bank, and Main."""
        if channel == md.ACT_VOLUME:
            return self.locate(number)
        if channel == md.ACT_OUT and number == 0:
            return self.locate(self.tracks)
        return None

    def touch(self, channel, number, on):
        found = self.fader_target(channel, number)
        if found is None:
            return
        unit, k = found
        key = (channel, number)
        if on:
            self.touched.add(key)
        else:
            self.touched.discard(key)
        self.send(unit, bytes([0x90, 0x70 if k == 8 else 0x68 + k, 0x7F if on else 0x00]))

    def set_pan(self, strip, value):
        """Turn the V-Pot until the pan shows what the console asks for (-100..100); the console's centre pushes it."""
        found = self.locate(strip)
        if found is None or found[1] >= 8:
            return
        unit, k = found
        target = int(round((max(0.0, min(1.0, value)) - 0.5) * 200))
        if target == 0:
            self.pan_aim[strip] = (0, time.monotonic())
            self.press(unit, 0x20 + k)
            return
        aimed, at = self.pan_aim.get(strip, (0, 0.0))
        if time.monotonic() - at < PAN_SETTLE:          # the display may still be showing an earlier step
            current = aimed
        else:
            current = int(round((self.number("a_pan[%d]" % strip, 0.5) - 0.5) * 200))
        self.pan_aim[strip] = (target, time.monotonic())
        delta = target - current
        while delta:
            ticks, units = next((t, u) for t, u in PAN_STEPS if u <= abs(delta))
            self.send(unit, bytes([0xB0, 0x10 + k, ticks | (0x40 if delta < 0 else 0)]))
            delta -= units if delta > 0 else -units
            time.sleep(0.004)

    def set_value(self, channel, number, value):
        if channel == md.ACT_PAN:
            with self.lock:                                       # a moving knob sends many values: one at a time
                self.set_pan(number, value)
            return
        found = self.fader_target(channel, number)
        if found is None:
            self.not_supported("set_value %d %d" % (channel, number))
            return
        unit, k = found
        position = value_to_position(value)
        held = (channel, number) in self.touched
        if not held:
            self.send(unit, bytes([0x90, 0x70 if k == 8 else 0x68 + k, 0x7F]))
            time.sleep(0.03)
        self.send(unit, bytes([0xE0 | k, position & 0x7F, position >> 7]))
        if not held:
            time.sleep(0.12)
            self.send(unit, bytes([0x90, 0x70 if k == 8 else 0x68 + k, 0x00]))

    def set_target(self, target, value):
        self.not_supported("send/knob target %r" % (target,))

    def touch_target(self, target, on):
        pass

    def aim(self, *a, **k):
        pass

    def resend(self):
        """The DAW sends its state when it connects and then only changes: say it all again to the bridge."""
        for name, value in list(self.state.items()):
            try:
                self.on_change(name, value)
            except Exception as e:
                self.log("ERR", "--", "report %s=%s: %r" % (name, value, e))

    def number(self, name, default=0.0):
        try:
            return float(self.state.get(name, ""))
        except ValueError:
            return default

    def text(self, name):
        return self.state.get(name, "")

    def close(self):
        for unit in self.units:
            unit.port.close()
