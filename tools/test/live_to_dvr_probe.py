"""Isolated FFmpeg experiment. Requires Python 3, ffmpeg (libx264), and ffprobe."""
import argparse
import contextlib
from collections import Counter
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
from urllib.request import urlopen


def ffmpeg(*args, **kwargs):
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", *args],
                          capture_output=True, text=True, timeout=100, **kwargs)


def must_run(*args):
    result = ffmpeg(*args)
    if result.returncode:
        raise RuntimeError(result.stderr)


def wait_for(check, label, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise RuntimeError("Timed out waiting for " + label)


def playlist(start, names, end=False):
    return ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n"
            f"#EXT-X-MEDIA-SEQUENCE:{start}\n"
            + "".join(f"#EXTINF:2.0,\n{name}\n" for name in names)
            + ("#EXT-X-ENDLIST\n" if end else ""))


class FixtureHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path
        with self.server.count_lock:
            self.server.requests[path] += 1
            if path == "/rolling/index.m3u8":
                rolled = self.server.requests["/rolling/seg_0.ts"] > 0
                body = playlist(3 if rolled else 0,
                                ["seg_3.ts", "seg_4.ts"] if rolled else ["seg_0.ts"], rolled).encode()
            else:
                body = None
        if body is None:
            super().do_GET()
        else:
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def make_media(root, seconds):
    raw = root / "video.h264"
    must_run("-f", "lavfi", "-i", "color=c=navy:size=1920x1080:rate=30", "-t", str(seconds),
             "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-g", "60",
             "-bf", "0", "-sc_threshold", "0", "-f", "h264", str(raw))
    # Inject a CEA-608 control pair in an ATSC A/53 SEI before each IDR.
    # This verifies caption carriage and recognition, not readable program subtitles.
    payload = bytes.fromhex("b5 00 31 47 41 39 34 03 41 ff fc 94 20 ff")
    sei = b"\x00\x00\x00\x01\x06\x04" + bytes([len(payload)]) + payload + b"\x80"
    data = raw.read_bytes()
    data = re.sub(rb"\x00\x00(?:\x00)?\x01\x65", lambda m: sei + m[0], data)
    raw.write_bytes(data)
    must_run("-fflags", "+genpts", "-r", "30", "-i", str(raw), "-f", "lavfi",
             "-i", "sine=frequency=700:sample_rate=48000", "-shortest", "-c:v", "copy",
             "-bsf:v", "setts=pts=N/(30*TB):dts=N/(30*TB):duration=1/(30*TB)",
             "-c:a", "aac", "-ac", "2", "-f", "mpegts", str(root / "upstream.ts"))


def output_args(directory, rolling=False):
    directory.mkdir()
    args = ["-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "hls", "-hls_time", "2",
            "-hls_list_size", "3" if rolling else "0"]
    if rolling:
        args += ["-hls_flags", "delete_segments+independent_segments+omit_endlist+temp_file",
                 "-hls_delete_threshold", "1"]
    else:
        args += ["-hls_playlist_type", "event", "-hls_flags", "independent_segments+temp_file"]
    return args + ["-hls_segment_filename", str(directory / "seg_%d.ts"), str(directory / "index.m3u8")]


@contextlib.contextmanager
def child(log, *args):
    with log.open("w+") as output:
        process = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", *args],
                                   stdin=subprocess.DEVNULL, stdout=output, stderr=output)
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(4)


def probe(path, *options):
    result = subprocess.run(["ffprobe", "-v", "error", *options, "-of", "json", str(path)],
                            capture_output=True, text=True, timeout=90, check=True)
    return json.loads(result.stdout)


def verify_playable(path):
    assert "#EXT-X-ENDLIST" in path.read_text()
    must_run("-xerror", "-i", str(path), "-f", "null", "-")
    streams = probe(path, "-show_streams")["streams"]
    video, audio = (next(s for s in streams if s["codec_type"] == kind) for kind in ("video", "audio"))
    assert (video["codec_name"], video["width"], video["height"], video["r_frame_rate"],
            audio["codec_name"], audio["channels"]) == ("h264", 1920, 1080, "30/1", "aac", 2)
    frames = probe(path, "-select_streams", "v:0", "-show_frames",
                   "-show_entries", "frame=side_data_list")["frames"]
    captions = sum("A53" in item.get("side_data_type", "")
                   for frame in frames for item in frame.get("side_data_list", []))
    assert captions > 0
    packets = probe(path, "-show_packets", "-show_entries", "packet=stream_index,dts_time,flags")["packets"]
    assert "K" in next(p for p in packets if p["stream_index"] == video["index"])["flags"]
    tracks = [[float(p["dts_time"]) for p in packets if p["stream_index"] == stream["index"]]
              for stream in (video, audio)]
    assert all(0 < b - a < 0.12 for track in tracks for a, b in zip(track, track[1:]))
    start_skew = abs(tracks[0][0] - tracks[1][0])
    end_skew = abs(tracks[0][-1] - tracks[1][-1])
    assert start_skew < 0.12 and end_skew < 0.12
    print(f"1080p30 H.264 / stereo AAC, {captions} A/53 caption frames, "
          f"monotonic DTS, A/V timestamp skew {start_skew:.3f}s start / {end_skew:.3f}s end", flush=True)


def healthy_remux(root, base, server):
    live, dvr, interrupted = (root / name for name in ("live", "dvr", "interrupted"))
    with child(root / "capture.log", "-re", "-seekable", "0", "-i", base + "/upstream.ts",
               *output_args(live, rolling=True)) as capture:
        wait_for(lambda: (live / "index.m3u8").is_file(), "live manifest")
        live_url = base + "/live/index.m3u8"
        for _ in range(2):
            with urlopen(live_url, timeout=3) as viewer:
                assert b"#EXTINF" in viewer.read()
        with child(root / "writer.log", "-live_start_index", "-1", "-i", live_url,
                   "-t", "6", *output_args(dvr)) as writer:
            assert writer.wait(20) == 0
            assert capture.poll() is None
            with urlopen(live_url, timeout=3) as viewer:
                assert b"#EXTINF" in viewer.read()
            assert capture.pid != writer.pid and server.requests["/upstream.ts"] == 1
            print(f"Normal: upstream GETs=1, capture PID={capture.pid}, DVR writer PID={writer.pid}, "
                  "capture still running after writer exit; tuner reservations not involved", flush=True)
        with child(root / "interrupted.log", "-live_start_index", "-1", "-i", live_url,
                   *output_args(interrupted)) as writer:
            wait_for(lambda: (interrupted / "index.m3u8").exists(), "partial writer output")
            assert capture.poll() is None
            capture.kill()
            assert capture.wait(5) != 0
            # An HLS pull has no producer PID. With the HTTP server still up,
            # a dead producer looks like an unchanged open playlist.
            assert writer.poll() is None
            writer.send_signal(signal.SIGINT)
            try:
                writer.wait(8)
                print("Interrupted producer: SIGINT stopped and reaped the writer", flush=True)
            except subprocess.TimeoutExpired:
                writer.kill()
                writer.wait(5)
                print("Interrupted producer: SIGINT exceeded 8s; SIGKILL stopped and reaped the writer", flush=True)
            assert server.requests["/upstream.ts"] == 1
        # Finalize the partial playlist only after confirmed exit.
        partial_manifest = interrupted / "index.m3u8"
        if "#EXT-X-ENDLIST" not in partial_manifest.read_text():
            with partial_manifest.open("a") as manifest:
                manifest.write("#EXT-X-ENDLIST\n")
    verify_playable(dvr / "index.m3u8")
    must_run("-xerror", "-i", str(partial_manifest), "-f", "null", "-")
    print("Published partial playlist decoded after finalization", flush=True)


def check_gap(root, base, server, name, strict):
    with server.count_lock:
        server.requests[f"/{name}/seg_0.ts"] = 0
        server.requests[f"/{name}/seg_1.ts"] = 0
        server.requests[f"/{name}/seg_3.ts"] = 0
    mode = "strict" if strict else "default"
    target = root / f"{name}-{mode}"
    result = ffmpeg(*(["-xerror"] if strict else []), "-live_start_index", "0",
                    "-i", f"{base}/{name}/index.m3u8", *output_args(target))
    media = target / "index.m3u8"
    text = media.read_text() if media.exists() else ""
    seconds = sum(float(s) for s in re.findall(r"#EXTINF:([\d.]+)", text))
    packets = None
    if "#EXT-X-ENDLIST" in text and seconds:
        packets = len(probe(media, "-select_streams", "v:0", "-show_packets",
                            "-show_entries", "packet=dts")["packets"])
    print(f"{name} ({mode}): FFmpeg exit={result.returncode}, playlist={seconds:g}s, "
          f"video packets={packets if packets is not None else 'unmeasured'} of 300 expected")
    for line in result.stderr.splitlines():
        if "segment" in line.lower() or "error" in line.lower():
            print("  " + line)
    if name == "missing":
        assert server.requests["/missing/seg_1.ts"] >= 1
    else:
        assert server.requests["/rolling/seg_0.ts"] >= 1 and server.requests["/rolling/seg_3.ts"] >= 1
    assert result.returncode != 0 or packets is not None and 0 < packets < 300, "fault did not reach the remuxer"
    if result.returncode == 0:
        print("  Integrity failure: process success did not prove segment completeness.", flush=True)


def missing_media(root, base, server):
    source = root / "segments"
    must_run("-i", str(root / "upstream.ts"), "-t", "10", *output_args(source))
    for name in ("missing", "rolling"):
        directory = root / name
        directory.mkdir()
        for seq in (0, 2, 3, 4):
            (directory / f"seg_{seq}.ts").write_bytes((source / f"seg_{seq}.ts").read_bytes())
    (root / "missing/index.m3u8").write_text(playlist(
        0, [f"seg_{seq}.ts" for seq in range(5)], True))
    for name in ("missing", "rolling"):
        for strict in (False, True):
            check_gap(root, base, server, name, strict)

    reset = playlist(0, ["seg_0.ts", "seg_1.ts", "seg_2.ts", "seg_1.ts"], True).replace(
        "#EXTINF:2.0,\nseg_2.ts", "#EXT-X-DISCONTINUITY\n#EXTINF:2.0,\nseg_0.ts")
    (source / "reset.m3u8").write_text(reset)
    result = ffmpeg("-xerror", "-i", base + "/segments/reset.m3u8",
                    *output_args(root / "reset-out"))
    media = root / "reset-out/index.m3u8"
    signalled = media.exists() and "#EXT-X-DISCONTINUITY" in media.read_text()
    print(f"timestamp reset: FFmpeg exit={result.returncode}, output discontinuity tag={signalled}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--faults-only", action="store_true", help="skip the real-time capture test")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rooftoptv-live-to-dvr-") as scratch:
        root = Path(scratch)
        make_media(root, 12 if options.faults_only else 20)
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(FixtureHandler, directory=scratch)) as server:
            server.requests = Counter()
            server.count_lock = threading.Lock()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                missing_media(root, base, server)
                if not options.faults_only:
                    healthy_remux(root, base, server)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
