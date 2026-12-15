"""MIDI ports for the bridge on Windows: WinMM through ctypes, on two loopMIDI ports.

Windows has no way to create a virtual MIDI port from a program without a driver, so the user creates two loopMIDI
ports (https://www.tobias-erichsen.de/software/loopmidi.html) and the bridge opens them:

    "<name> to DAW"     the bridge writes, Studio Pro reads  (Studio Pro's receive port)
    "<name> from DAW"   Studio Pro writes, the bridge reads  (Studio Pro's send port)

One port used in both directions would feed the bridge its own messages, so there are two.

VirtualPort(name, on_message) has the same shape as coremidi.VirtualPort: send(*messages), close(), and
on_message(bytes) for every complete message, SysEx reassembled.

The Windows calls are in _WinAPI, which is small and plain on purpose: it is the only part that cannot be tried
without Windows. Everything else works on a Python object with the same methods, which is how the tests run.
"""
import ctypes
import queue
import threading
import sys
import time
from ctypes import POINTER, Structure, byref, c_size_t, c_uint, c_uint16, c_uint32, c_void_p, c_wchar, sizeof

from midiparse import Parser

MAXPNAMELEN = 32                  # WinMM cuts device names to 31 characters
BUFFER = 1024                     # one SysEx buffer; longer messages arrive in pieces and are put together
BUFFERS = 2048                    # Studio Pro sends about a thousand reports at once when a song opens, faster than
                                  # Python can take them one by one; Windows drops SysEx while no buffer is free
CALLBACK_FUNCTION = 0x00030000
MIM_DATA, MIM_LONGDATA, MIM_LONGERROR, MIM_MOREDATA = 0x3C3, 0x3C4, 0x3C5, 0x3CC
MHDR_DONE = 0x1


def port_names(name):
    """(the port the bridge writes, the port the bridge reads)"""
    return "%s to DAW" % name, "%s from DAW" % name


def short_length(status):
    return Parser.LEN.get(status & 0xF0, 1)


# ---------------------------------------------------------------- the Windows calls
class MIDIOUTCAPSW(Structure):
    _fields_ = [("wMid", c_uint16), ("wPid", c_uint16), ("vDriverVersion", c_uint32), ("szPname", c_wchar * MAXPNAMELEN),
                ("wTechnology", c_uint16), ("wVoices", c_uint16), ("wNotes", c_uint16), ("wChannelMask", c_uint16),
                ("dwSupport", c_uint32)]


class MIDIINCAPSW(Structure):
    _fields_ = [("wMid", c_uint16), ("wPid", c_uint16), ("vDriverVersion", c_uint32), ("szPname", c_wchar * MAXPNAMELEN),
                ("dwSupport", c_uint32)]


class MIDIHDR(Structure):
    _fields_ = [("lpData", c_void_p), ("dwBufferLength", c_uint32), ("dwBytesRecorded", c_uint32),
                ("dwUser", c_size_t), ("dwFlags", c_uint32), ("lpNext", c_void_p), ("reserved", c_size_t),
                ("dwOffset", c_uint32), ("dwReserved", c_size_t * 8)]


class _WinAPI:
    """winmm.dll with Python-sized methods. Handles are plain integers."""

    def __init__(self):
        self.dll = ctypes.WinDLL("winmm")
        d = self.dll
        d.midiOutGetNumDevs.restype = c_uint
        d.midiInGetNumDevs.restype = c_uint
        for fn in ("midiOutGetDevCapsW", "midiInGetDevCapsW"):
            getattr(d, fn).restype = c_uint
            getattr(d, fn).argtypes = [c_size_t, c_void_p, c_uint]
        d.midiOutOpen.restype = c_uint
        d.midiOutOpen.argtypes = [POINTER(c_void_p), c_uint, c_size_t, c_size_t, c_uint32]
        d.midiOutShortMsg.restype = c_uint
        d.midiOutShortMsg.argtypes = [c_void_p, c_uint32]
        d.midiInOpen.restype = c_uint
        d.midiInOpen.argtypes = [POINTER(c_void_p), c_uint, c_void_p, c_size_t, c_uint32]
        for fn in ("midiOutPrepareHeader", "midiOutLongMsg", "midiOutUnprepareHeader",
                   "midiInPrepareHeader", "midiInAddBuffer", "midiInUnprepareHeader"):
            getattr(d, fn).restype = c_uint
            getattr(d, fn).argtypes = [c_void_p, POINTER(MIDIHDR), c_uint]
        for fn in ("midiOutClose", "midiInClose", "midiInStart", "midiInStop", "midiInReset"):
            getattr(d, fn).restype = c_uint
            getattr(d, fn).argtypes = [c_void_p]
        self.proc_type = ctypes.WINFUNCTYPE(None, c_void_p, c_uint, c_size_t, c_size_t, c_size_t)
        self.keep = {}                                 # callbacks and buffers must outlive the calls

    def _check(self, code, what):
        if code != 0:
            raise OSError("%s failed (MMSYSERR %d)" % (what, code))

    def out_devices(self):
        names = []
        for i in range(self.dll.midiOutGetNumDevs()):
            caps = MIDIOUTCAPSW()
            if self.dll.midiOutGetDevCapsW(i, byref(caps), sizeof(caps)) == 0:
                names.append(caps.szPname)
            else:
                names.append("")
        return names

    def in_devices(self):
        names = []
        for i in range(self.dll.midiInGetNumDevs()):
            caps = MIDIINCAPSW()
            if self.dll.midiInGetDevCapsW(i, byref(caps), sizeof(caps)) == 0:
                names.append(caps.szPname)
            else:
                names.append("")
        return names

    def out_open(self, device):
        h = c_void_p()
        self._check(self.dll.midiOutOpen(byref(h), device, 0, 0, 0), "midiOutOpen")
        return h.value

    def out_short(self, handle, word):
        self._check(self.dll.midiOutShortMsg(c_void_p(handle), word), "midiOutShortMsg")

    def out_long(self, handle, data):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        hdr = MIDIHDR()
        hdr.lpData = ctypes.cast(buf, c_void_p)
        hdr.dwBufferLength = len(data)
        h = c_void_p(handle)
        self._check(self.dll.midiOutPrepareHeader(h, byref(hdr), sizeof(hdr)), "midiOutPrepareHeader")
        try:
            self._check(self.dll.midiOutLongMsg(h, byref(hdr), sizeof(hdr)), "midiOutLongMsg")
            end = time.time() + 2.0
            while not hdr.dwFlags & MHDR_DONE and time.time() < end:
                time.sleep(0.001)
        finally:
            self.dll.midiOutUnprepareHeader(h, byref(hdr), sizeof(hdr))

    def out_close(self, handle):
        self.dll.midiOutClose(c_void_p(handle))

    def in_open(self, device, callback):
        """callback(kind, data, token) runs on a Windows thread: kind is "short" (data = the message bytes),
        "long" (data = SysEx bytes) or "longerror" (a SysEx Windows found invalid); for the last two token is the
        buffer to hand back with in_requeue. A buffer that is not handed back is lost for good."""
        def proc(hmidi, msg, instance, p1, p2):
            try:
                if msg == MIM_DATA:
                    status = p1 & 0xFF
                    callback("short", bytes((p1 >> (8 * i)) & 0xFF for i in range(short_length(status))), None)
                elif msg in (MIM_LONGDATA, MIM_LONGERROR):
                    try:
                        hdr = ctypes.cast(c_void_p(p1), POINTER(MIDIHDR)).contents
                        data = ctypes.string_at(hdr.lpData, hdr.dwBytesRecorded)
                    except Exception:
                        data = b""
                    callback("long" if msg == MIM_LONGDATA else "longerror", data, p1)
            except Exception:                         # nothing may escape into the Windows thread
                pass
        cb = self.proc_type(proc)
        h = c_void_p()
        self._check(self.dll.midiInOpen(byref(h), device, ctypes.cast(cb, c_void_p), 0, CALLBACK_FUNCTION), "midiInOpen")
        self.keep[h.value] = {"proc": cb, "headers": {}}
        for _ in range(BUFFERS):
            buf = ctypes.create_string_buffer(BUFFER)
            hdr = MIDIHDR()
            hdr.lpData = ctypes.cast(buf, c_void_p)
            hdr.dwBufferLength = BUFFER
            self._check(self.dll.midiInPrepareHeader(h, byref(hdr), sizeof(hdr)), "midiInPrepareHeader")
            self._check(self.dll.midiInAddBuffer(h, byref(hdr), sizeof(hdr)), "midiInAddBuffer")
            self.keep[h.value]["headers"][ctypes.addressof(hdr)] = (hdr, buf)
        return h.value

    def in_start(self, handle):
        self._check(self.dll.midiInStart(c_void_p(handle)), "midiInStart")

    def in_requeue(self, handle, token):
        hdr = self.keep[handle]["headers"][token][0]
        return self.dll.midiInAddBuffer(c_void_p(handle), byref(hdr), sizeof(hdr))     # 0 = handed back

    def in_close(self, handle):
        h = c_void_p(handle)
        self.dll.midiInStop(h)
        self.dll.midiInReset(h)                       # returns the buffers
        for hdr, _ in self.keep[handle]["headers"].values():
            self.dll.midiInUnprepareHeader(h, byref(hdr), sizeof(hdr))
        self.dll.midiInClose(h)
        self.keep.pop(handle, None)


# ---------------------------------------------------------------- the port
def find_device(names, wanted):
    """Index of the device called wanted (WinMM shortens names to 31 characters), or None."""
    short = wanted[:MAXPNAMELEN - 1]
    for i, n in enumerate(names):
        if n == short or n == wanted:
            return i
    return None


def list_ports(api=None):
    api = api or _WinAPI()
    return api.out_devices(), api.in_devices()


class VirtualPort:
    def __init__(self, name, on_message=None, api=None):
        self.name = name
        self.on_message = on_message
        self.api = api or _WinAPI()
        out_name, in_name = port_names(name)
        outs, ins = self.api.out_devices(), self.api.in_devices()
        out_id, in_id = find_device(outs, out_name), find_device(ins, in_name)
        if out_id is None or in_id is None:
            missing = [n for n, i in ((out_name, out_id), (in_name, in_id)) if i is None]
            raise OSError('MIDI port(s) not found: %s. Create them in loopMIDI (names must match exactly). '
                          'Output devices: %s. Input devices: %s.' % (
                              ", ".join('"%s"' % m for m in missing), outs or "none", ins or "none"))
        sys.setswitchinterval(0.0005)                 # the Windows callback thread waits for the GIL: do not make it wait 5 ms
        self.parser = Parser()
        self.stats = {"long": 0, "bytes": 0, "short": 0, "longerror": 0, "requeued": 0, "requeue_failed": 0,
                      "read_failed": 0, "last_requeue_error": None, "inbox_peak": 0}
        self.stats_logged = None
        self.lock = threading.Lock()
        self.inbox = queue.Queue()
        self.returns = queue.Queue()                  # SysEx buffers waiting to go back to Windows
        self.closed = False
        self.out = self.api.out_open(out_id)
        self.inp = self.api.in_open(in_id, self._arrived)
        self.thread = threading.Thread(target=self._worker, name="winmidi", daemon=True)
        self.thread.start()
        self.giver = threading.Thread(target=self._give_back, name="winmidi-buffers", daemon=True)
        self.giver.start()
        self.api.in_start(self.inp)

    def _arrived(self, kind, data, token):
        """On a Windows thread: only hand over. Calling back into WinMM here can deadlock."""
        if kind == "short":
            self.stats["short"] += 1
        else:
            self.stats[kind] += 1
            self.stats["bytes"] += len(data)
        self.inbox.put((kind, data, token))
        depth = self.inbox.qsize()
        if depth > self.stats["inbox_peak"]:
            self.stats["inbox_peak"] = depth
        if token is not None:
            self.returns.put(token)                   # the bytes are already copied: the buffer can go back now

    def _give_back(self):
        """Hand buffers back to Windows at once, whatever the reader is doing. While no buffer is queued Windows
        drops the SysEx that arrive: a slow reader used to lose most of a burst of reports (only the first strips
        reached the bridge)."""
        while True:
            token = self.returns.get()
            if token is None:
                return
            if not self.closed:
                try:
                    code = self.api.in_requeue(self.inp, token)
                except Exception as e:                # the thread must not die: no buffer would ever come back
                    code = repr(e)
                if code:
                    self.stats["requeue_failed"] += 1
                    self.stats["last_requeue_error"] = code
                else:
                    self.stats["requeued"] += 1

    def _worker(self):
        while True:
            item = self.inbox.get()
            if item is None:
                return
            kind, data, token = item
            if kind == "longerror":
                continue
            try:
                for msg in self.parser.feed(data):
                    if self.on_message:
                        self.on_message(msg)
            except Exception as e:                    # a bad message must not stop the port
                self.stats["read_failed"] += 1
                print("winmidi: read error on %s: %s" % (self.name, e), flush=True)

    def stats_line(self):
        """One line for the log when something arrived since the last call, else None."""
        snapshot = tuple(sorted((k, str(v)) for k, v in self.stats.items()))
        if snapshot == self.stats_logged:
            return None
        self.stats_logged = snapshot
        s = self.stats
        return ("MIDI in: %d SysEx (%d bytes), %d short, %d invalid; buffers handed back %d, failed %d%s; handler errors %d; most waiting %d"
                % (s["long"], s["bytes"], s["short"], s["longerror"], s["requeued"], s["requeue_failed"],
                   (" (%s)" % s["last_requeue_error"]) if s["last_requeue_error"] else "", s["read_failed"], s["inbox_peak"]))

    def send(self, *messages):
        with self.lock:
            for m in messages:
                m = bytes(m)
                if not m:
                    continue
                if m[0] == 0xF0 or len(m) > 3:
                    self.api.out_long(self.out, m)
                else:
                    word = 0
                    for i, b in enumerate(m):
                        word |= b << (8 * i)
                    self.api.out_short(self.out, word)

    def close(self):
        self.closed = True
        self.inbox.put(None)
        self.returns.put(None)
        self.api.in_close(self.inp)
        self.api.out_close(self.out)
