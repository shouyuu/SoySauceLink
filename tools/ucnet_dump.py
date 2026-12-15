#!/usr/bin/env python3
"""Reassemble UCNET TCP streams from a capture and list the messages.

Uses tcpdump to read the file (pcap or pcapng), reassembles each TCP direction by
sequence number and splits it into UCNET frames:

    "UC" 00 01 | length (u16 LE, bytes after this field) | type (2 ASCII) | body

Usage:  python3 ucnet_dump.py <capture> [--port N] [--types JM,PV] [--out DIR]
With --out, each direction's raw stream and decoded payloads are written to DIR.
"""
import argparse
import collections
import json
import os
import re
import struct
import subprocess
import zlib


def packets(path, port):
    """Yield (time, src, sport, dst, dport, seq, payload) for TCP packets on port."""
    out = subprocess.run(["tcpdump", "-nn", "-tt", "-x", "-r", path, f"tcp and port {port}"],
                         capture_output=True, text=True).stdout
    cur, hexs = None, []

    def flush():
        if not cur:
            return None
        b = bytes.fromhex("".join(hexs))
        ihl = (b[0] & 15) * 4
        tot = struct.unpack("!H", b[2:4])[0]
        t = b[ihl:tot]
        sport, dport, seq = struct.unpack("!HHI", t[:8])
        off = (t[12] >> 4) * 4
        src = ".".join(map(str, b[12:16]))
        dst = ".".join(map(str, b[16:20]))
        return (cur, src, sport, dst, dport, seq, t[off:])

    for line in out.splitlines():
        m = re.match(r"^(\d+\.\d+) ", line)
        if m:
            p = flush()
            if p:
                yield p
            cur, hexs = float(m.group(1)), []
        else:
            hexs.append(re.sub(r"0x[0-9a-f]+:|\s", "", line))
    p = flush()
    if p:
        yield p


def streams(path, port):
    """{(src, sport, dst, dport): bytes} with segments ordered by sequence and deduplicated."""
    segs = collections.defaultdict(dict)
    for _, src, sport, dst, dport, seq, data in packets(path, port):
        if data:
            segs[(src, sport, dst, dport)][seq] = data
    result = {}
    for key, by_seq in segs.items():
        buf, nxt = bytearray(), None
        for seq in sorted(by_seq):
            data = by_seq[seq]
            end = seq + len(data)
            if nxt is not None and seq < nxt:  # retransmission / overlap: keep only the new tail
                data = data[nxt - seq:] if end > nxt else b""
            buf += data
            nxt = end if nxt is None else max(nxt, end)
        result[key] = bytes(buf)
    return result


def frames(stream):
    """Split a UCNET stream into (type, body) frames; resynchronises on the magic if needed."""
    i = 0
    while True:
        j = stream.find(b"UC\x00\x01", i)
        if j < 0 or j + 8 > len(stream):
            return
        length = struct.unpack("<H", stream[j + 4:j + 6])[0]
        yield stream[j + 6:j + 8].decode("latin1"), stream[j + 8:j + 6 + length]
        i = j + 6 + max(length, 2)


def describe(t, body):
    """Short human-readable form of a frame body."""
    ids, rest = body[:4], body[4:]
    if t in ("JM",):
        n = struct.unpack("<I", rest[:4])[0]
        return rest[4:4 + n].decode("utf-8", "replace")
    if t in ("ZM",):
        k = rest.find(b"x^")
        try:
            return "zlib:" + zlib.decompress(rest[k:]).decode("utf-8", "replace")[:300]
        except Exception:
            return f"zlib? {rest[:24].hex()}"
    if t in ("PV", "PS", "PE", "PL"):
        parts = rest.split(b"\x00")
        return f"{parts[0].decode('latin1')} | {rest[len(parts[0]) + 1:][:40].hex()}"
    return rest[:40].hex()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture")
    ap.add_argument("--port", type=int, help="DAW TCP port (default: the busiest TCP port)")
    ap.add_argument("--types", help="only these frame types, comma separated")
    ap.add_argument("--out", help="write raw streams and decoded payloads here")
    args = ap.parse_args()

    port = args.port
    if not port:
        counts = collections.Counter()
        for _, src, sport, dst, dport, _, data in packets(args.capture, "1-65535"):
            counts[min(sport, dport)] += len(data)
        port = counts.most_common(1)[0][0]
    wanted = set(args.types.split(",")) if args.types else None

    for key, stream in streams(args.capture, port).items():
        name = f"{key[0]}.{key[1]}->{key[2]}.{key[3]}"
        fr = list(frames(stream))
        print(f"== {name}: {len(stream)} bytes, {len(fr)} frames, types {collections.Counter(t for t, _ in fr).most_common()}")
        for t, body in fr:
            if wanted and t not in wanted:
                continue
            print(f"  {t} {len(body):5d}  {describe(t, body)}")
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            open(os.path.join(args.out, name + ".bin"), "wb").write(stream)


if __name__ == "__main__":
    main()
