"""Markers for the console, read from the saved song file.

The FaderPort protocol carries no marker list, so it comes from the .song file: the one
among Studio Pro's recent songs whose tracks match what the DAW shows. The list is as
current as the last save.
"""
import html
import os
import re
import struct
import urllib.parse
import zipfile

import sysdirs
from fp16plug import abbreviates

RECENT = sysdirs.recent_documents_file()
KINDS = {"2": b"MSta", "3": b"MEnd"}            # markerType in the song; anything else is b"Mark"


def recent_songs(recent=RECENT, limit=10):
    with open(recent, encoding="utf-8-sig") as f:
        urls = re.findall(r'url="file://([^"]+)"', f.read())
    paths = (re.sub(r"^/([A-Za-z]:/)", r"\1", urllib.parse.unquote(html.unescape(u))) for u in urls)   # file:///C:/...
    return [p for p in paths if p.endswith(".song") and os.path.exists(p)][:limit]


def entry(song, name):
    return song.read(name).decode("utf-8-sig", "replace")


def track_labels(path):
    with zipfile.ZipFile(path) as z:
        xml = entry(z, "Devices/audiomixer.xml")
    found = re.findall(r'<Audio(?:Track|Group|Synth|Effect)Channel\b[^>]*?\blabel="([^"]*)"', xml, re.S)
    return [html.unescape(x) for x in found]


def match_score(labels, tracks):
    """Share of the DAW's track names (possibly shortened) found in the song."""
    left = list(tracks)
    hits = 0
    for label in labels:
        for i, t in enumerate(left):
            if t == label or abbreviates(label, t):
                hits += 1
                del left[i]
                break
    return hits / max(len(labels), len(tracks), 1)


def find_song(labels, recent=RECENT):
    """The recent song that matches the DAW's tracks best; ties go to the more recent."""
    best, best_score = None, 0.6                # below this it is some other song
    for path in recent_songs(recent):
        try:
            score = match_score(labels, track_labels(path))
        except (OSError, KeyError, zipfile.BadZipFile):
            continue
        if score > best_score:
            best, best_score = path, score
    return best


def seconds_at(beats, tempo_map):
    """tempo_map: [(start beat, end beat, seconds per beat)]; tempo ramps count as steps."""
    t = 0.0
    for start, end, per_beat in tempo_map:
        if beats <= start:
            break
        t += (min(beats, end) - start) * per_beat
    return t


def read_markers(path):
    """[(kind, seconds, name, beats)] in timeline order."""
    with zipfile.ZipFile(path) as z:
        xml = entry(z, "Song/song.xml")
    attr = lambda tag, key: (re.search(r'\b%s="([^"]*)"' % key, tag) or [None, None])[1]
    tempo_map = [(float(attr(t, "start") or 0), float(attr(t, "end") or 1e300), float(attr(t, "tempo") or 0.5))
                 for t in re.findall(r"<TempoMapSegment\b[^>]*>", xml, re.S)] or [(0.0, 1e300, 0.5)]
    found = []
    for tag in re.findall(r"<MarkerEvent\b[^>]*>", xml, re.S):
        pos = float(attr(tag, "start") or 0)
        in_beats = attr(tag, "timeFormat") == "2"
        seconds = seconds_at(pos, tempo_map) if in_beats else pos
        found.append((KINDS.get(attr(tag, "markerType"), b"Mark"), seconds,
                      html.unescape(attr(tag, "name") or ""), pos))
    found.sort(key=lambda m: m[1])
    return [(kind, sec, name or "#%d" % (i + 1), pos) for i, (kind, sec, name, pos) in enumerate(found)]


def event_list(markers):
    """The BO payload a DAW sends for its marker track (captured from Studio Pro 8)."""
    body = b"\x01\x00Mark" + struct.pack("<II", 0, len(markers))
    for kind, seconds, name, _ in markers:
        body += kind + bytes(8) + struct.pack("<dd", seconds, seconds) + name.encode("utf-8") + b"\0"
    return b"EvDL" + struct.pack("<I", len(body)) + body
