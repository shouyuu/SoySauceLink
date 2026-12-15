"""Helpers for the loopback tests (test_cs18.py): a fake console and the check counter."""
import os
import socket
import struct
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "fakedaw"))
import fakedaw as fd  # noqa: E402

CS_TAG = b"l\x00"
ok = 0


def pe(path, on):
    """PE as the CS18AI sends it: path, NUL, 02 00 (touch) or 00 00 (release)."""
    return path.encode() + b"\x00" + (b"\x02\x00" if on else b"\x00\x00")


def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        raise SystemExit(1)
    ok += 1
    print("ok  ", msg)


class Console:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.s.settimeout(0.1)
        self.buf = b""
        self.frames = []

    def send(self, ty, payload):
        self.s.sendall(fd.frame(ty, payload, CS_TAG, fd.DAW))

    def pump(self, secs=0.4):
        t = time.time()
        while time.time() - t < secs:
            try:
                d = self.s.recv(65536)
                if not d:
                    break
                self.buf += d
            except socket.timeout:
                pass
            fr, self.buf = fd.split_frames(self.buf)
            self.frames += fr

    def take(self):
        f, self.frames = self.frames, []
        return f

    def pvs(self, frames):
        out = {}
        for ty, frm, to, p, raw in frames:
            if ty in ("PV", "PS"):
                path, tail = fd.parse_path_value(p)
                if ty == "PV":
                    out[path] = round(struct.unpack("<f", tail[2:6])[0], 4)
                else:
                    out[path] = tail[2:].split(b"\x00")[0].decode()
        return out


def last_sync(frames):
    out = None
    for f in frames:
        if f[0] == "ZM":
            obj = fd.decode_zm(f[3])
            if obj.get("id") == "Synchronize":
                out = obj
    return out


def write_song(path, tracks, markers):
    """A .song with just what the bridge reads: track names and the marker track."""
    mixer = "".join('<AudioTrackChannel gain="1"\n  label="%s">' % t for t in tracks)
    events = "".join('<MarkerEvent markerType="%s" start="%s" timeFormat="2"%s/>'
                     % (kind, beat, ' name="%s"' % name if name else "") for kind, beat, name in markers)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Devices/audiomixer.xml", mixer)
        z.writestr("Song/song.xml", '<TempoMapSegment start="0" end="4800000" tempo="0.5"/>' + events)


def marker_list(frames):
    """[(kind, seconds, name)] of the last marker list the console got."""
    out = None
    for f in frames:
        if f[0] == "BO" and f[3][:4] == b"EvDL" and f[3][10:14] == b"Mark":
            body, at, out = f[3], 22, []
            for _ in range(struct.unpack("<I", body[18:22])[0]):
                kind, seconds = body[at:at + 4], struct.unpack("<d", body[at + 12:at + 20])[0]
                end = body.index(b"\0", at + 28)
                out.append((kind.decode(), seconds, body[at + 28:end].decode()))
                at = end + 1
    return out
