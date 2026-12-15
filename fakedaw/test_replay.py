#!/usr/bin/env python3
"""Replay test for fakedaw.py using the real Studio One 7 <-> CS18AI capture (cap7).

Part A (offline): fakedaw's parser decodes every frame Studio One sent in cap7, and the
         frames fakedaw builds match Studio One's bytes where they should.
Part B (loopback): fakedaw runs on 127.0.0.1; this script plays the CS18AI, sending the
         CS18AI's own captured bytes (UM, Subscribe, KA, fader touch/moves), and checks the answers.

Run:  python3 test_replay.py [--pcap path/to/dedff2c4-cap7.pcap]
Nothing here touches the network outside 127.0.0.1.
"""
import argparse
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fakedaw as fd  # noqa: E402

# the two hosts inside the cap7 capture (private addresses of the network it was recorded on)
CS_IP, DAW_IP = "192.168.0.101", "192.168.0.171"
ok_count = 0


def check(cond, msg):
    global ok_count
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    ok_count += 1
    print("ok  ", msg)


# ---------------------------------------------------------------- pcap / pcapng reader
def read_packets(path):
    d = open(path, "rb").read()
    pk = []
    if d[:4] == b"\x0a\x0d\x0d\x0a":
        off, ifs, e = 0, [], "<"
        while off + 12 <= len(d):
            bt = struct.unpack(e + "I", d[off:off + 4])[0]
            if bt == 0x0A0D0D0A:
                e = "<" if d[off + 8:off + 12] == b"\x4d\x3c\x2b\x1a" else ">"
                ifs = []
            bl = struct.unpack(e + "I", d[off + 4:off + 8])[0]
            body = d[off + 8:off + bl - 4]
            if bt == 1:
                ifs.append(struct.unpack(e + "H", body[:2])[0])
            elif bt == 6:
                iid, th, tl, cl, _ = struct.unpack(e + "IIIII", body[:20])
                pk.append((((th << 32) | tl) / 1e6, ifs[iid], body[20:20 + cl]))
            off += bl
    else:
        e = "<" if d[:4] in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
        lt = struct.unpack(e + "I", d[20:24])[0]
        off = 24
        while off + 16 <= len(d):
            ts, tu, cl, _ = struct.unpack(e + "IIII", d[off:off + 16])
            pk.append((ts + tu / 1e6, lt, d[off + 16:off + 16 + cl]))
            off += 16 + cl
    return pk


def ip_of(lt, p):
    if lt == 1:
        return p[14:] if p[12:14] == b"\x08\x00" else None
    if lt == 0:
        return p[4:]
    if lt in (149, 258):  # Apple pktap
        hl, dlt = struct.unpack("<I", p[0:4])[0], struct.unpack("<I", p[8:12])[0]
        return ip_of(dlt, p[hl:])
    if lt == 101:
        return p
    return None


def parse(path):
    out = []
    for ts, lt, p in read_packets(path):
        ip = ip_of(lt, p)
        if not ip or ip[0] >> 4 != 4:
            continue
        ihl, tl, proto = (ip[0] & 15) * 4, struct.unpack(">H", ip[2:4])[0], ip[9]
        src, dst = ".".join(map(str, ip[12:16])), ".".join(map(str, ip[16:20]))
        seg = ip[ihl:tl]
        if proto == 6:
            sp, dp, seq = struct.unpack(">HHI", seg[:8])
            out.append(dict(ts=ts, proto="tcp", src=src, dst=dst, sp=sp, dp=dp, seq=seq, flags=seg[13],
                            data=seg[(seg[12] >> 4) * 4:]))
        elif proto == 17:
            sp, dp = struct.unpack(">HH", seg[:4])
            out.append(dict(ts=ts, proto="udp", src=src, dst=dst, sp=sp, dp=dp, data=seg[8:]))
    return out


def tcp_stream(pk, src, sp, dst, dp):
    segs = {}
    for x in pk:
        if x["proto"] == "tcp" and (x["src"], x["sp"], x["dst"], x["dp"]) == (src, sp, dst, dp) and x["data"]:
            segs.setdefault(x["seq"], x["data"])
    buf, exp = b"", None
    for s in sorted(segs):
        d = segs[s]
        if exp is not None and s < exp:
            d = d[exp - s:]
        buf += d
        exp = s + len(segs[s])
    return buf


def sessions(pk):
    """[(cs_port, daw_port)] for every TCP connection the CS18AI opened to the DAW (SYN from CS)."""
    conns = []
    for x in pk:
        if x["proto"] == "tcp" and x["src"] == CS_IP and x["dst"] == DAW_IP:
            k = (x["sp"], x["dp"])
            if k not in conns:
                conns.append(k)
    return conns


# ---------------------------------------------------------------- part A
def part_a(pk):
    print("\n== Part A: decode cap7 with fakedaw's parser")
    conns = sessions(pk)
    check(len(conns) == 2, "cap7 has two CS18AI->DAW TCP sessions (before and after the Studio One restart): %s" % conns)
    syn = [x for x in pk if x["proto"] == "tcp" and (x["flags"] & 0x12) == 0x02 and {x["src"], x["dst"]} == {CS_IP, DAW_IP}]
    check(syn and all(x["src"] == CS_IP for x in syn),
          "every SYN between the two comes from the CS18AI (it is always the TCP client)")
    cs2, daw2 = conns[1]
    up = tcp_stream(pk, CS_IP, cs2, DAW_IP, daw2)
    down = tcp_stream(pk, DAW_IP, daw2, CS_IP, cs2)
    fu, rest_u = fd.split_frames(up)
    fdn, rest_d = fd.split_frames(down)
    check(not rest_u and not rest_d, "both directions split into whole frames, no leftover bytes")
    check(len(fdn) == 87, "87 frames from Studio One in session 2 (got %d)" % len(fdn))
    check([f[0] for f in fu[:3]] == ["UM", "JM", "KA"], "CS18AI opens with UM, JM Subscribe, KA")
    sub = json.loads(fu[1][3][4:])
    check(sub["id"] == "Subscribe" and sub["clientInternalName"] == "professorx" and sub["clientEncoding"] == 0x5A4D,
          "Subscribe: clientInternalName professorx, clientEncoding 23117 = 0x5A4D, the bytes of 'ZM' (inferred: asks for zlib)")
    ck, objs, sizes = fd.Chunks(), [], []
    check(all(f[1] == fd.DAW and f[2] == fd.CS for f in fdn) and all(f[1] == fd.CS for f in fu[1:]),
          "Studio One tags every frame j->m, the CS18AI m->j")
    for ty, frm, to, p, raw in fdn:
        if ty == "ZM":
            objs.append(fd.decode_zm(p))
            sizes.append(struct.unpack("<I", p[:4])[0] == len(p) - 4)
        elif ty == "CK":
            r = ck.add(p)
            if r:
                objs.append(r[1])
    check(sizes and all(sizes), "ZM = LE32 length of the zlib stream + zlib stream (all %d)" % len(sizes))
    ids = [o["id"] for o in objs]
    check(ids.count("AdviseCommands") == 2, "two AdviseCommands rebuilt from CK chunks")
    check("Synchronize" in ids and "SubscriptionReply" in [json.loads(f[3][4:])["id"] for f in fdn if f[0] == "JM"],
          "Synchronize and SubscriptionReply present")
    full = [o for o in objs if o["id"] == "Synchronize" and "ranges" in o][0]
    check(set(fd.build_sync([{"label": "x", "color": 0, "volume": 0.5, "mute": 0.0, "solo": 0.0}], "t")["children"])
          == set(full["children"]), "fakedaw's Synchronize has the same top-level nodes as Studio One's")
    real_ch = full["children"]["mixer"]["children"]["channel"]["children"]["ch2"]
    mine = fd.channel_node(2, {"label": "x", "color": 0, "volume": 0.5, "mute": 0.0, "solo": 0.0})
    check(set(real_ch["values"]) == set(mine["values"]) and set(real_ch["children"]) == set(mine["children"]),
          "fakedaw channel node has the same keys as Studio One's track node")
    # byte-exact frames
    real = {(f[0], f[3]) for f in fdn}
    check(("JM", fd.jm({"id": "SubscriptionReply"})) in real, "SubscriptionReply bytes identical to Studio One's")
    check(all(("BO", b) in real for b in fd.EMPTY_BO), "empty event lists (BO) identical")
    check(all(("TC", b) in real for b in fd.EMPTY_TC), "empty loop markers (TC) identical")
    check(("PS", fd.ps("mixer/focus/path", "mixer/channel/ch2")) in real, "PS string layout identical")
    check(("PV", fd.pv("document/active", 1.0)) in real, "PV float layout identical")
    tc = [f[3] for f in fdn if f[0] == "ZM" and fd.decode_zm(f[3]) == {"id": "UpdateTimeContext"}][0]
    check(fd.zm_payload(json.loads(fd.zlib.decompress(tc[4:])))[:4] == struct.pack("<I", len(fd.zlib.compress(b'{"id": "UpdateTimeContext"}'))),
          "fakedaw's ZM length prefix follows the same rule")
    # session 1: fader echo
    cs1, daw1 = conns[0]
    f1u, _ = fd.split_frames(tcp_stream(pk, CS_IP, cs1, DAW_IP, daw1))
    f1d, _ = fd.split_frames(tcp_stream(pk, DAW_IP, daw1, CS_IP, cs1))
    echoes = [f[3] for f in f1d if f[0] == "PV"]
    sent = [f[3] for f in f1u if f[0] == "PV"]
    check(echoes and all(e in sent for e in echoes), "Studio One's PV replies are byte copies of the CS18AI's PV (echo)")
    # discovery
    da = [x["data"] for x in pk if x["proto"] == "udp" and x["src"] == DAW_IP and x["data"][6:8] == b"DA"][0]
    name, kind, ident, host = da[16:].split(b"\x00")[:4]
    check(name.decode() == fd.DAW_NAME and ident.endswith(b".studioapp7") and kind == b"DAW",
          "Studio One DA announcement matches fakedaw's name / app id")
    check(da[8:16] == b"\x6a" + b"\x00" * 7, "DA fixed bytes 6a 00x7 match")
    udp = [x for x in pk if x["proto"] == "udp" and x["dst"] == CS_IP]
    check(all(struct.unpack("<H", x["data"][4:6])[0] in (daw1, daw2) for x in udp),
          "every DAW->CS18AI UDP frame carries the DAW's TCP port in the length slot")
    return fu, f1u, [o for o in objs if o["id"] == "AdviseCommands"][-1]


# ---------------------------------------------------------------- part B
def recv_frames(sock, until, timeout=5.0):
    sock.settimeout(0.2)
    got, buf, t0 = [], b"", time.time()
    while time.time() - t0 < timeout:
        try:
            d = sock.recv(65536)
            if not d:
                break
            buf += d
        except socket.timeout:
            pass
        fr, buf = fd.split_frames(buf)
        got += fr
        if until(got):
            break
    return got


def part_b(fu, f1u, advise):
    print("\n== Part B: fakedaw on 127.0.0.1, this script plays the CS18AI with captured bytes")
    tmp = tempfile.mkdtemp(prefix="fakedaw_test_")
    log = os.path.join(tmp, "fakedaw.log")
    adv = os.path.join(tmp, "advise.json")
    json.dump(advise, open(adv, "w"))
    disc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    disc.bind(("127.0.0.1", 0))
    disc.settimeout(5)
    names = "Kick,Snare,Bass,Vox"
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "fakedaw.py"), "--bind", "127.0.0.1",
                             "--announce-addr", "127.0.0.1", "--discovery-port", str(disc.getsockname()[1]),
                             "--channels", names, "--muted", "3", "--log", log, "--interval", "0.3",
                             "--advise", adv, "--quiet"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        first, _ = disc.recvfrom(2048)
        check(first[6:8] == b"NO", "startup NO query sent first")
        pkt, daw_udp_addr = disc.recvfrom(2048)
        check(pkt[6:8] == b"DA", "DA announcement received")
        port = struct.unpack("<H", pkt[4:6])[0]
        fields = pkt[16:].split(b"\x00")
        check(fields[0].decode() == fd.DAW_NAME and fields[2].endswith(b".studioapp7"), "announces as Studio One 7")

        meter = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        meter.bind(("127.0.0.1", 0))
        meter.settimeout(3)
        mport = meter.getsockname()[1]
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
        um = fu[0][4][:12] + struct.pack("<H", mport)        # captured UM, UDP port rewritten
        s.sendall(um + fu[1][4] + fu[2][4])                    # + captured Subscribe + KA, byte for byte
        got = recv_frames(s, lambda g: any(f[0] == "PV" and f[3].startswith(b"mixer/channel/ch1/selected") for f in g))
        tys = [f[0] for f in got]
        check("CK" in tys, "big AdviseCommands goes out as CK chunks (%d chunks)" % tys.count("CK"))
        ck = fd.Chunks()
        adv_back = [r for r in (ck.add(f[3]) for f in got if f[0] == "CK") if r]
        check(adv_back and adv_back[0][1] == advise, "CK chunks reassemble to the same AdviseCommands")
        reply_i = [i for i, f in enumerate(got) if f[0] == "JM" and b"SubscriptionReply" in f[3]]
        check(reply_i, "SubscriptionReply received")
        syncs = [fd.decode_zm(f[3]) for f in got if f[0] == "ZM" and fd.decode_zm(f[3])["id"] == "Synchronize"]
        check(len(syncs) == 2, "Synchronize sent before the reply and once more after it")
        chans = syncs[0]["children"]["mixer"]["children"]["channel"]
        labels = [chans["children"]["ch%d" % i]["values"]["label"] for i in range(1, 5)]
        check(labels == names.split(","), "channel labels in Synchronize: %s" % labels)
        check(abs(chans["values"]["count"] - 0.004) < 1e-9, "channel count encoded as n/1000")
        check(chans["children"]["ch3"]["values"]["mute"] == 1.0 and syncs[0]["children"]["mixer"]["values"]["anyMute"] == 1.0,
              "ch3 starts muted, anyMute set")
        check(all(f[1] == fd.DAW and f[2] == fd.CS for f in got), "all replies tagged j->m")
        udp_types = set()
        t0 = time.time()
        while time.time() - t0 < 2 and len(udp_types) < 2:
            raw, _ = meter.recvfrom(4096)
            u = fd.parse_udp(raw)
            check(u[1] == port, "UDP %s frame carries TCP port %d" % (u[0], port)) if u[0] not in udp_types else None
            udp_types.add(u[0])
        check(udp_types == {"MB", "TC"}, "UDP MB and TC sent to the port from UM")

        # captured fader touch + moves from session 1
        moves = [f for f in f1u if f[0] in ("PE", "PV")]
        s.sendall(b"".join(f[4] for f in moves))
        pvs = [f for f in moves if f[0] == "PV"]
        got2 = recv_frames(s, lambda g: sum(1 for f in g if f[0] == "PV") >= len(pvs))
        echoed = [f[3] for f in got2 if f[0] == "PV" and b"/volume" in f[3]]
        check(echoed == [f[3] for f in pvs], "all %d captured fader moves echoed back unchanged" % len(pvs))
        # mute toggle
        s.sendall(fd.frame("PV", fd.pv("mixer/channel/ch3/mute", 0.0), fd.CS, fd.DAW))
        got3 = recv_frames(s, lambda g: any(b"anyMute" in f[3] for f in g))
        check(any(f[0] == "PV" and f[3] == fd.pv("mixer/anyMute", 0.0) for f in got3), "unmuting ch3 clears anyMute")
        s.close()
        time.sleep(0.5)
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
    dl = []
    disc.settimeout(0.5)
    try:
        while True:
            dl.append(disc.recvfrom(2048)[0][6:8])
    except socket.timeout:
        pass
    check(dl.count(b"DL") == 4, "Ctrl+C sends DL four times like Studio One")
    text = open(log, encoding="utf-8").read()
    for needle in ("CS->DAW    UM", "CS->DAW    JM", "DAW->CS    CK", "DAW->CS    ZM", "echo mixer/channel/ch1/volume",
                   "UDP>CS     MB", "CS18AI disconnected", "STOP"):
        check(needle in text, "log has %r" % needle)
    print("   log sample:", log)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pcap", default=os.path.join(HERE, "..", "capture", "dedff2c4-cap7.pcap"))
    a = ap.parse_args()
    pk = parse(a.pcap)
    fu, f1u, advise = part_a(pk)
    part_b(fu, f1u, advise)
    print("\nALL %d CHECKS PASSED" % ok_count)


if __name__ == "__main__":
    main()
