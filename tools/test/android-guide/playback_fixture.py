"""Loopback-only Android emulator fixture. Supply a directory of synthetic HLS files."""
import argparse
import struct
import zlib
import gzip
import json
import threading
import time
from functools import partial
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class Handler(SimpleHTTPRequestHandler):
    def json(self, value, status=200):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if "gzip" in self.headers.get("Accept-Encoding", ""):
            data = gzip.compress(data)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def expire_viewers(self):
        ttl = self.server.viewer_ttl
        if ttl <= 0:
            return
        with self.server.lock:
            now = time.monotonic()
            for sid, seen in list(self.server.viewer_last_seen.items()):
                if now - seen > ttl or sid not in self.server.viewers:
                    self.server.viewers.pop(sid, None)
                    self.server.viewer_last_seen.pop(sid, None)

    def do_GET(self):
        self.expire_viewers()
        url = urlsplit(self.path)
        if url.path in ("/logo.png", "/missing-logo.png"):
            self.server.logo_requests.append(url.path)
            if url.path == "/missing-logo.png":
                self.send_error(404)
            else:
                def chunk(kind, payload):
                    return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))
                data = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB',16,16,8,2,0,0,0)) + chunk(b'IDAT',zlib.compress((b'\x00'+b'\x32\x96\xfa'*16)*16)) + chunk(b'IEND',b'')
                self.send_response(200); self.send_header("Content-Type", "image/png"); self.end_headers(); self.wfile.write(data)
            return
        origin = int(time.time()) // 1800 * 1800
        if url.path == "/api/info":
            self.json({"max_windows": 4, "back_buffer_s": 60})
        elif url.path == "/api/lineup":
            self.json(self.server.lineup)
        elif url.path == "/api/guide":
            with self.server.lock:
                self.server.guide_requests += 1
                revision = self.server.guide_requests
                unavailable = self.server.guide_unavailable
            if unavailable:
                self.json({"error": "Fixture guide unavailable"}, 503)
                return
            if self.server.stress:
                # Keep the initial load and the changed refresh pending while the remote repeats.
                time.sleep(self.server.guide_delay)
                schedule = self.server.schedule.copy()
                first, *rest = schedule["5.1"]
                schedule["5.1"] = [{**first, "d": f"Fixture guide revision {revision}."}, *rest]
                stations = {"5.1":{"icon":f"http://127.0.0.1:{self.server.server_port}/logo.png"},
                            "7.1":{"icon":f"http://127.0.0.1:{self.server.server_port}/missing-logo.png"}} if getattr(self.server, 'logos', False) else {}
                self.json({"updated": revision, "channels": schedule, "stations":stations})
                return
            if parse_qs(url.query).get("since") == [str(origin)]:
                self.json({"updated": origin, "unchanged": True})
                return
            self.json({"updated": origin, "channels": {
                guide: [{"s": origin - 900, "e": origin + 3600, "t": title, "d": "Synthetic guide listing."}]
                for guide, title in (("5.1", "Fixture Broadcast"), ("7.1", "Busy Broadcast"))
            }})
        elif url.path == "/api/status":
            with self.server.lock:
                active = self.server.recordings.get("active")
                protected = active is not None and active["status"] == "recording"
                streams = [{"guide": "5.1", "name": "Fixture Live", "generation": "protected",
                            "alive": True, "recording_active": True,
                            "viewers": [{"ip": "127.0.0.1", "idle": 0}]}] if protected else []
                if self.server.status_live:
                    streams.append({"guide": "8.1", "name": "Fixture Status Live", "generation": "status-live",
                                    "alive": True, "recording_active": False,
                                    "viewers": [{"ip": "127.0.0.1", "idle": 0}]})
                self.json({"sessions": streams, "playbacks": [], "recordings": [active] if protected else [],
                           "upcoming": [item for item in self.server.recordings.values() if item["status"] == "scheduled"],
                           "tuners": {"used": len(streams), "total": 4}, "admin_ssh_only": False, "problem": None})
        elif url.path == "/api/dvr":
            with self.server.lock:
                dvr = list(self.server.recordings.values())
                error = self.server.dvr_unavailable
                series = list(self.server.series.values())
            if error:
                self.json({"error": "Fixture DVR unavailable"}, 503)
            else:
                self.json({"items": dvr, "series": series})
        elif self.server.phone_live and url.path == "/phone-video.m3u8":
            self.phone_media()
        elif url.path in ("/active.m3u8", "/short.m3u8"):
            self.recording_playlist(url.path)
        elif url.path == "/missing.m3u8" and self.server.dvr_recovered:
            self.path = "/index.m3u8"
            super().do_GET()
        elif url.path == "/fixture/state":
            with self.server.lock:
                now = int(time.time())
                airing = {guide: next((item["t"] for item in programs if item["s"] <= now < item["e"]), None)
                          for guide, programs in self.server.schedule.items()} if self.server.stress else {}
                self.json({"requests": self.server.requests, "viewers": self.server.viewers,
                           "guide_requests": self.server.guide_requests, "airing": airing, "logo_requests":self.server.logo_requests,
                           "recording_requests": self.server.recording_requests, "recording_viewers": self.server.recording_viewers,
                           "schedule_requests": self.server.schedule_requests, "series_requests": self.server.series_requests,
                           "release_requests": self.server.release_requests,
                           "recordings": dvr_state(self.server.recordings), "series": list(self.server.series.values())})
        else:
            super().do_GET()

    def do_POST(self):
        self.expire_viewers()
        url = urlsplit(self.path)
        if url.path == "/fixture/options":
            values = parse_qs(url.query)
            with self.server.lock:
                self.server.busy = values.get("busy") == ["1"]
                self.server.guide_unavailable = values.get("unavailable") == ["1"]
                self.server.watch_delay = float(values.get("watch_delay", ["0"])[0])
                self.server.released = values.get("released", [""])[0]
                self.server.offline = values.get("offline", [""])[0]
                self.server.dvr_unavailable = values.get("dvr_unavailable") == ["1"]
                self.server.dvr_rejected = values.get("dvr_rejected") == ["1"]
                self.server.schedule_error = values.get("schedule_error", [""])[0]
                self.server.dvr_recovered = values.get("dvr_recovered") == ["1"]
                if values.get("reset_live") == ["1"]:
                    self.server.phone_live_start = None
                if "empty_dvr" in values:
                    self.server.recordings = {} if values["empty_dvr"] == ["1"] else recording_fixture()
                    self.server.active_segments = 12
            self.json({"ok": True})
            return
        if url.path == "/api/release-tuner":
            params = parse_qs(url.query)
            with self.server.lock:
                self.server.release_requests.append(params)
                if self.headers.get("X-RooftopTV-Action") != "release":
                    self.json({"error": "Missing release header"}, 403)
                elif params == {"guide": ["8.1"], "mv": ["0"], "generation": ["status-live"]} and self.server.status_live:
                    self.server.status_live = False
                    self.json({"ok": True, "viewers": 1})
                else:
                    self.json({"error": "Protected or changed generation"}, 409)
            return
        route = url.path.split("/")
        if url.path in ("/api/dvr/record", "/api/series/add"):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if url.path == "/api/dvr/record":
                self.schedule_recording(request)
            else:
                self.series_action("add", None, request)
            return
        if len(route) == 5 and route[1:3] == ["api", "series"] and route[3] in ("delete", "toggle"):
            self.series_action(route[3], route[4])
            return
        if (len(route) == 4 and route[1:3] in (["api", "rping"], ["api", "rstop"])) or (
                len(route) == 5 and route[1:3] == ["api", "dvr"] and route[3] in ("cancel", "delete")):
            self.recording_action(route[-2], route[-1], parse_qs(url.query))
            return
        if len(route) != 4 or route[1] != "api" or route[2] not in ("watch", "ping", "stop"):
            self.json({"error": "Fixture does not implement this action"}, 404)
            return
        op, guide = route[2:]
        query = parse_qs(url.query)
        sid = query.get("sid", [""])[0]
        attachment = query.get("attachment", [""])[0]
        if op == "watch":
            time.sleep(self.server.watch_delay)
        with self.server.lock:
            self.server.requests.append({"op": op, "guide": guide, "sid": sid, "attachment": attachment})
            viewer = self.server.viewers.get(sid)
            if op == "watch":
                if self.server.busy or guide == "7.1":
                    self.json({"reason": "no_tuner", "error": "No tuners available"}, 429)
                    return
                lease = f"fixture-{len(self.server.requests)}"
                self.server.viewers[sid] = lease
                self.server.viewer_last_seen[sid] = time.monotonic()
                playlist = "/phone-video.m3u8" if self.server.phone_live else "/index.m3u8"
                self.json({"playlist": playlist, "boot_id": "fixture", "generation": "fixture",
                           "lease_id": lease, "source": "recording" if guide == "5.1" else "live"})
            elif op == "ping":
                if viewer == attachment and viewer:
                    self.server.viewer_last_seen[sid] = time.monotonic()
                if guide == self.server.released:
                    self.server.viewers.pop(sid, None)
                    self.json({"alive": False, "reason": "released"})
                elif guide == self.server.offline:
                    self.json({"error": "Fixture network interruption"}, 503)
                else:
                    self.json({"alive": viewer == attachment and bool(viewer), "boot_id": "fixture",
                               "generation": "fixture"})
            else:
                if viewer == attachment and viewer:
                    del self.server.viewers[sid]
                    self.server.viewer_last_seen.pop(sid, None)
                self.json({"ok": True})

    def schedule_recording(self, request):
        with self.server.lock:
            self.server.schedule_requests.append(request)
            problem = self.server.schedule_error
            if problem:
                self.json({"error": problem}, 409)
                return
            guide = request["guide"]
            existing = next((item for item in self.server.recordings.values()
                             if item["guide"] == guide and item.get("ps") == request["ps"]), None)
            if existing:
                self.json({"item": existing, "existing": True})
                return
            item = self.make_booking(request, f"scheduled-{len(self.server.schedule_requests)}")
            self.server.recordings[item["id"]] = item
            self.json({"item": item, "existing": False})

    def make_booking(self, request, item_id):
        guide = request["guide"]
        status = "recording" if request["ps"] <= time.time() else "scheduled"
        name = next(channel["name"] for channel in self.server.lineup if channel["guide"] == guide)
        return dict(id=item_id, title=request["t"], sub=request.get("st", ""), desc=request.get("d", ""),
                    guide=guide, name=name, ps=request["ps"], start=request["ps"], end=request["pe"],
                    status=status, bytes=5000 if status == "recording" else 0,
                    url="/index.m3u8" if status == "recording" else "")

    def series_action(self, action, item_id, request=None):
        with self.server.lock:
            self.server.series_requests.append([action, request if action == "add" else item_id])
            if action == "add":
                origin = int(time.time()) // 1800 * 1800
                rule_id = f"series-{len(self.server.series_requests)}"
                episode = self.make_booking(dict(guide=request["guide"] or "8.1", t=request["title"],
                                                 ps=origin + 3600, pe=origin + 5400), "series-episode")
                self.server.recordings[episode["id"]] = {**episode, "rule": rule_id}
                rule = dict(id=rule_id, title=request["title"], guide=request["guide"], enabled=True,
                            upcoming=1, recorded=0, post=request["post"], new_only=request["new_only"])
                self.server.series[rule_id] = rule
                self.json({"series": rule, "scan": {"added": 1}})
                return
            rule = self.server.series.get(item_id)
            if not rule:
                self.json({"error": "Series no longer exists"}, 404)
                return
            if action == "delete" or rule["enabled"]:
                self.server.recordings = {
                    identity: item for identity, item in self.server.recordings.items()
                    if item.get("rule") != item_id or item["status"] != "scheduled"
                }
            if action == "delete":
                del self.server.series[item_id]
                self.json({"ok": True})
            else:
                rule = {**rule, "enabled": not rule["enabled"], "upcoming": 0}
                self.server.series[item_id] = rule
                self.json({"series": rule})

    def phone_media(self):
        lines = (Path(self.directory) / "index.m3u8").read_text(encoding="utf-8").splitlines()
        first = next(i for i, line in enumerate(lines) if line.startswith("#EXTINF:"))
        segments = [line for line in lines[first:] if line != "#EXT-X-ENDLIST"]
        with self.server.lock:
            if self.server.phone_live_start is None:
                self.server.phone_live_start = time.monotonic()
            elapsed = time.monotonic() - self.server.phone_live_start
        count = 28 + int(elapsed / 2)
        playlist = [line for line in lines[:first] if not line.startswith("#EXT-X-PLAYLIST-TYPE")]
        if getattr(self.server, 'loop_live', False):
            entries = []
            for index in range(0, len(segments) - 1, 2):
                entries.append(segments[index:index+2])
            playlist.append("#EXT-X-PLAYLIST-TYPE:EVENT")
            for index in range(count):
                if index and index % len(entries) == 0:
                    playlist.append("#EXT-X-DISCONTINUITY")
                playlist += entries[index % len(entries)]
            self.media_response("\n".join(playlist)+"\n", "application/vnd.apple.mpegurl")
            return
        playlist += ["#EXT-X-PLAYLIST-TYPE:EVENT"] + segments[:count * 2]
        if count * 2 >= len(segments):
            playlist.append("#EXT-X-ENDLIST")
        self.media_response("\n".join(playlist) + "\n", "application/vnd.apple.mpegurl")

    def media_response(self, body, content_type):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def recording_playlist(self, path):
        lines = (Path(self.directory) / "index.m3u8").read_text(encoding="utf-8").splitlines()
        first_segment = next(i for i, line in enumerate(lines) if line.startswith("#EXTINF:"))
        with self.server.lock:
            active = path == "/active.m3u8" and self.server.recordings.get("active", {}).get("status") == "recording"
            count = self.server.active_segments if path == "/active.m3u8" else 3
            if active:
                self.server.active_segments = min(count + 1, 90)
        header = [line for line in lines[:first_segment] if not line.startswith("#EXT-X-PLAYLIST-TYPE")]
        segments = lines[first_segment:first_segment + count * 2]
        playlist = header + (["#EXT-X-PLAYLIST-TYPE:EVENT"] if active else []) + segments
        if not active:
            playlist = [line for line in playlist if line != "#EXT-X-ENDLIST"] + ["#EXT-X-ENDLIST"]
        self.media_response("\n".join(playlist) + "\n", "application/vnd.apple.mpegurl")

    def recording_action(self, action, item_id, query):
        sid = query.get("sid", [""])[0]
        with self.server.lock:
            self.server.recording_requests.append([action, item_id])
            item = self.server.recordings.get(item_id)
            if action in ("cancel", "delete") and (self.server.dvr_rejected or item is None):
                self.json({"error": "Fixture rejected recording update"}, 409)
                return
            if action == "rping":
                self.server.recording_viewers[sid] = item_id
                if item is not None:
                    self.server.recordings[item_id] = {**item, "pos": float(query["pos"][0])}
            elif action == "rstop":
                self.server.recording_viewers.pop(sid, None)
            elif action == "cancel" and item["status"] == "recording":
                if item_id == "active":
                    self.server.recordings[item_id] = {**item, "status": "done", "cancel_requested": True,
                                                       "dur": self.server.active_segments * 2, "note": "Stopped early"}
                else:
                    self.server.recordings[item_id] = {**item, "status": "done", "cancel_requested": True}
            else:
                del self.server.recordings[item_id]
            self.json({"ok": True})


def dvr_state(recordings):
    return {item_id: item["status"] for item_id, item in recordings.items()}


def recording_fixture():
    now = int(time.time())
    rows = [("saved", "Saved recording", "done"), ("active", "Active recording", "recording"),
            ("schedule", "Future recording", "scheduled"), ("failed", "Failed recording", "failed"),
            ("broken", "Unavailable recording", "done"), ("short", "Short recording", "done")]
    rows.extend((f"archive-{i}", f"Archive {i:03}", "done") for i in range(60))
    return {item_id: dict(id=item_id, guide="5.1", name="Fixture Live", title=title, status=status,
                          sub="Fixture episode", desc="Fixture recording description",
                          start=now - i * 600, end=now + 600, dur=(6 if item_id == "short" else 420) if status == "done" else 0,
                          note={"failed": "Tuner unavailable", "archive-50": "Imported recording",
                                "archive-51": "stopped early: the recordings drive is nearly full"}.get(item_id, ""),
                          pos=90 if item_id == "saved" else 0, bytes=5000,
                          url={"broken": "/missing.m3u8", "active": "/active.m3u8", "short": "/short.m3u8"}
                          .get(item_id, "/index.m3u8")
                          if status in ("done", "recording") else "")
            for i, (item_id, title, status) in enumerate(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media_dir")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--busy", action="store_true", help="Deny both live channels to test startup failure")
    parser.add_argument("--stress-guide", action="store_true", help="Serve a large EPG with delayed guide responses")
    parser.add_argument("--guide-delay", type=float, default=3)
    parser.add_argument("--dvr-library", action="store_true")
    parser.add_argument("--phone-live", action="store_true")
    parser.add_argument("--logos", action="store_true")
    parser.add_argument("--loop-live", action="store_true", help="Repeat synthetic segments with discontinuities; never allocate a tuner")
    parser.add_argument("--viewer-ttl", type=float, default=0, help="Optional synthetic live-viewer lease expiry in seconds")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, directory=args.media_dir)) as server:
        server.lock = threading.Lock()
        server.busy = args.busy
        server.requests = []
        server.viewers = {}
        server.viewer_last_seen = {}
        server.viewer_ttl = args.viewer_ttl
        server.guide_requests = 0
        server.guide_unavailable = False
        server.guide_delay = args.guide_delay
        server.watch_delay = 0
        server.released = ""
        server.offline = ""
        server.recordings = recording_fixture() if args.dvr_library else {}
        server.recording_requests = []
        server.recording_viewers = {}
        server.series = {}
        server.schedule_requests = []
        server.series_requests = []
        server.status_live = True
        server.release_requests = []
        server.schedule_error = ""
        server.dvr_unavailable = False
        server.dvr_rejected = False
        server.dvr_recovered = False
        server.active_segments = 12
        server.phone_live = args.phone_live
        server.logos = args.logos
        server.loop_live = args.loop_live
        server.logo_requests = []
        server.phone_live_start = None
        server.stress = args.stress_guide
        channels = [("5.1", "Fixture Live"), ("7.1", "Fixture Busy")]
        if server.stress:
            channels.extend((f"{i}.1", f"Stress Channel {i:03d}") for i in range(8, 150))
        if args.phone_live and args.stress_guide:
            upcoming = int(time.time()) // 1800 * 1800 + 1800
            server.recordings["phone-schedule"] = {
                "id": "phone-schedule", "guide": "5.1", "title": "Fixture Live Program 049",
                "status": "scheduled", "ps": upcoming, "start": upcoming, "end": upcoming + 1800,
            }
        server.lineup = [{"guide": guide,
                          "name": "Stress Channel 008 with a deliberately long name" if args.phone_live and guide == "8.1" else name,
                          "hd": not (args.phone_live and guide == "7.1"), "fav": guide == "5.1"}
                         for guide, name in channels]
        if server.stress:
            origin = int(time.time()) // 1800 * 1800
            server.schedule = {
                guide: [{"s": origin + slot * 1800, "e": origin + (slot + 1) * 1800,
                         "t": f"{name} Program {slot + 48:03d}", "d": "Synthetic stress listing."}
                        for slot in range(-48, 6 * 48)]
                for guide, name in channels if guide != "148.1"
            }
        if args.phone_live and args.stress_guide:
            current, future, following = server.schedule["5.1"][48:51]
            current["c"] = "sports"
            future["e"] = future["s"] + 900
            future["t"] += " with a deliberately long title to check that the guide stays on two lines"
            following["s"] = future["e"]
        server.serve_forever()


if __name__ == "__main__":
    main()
