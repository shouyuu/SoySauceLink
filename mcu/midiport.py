"""The virtual MIDI port the bridge talks to Studio Pro through, for the platform it runs on.

macOS:   coremidi.VirtualPort, one virtual port pair called name (created by the bridge).
Windows: winmidi.VirtualPort, two loopMIDI ports the user created, "<name> to DAW" and "<name> from DAW".
Both give send(*messages), close(), and call on_message(bytes) for every complete message from Studio Pro.
"""
import sys


def VirtualPort(name, on_message=None):
    if sys.platform == "win32":
        import winmidi
        return winmidi.VirtualPort(name, on_message)
    import coremidi
    return coremidi.VirtualPort(name, on_message)


def describe(name):
    """One line for the log: what to set up in Studio Pro."""
    if sys.platform == "win32":
        import winmidi
        out, inp = winmidi.port_names(name)
        return 'MIDI ports (loopMIDI): "%s" and "%s"; in Studio Pro add "PreSonus CS18AI" with receive "%s", send "%s"' % (
            out, inp, out, inp)
    return 'MIDI port: %s (add "PreSonus CS18AI" in Studio Pro)' % name
