#!/usr/bin/env python3
"""Check on Windows that what SoySauce Link needs is there and works. Prints a report and saves win_selftest.txt.

    py -3 tools\\win_selftest.py

Before: install loopMIDI (https://www.tobias-erichsen.de/software/loopmidi.html) and create two ports named exactly
"CS18AI to DAW" and "CS18AI from DAW". Studio Pro may be running or not. Nothing is installed or changed: the test
only reads folders, opens the two MIDI ports for a moment and sends a few test messages through them.

Send the printed report back; it holds no personal data except the folder paths of your user name.
"""
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "mcu"), os.path.join(HERE, "..", "fakedaw")]

lines = []
bad = []


def say(text=""):
    print(text, flush=True)
    lines.append(text)


def result(name, good, detail=""):
    say("[%s] %s%s" % ("ok" if good else "PROBLEM", name, (": " + detail) if detail else ""))
    if not good:
        bad.append(name)


def note(name, good, hint=""):
    """A check that is worth knowing but is not a failure of the program."""
    say("[%s] %s%s" % ("ok" if good else "note", name, "" if good or not hint else ": " + hint))


def wait_for(fn, secs=2.0):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return fn()


def main():
    say("SoySauce Link Windows self-test, %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    say("Windows: %s | Python %s (%s)" % (sys.platform, sys.version.split()[0], sys.executable))
    result("running on Windows", sys.platform == "win32", sys.platform)
    if sys.platform != "win32":
        return finish()
    result("Python 3.8 or newer", sys.version_info >= (3, 8))
    if not getattr(sys, "frozen", False):
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        result("pythonw.exe next to python.exe (no console window at login)", os.path.exists(pyw), pyw)

    import sysdirs
    say("\n-- folders")
    for label, path in (("Studio Pro", sysdirs.studio_pro_dir()), ("User Devices", sysdirs.user_devices_dir()),
                        ("Surface Data[1]", sysdirs.surface_data_dir())):
        result(label + " folder exists", os.path.isdir(path), path)
    for label, path in (("MusicDevices.settings", sysdirs.music_devices_file()),
                        ("RecentDocuments.settings", sysdirs.recent_documents_file())):
        result(label + " exists", os.path.exists(path), path)
    sd = sysdirs.surface_data_dir()
    if os.path.isdir(sd):
        names = sorted(os.listdir(sd))
        say("   Surface Data files: %s" % names[:12])
        knobs = any("UCNET" in n for n in names) or any(
            any("UCNET" in n for n in os.listdir(d)) for d in sysdirs.studio_one_surface_dirs())
        note("UCNET Remote knob layout present", knobs,
             "without it plug-in knobs do nothing: copy 'PreSonus UCNET Remote.factory.surfacedata' and "
             "'PreSonus UCNET Remote.surfacedata' from a Mac's Studio One 7 'Surface Data[1]' folder into %s, then install again" % sd)
        note("FaderPort 16 factory data (extra plug-in names)", any("FaderPort 16.factory" in n for n in names),
             "optional: the built-in plug-in names ship with SoySauce Link")
    base = os.path.dirname(sysdirs.studio_pro_dir())
    if os.path.isdir(base):
        say("   inside %s: %s" % (base, sorted(os.listdir(base))))
    result("Studio Pro running check works", isinstance(sysdirs.studio_pro_running(), bool),
           "running now: %s" % sysdirs.studio_pro_running())

    say("\n-- MIDI ports (WinMM)")
    import winmidi
    try:
        api = winmidi._WinAPI()
    except Exception as e:
        result("load winmm.dll", False, repr(e))
        return finish()
    outs, ins = api.out_devices(), api.in_devices()
    say("   output devices: %s" % outs)
    say("   input devices:  %s" % ins)
    out_name, in_name = winmidi.port_names("CS18AI")
    for n in (out_name, in_name):
        result('loopMIDI port "%s" as output and input' % n,
               winmidi.find_device(outs, n) is not None and winmidi.find_device(ins, n) is not None)
    if any("loopMIDI port" in b for b in bad):
        say("\nCreate the missing ports in loopMIDI (names must match exactly) and run this again.")
        return finish()

    say("\n-- messages through the ports")
    for name in (out_name, in_name):
        got = []
        o, i = winmidi.find_device(outs, name), winmidi.find_device(ins, name)
        h_in = api.in_open(i, lambda kind, data, token, got=got: got.append((kind, data, token)))
        api.in_start(h_in)
        h_out = api.out_open(o)
        api.out_short(h_out, 0x7F01B0)                              # CC 1 = 127 on channel 1
        api.out_long(h_out, bytes([0xF0, 0x7D, 0x43, 0x19, 0x01, 0x02, 0x03, 0xF7]))
        wait_for(lambda: len(got) >= 2)
        shorts = [d for k, d, t in got if k == "short"]
        longs = [d for k, d, t in got if k == "long"]
        result('"%s": a short message comes back' % name, shorts == [bytes([0xB0, 0x01, 0x7F])], repr(shorts))
        result('"%s": a SysEx message comes back' % name, longs == [bytes([0xF0, 0x7D, 0x43, 0x19, 1, 2, 3, 0xF7])], repr(longs))
        for k, d, t in got:
            if t is not None:
                api.in_requeue(h_in, t)
        api.in_close(h_in)
        api.out_close(h_out)

    say("\n-- the bridge's own port class, both directions")
    try:
        heard = []
        port = winmidi.VirtualPort("CS18AI", heard.append)
        o = winmidi.find_device(outs, in_name)                      # what Studio Pro would write to
        h = api.out_open(o)
        api.out_short(h, 0x40E3)                                    # pitch bend on channel 4, low bits 0
        long_msg = bytes([0xF0, 0x7D, 0x43] + [0x41] * 600 + [0xF7])   # longer than one 8 KiB buffer is not needed, but long
        api.out_long(h, long_msg)
        wait_for(lambda: len(heard) >= 2)
        result("VirtualPort receives a short message", bytes([0xE3, 0x40, 0x00]) in heard or any(m[0] == 0xE3 for m in heard), repr(heard[:1]))
        result("VirtualPort receives a 600-byte SysEx whole", long_msg in heard, "%d messages" % len(heard))
        port.send(bytes([0xB0, 0x05, 0x10]), bytes([0xF0, 0x7D, 0x01, 0xF7]))
        result("VirtualPort.send runs without an error", True)
        api.out_close(h)
        port.close()
    except Exception as e:
        result("VirtualPort", False, repr(e))

    say("\n-- network")
    try:
        names = socket.gethostbyname_ex(socket.gethostname())[2]
        say("   this computer's IPv4 addresses: %s" % names)
        result("exactly one address on the console's network is expected: pick it with --bind if there are several",
               True, "%d found" % len(names))
    except OSError as e:
        result("list IPv4 addresses", False, repr(e))
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        u.bind(("0.0.0.0", 0))
        u.sendto(b"UC\x00\x01selftest", ("255.255.255.255", 47809))
        result("UDP broadcast to port 47809 can be sent", True)
        u.close()
    except OSError as e:
        result("UDP broadcast to port 47809 can be sent", False, repr(e))
    try:
        t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        t.bind(("0.0.0.0", 0))
        t.listen(1)
        result("a TCP port can be opened (Windows may ask about the firewall the first time the bridge runs)", True)
        t.close()
    except OSError as e:
        result("a TCP port can be opened", False, repr(e))

    say("\n-- the bridge modules load")
    for mod in ("fakedaw", "midiport", "filelock", "songmarkers", "fp16plug", "cs18bridge"):
        try:
            __import__(mod)
            result("import " + mod, True)
        except Exception as e:
            result("import " + mod, False, repr(e))
    try:
        import filelock
        path = os.path.join(os.environ.get("TEMP", "."), "soysauce_selftest.lock")
        a, b = open(path, "a+"), open(path, "a+")
        filelock.lock(a)
        try:
            filelock.lock(b)
            result("a second lock on the same file is refused", False)
        except OSError:
            result("a second lock on the same file is refused", True)
        a.close()
        b.close()
        os.remove(path)
    except Exception as e:
        result("file lock", False, repr(e))
    return finish()


def finish():
    say("\n%s" % ("ALL GOOD" if not bad else "%d PROBLEM(S): %s" % (len(bad), "; ".join(bad))))
    try:
        with open("win_selftest.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        say("report saved to %s" % os.path.abspath("win_selftest.txt"))
    except OSError:
        pass
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
