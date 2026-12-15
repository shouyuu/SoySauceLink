"""Turns a MIDI byte stream into complete messages. Shared by the macOS and Windows ports."""


class Parser:
    """Turns a byte stream into complete MIDI messages (handles SysEx split over packets
    and running status)."""
    LEN = {0x80: 3, 0x90: 3, 0xA0: 3, 0xB0: 3, 0xC0: 2, 0xD0: 2, 0xE0: 3}

    def __init__(self):
        self.sysex = None
        self.status = 0
        self.buf = []

    def feed(self, data):
        out = []
        for b in data:
            if self.sysex is not None:
                if b == 0xF7:
                    self.sysex.append(b)
                    out.append(bytes(self.sysex))
                    self.sysex = None
                elif b >= 0xF8:
                    out.append(bytes([b]))
                elif b & 0x80:          # broken SysEx, start over with this status
                    self.sysex = None
                    out += self.feed(bytes([b]))
                else:
                    self.sysex.append(b)
                continue
            if b == 0xF0:
                self.sysex = bytearray([b])
                continue
            if b >= 0xF8:
                out.append(bytes([b]))
                continue
            if b & 0x80:
                self.status = b
                self.buf = [b]
            elif self.status:
                if not self.buf:
                    self.buf = [self.status]
                self.buf.append(b)
            else:
                continue
            need = self.LEN.get(self.status & 0xF0, 1)
            if len(self.buf) >= need:
                out.append(bytes(self.buf))
                self.buf = []
        return out
