#!/usr/bin/env python3
"""Scan every installed VST3 bundle with vst3scan (one process per bundle, with a timeout).

Usage:  python3 scan_all.py [--out FILE] [--jobs N] [--timeout SEC] [--only SUBSTRING]
Output: JSON list of per-bundle results (see vst3scan), plus a summary on stdout.
"""
import argparse
import concurrent.futures as cf
import glob
import json
import os
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCANNER = os.path.join(HERE, "vst3scan", "vst3scan")
DIRS = ["/Library/Audio/Plug-Ins/VST3", os.path.expanduser("~/Library/Audio/Plug-Ins/VST3")]


def bundles(only):
    found = []
    for d in DIRS:
        for path in glob.glob(os.path.join(d, "**", "*.vst3"), recursive=True):
            # nested .vst3 inside another bundle are not separate plug-ins
            if ".vst3/" in path[len(d):].replace(os.path.basename(path), ""):
                continue
            if only and only.lower() not in path.lower():
                continue
            found.append(path)
    return sorted(set(found))


def scan(path, timeout):
    t0 = time.time()
    try:
        r = subprocess.run([SCANNER, path], capture_output=True, text=True, timeout=timeout)
        try:
            result = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            result = {"path": path, "error": f"exit {r.returncode}, no JSON"}
    except subprocess.TimeoutExpired:
        result = {"path": path, "error": f"timeout after {timeout}s"}
    result["seconds"] = round(time.time() - t0, 1)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "captures", "vst3-params.json"))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=45)
    ap.add_argument("--only")
    args = ap.parse_args()

    paths = bundles(args.only)
    print(f"{len(paths)} bundles", flush=True)
    results = []
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        futures = {pool.submit(scan, p, args.timeout): p for p in paths}
        for i, f in enumerate(cf.as_completed(futures), 1):
            res = f.result()
            results.append(res)
            if i % 25 == 0 or "error" in res:
                tag = res.get("error", "ok")
                print(f"[{i}/{len(paths)}] {os.path.basename(res['path'])}: {tag}", flush=True)
    results.sort(key=lambda r: r["path"])
    with open(args.out, "w") as fh:
        json.dump(results, fh, ensure_ascii=False)
    classes = sum(len(r.get("classes", [])) for r in results)
    params = sum(len(c.get("params", [])) for r in results for c in r.get("classes", []))
    failed = [r for r in results if "error" in r]
    print(f"done: {len(results)} bundles, {classes} classes, {params} parameters, {len(failed)} failed -> {args.out}")


if __name__ == "__main__":
    main()
