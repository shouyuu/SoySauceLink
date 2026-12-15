#!/bin/sh
# Records UCNET traffic between this Mac and the console while you operate it.
# Usage: sudo CONSOLE=<console IP> sh capture.sh <name>     (stop with Ctrl+C)
# Output: ../captures/<name>.pcap
set -e
NAME=${1:?usage: sudo sh capture.sh <name>}
CONSOLE=${CONSOLE:?set CONSOLE to the console IP, e.g. sudo CONSOLE=192.0.2.10 sh capture.sh <name>}
OUT="$(cd "$(dirname "$0")/.." && pwd)/captures/$NAME.pcap"
echo "Capturing to $OUT (console $CONSOLE). Press Ctrl+C to stop."
tcpdump -i any -k INP -w "$OUT" "host $CONSOLE or udp port 47809"
