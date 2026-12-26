"""Linux-only, isolated live-to-DVR retention experiment. Never imports the server."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
from urllib.request import urlopen

from live_to_dvr_probe import FixtureHandler, child, ffmpeg, make_media, must_run, output_args, probe, wait_for


class UnsafeRecording(Exception):
    pass


@dataclass(frozen=True)
class Segment:
    number: int
    duration: float
    name: str
    discontinuity: bool = False


def read_segments(text):
    lines = text.splitlines()
    first = next((int(line.split(":", 1)[1]) for line in lines
                  if line.startswith("#EXT-X-MEDIA-SEQUENCE:")), 0)
    duration = None
    reset = False
    segments = []
    for line in lines:
        if line.startswith("#EXTINF:"):
            duration = float(line[8:].split(",", 1)[0])
        elif line == "#EXT-X-DISCONTINUITY":
            reset = True
        elif line and not line.startswith("#"):
            number = first + len(segments)
            if (not re.fullmatch(r"seg_[0-9]+\.ts", line)
                    or int(line[4:-3]) != number or duration is None or not 0 < duration < 30):
                raise UnsafeRecording("invalid segment identity or duration")
            segments.append(Segment(number, duration, line, reset))
            duration, reset = None, False
    return first, segments


def pes_clock(data):
    return ((data[0] & 14) << 29 | data[1] << 22 | (data[2] & 254) << 14
            | data[3] << 7 | data[4] >> 1)


def check_transport(data, previous):
    """Check sync, payload continuity and PES DTS for this fixture's known A/V PIDs."""
    if not data or len(data) % 188:
        raise UnsafeRecording("truncated transport stream")
    counters, clocks = (dict(state) for state in previous)
    seen_clocks = set()
    for offset in range(0, len(data), 188):
        packet = data[offset:offset + 188]
        if packet[0] != 0x47 or packet[1] & 0x80:
            raise UnsafeRecording("invalid TS sync or transport error")
        pid = ((packet[1] & 31) << 8) | packet[2]
        control = (packet[3] >> 4) & 3
        if pid not in (0x100, 0x101) or not control & 1:
            continue
        cc = packet[3] & 15
        if pid in counters and cc != (counters[pid] + 1) % 16:
            raise UnsafeRecording("TS continuity counter gap")
        counters[pid] = cc
        start = 5 + packet[4] if control & 2 else 4
        payload = packet[start:]
        if packet[1] & 0x40 and len(payload) >= 14 and payload[:3] == b"\x00\x00\x01":
            flags = payload[7] >> 6
            if flags not in (2, 3):
                continue
            index = 14 if flags == 3 else 9
            if len(payload) < index + 5:
                raise UnsafeRecording("split PES timing header outside fixture contract")
            clock = pes_clock(payload[index:index + 5])
            if pid in clocks and not 0 < (clock - clocks[pid]) % (1 << 33) < 67500:
                raise UnsafeRecording("DTS gap or timestamp reset")
            clocks[pid] = clock
            seen_clocks.add(pid)
    if seen_clocks != {0x100, 0x101}:
        raise UnsafeRecording("fixture audio or video timing missing")
    return counters, clocks


class Retention:
    def __init__(self, mount, destination, generation, boundary):
        self.mount, self.destination = mount, destination
        self.generation, self.boundary = generation, boundary
        self.entries = []
        self.transport = ({}, {})
        self.ended = False
        if not os.path.ismount(mount):
            raise UnsafeRecording("recording mount absent")
        if mount.resolve() not in destination.resolve().parents:
            raise UnsafeRecording("recording directory outside mount")
        mount_stat = mount.stat()
        self.mount_identity = (mount_stat.st_dev, mount_stat.st_ino)
        self.fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self.guard()
        except BaseException:
            os.close(self.fd)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        os.close(self.fd)

    def guard(self):
        if not os.path.ismount(self.mount):
            raise UnsafeRecording("recording mount absent")
        try:
            mount_stat = self.mount.stat()
            current = self.destination.stat()
        except OSError as error:
            raise UnsafeRecording("recording directory unavailable") from error
        pinned = os.fstat(self.fd)
        if (mount_stat.st_dev, mount_stat.st_ino) != self.mount_identity or pinned.st_dev != mount_stat.st_dev:
            raise UnsafeRecording("recording mount replaced")
        if (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
            raise UnsafeRecording("recording directory replaced")

    def read(self, name):
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.fd), "rb") as file:
            return file.read()

    def publish(self, name, data, before_replace=None):
        self.guard()
        temp = "." + name + ".pending"
        mode = 0o600 if name == "retention.json" else 0o644
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, dir_fd=self.fd), "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if before_replace:
            before_replace()
        self.guard()
        os.replace(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)

    def checkpoint(self, entries):
        self.publish("retention.json", json.dumps({
            "generation": self.generation, "boundary": self.boundary, "entries": entries,
            "ended": self.ended,
        }).encode())

    def manifest(self):
        if not self.entries:
            return
        body = ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:3\n"
                "#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXT-X-INDEPENDENT-SEGMENTS\n")
        body += "".join(f"#EXTINF:{entry['seconds']:.6f},\n{entry['file']}\n" for entry in self.entries)
        self.publish("index.m3u8", (body + ("#EXT-X-ENDLIST\n" if self.ended else "")).encode())

    def step(self, directory, text, before_replace=None, after_checkpoint=None):
        if self.ended:
            raise UnsafeRecording("recording already finalized")
        self.guard()
        expected = self.boundary + len(self.entries)
        first, segments = read_segments(text)
        if first > expected:
            raise UnsafeRecording("expected segment expired")
        segment = next((part for part in segments if part.number == expected), None)
        if segment is None:
            return False
        if segment.discontinuity:
            raise UnsafeRecording("explicit source discontinuity")
        if segment.duration > 3:
            raise UnsafeRecording("segment exceeds fixed fixture target duration")
        try:
            with os.fdopen(os.open(directory / segment.name, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
                closed = os.fstat(file.fileno())
                if not stat.S_ISREG(closed.st_mode):
                    raise UnsafeRecording("source segment is not a regular file")
                data = file.read()
                if len(data) != closed.st_size:
                    raise UnsafeRecording("source segment changed during copy")
        except FileNotFoundError:
            return False  # retry this exact sequence within the caller's deadline
        transport = check_transport(data, self.transport)
        name = f"seg_{len(self.entries):05d}.ts"
        self.publish(name, data, before_replace)
        digest = sha256(data).hexdigest()
        if sha256(self.read(name)).hexdigest() != digest:
            raise UnsafeRecording("copy verification failed")
        entries = self.entries + [{"source": expected, "file": name, "seconds": segment.duration,
                                   "size": len(data), "hash": digest}]
        self.checkpoint(entries)
        self.entries, self.transport = entries, transport
        if after_checkpoint:
            after_checkpoint()
        self.manifest()
        return True

    def recover(self):
        self.guard()
        state = json.loads(self.read("retention.json"))
        if (state["generation"], state["boundary"]) != (self.generation, self.boundary):
            raise UnsafeRecording("checkpoint belongs to another generation or boundary")
        transport = ({}, {})
        for index, entry in enumerate(state["entries"]):
            if (entry["source"], entry["file"]) != (self.boundary + index, f"seg_{index:05d}.ts"):
                raise UnsafeRecording("checkpoint sequence gap")
            data = self.read(entry["file"])
            if (len(data), sha256(data).hexdigest()) != (entry["size"], entry["hash"]):
                raise UnsafeRecording("checkpoint media changed")
            transport = check_transport(data, transport)
        self.transport, self.entries, self.ended = transport, state["entries"], state["ended"]
        self.manifest()

    def finalize(self):
        self.ended = True
        self.checkpoint(self.entries)
        self.manifest()


@contextmanager
def recording_volume(root, real_mount):
    if real_mount:
        mount = root / "external"
        mount.mkdir()
        (mount / "underlying").mkdir()
        subprocess.run(["mount", "-t", "tmpfs", "-o", "size=64m", "rooftoptv-test", str(mount)], check=True)
        try:
            yield mount, mount
        finally:
            if os.path.ismount(mount):
                subprocess.run(["umount", str(mount)], check=True)
    else:
        with tempfile.TemporaryDirectory(prefix="rooftoptv-dvr-volume-", dir="/dev/shm") as volume:
            yield Path("/dev/shm"), Path(volume)


def manifest_for(parts, *, discontinuity=False):
    text = f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{parts[0].number}\n"
    for index, part in enumerate(parts):
        if index and discontinuity:
            text += "#EXT-X-DISCONTINUITY\n"
        text += f"#EXTINF:{part.duration},\n{part.name}\n"
    return text


@contextmanager
def rejects(message):
    try:
        yield
    except (UnsafeRecording, OSError) as error:
        assert message in str(error), str(error)
    else:
        raise AssertionError("expected rejection: " + message)


def metrics(path):
    data = probe(path, "-show_packets", "-show_entries", "packet=codec_type,pts_time,dts_time,duration_time,flags")
    video, audio = ([p for p in data["packets"] if p["codec_type"] == kind] for kind in ("video", "audio"))
    for track in (video, audio):
        for key in ("pts_time", "dts_time"):
            times = [float(p[key]) for p in track]
            assert all(0 < b - a < 0.12 for a, b in zip(times, times[1:]))
    assert "K" in video[0]["flags"]
    v0, a0 = (float(track[0]["pts_time"]) for track in (video, audio))
    end = [float(track[-1]["pts_time"]) + float(track[-1]["duration_time"]) for track in (video, audio)]
    skew = abs(v0 - a0), abs(end[0] - end[1])
    assert max(skew) < 0.12
    return len(video), end[0] - v0, skew


def caption_frames(index):
    frames = probe(index, "-select_streams", "v:0", "-show_frames", "-show_entries", "frame=side_data_list")
    return sum("A53" in item.get("side_data_type", "") for frame in frames["frames"]
               for item in frame.get("side_data_list", []))


def frames_written(progress):
    return max((int(value) for value in re.findall(r"^frame=(\d+)", progress, re.M)), default=0)


def live_test(root, mount, volume, base, server):
    live, archive, dest = root / "live", root / "archive", volume / "complete"
    archive.mkdir()
    dest.mkdir()
    (root / "playback").symlink_to(volume, target_is_directory=True)
    assert live.parent.stat().st_dev != dest.stat().st_dev
    with child(root / "capture.log", "-re", "-seekable", "0", "-i", base + "/upstream.ts",
               *output_args(live, rolling=True)) as capture:
        manifest = live / "index.m3u8"
        wait_for(manifest.is_file, "first live segment")
        boundary = read_segments(manifest.read_text())[1][-1].number + 1
        with urlopen(base + "/live/index.m3u8", timeout=4) as response:
            assert b"#EXTINF" in response.read()
        with Retention(mount, dest, "capture-1", boundary) as writer:
            wait_for(lambda: writer.step(live, manifest.read_text()), "first recording segment")
            growing = base + "/playback/complete/index.m3u8"
            with child(root / "growing.log", "-xerror", "-live_start_index", "0", "-i", growing,
                       "-frames:v", "72", "-progress", "pipe:1", "-f", "null", "-") as player:
                wait_for(lambda: server.requests["/playback/complete/index.m3u8"], "growing playback request")
                for _ in range(3):
                    wait_for(lambda: writer.step(live, manifest.read_text()), "next recording segment")
                assert player.wait(35) == 0, (root / "growing.log").read_text()
                assert frames_written((root / "growing.log").read_text()) == 72
                assert server.requests["/playback/complete/seg_00001.ts"] >= 1
            for entry in writer.entries:
                data = writer.read(entry["file"])
                assert sha256(data).hexdigest() == entry["hash"]
                (archive / f"seg_{entry['source']}.ts").write_bytes(data)
            parts = [Segment(e["source"], e["seconds"], f"seg_{e['source']}.ts") for e in writer.entries]
            assert capture.poll() is None
            assert server.requests["/upstream.ts"] == 1
            writer.finalize()
            assert capture.poll() is None
        wait_for(lambda: not (live / parts[0].name).exists(), "FFmpeg eviction of a retained segment")
        for stop_source in (False, True):
            partial = volume / ("capture-lost" if stop_source else "cancelled")
            partial.mkdir()
            last = read_segments(manifest.read_text())[1][-1].number
            with Retention(mount, partial, "capture-1", last) as writer:
                assert writer.step(live, manifest.read_text())
                if stop_source:
                    capture.kill()
                    assert capture.wait(5) != 0
                writer.finalize()
                assert len(writer.entries) == 1
                assert (capture.poll() is not None) == stop_source
    print(f"A capture: one upstream HTTP request, one capture PID {capture.pid}, zero FFmpeg writers; "
          "growing HTTP playback decoded 72 frames across the first appended segment; "
          "FFmpeg evicted a retained source segment", flush=True)
    for name in ("cancelled", "capture-lost"):
        index = volume / name / "index.m3u8"
        must_run("-xerror", "-i", str(index), "-f", "null", "-")
        packets, duration, _ = metrics(index)
        assert packets == 60 and abs(duration - 2) < 0.04
        print(f"A {name}: one finalized segment, {packets} video packets, {duration:.3f}s decoded", flush=True)
    return dest, archive, parts


def faults(root, mount, volume, source, parts, real_mount):
    destination = volume / "faults"
    destination.mkdir()
    manifest = manifest_for(parts)
    with Retention(mount, destination, "fault-fixture", parts[0].number) as writer:
        assert writer.step(source, manifest)
        held = source / parts[1].name
        pending = held.with_suffix(".delayed")
        held.rename(pending)
        before = writer.read("index.m3u8")
        for _ in range(2):
            assert not writer.step(source, manifest) and writer.read("index.m3u8") == before
        pending.rename(held)
        assert writer.step(source, manifest)
        # The next expected segment is permanently missing from this later window.
        with rejects("expected segment expired"):
            writer.step(source, manifest_for(parts[3:]))
        reset = manifest_for(parts, discontinuity=True)
        with rejects("explicit source discontinuity"):
            writer.step(source, reset)
        with rejects("truncated transport stream"):
            check_transport(b"\x47", writer.transport)
        with rejects("gap"):
            check_transport((source / parts[0].name).read_bytes(), writer.transport)
        def failed_copy():
            raise OSError("injected copy failure before publish")
        with rejects("injected copy failure"):
            writer.step(source, manifest, before_replace=failed_copy)
        writer.finalize()  # Stop/cancel only the writer, preserving committed media.
        assert len(writer.entries) == 2 and b"#EXT-X-ENDLIST" in writer.read("index.m3u8")
        assert not (destination / "seg_00002.ts").exists()
        with rejects("already finalized"):
            writer.step(source, manifest)
    must_run("-xerror", "-i", str(destination / "index.m3u8"), "-f", "null", "-")
    print("A faults: delayed segment recovered, eviction/reset/copy failure rejected, cancelled prefix decoded",
          flush=True)

    restart = volume / "restart"
    restart.mkdir()
    pid = os.fork()
    if pid == 0:
        try:
            with Retention(mount, restart, "before-restart", parts[0].number) as writer:
                writer.step(source, manifest, after_checkpoint=lambda: os._exit(77))
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 77
    assert not (restart / "index.m3u8").exists()
    with Retention(mount, restart, "before-restart", parts[0].number) as recovery:
        recovery.recover()
        assert len(recovery.entries) == 1
        recovery.finalize()  # The old capture generation is gone.
    must_run("-xerror", "-i", str(restart / "index.m3u8"), "-f", "null", "-")
    with Retention(mount, restart, "replacement-capture", parts[0].number) as stale:
        with rejects("another generation"):
            stale.recover()
    print("A restart: actual child exit between checkpoint and playlist; recovered one playable segment",
          flush=True)

    detached = volume / "underlying"
    detached.mkdir(exist_ok=True)
    with Retention(mount, detached, "mount-test", parts[0].number) as writer:
        assert writer.step(source, manifest)
        def disappear():
            if real_mount:
                subprocess.run(["umount", "-l", str(mount)], check=True)
            else:
                detached.rename(volume / "old-target")
                detached.mkdir()
        reason = "mount absent" if real_mount else "directory replaced"
        with rejects(reason):
            writer.step(source, manifest, before_replace=disappear)
        with rejects(reason):
            writer.finalize()
        assert not list(detached.iterdir())
        if real_mount:
            with rejects("mount absent"):
                Retention(mount, detached, "new-writer", parts[0].number)
    print(f"A storage: {'lazy unmount' if real_mount else 'directory replacement'} during copy; "
          "underlying directory stayed empty", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mount-test", action="store_true", help="use guest root to create and detach a test tmpfs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rooftoptv-shared-recording-") as scratch:
        root = Path(scratch)
        make_media(root, 20)
        with recording_volume(root, args.mount_test) as (mount, volume):
            with ThreadingHTTPServer(("127.0.0.1", 0), partial(FixtureHandler, directory=scratch)) as server:
                server.count_lock, server.requests = threading.Lock(), Counter()
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    complete, source, parts = live_test(root, mount, volume,
                                                        f"http://127.0.0.1:{server.server_port}", server)
                finally:
                    server.shutdown()
                    thread.join()
            index = complete / "index.m3u8"
            must_run("-xerror", "-i", str(index), "-f", "null", "-")
            seek = ffmpeg("-xerror", "-ss", "4", "-i", str(index), "-frames:v", "12",
                          "-progress", "pipe:1", "-f", "null", "-")
            assert seek.returncode == 0 and frames_written(seek.stdout) == 12, seek.stderr
            count, duration, skew = metrics(index)
            assert count == 240 and abs(duration - 8) < 0.04
            captions = caption_frames(index)
            assert captions == 4
            a_bytes = sum(p.stat().st_size for p in complete.glob("seg_*.ts"))
            print(f"A completed: {len(parts)} byte-verified segments, {count} video packets, "
                  f"{duration:.3f}s, {a_bytes} TS bytes, {captions} caption frames, "
                  f"A/V skew {skew[0]:.3f}s / {skew[1]:.3f}s; seek decoded",
                  flush=True)

            with Retention(mount, complete, "capture-1", parts[0].number) as verified:
                verified.recover()  # Audit the retained input before any remux.
            b = root / "option-b"
            must_run("-xerror", "-i", str(index), *output_args(b))
            must_run("-xerror", "-i", str(b / "index.m3u8"), "-f", "null", "-")
            b_count, b_duration, _ = metrics(b / "index.m3u8")
            assert (b_count, round(b_duration, 3)) == (count, round(duration, 3))
            b_captions = caption_frames(b / "index.m3u8")
            assert b_captions == captions
            b_segments = list(b.glob("seg_*.ts"))
            print(f"B verified finite input: one extra FFmpeg writer, {len(b_segments)} segments, "
                  f"{b_count} video packets, {b_duration:.3f}s, {sum(p.stat().st_size for p in b_segments)} TS bytes, "
                  f"{b_captions} caption frames, no upstream request", flush=True)
            tail = complete / "seg_00003.ts"
            tail.write_bytes(tail.read_bytes()[:-188])
            with Retention(mount, complete, "capture-1", parts[0].number) as verified:
                with rejects("checkpoint media changed"):
                    verified.recover()
            print("B preflight rejected a tampered retained segment before launching a writer", flush=True)
            faults(root, mount, volume, source, parts, args.mount_test)


if __name__ == "__main__":
    main()
