"""Bounded ADB sampling of an already running Rooftop TV session."""

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import time


PACKAGE = "com.netscooby.rooftoptv"
MAX_CAPTURE = 512 * 1024


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(adb, *args):
    try:
        result = subprocess.run([*adb, *args], capture_output=True, timeout=15)
    except subprocess.TimeoutExpired:
        return "[ADB command timed out]\n"
    output = result.stdout + result.stderr
    return output[:MAX_CAPTURE].decode("utf-8", errors="replace") + (
        "\n[capture truncated]\n" if len(output) > MAX_CAPTURE else "")


def value(body, pattern):
    match = re.search(pattern, body, re.MULTILINE)
    return match[1] if match else ""


def collect(adb, output, seconds, interval, label, streams, deep=False):
    output.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    start_log = run(adb, "shell", "date '+%m-%d %H:%M:%S.000'").strip()
    pid = run(adb, "shell", "pidof", PACKAGE).strip()
    if not pid.isdecimal():
        raise RuntimeError(f"Expected one running {PACKAGE} process, got {pid!r}")
    properties = ("ro.product.model", "ro.build.fingerprint", "ro.build.version.sdk")
    metadata = [f"start_utc={utc()}", f"scenario={label}", f"expected_streams={streams}", f"pid={pid}",
                f"duration_s={seconds}", f"interval_s={interval}"]
    metadata += [f"{prop}={run(adb, 'shell', 'getprop', prop).strip()}" for prop in properties]
    metadata += [run(adb, "shell", "wm", "size"), run(adb, "shell", "wm", "density")]
    package = run(adb, "shell", "dumpsys", "package", PACKAGE)
    metadata += re.findall(r"^\s*(?:versionName|versionCode)=.*$", package, re.MULTILINE)
    (output / "device.txt").write_text("\n".join(metadata), encoding="utf-8")
    fields = ("utc", "elapsed_s", "pid", "pss_kib", "java_pss_kib", "native_pss_kib",
              "managed_heap_alloc_kib", "native_heap_alloc_kib",
              "graphics_pss_kib", "frames_total", "janky_frames", "p95_ms")
    deadline = start + seconds
    next_sample = start
    with (output / "samples.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index in range(seconds // interval + 2):
            elapsed = round(time.monotonic() - start, 1)
            prefix = output / f"{index:03d}"
            current = run(adb, "shell", "pidof", PACKAGE).strip()
            if current != pid:
                (output / "process-change.txt").write_text(f"{utc()} expected {pid}; observed {current!r}\n",
                                                          encoding="utf-8")
                break
            mem = run(adb, "shell", "dumpsys", "meminfo", pid)
            gfx = run(adb, "shell", "dumpsys", "gfxinfo", PACKAGE)
            top = run(adb, "shell", "top", "-b", "-n", "2", "-d", "1", "-p", pid)
            for suffix, body in (("meminfo", mem), ("gfxinfo", gfx), ("cpu", top)):
                prefix.with_suffix(f".{suffix}.txt").write_text(body, encoding="utf-8")
            writer.writerow(dict(utc=utc(), elapsed_s=elapsed, pid=pid,
                                 pss_kib=value(mem, r"^\s*TOTAL(?: PSS)?:?\s+(\d+)"),
                                 java_pss_kib=value(mem, r"^\s*Java Heap:\s+(\d+)"),
                                 native_pss_kib=value(mem, r"^\s*Native Heap:\s+(\d+)"),
                                 managed_heap_alloc_kib=value(mem, r"^\s*Dalvik Heap\s+(?:\d+\s+){5}(\d+)"),
                                 native_heap_alloc_kib=value(mem, r"^\s*Native Heap\s+(?:\d+\s+){5}(\d+)"),
                                 graphics_pss_kib=value(mem, r"^\s*Graphics:\s+(\d+)"),
                                 frames_total=value(gfx, r"Total frames rendered:\s+(\d+)"),
                                 janky_frames=value(gfx, r"Janky frames:\s+(\d+)"),
                                 p95_ms=value(gfx, r"95th percentile:\s+(\d+)ms")))
            handle.flush()
            now = time.monotonic()
            if deep and (index == 0 or now >= deadline):
                for name, command in {
                    "resources": ("dumpsys", "media.resource_manager"),
                    "codec": ("dumpsys", "media.codec"),
                    "layers": ("dumpsys", "SurfaceFlinger", "--list"),
                    "network": ("cat", "/proc/net/dev"),
                }.items():
                    prefix.with_suffix(f".{name}.txt").write_text(
                        run(adb, "shell", *command), encoding="utf-8")
            if now >= deadline:
                break
            next_sample = max(next_sample + interval, now)
            time.sleep(max(0, min(deadline, next_sample) - now))
    if re.fullmatch(r"\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}", start_log):
        log = run(adb, "shell", f"logcat -d -T '{start_log}' --pid {pid} -v threadtime "
                  "ExoPlayerImpl:I MediaCodecVideoRenderer:W MediaCodec:W AndroidRuntime:E '*:S'")
        (output / "player-log.txt").write_text(log, encoding="utf-8")
    else:
        (output / "player-log.txt").write_text("Device log timestamp was unavailable.\n", encoding="utf-8")
    if (output / "process-change.txt").exists():
        raise RuntimeError("Rooftop TV PID changed during sampling")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("output", type=Path, help="A new directory for this scenario")
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--label", required=True)
    parser.add_argument("--streams", type=int, choices=range(5), required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--deep", action="store_true", help="Collect optional system-wide endpoint dumps")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 14400 or args.interval < 10:
        parser.error("Use 1–14400 seconds and an interval of at least 10 seconds")
    collect([args.adb, "-s", args.serial], args.output, args.seconds, args.interval,
            args.label, args.streams, args.deep)


if __name__ == "__main__":
    main()
