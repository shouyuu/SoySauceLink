#!/usr/bin/env python3
"""Print what MIDI sources send, to learn what a hardware controller says to a DAW (macOS).

    python3 tools/midi_listen.py                     list the sources
    python3 tools/midi_listen.py NAME [SECONDS]      listen to every source whose name contains NAME
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mcu"))
import coremidi  # noqa: E402
from ctypes import byref, c_uint32  # noqa: E402


def sources():
    refs = [coremidi._CM.MIDIGetSource(i) for i in range(coremidi._CM.MIDIGetNumberOfSources())]
    return [(coremidi.endpoint_name(r), r) for r in refs]


def main(argv):
    if not argv:
        print("\n".join(name for name, _ in sources()))
        return
    wanted, seconds = argv[0].lower(), float(argv[1]) if len(argv) > 1 else 120.0
    keep = []
    client = coremidi.client()
    for name, ref in sources():
        if wanted not in name.lower():
            continue
        parser = coremidi.Parser()

        def read(pktlist, _a, _b, name=name, parser=parser):
            for data in coremidi.iter_packets(pktlist):
                for m in parser.feed(data):
                    now = time.time()                               # clock time, to line up with the bridge's log
                    print("%s.%03d  %-24s %s" % (time.strftime("%H:%M:%S", time.localtime(now)), now % 1 * 1000, name,
                                                 " ".join("%02X" % x for x in m)), flush=True)

        proc, port = coremidi.ReadProc(read), c_uint32()
        coremidi._check(coremidi._CM.MIDIInputPortCreate(client, coremidi.cfstr("listen " + name), proc, None,
                                                         byref(port)), "MIDIInputPortCreate")
        coremidi._check(coremidi._CM.MIDIPortConnectSource(port.value, ref, None), "MIDIPortConnectSource")
        keep.append((proc, port))
        print("listening to", name, flush=True)
    if not keep:
        sys.exit("no source named like %r" % argv[0])
    time.sleep(seconds)


if __name__ == "__main__":
    main(sys.argv[1:])
