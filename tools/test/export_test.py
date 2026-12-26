"""Export scenario against the running stack (./stack.sh start): record, restart the server mid-recording (so the playlist has a resume gap), export, check the MP4."""
import json, os, signal, subprocess, sys, time, unittest, urllib.request, urllib.error
API = "http://127.0.0.1:8109/api/"
W = os.path.dirname(os.path.abspath(__file__)) + "/.work"

# This scenario records and restarts its disposable stack. Never run it merely
# because a server happens to answer at localhost during test discovery.
if os.environ.get('ROOFTOPTV_EXPORT_TEST_STACK') != '1':
    reason = 'Export integration requires an explicitly started disposable stack and ROOFTOPTV_EXPORT_TEST_STACK=1'
    if __name__ == '__main__':
        print('SKIP ' + reason)
        raise SystemExit(0)
    raise unittest.SkipTest(reason)
fixture_config = os.path.realpath(W + '/cfg.json')
with open(fixture_config) as fixture_file:
    fixture_settings = json.load(fixture_file)
for key in ('state_file', 'recordings_dir', 'hls_dir'):
    assert os.path.commonpath([os.path.realpath(W), os.path.realpath(fixture_settings[key])]) == os.path.realpath(W), 'Disposable fixture paths required'
with open(W + '/server.pid') as fixture_file:
    fixture_pid = int(fixture_file.read())
with open('/proc/%d/environ' % fixture_pid, 'rb') as fixture_file:
    fixture_environment = fixture_file.read().split(b'\0')
assert ('ROOFTOPTV_CONFIG=' + fixture_config).encode() in fixture_environment, 'Server PID does not belong to the disposable stack'


def call(path, method="GET", body=None):
    d = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    r = urllib.request.Request(API + path, data=d, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def item(rid):
    return next(i for i in call("dvr")[1]["items"] if i["id"] == rid)


def wait(cond, secs):
    end = time.time() + secs
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.5)
    return None


def check(c, msg):
    print(("PASS " if c else "FAIL ") + msg, flush=True)
    if not c:
        raise AssertionError(msg)


def restart():
    pid = int(open(W + "/server.pid").read())
    os.kill(pid, signal.SIGTERM)
    wait(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0, 20)
    p = subprocess.Popen(["python3", "-I", "../../server/server.py"], env=dict(os.environ, ROOFTOPTV_CONFIG=W + "/cfg.json"), stdout=open(W + "/server.log", "a"), stderr=subprocess.STDOUT, start_new_session=True)
    open(W + "/server.pid", "w").write(str(p.pid))
    wait(lambda: subprocess.run(["curl", "-sf", API + "info"], capture_output=True).returncode == 0, 20)


now = int(time.time())
code, r = call("dvr/record", "POST", {"guide": "7.1", "now": True, "ps": now, "pe": now + 900, "t": 'Export: test / "show"', "st": "Ep 1", "d": ""})
rid = r["item"]["id"]
check(code == 200, "recording started: " + rid)
check(call("dvr/export/" + rid, "POST")[0] == 400, "an unfinished recording cannot be exported")
time.sleep(25)
restart()
print("server restarted mid-recording", flush=True)
wait(lambda: item(rid)["status"] == "recording", 30)
time.sleep(25)
call("dvr/cancel/" + rid, "POST")
it = wait(lambda: (lambda x: x if x["status"] == "done" else None)(item(rid)), 40)
check(bool(it), "recording finished, duration %s s" % (it and it.get("dur")))
print("discontinuities in playlist:", open(W + "/rec/%s/index.m3u8" % rid).read().count("DISCONTINUITY"), flush=True)
check(it["export"] is None, "no export yet")
check(call("dvr/export/" + rid, "POST")[0] == 200, "export accepted")
ex = wait(lambda: (lambda e: e if e and e["state"] in ("ready", "failed") else None)(item(rid)["export"]), 60)
print("export:", ex, flush=True)
check(bool(ex) and ex["state"] == "ready", "export finished")
f = W + "/rec/%s/export.mp4" % rid
p = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", f], capture_output=True, text=True).stdout)
kinds = [s["codec_type"] + ":" + s["codec_name"] for s in p["streams"]]
dur = float(p["format"]["duration"])
print("mp4 streams:", kinds, "duration", dur, flush=True)
check("video:h264" in kinds and "audio:aac" in kinds, "MP4 has H.264 video and AAC audio")
check(abs(dur - it["dur"]) < max(15, it["dur"] * 0.35), "MP4 duration %.0f s is close to the recording's %s s" % (dur, it["dur"]))
head = open(f, "rb").read(4096)
check(head.find(b"moov") >= 0 and head.find(b"moov") < head.find(b"mdat") if b"mdat" in head else b"moov" in head, "index is at the start of the file (faststart)")
check("/" not in ex["name"] and '"' not in ex["name"] and ex["name"].endswith(".mp4"), "safe download name: " + ex["name"])
check(item(rid)["bytes"] == it["bytes"], "the recording's own size is unchanged")
call("dvr/export-remove/" + rid, "POST")
check(not os.path.exists(f) and item(rid)["export"] is None and os.path.exists(W + "/rec/%s/index.m3u8" % rid), "remove deletes only the export")
call("dvr/export/" + rid, "POST")
check(item(rid)["export"] is not None, "export can run again")
call("dvr/export-remove/" + rid, "POST")
check(not os.path.exists(W + "/rec/%s/export.part" % rid), "cancel leaves no partial file")
check(call("lineup")[1] and all(c["guide"] != "105.1" for c in call("lineup")[1]), "NextGen hidden by default")
call("config", "POST", {"hide_nextgen": False})
check(any(c["guide"] == "105.1" for c in call("lineup")[1]), "setting off shows it, applied live")
call("config", "POST", {"hide_nextgen": None})
check(all(c["guide"] != "105.1" for c in call("lineup")[1]), "reset returns to hidden")
print("seeded recording left in place for ui.js:", rid, flush=True)
