#!/usr/bin/env python3
"""fakedaw.py - minimal "fake DAW" for the PreSonus StudioLive CS18AI (DAW mode, UCNet).

Pretends to be Studio One 7 on the LAN so the CS18AI connects to it, then sends a
small mixer state (a few made-up channels) and echoes fader moves back so the
motor faders stay where you put them. Network only: it never touches firmware.

Protocol notes (from a Studio One 7 <-> CS18AI capture, cap7, 2026-10):
  frame   = "UC" 00 01 | LE16 x | type(2 ASCII) | from(2) | to(2) | payload
            TCP: x = number of bytes after the x field
            UDP: x = the DAW's TCP listen port (CS18AI drops UDP with a wrong value)
  tags    = DAW "j\\0", CS18AI "m\\0" (the CS18AI's first UM uses from=00 00)
  discovery (UDP 47809 broadcast):  DA = "I'm here, TCP port x", DL = "leaving", NO = startup query
  TCP     : CS18AI is the TCP client. It sends UM (its UDP port), JM Subscribe, KA every ~1.5 s,
            PE (touch on/off), PV (value). The DAW answers with ZM (zlib JSON), CK (chunked ZM),
            JM SubscriptionReply, PV / PS (value / string updates), TC, BO.
  UDP     : DAW -> CS18AI UDP port from UM: MS meters, MB activity, TC.

stdlib only. Python 3.8+.  Stop with Ctrl+C.
"""
import argparse
import json
import math
import os
import random
import socket
import string
import struct
import sys
import threading
import time
import uuid
import zlib

DISCOVERY_PORT = 47809
MAGIC = b"UC\x00\x01"
DAW = b"j\x00"
CS = b"m\x00"
CK_CHUNK = 16256                      # chunk size Studio One used
DAW_NAME = "Studio One/7.2.3.108761 macOS Arm64"
DAW_APP = "studioapp7"

# Studio One's channel color palette (signed ARGB ints), sent as ranges._channelColors
PALETTE = [-53986, -41430, -21206, -3270, -5046486, -11207651, -13960136, -13959276, -13959195, -13972737,
           -13993473, -14013697, -9295105, -3527937, -54558, -54636, -1040623, -1027812, -1008100, -1187531,
           -6098916, -11738342, -14162382, -14880634, -14880553, -14894352, -14914832, -14934800, -10281744,
           -4580112, -1041198, -1041274, -3399403, -3388898, -3372514, -3160778, -7484386, -12140004, -14039247,
           -14758794, -14758728, -14769716, -14786868, -14803252, -10936628, -6218036, -3400011, -3400074,
           -5104366, -5095397, -5081061, -4542156, -8670693, -12736230, -14241749, -14962073, -14962015,
           -14971726, -14986574, -15000654, -11723854, -7595086, -5104738, -5104793, -56800, -309979, -301531,
           -683971, -2520792, -8026581, -12676788, -13268554, -13400100, -13472277, -13547026, -13555985,
           -4576615, -842591, -54881, -55922, -1043437, -1950174, -1942750, -1997510, -3965916, -8881881,
           -13007804, -13665373, -13731387, -13802541, -13876266, -13949992, -5822838, -2416240, -1106801,
           -1042560, -3401706, -4113886, -4107742, -3835590, -5870556, -10131933, -13274307, -13866357,
           -13866327, -13870924, -13943114, -13950024, -7461770, -4578690, -3465602, -3401104, -5106412,
           -5754338, -5748706, -5083593, -7250401, -10987234, -13604810, -14262919, -14262893, -14266979,
           -14272865, -14278751, -8642713, -6087314, -1, 0]
UNITY = 0.7600051164627075            # volume value Studio One sent for 0 dB channels (inferred)


# ---------------------------------------------------------------- frames
def frame(ty, payload, frm=DAW, to=CS, udp_port=None):
    body = ty.encode("ascii") + frm + to + payload
    x = udp_port if udp_port is not None else len(body)
    return MAGIC + struct.pack("<H", x) + body


def split_frames(buf):
    """-> (list of (type, from, to, payload, raw), remaining bytes). TCP framing."""
    out, o = [], 0
    while len(buf) - o >= 6:
        if buf[o:o + 4] != MAGIC:
            j = buf.find(MAGIC, o + 1)
            if j < 0:
                return out, b""
            o = j
            continue
        n = struct.unpack("<H", buf[o + 4:o + 6])[0]
        if len(buf) - o - 6 < n:
            break
        body = buf[o + 6:o + 6 + n]
        out.append((body[:2].decode("latin1"), body[2:4], body[4:6], body[6:], buf[o:o + 6 + n]))
        o += 6 + n
    return out, buf[o:]


def parse_udp(raw):
    if raw[:4] != MAGIC or len(raw) < 12:
        return None
    return raw[6:8].decode("latin1"), struct.unpack("<H", raw[4:6])[0], raw[8:10], raw[10:12], raw[12:]


def path_payload(path, tail):
    return path.encode() + b"\x00" + b"\x00\x00" + tail


def pv(path, value):
    return path_payload(path, struct.pack("<f", value))


def ps(path, text):
    return path_payload(path, text.encode() + b"\x00")


def parse_path_value(p):
    i = p.find(b"\x00")
    if i < 0:
        return None, p
    return p[:i].decode("utf-8", "replace"), p[i + 1:]


def jm(obj):
    js = json.dumps(obj).encode()
    return struct.pack("<I", len(js)) + js


def zm_payload(obj):
    z = zlib.compress(json.dumps(obj).encode())
    return struct.pack("<I", len(z)) + z      # LE32 = length of the zlib stream that follows


def zm_frames(obj, frm=DAW, to=CS):
    """One ZM frame, or CK chunks like Studio One does for big objects."""
    js = json.dumps(obj).encode()
    z = zlib.compress(js)
    if len(z) + 4 <= CK_CHUNK:
        return [frame("ZM", struct.pack("<I", len(z)) + z, frm, to)]
    out = []
    for off in range(0, len(z), CK_CHUNK):
        part = z[off:off + CK_CHUNK]
        out.append(frame("CK", b"\x00\x00" + b"ZM" + struct.pack("<III", off, len(z), len(part)) + part, frm, to))
    return out


class Chunks:
    """Reassemble CK frames: 00 00 | inner type | LE32 offset | LE32 total | LE32 len | data (raw zlib)."""
    def __init__(self):
        self.parts = {}

    def add(self, p):
        inner = p[2:4].decode("latin1")
        off, total, n = struct.unpack("<III", p[4:16])
        self.parts[off] = p[16:16 + n]
        if sum(len(v) for v in self.parts.values()) < total:
            return None
        data = b"".join(self.parts[k] for k in sorted(self.parts))
        self.parts = {}
        return inner, json.loads(zlib.decompress(data))


def decode_zm(p):
    n = struct.unpack("<I", p[:4])[0]
    return json.loads(zlib.decompress(p[4:4 + n]))


def summarize(ty, p, chunks=None):
    """Human-readable one-liner for the log."""
    try:
        if ty in ("PV", "PE", "PS"):
            path, tail = parse_path_value(p)
            if ty == "PE":
                return "%s touch=%s" % (path, "on" if tail[:2] == b"\x02\x00" else "off" if tail[:2] == b"\x00\x00" else tail.hex())
            if ty == "PV" and len(tail) >= 6:
                return "%s = %.6f" % (path, struct.unpack("<f", tail[2:6])[0])
            if ty == "PS":
                return "%s = %r" % (path, tail[2:].split(b"\x00")[0].decode("utf-8", "replace"))
            return "%s %s" % (path, tail.hex())
        if ty == "JM":
            return p[4:].decode("utf-8", "replace")
        if ty == "ZM":
            return json.dumps(decode_zm(p))[:400]
        if ty == "CK":
            off, total, n = struct.unpack("<III", p[4:16])
            s = "chunk %s off=%d total=%d len=%d" % (p[2:4].decode("latin1"), off, total, n)
            if chunks is not None:
                done = chunks.add(p)
                if done:
                    s += " -> complete " + json.dumps(done[1])[:300]
            return s
        if ty == "UM":
            return "CS18AI UDP port %d" % struct.unpack("<H", p[:2])[0]
        if ty == "KA":
            return "keepalive"
    except Exception as e:  # never let logging kill the session
        return "(decode error %s) %s" % (e, p[:64].hex())
    return p[:64].hex()


# ---------------------------------------------------------------- state tree
def channel_node(n, ch):
    vals = {
        "type": ch.get("type", "AudioTrack"), "input": "None", "output": "Main", "label": ch["label"],
        "number": n * 0.0001, "color": ch["color"] & 0xFFFFFFFF, "iconid": "",
        "selected": 1.0 if n == 1 else 0.0, "edit": 0.0, "macroEdit": 0.0,
        "volume": ch["volume"], "pan": ch.get("pan", 0.5), "stereo": 1.0, "clip": 0.0,
        "mute": ch["mute"], "solo": ch["solo"], "monitor": 0.0, "recordArmed": 0.0,
        "automationMode": 0.0, "identity": "{%s}" % str(uuid.uuid4()).upper(), "hardwarePath": "",
        "isMixFxInput": 0.0, "mixFxColor": 0, "editGroup": "None", "isGrouped": 0.0,
        "groupColor": 4278190080, "speakerSetup": 0.06666667014360428,
        "speakerFormat": "Stereo", "meterFormat": "Stereo",
    }
    bp = lambda: {"states": {"bypassAll": 1}, "values": {"count": 0.0, "bypassAll": 0.0}}
    return {
        "states": {"clip": 1, "hardwarePath": 1, "groupColor": 1},
        "values": vals,
        "children": {
            "inserts": bp(), "sends": bp(), "cuemix": bp(),
            "inputfx": {"values": {"gain": 0.5, "invertPhaseL": 0.0, "invertPhaseR": 0.0}},
            "hardware": {"states": {k: 1 for k in ("preampgain1", "polarity1", "48v1", "sensitivity1", "preampgain2",
                                                    "polarity2", "48v2", "sensitivity2", "dawpostdsp")},
                         "values": {"connected": 0.0, "preampgain1": 0.0, "polarity1": 0.0, "48v1": 0.0,
                                    "sensitivity1": 0.0, "preampgain2": 0.0, "polarity2": 0.0, "48v2": 0.0,
                                    "sensitivity2": 0.0, "dawpostdsp": 0.0}},
            "mixfx": {"states": {"bypassAll": 1, "passThrough": 1},
                      "values": {"count": 0.0, "bypassAll": 0.0, "passThrough": 0.0}},
        },
    }


def bus_node(kind, label, number, output, extra=None):
    vals = {"type": kind, "input": "", "output": output, "label": label, "number": number * 0.0001,
            "color": 0, "iconid": "", "selected": 0.0, "edit": 0.0, "macroEdit": 0.0, "volume": UNITY,
            "pan": 0.0, "stereo": 1.0, "clip": 0.0, "mute": 0.0, "solo": 0.0, "monitor": 0.0,
            "recordArmed": 0.0, "automationMode": 0.0, "identity": "{%s}" % str(uuid.uuid4()).upper(),
            "hardwarePath": "", "isMixFxInput": 0.0, "mixFxColor": 0, "editGroup": "None", "isGrouped": 0.0,
            "groupColor": 4278190080, "speakerSetup": 0.06666667014360428, "speakerFormat": "Stereo",
            "meterFormat": "", "mono": 0.0}
    vals.update(extra or {})
    bp = lambda: {"states": {"bypassAll": 1}, "values": {"count": 0.0, "bypassAll": 0.0}}
    return {"states": {k: 1 for k in ("input", "pan", "stereo", "monitor", "recordArmed", "hardwarePath",
                                       "groupColor", "speakerSetup")},
            "values": vals,
            "children": {"inserts": bp(), "posts": bp(), "click": {"values": {"on": 1.0, "gain": 0.6666666865348816}},
                         "mixfx": {"states": {"bypassAll": 1}, "values": {"count": 0.0, "bypassAll": 0.0, "passThrough": 1.0}}}}


def build_sync(channels, title, subs=()):
    chans = {"ch%d" % (i + 1): channel_node(i + 1, c) for i, c in enumerate(channels)}
    sub_nodes = {"ch%d" % (i + 1): bus_node("AudioOutput", name, 100 + i, name) for i, name in enumerate(subs)}
    return {
        "id": "Synchronize",
        "ranges": {"_channelColors": PALETTE},
        "values": {"_channelColors": 4278190080},
        "children": {
            "transport": {"values": {"start": 0.0, "stop": 1.0, "record": 0.0, "returnToZero": 0.0, "fastForward": 0.0,
                                     "rewind": 0.0, "loop": 0.0, "punch": 0.0, "preroll": 0.0, "precount": 0.0,
                                     "tempo": 0.28205129504203796, "timeSignatureNum": 0.09677419066429138,
                                     "timeSignatureDenom": 0.25}},
            "metronome": {"values": {"clickOn": 0.0, "precountDisplay": ""}},
            "recordpanel": {"values": {"recordMode": 0.0, "loopRecordMode": 1.0, "inputQuantize": 1.0,
                                       "recordLayersEnabled": 0.0}},
            "channelgui": {"values": {"showChannelIcons": 0.0}},
            "mixer": {
                "values": {"anySolo": 1.0 if any(c["solo"] for c in channels) else 0.0,
                           "anyMute": 1.0 if any(c["mute"] for c in channels) else 0.0},
                "children": {
                    "focus": {"values": {"path": "mixer/channel/ch1"}},
                    "input": {"values": {"count": 0.0}},
                    "channel": {"values": {"count": len(channels) * 0.001}, "children": chans},
                    "sub": {"values": {"count": len(sub_nodes) * 0.001}, "children": sub_nodes},
                    "main": {"values": {"count": 0.001}, "children": {"ch1": bus_node("AudioOutput", "Main", 1, "Analog 1 + 2")}},
                    "listen": {"values": {"count": 0.001}, "children": {"ch1": bus_node(
                        "AudioListenBus", "Listen Bus", 2, "Analog 1 + 2", {"listen": 0.0, "prefaderListen": 0.0})}},
                },
            },
            "cuemixrouter": {"children": {"output%d" % i: {"states": {"label": 1}, "values": {"label": ""}} for i in range(1, 9)}},
            "hardwaremixer": {"children": {"global": {"states": {"mono": 1, "dim": 1, "mute": 1, "talk": 1},
                                                      "values": {"mono": 0.0, "dim": 0.0, "mute": 0.0, "talk": 0.0}},
                                           "input": {"values": {"count": 0.0}}}},
            "controls": {"children": {"c%d" % i: {"values": {"value": 0.0, "text": "", "title": ""}} for i in range(20)}},
            "surface": {"states": {"focusBypass": 1, "focusAutomationMode": 1, "focusPresetName": 1},
                        "values": {"focusDeviceName": "", "focusDeviceFolder": "", "focusBypass": 0.0,
                                   "focusAutomationMode": 0.0, "focusPresetName": "", "focusPresetList": "",
                                   "focusComponentPath": "", "focusComponentClass": "", "focusComponentEditor": ""}},
            "document": {"values": {"active": 1.0, "title": title, "type": "song"}},
            "options": {"ranges": {"channelColors": PALETTE},
                        "values": {"colorizeChannels": 1.0, "channelColors": 4278190080, "hostAppLuminance": 0.056,
                                   "hostAppSaturation": 0.5, "hostAppHue": 0.0}},
            "recorddiskspace": {"values": {"remainingTime": "99:00 days", "remainingPercent": 0.9, "alertState": 0.0}},
            "show": {"classId": "{00000000-0000-0000-0000-000000000000}"},
        },
    }


MIN_ADVISE = {"id": "AdviseCommands", "categories": [
    {"displayName": "Transport", "commands": [
        {"displayName": n, "name": n, "category": "Transport", "englishName": n}
        for n in ("Start", "Stop", "Record", "Return to Zero", "Loop Active")]}]}

TIME_CONTEXT = {"id": "UpdateTimeContext", "sampleRate": 48000.0, "frameType": 1, "frameOffset": 0.0,
                "timeOffset": 0.0, "barOffset": 0, "tempoMap": [{"ppq": 0.0, "tempo": 0.5}],
                "timeSignatureMap": [{"ppq": 0.0, "num": 4, "denom": 4}]}

# empty marker/arrangement/chord/lyric lists and loop markers, byte-for-byte as Studio One sent them
EMPTY_BO = [b"EvDL" + struct.pack("<I", 14) + b"\x01\x00" + n + b"\x00" * 8 for n in (b"Mark", b"Arng", b"Chrd", b"Lyrc")]
EMPTY_TC = [b"LpSt\x00", b"LpEn\x00"]
UDP_MB_IDLE = bytes.fromhex("416374760000060000000000000001000000000600")   # 'Actv' activity, all 0
UDP_TC_IDLE = bytes.fromhex("0000000000")


def meter_payload(levels):
    """MS level meters, layout as captured: 4-byte name (empty), 00 00, LE16 count, LE16 values,
    u8 segment count, then (LE16 id, LE16 offset, LE16 count) per segment. Value scale unknown (inferred)."""
    segs = [(0, 0, 40), (1, 40, 6), (2, 46, 18), (3, 64, 2), (4, 66, 2)]
    vals = list(levels[:68]) + [0x8BA2] * (68 - len(levels))
    out = b"\x00" * 4 + b"\x00\x00" + struct.pack("<H", 68) + struct.pack("<68H", *vals)
    out += bytes([len(segs)]) + b"".join(struct.pack("<HHH", *s) for s in segs)
    return out


# ---------------------------------------------------------------- the fake DAW
class FakeDAW:
    def __init__(self, a):
        self.a = a
        self.channels = []
        names = [s.strip() for s in a.channels.split(",") if s.strip()]
        for i, name in enumerate(names):
            self.channels.append({"label": name, "color": PALETTE[(i * 8) % 120], "volume": UNITY,
                                  "mute": 1.0 if i + 1 in a.muted else 0.0, "solo": 1.0 if i + 1 in a.soloed else 0.0})
        self.subs = []
        if getattr(a, "probe", False):
            self.channels, self.subs = probe_layout()
        self.log_f = open(a.log, "a", encoding="utf-8")
        self.lock = threading.Lock()
        self.conn = None
        self.peer = None
        self.cs_udp_port = None
        self.cs_tag = CS
        self.stop = threading.Event()
        self.touched = set()
        self.advise = MIN_ADVISE
        if a.advise:
            with open(a.advise, encoding="utf-8") as f:
                self.advise = json.load(f)

        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind((a.bind, a.port))
        self.tcp.listen(2)
        self.tcp_port = self.tcp.getsockname()[1]
        # one UDP socket for discovery and for meters: the CS18AI only takes UDP from the announcing port
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.udp.bind((a.bind, 0))

    # ---- logging
    def log(self, direction, ty, summary, raw=b""):
        line = "%s %-10s %s %s" % (time.strftime("%H:%M:%S") + ".%03d" % (int(time.time() * 1000) % 1000),
                                   direction, ty, summary)
        hx = raw.hex() if self.a.full_hex else raw[:96].hex() + ("..." if len(raw) > 96 else "")
        with self.lock:
            day = time.strftime("%Y-%m-%d")
            if day != getattr(self, "log_day", None):       # the lines carry the time only: say which day it is
                self.log_day = day
                self.log_f.write("---- %s ----\n" % day)
            self.log_f.write(line + ("  | " + hx if raw else "") + "\n")
            self.log_f.flush()
        if not self.a.quiet and ty not in ("KA", "MS", "MB"):
            print(line[:200], flush=True)

    # ---- sending
    def announce(self, ty="DA"):
        host = self.a.host_name
        body = b"\x00".join(s.encode() for s in (DAW_NAME, "DAW", "%s.%s" % (self.a.id, DAW_APP), host)) + b"\x00"
        if ty == "DA":
            raw = MAGIC + struct.pack("<H", self.tcp_port) + b"DA" + b"\x6a" + b"\x00" * 7 + body
        elif ty == "DL":
            raw = MAGIC + struct.pack("<H", self.tcp_port) + b"DL" + b"\x6a\x00\x00\x00"
        else:  # NO: startup query, port 0 as Studio One sent it
            raw = MAGIC + b"\x00\x00" + b"NO" + b"\x00" * 4
        try:
            self.udp.sendto(raw, (self.a.announce_addr, self.a.discovery_port))
        except OSError as e:
            if str(e) != getattr(self, "announce_error", None):     # once: a sleeping computer fails for hours
                self.announce_error = str(e)
                self.log("ERR", ty, "announce failed: %s" % e)
        else:
            if getattr(self, "announce_error", None):
                self.announce_error = None
                self.log("BRIDGE", "--", "announcing works again")

    def send(self, frames, note=None):
        conn = self.conn
        if conn is None:
            return
        if isinstance(frames, bytes):
            frames = [frames]
        for raw in frames:
            ty = raw[6:8].decode("latin1")
            body = raw[12:]
            self.log("DAW->CS", ty, note or summarize(ty, body), raw)
            try:
                with self.lock:
                    conn.sendall(raw)
            except OSError as e:
                self.log("ERR", ty, "send failed: %s" % e)
                return

    def send_udp(self, ty, payload):
        if not self.cs_udp_port or not self.peer:
            return
        raw = frame(ty, payload, DAW, self.cs_tag, udp_port=self.tcp_port)
        try:
            self.udp.sendto(raw, (self.peer[0], self.cs_udp_port))
            self.log("UDP>CS", ty, payload[:8].hex(), raw)
        except OSError as e:
            self.log("ERR", ty, "udp send failed: %s" % e)

    # ---- protocol
    def on_subscribe(self):
        t = self.cs_tag
        sync = build_sync(self.channels, self.a.title, self.subs)
        out = []
        out += zm_frames(self.advise, DAW, t)
        out += zm_frames(TIME_CONTEXT, DAW, t)
        out += [frame("TC", p, DAW, t) for p in EMPTY_TC]
        out += [frame("BO", p, DAW, t) for p in EMPTY_BO]
        out += zm_frames(sync, DAW, t)
        out += [frame("JM", jm({"id": "SubscriptionReply"}), DAW, t)]
        self.send(out)
        self.send_udp("MB", UDP_MB_IDLE)
        self.send_udp("TC", UDP_TC_IDLE)
        time.sleep(0.3)
        # Studio One sends the full tree once more after the song finished loading; do the same
        self.send(zm_frames(sync, DAW, t))
        self.send([frame("PS", ps("mixer/focus/path", "mixer/channel/ch1"), DAW, t),
                   frame("PS", ps("mixer/main/ch1/output", "Analog 1 + 2"), DAW, t),
                   frame("PV", pv("document/active", 1.0), DAW, t),
                   frame("PS", ps("document/title", self.a.title), DAW, t),
                   frame("PS", ps("document/type", "song"), DAW, t),
                   frame("PV", pv("mixer/channel/ch1/selected", 1.0), DAW, t)])
        print(">> Subscribe answered: %d channels sent (%s)" % (len(self.channels),
              ", ".join(c["label"] for c in self.channels)), flush=True)

    def on_pv(self, p, raw):
        path, tail = parse_path_value(p)
        if path is None or len(tail) < 6:
            return
        val = struct.unpack("<f", tail[2:6])[0]
        parts = path.split("/")
        if len(parts) == 4 and parts[0] == "mixer" and parts[1] == "channel" and parts[2].startswith("ch"):
            try:
                i = int(parts[2][2:]) - 1
                if 0 <= i < len(self.channels) and parts[3] in ("volume", "mute", "solo", "pan"):
                    self.channels[i][parts[3]] = val
            except ValueError:
                pass
        # Studio One echoes the value back (motor fader feedback); same payload, swapped tags
        self.send(frame("PV", p, DAW, self.cs_tag), "echo " + summarize("PV", p))
        if parts[-1] in ("mute", "solo") and parts[0] == "mixer":
            key = "anyMute" if parts[-1] == "mute" else "anySolo"
            anyv = 1.0 if any(c[parts[-1]] for c in self.channels) else 0.0
            self.send(frame("PV", pv("mixer/" + key, anyv), DAW, self.cs_tag))

    def on_command(self, obj):
        """InvokeCommand from the surface (markers and the like). Subclasses hook in here."""

    def on_pe(self, path, on):
        """Touch begin/end from the surface. Subclasses hook in here."""

    def handle(self, conn, addr):
        self.conn, self.peer = conn, addr
        self.log("TCP", "--", "CS18AI connected from %s:%d" % addr)
        print(">> CS18AI connected from %s:%d" % addr, flush=True)
        since, why, unsubscribed = time.time(), "the bridge is stopping", False
        buf = b""
        conn.settimeout(1.0)
        last_rx = time.time()
        while not self.stop.is_set():
            try:
                data = conn.recv(65536)
                if not data:
                    why = "the console closed the connection"
                    break
                last_rx = time.time()
            except socket.timeout:
                if time.time() - last_rx > self.a.timeout:
                    self.log("TCP", "--", "no data for %.0f s, dropping" % self.a.timeout)
                    why = "nothing heard from the console: switched off, asleep or off the network"
                    break
                continue
            except OSError as e:
                why = "the connection ended: %s" % e
                break
            buf += data
            frames, buf = split_frames(buf)
            for ty, frm, to, p, raw in frames:
                self.log("CS->DAW", ty, summarize(ty, p), raw)
                if ty == "UM":
                    self.cs_udp_port = struct.unpack("<H", p[:2])[0]
                elif ty == "JM":
                    try:
                        obj = json.loads(p[4:])
                    except ValueError:
                        continue
                    if frm != b"\x00\x00":
                        self.cs_tag = frm
                    if obj.get("id") == "Unsubscribe":
                        unsubscribed = True
                    if obj.get("id") == "Subscribe":
                        unsubscribed = False
                        threading.Thread(target=self.on_subscribe, daemon=True).start()
                    elif obj.get("id") == "InvokeCommand":
                        self.on_command(obj)
                elif ty == "PV":
                    self.on_pv(p, raw)
                elif ty == "PE":
                    path, tail = parse_path_value(p)
                    on = tail[:2] == b"\x02\x00"
                    (self.touched.add if on else self.touched.discard)(path)
                    self.on_pe(path, on)
        if unsubscribed:
            why = "the console said goodbye (Unsubscribe): another DAW was picked on it, or it was switched off"
        self.log("TCP", "--", "CS18AI disconnected after %d s: %s" % (time.time() - since, why))
        print(">> CS18AI disconnected", flush=True)
        if self.conn is conn:
            self.conn = None
        try:
            conn.close()
        except OSError:
            pass

    def accept_loop(self):
        self.tcp.settimeout(1.0)
        while not self.stop.is_set():
            try:
                conn, addr = self.tcp.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if self.conn is not None:
                try:
                    self.conn.close()
                except OSError:
                    pass
            threading.Thread(target=self.handle, args=(conn, addr), daemon=True).start()

    def udp_rx_loop(self):
        """Log anything that comes back to our UDP port (normally nothing)."""
        self.udp.settimeout(1.0)
        while not self.stop.is_set():
            try:
                raw, src = self.udp.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            u = parse_udp(raw)
            self.log("UDP<%s" % src[0], u[0] if u else "??", raw[:32].hex(), raw)

    def demo_loop(self):
        t0 = time.time()
        level = 0
        while not self.stop.is_set():
            time.sleep(0.07)
            if self.conn is None or self.cs_udp_port is None:
                continue
            t = time.time() - t0
            if self.a.wiggle:
                # every 0.35 s move each fader along a slow sine, offset per channel
                if int(t / 0.35) != level:
                    level = int(t / 0.35)
                    for i, c in enumerate(self.channels):
                        if "mixer/channel/ch%d/volume" % (i + 1) in self.touched:
                            continue        # your hand is on it
                        v = 0.45 + 0.35 * math.sin(t * 0.8 + i * 0.7)
                        c["volume"] = v
                        self.send(frame("PV", pv("mixer/channel/ch%d/volume" % (i + 1), v), DAW, self.cs_tag),
                                  "wiggle ch%d volume = %.3f" % (i + 1, v))
            if self.a.meters:
                lv = [int(0x8BA2 + (0xD4CB - 0x8BA2) * (0.5 + 0.5 * math.sin(t * 3 + i))) for i in range(40)]
                self.send_udp("MS", meter_payload(lv))

    def run(self):
        print("fakedaw: TCP %s:%d, announcing as %r host %r id %s to %s:%d" % (
            self.a.bind, self.tcp_port, DAW_NAME, self.a.host_name, self.a.id,
            self.a.announce_addr, self.a.discovery_port), flush=True)
        print("log -> %s   (Ctrl+C to stop)" % os.path.abspath(self.a.log), flush=True)
        try:
            import buildinfo                         # written by tools/build_windows.py
            build = buildinfo.BUILD
        except ImportError:
            build = "source"
        self.log("START", "--", "build=%s tcp=%d channels=%s" % (build, self.tcp_port, [c["label"] for c in self.channels]))
        for target in (self.accept_loop, self.udp_rx_loop, self.demo_loop):
            threading.Thread(target=target, daemon=True).start()
        self.announce("NO")
        try:
            while not self.stop.is_set():
                self.announce("DA")
                self.stop.wait(self.a.interval)
        except KeyboardInterrupt:
            pass
        self.shutdown()

    def shutdown(self):
        if self.stop.is_set() and self.tcp is None:
            return
        self.stop.set()
        for _ in range(4):           # Studio One sends DL four times when it quits
            self.announce("DL")
        if self.conn:
            try:
                self.conn.shutdown(socket.SHUT_RDWR)
                self.conn.close()
            except OSError:
                pass
        for s in (self.tcp, self.udp):
            try:
                s.close()
            except OSError:
                pass
        self.tcp = None
        self.log("STOP", "--", "bye")
        self.log_f.close()
        print("fakedaw: stopped", flush=True)


def probe_layout():
    """Mixed channel types to find out what the console's layer buttons
    (A-D, Return, Mix Master, Group Master) show. Labels say type and number."""
    kinds = ([("AudioTrack", "Trk%d")] * 40 + [("AudioSynth", "Syn%d")] * 4 + [("AudioEffect", "FX%d")] * 4
             + [("AudioGroup", "Bus%d")] * 4 + [("AudioVCA", "VCA%d")] * 2 + [("AudioTrack", "Trk%d")] * 10)
    chans, counts = [], {}
    for i, (t, fmt) in enumerate(kinds):
        counts[fmt] = counts.get(fmt, 0) + 1
        chans.append({"label": fmt % counts[fmt], "type": t, "color": PALETTE[(i * 8) % 120],
                      "volume": 0.1 + 0.8 * (i % 16) / 15, "mute": 0.0, "solo": 0.0})
    return chans, ["Out%d" % (i + 1) for i in range(4)]


def random_id():
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(16))


def make_parser(description="Fake Studio One 7 for the CS18AI (UCNet, network only)"):
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--channels", default="Kick,Snare,Bass,Gtr L,Gtr R,Vox,Pad,FX",
                    help="comma separated channel names (default 8 channels)")
    ap.add_argument("--muted", type=lambda s: [int(x) for x in s.split(",") if x], default=[],
                    help="channel numbers to start muted, e.g. 3,5")
    ap.add_argument("--soloed", type=lambda s: [int(x) for x in s.split(",") if x], default=[],
                    help="channel numbers to start soloed")
    ap.add_argument("--title", default="FakeDAW Test Song", help="song title sent to the surface")
    ap.add_argument("--host-name", default="FakeDAW", help="computer name in the announcement")
    ap.add_argument("--id", default=None, help="16-char UCNet id (default: random each run)")
    ap.add_argument("--bind", default="0.0.0.0", help="local IP to listen/announce from")
    ap.add_argument("--port", type=int, default=0, help="TCP listen port (0 = any free port)")
    ap.add_argument("--announce-addr", default="255.255.255.255", help="where DA broadcasts go")
    ap.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT, help=argparse.SUPPRESS)
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between DA announcements")
    ap.add_argument("--timeout", type=float, default=10.0, help="drop the connection after this many silent seconds")
    ap.add_argument("--advise", help="AdviseCommands JSON file to send instead of the tiny built-in one")
    ap.add_argument("--wiggle", action="store_true", help="move the motor faders slowly by themselves (demo)")
    ap.add_argument("--meters", action="store_true", help="send fake level meters over UDP (experimental, scale unknown)")
    ap.add_argument("--log", default="fakedaw.log", help="log file (appended)")
    ap.add_argument("--full-hex", action="store_true", help="log whole frames in hex, not only the first 96 bytes")
    ap.add_argument("--quiet", action="store_true", help="only log to the file")
    ap.add_argument("--probe", action="store_true",
                    help="64 channels of mixed types + 4 outputs, to see what the layer buttons show")
    return ap


def main(argv=None):
    a = make_parser().parse_args(argv)
    a.id = a.id or random_id()
    d = FakeDAW(a)
    d.run()


if __name__ == "__main__":
    main()
