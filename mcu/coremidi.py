"""Minimal CoreMIDI wrapper (ctypes, stdlib only) for virtual MIDI ports on macOS.

VirtualPort(name) creates one virtual source and one virtual destination with that
name. DAWs see the source as a MIDI input and the destination as a MIDI output.
  port.send(bytes)        -> bytes go out of the virtual source (to the DAW)
  port.on_message = fn    -> fn(bytes) for every complete message the DAW sends
                             (called on a CoreMIDI thread; SysEx is reassembled)
"""
import ctypes
import platform
import threading
import zlib
from ctypes import CFUNCTYPE, POINTER, byref, c_char_p, c_int32, c_uint16, c_uint32, c_uint64, c_void_p

_CM = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI")
_CF = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

_UTF8 = 0x08000100
_CF.CFStringCreateWithCString.restype = c_void_p
_CF.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
_CF.CFStringGetCString.restype = ctypes.c_bool
_CF.CFStringGetCString.argtypes = [c_void_p, ctypes.c_char_p, ctypes.c_long, c_uint32]
_CF.CFRelease.argtypes = [c_void_p]

ReadProc = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)

_CM.MIDIClientCreate.restype = c_int32
_CM.MIDIClientCreate.argtypes = [c_void_p, c_void_p, c_void_p, POINTER(c_uint32)]
_CM.MIDISourceCreate.restype = c_int32
_CM.MIDISourceCreate.argtypes = [c_uint32, c_void_p, POINTER(c_uint32)]
_CM.MIDIDestinationCreate.restype = c_int32
_CM.MIDIDestinationCreate.argtypes = [c_uint32, c_void_p, ReadProc, c_void_p, POINTER(c_uint32)]
_CM.MIDIEndpointDispose.restype = c_int32
_CM.MIDIEndpointDispose.argtypes = [c_uint32]
_CM.MIDIPacketListInit.restype = c_void_p
_CM.MIDIPacketListInit.argtypes = [c_void_p]
_CM.MIDIPacketListAdd.restype = c_void_p
_CM.MIDIPacketListAdd.argtypes = [c_void_p, c_uint64, c_void_p, c_uint64, c_uint64, c_char_p]
_CM.MIDIReceived.restype = c_int32
_CM.MIDIReceived.argtypes = [c_uint32, c_void_p]
_CM.MIDISend.restype = c_int32
_CM.MIDISend.argtypes = [c_uint32, c_uint32, c_void_p]
_CM.MIDIObjectSetIntegerProperty.restype = c_int32
_CM.MIDIObjectSetIntegerProperty.argtypes = [c_uint32, c_void_p, c_int32]
_CM.MIDIObjectGetStringProperty.restype = c_int32
_CM.MIDIObjectGetStringProperty.argtypes = [c_uint32, c_void_p, POINTER(c_void_p)]
_CM.MIDIGetNumberOfSources.restype = c_uint64
_CM.MIDIGetNumberOfDestinations.restype = c_uint64
_CM.MIDIGetSource.restype = c_uint32
_CM.MIDIGetSource.argtypes = [c_uint64]
_CM.MIDIGetDestination.restype = c_uint32
_CM.MIDIGetDestination.argtypes = [c_uint64]
_CM.MIDIInputPortCreate.restype = c_int32
_CM.MIDIInputPortCreate.argtypes = [c_uint32, c_void_p, ReadProc, c_void_p, POINTER(c_uint32)]
_CM.MIDIOutputPortCreate.restype = c_int32
_CM.MIDIOutputPortCreate.argtypes = [c_uint32, c_void_p, POINTER(c_uint32)]
_CM.MIDIPortConnectSource.restype = c_int32
_CM.MIDIPortConnectSource.argtypes = [c_uint32, c_uint32, c_void_p]

_kName = c_void_p.in_dll(_CM, "kMIDIPropertyName")
_kUniqueID = c_void_p.in_dll(_CM, "kMIDIPropertyUniqueID")
_ALIGN4 = platform.machine() == "arm64"   # MIDIPacketNext aligns to 4 bytes on ARM


def cfstr(s):
    return _CF.CFStringCreateWithCString(None, s.encode("utf-8"), _UTF8)


def _check(err, what):
    if err != 0:
        raise OSError("%s failed: OSStatus %d" % (what, err))


def iter_packets(pktlist):
    """Yield the data bytes of every MIDIPacket in a MIDIPacketList pointer."""
    n = c_uint32.from_address(pktlist).value
    off = pktlist + 4
    for _ in range(n):
        length = c_uint16.from_address(off + 8).value
        yield ctypes.string_at(off + 10, length)
        off = off + 10 + length
        if _ALIGN4:
            off = (off + 3) & ~3


from midiparse import Parser  # noqa: E402,F401  (kept here for the tests that use coremidi.Parser)


_client = None
_client_lock = threading.Lock()


def client():
    global _client
    with _client_lock:
        if _client is None:
            ref = c_uint32()
            _check(_CM.MIDIClientCreate(cfstr("CS18AI MCU Bridge"), None, None, byref(ref)), "MIDIClientCreate")
            _client = ref.value
        return _client


def _send_packets(fn, data_list, *args):
    size = 64 + sum(len(d) + 16 for d in data_list)
    buf = ctypes.create_string_buffer(max(size, 1024))
    pkt = _CM.MIDIPacketListInit(buf)
    for d in data_list:
        pkt = _CM.MIDIPacketListAdd(buf, len(buf), pkt, 0, len(d), d)
        if not pkt:
            raise OSError("MIDIPacketListAdd: packet list full")
    _check(fn(*args, buf), fn.__name__)


def unique_ids(name):
    """(source, destination) unique IDs of the virtual port called name. They depend only on the name, so
    they are the same on every computer, and a DAW's saved device entry can be written ahead of time."""
    uid = zlib.crc32(name.encode()) & 0x7FFFFFFF
    return uid | 1, (uid & ~1) or 2


class VirtualPort:
    def __init__(self, name, on_message=None):
        self.name = name
        self.on_message = on_message
        self.parser = Parser()
        c = client()
        src, dst = c_uint32(), c_uint32()
        _check(_CM.MIDISourceCreate(c, cfstr(name), byref(src)), "MIDISourceCreate")
        self._proc = ReadProc(self._read)          # keep a reference or ctypes frees it
        _check(_CM.MIDIDestinationCreate(c, cfstr(name), self._proc, None, byref(dst)), "MIDIDestinationCreate")
        self.src, self.dst = src.value, dst.value
        # stable unique IDs so DAWs remember the ports across restarts
        source_id, destination_id = unique_ids(name)
        _CM.MIDIObjectSetIntegerProperty(self.src, _kUniqueID, source_id)
        _CM.MIDIObjectSetIntegerProperty(self.dst, _kUniqueID, destination_id)
        self.lock = threading.Lock()

    def _read(self, pktlist, _ref1, _ref2):
        try:
            for data in iter_packets(pktlist):
                for msg in self.parser.feed(data):
                    if self.on_message:
                        self.on_message(msg)
        except Exception as e:  # an exception must not escape into CoreMIDI
            print("coremidi: read error on %s: %s" % (self.name, e), flush=True)

    def send(self, *messages):
        with self.lock:
            _send_packets(_CM.MIDIReceived, [bytes(m) for m in messages], self.src)

    def close(self):
        _CM.MIDIEndpointDispose(self.src)
        _CM.MIDIEndpointDispose(self.dst)


# ---------------------------------------------------------------- helpers for tests / tools
def endpoint_name(ref):
    s = c_void_p()
    if _CM.MIDIObjectGetStringProperty(ref, _kName, byref(s)) != 0 or not s.value:
        return ""
    buf = ctypes.create_string_buffer(512)
    _CF.CFStringGetCString(s.value, buf, 512, _UTF8)
    _CF.CFRelease(s.value)
    return buf.value.decode("utf-8", "replace")


def find_source(name):
    for i in range(_CM.MIDIGetNumberOfSources()):
        r = _CM.MIDIGetSource(i)
        if endpoint_name(r) == name:
            return r
    return None


def find_destination(name):
    for i in range(_CM.MIDIGetNumberOfDestinations()):
        r = _CM.MIDIGetDestination(i)
        if endpoint_name(r) == name:
            return r
    return None


class HostSide:
    """The DAW's view of a virtual port pair: reads from its source, writes to its destination."""

    def __init__(self, name, on_message):
        self.parser = Parser()
        self.on_message = on_message
        c = client()
        self._proc = ReadProc(self._read)
        inp, out = c_uint32(), c_uint32()
        _check(_CM.MIDIInputPortCreate(c, cfstr("test in " + name), self._proc, None, byref(inp)), "MIDIInputPortCreate")
        _check(_CM.MIDIOutputPortCreate(c, cfstr("test out " + name), byref(out)), "MIDIOutputPortCreate")
        src, dst = find_source(name), find_destination(name)
        if src is None or dst is None:
            raise OSError("virtual port %r not found" % name)
        _check(_CM.MIDIPortConnectSource(inp.value, src, None), "MIDIPortConnectSource")
        self.out, self.dst = out.value, dst

    def _read(self, pktlist, _a, _b):
        for data in iter_packets(pktlist):
            for msg in self.parser.feed(data):
                self.on_message(msg)

    def send(self, *messages):
        _send_packets(_CM.MIDISend, [bytes(m) for m in messages], self.out, self.dst)
