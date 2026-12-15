#!/usr/bin/env python3
"""Tests for winmidi.py with a stand-in for the Windows calls (runs on any computer).

What this cannot show is that the real WinMM calls in _WinAPI work: that needs Windows (tools/win_selftest.py).
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import winmidi  # noqa: E402

ok = 0


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


class FakeAPI:
    def __init__(self, outs, ins):
        self.outs, self.ins = outs, ins
        self.shorts, self.longs, self.requeued = [], [], []
        self.callback = None
        self.closed = []

    def out_devices(self):
        return self.outs

    def in_devices(self):
        return self.ins

    def out_open(self, device):
        self.out_device = device
        return 11

    def out_short(self, handle, word):
        self.shorts.append(word)

    def out_long(self, handle, data):
        self.longs.append(bytes(data))

    def out_close(self, handle):
        self.closed.append("out")

    def in_open(self, device, callback):
        self.in_device, self.callback = device, callback
        return 22

    def in_start(self, handle):
        self.started = True

    def in_requeue(self, handle, token):
        self.requeued.append(token)

    def in_close(self, handle):
        self.closed.append("in")


def wait_for(fn, secs=1.0):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.01)
    return fn()


OUT, IN = winmidi.port_names("CS18AI")
check((OUT, IN) == ("CS18AI to DAW", "CS18AI from DAW"), "the two port names")
check(winmidi.find_device(["Other", "CS18AI to DAW"], OUT) == 1, "a device is found by its name")
long_name = "A very long loopMIDI port name that WinMM cuts"
check(winmidi.find_device([long_name[:31]], long_name) == 0, "WinMM's 31-character names still match")
check(winmidi.find_device(["CS18AI to DAW"], IN) is None, "a missing device is None")
check([winmidi.short_length(s) for s in (0x80, 0xB0, 0xC0, 0xD0, 0xE0, 0xF8)] == [3, 3, 2, 2, 3, 1], "message lengths")

try:
    winmidi.VirtualPort("CS18AI", api=FakeAPI(["Other"], [IN]))
    check(False, "missing ports raise an error")
except OSError as e:
    check('"CS18AI to DAW"' in str(e) and "loopMIDI" in str(e) and "Other" in str(e),
          "the error names the missing port, loopMIDI and what exists")

api = FakeAPI(["x", OUT], ["y", "z", IN])
got = []
port = winmidi.VirtualPort("CS18AI", got.append, api=api)
check(api.out_device == 1 and api.in_device == 2 and api.started, "the right devices are opened and started")

port.send(bytes([0xB3, 0x20, 0x7F]), bytes([0xE0, 0x00, 0x40]), bytes([0xC1, 5]))
check(api.shorts == [0x7F20B3, 0x4000E0, 0x05C1], "short messages are packed little-endian into one word %s" % [hex(w) for w in api.shorts])
sysex = bytes([0xF0, 0x7D, 0x43, 0x19, 1, 2, 3, 0xF7])
port.send(sysex, bytes([1, 2, 3, 4]))
check(api.longs == [sysex, bytes([1, 2, 3, 4])], "SysEx and long messages go out as long messages")

api.callback("short", bytes([0xB0, 0x01, 0x7F]), None)
api.callback("short", bytes([0xC2, 0x09]), None)
check(wait_for(lambda: len(got) == 2) and got == [bytes([0xB0, 0x01, 0x7F]), bytes([0xC2, 0x09])],
      "short messages from Studio Pro arrive whole")
api.callback("long", bytes([0xF0, 0x01, 0x02]), 101)
api.callback("long", bytes([0x03, 0xF7]), 102)
check(wait_for(lambda: len(got) == 3) and got[2] == bytes([0xF0, 1, 2, 3, 0xF7]), "SysEx split over two buffers is put together")
check(wait_for(lambda: api.requeued == [101, 102]), "every buffer is handed back after it is read %s" % api.requeued)

# a slow reader must not keep the buffers: Windows drops SysEx while none is queued
import threading  # noqa: E402
gate = threading.Event()
slow = []


def slow_handler(msg):
    gate.wait(5)
    slow.append(msg)


api.requeued.clear()
port.on_message = slow_handler
for i in range(20):
    api.callback("long", bytes([0xF0, 0x7D, i, 0xF7]), 200 + i)
check(wait_for(lambda: len(api.requeued) == 20), "buffers go back at once while the reader is still busy (%d of 20)" % len(api.requeued))
gate.set()
check(wait_for(lambda: len(slow) == 20) and slow[19] == bytes([0xF0, 0x7D, 19, 0xF7]), "and every message of the burst is read in order")
port.on_message = got.append

# an invalid SysEx (MIM_LONGERROR) also returns its buffer, and the counters tell what happened
api.requeued.clear()
before = dict(port.stats)
api.callback("longerror", bytes([0xF0, 0x01]), 300)
api.callback("long", bytes([0xF0, 0x7D, 1, 0xF7]), 301)
check(wait_for(lambda: api.requeued == [300, 301]), "an invalid SysEx buffer is handed back too")
check(port.stats["longerror"] == before["longerror"] + 1 and port.stats["long"] == before["long"] + 1,
      "the invalid and the valid SysEx are counted")
line = port.stats_line()
check(line and "invalid" in line and port.stats_line() is None, "the stats line appears once, then only when something changed: %s" % line)

def boom(msg):
    raise RuntimeError("handler failed")
port.on_message = boom
api.callback("short", bytes([0x90, 1, 1]), None)
time.sleep(0.1)
port.on_message = got.append
api.callback("short", bytes([0x90, 2, 2]), None)
check(wait_for(lambda: got[-1] == bytes([0x90, 2, 2])), "a failing handler does not stop the port")

port.close()
check(api.closed == ["in", "out"], "close shuts both ends")
print("\nALL %d CHECKS PASSED" % ok)
