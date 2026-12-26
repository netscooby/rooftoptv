"""Deterministic stream lifecycle regressions; stdlib only, no tuner/FFmpeg needed.

Run: python3 tools/test/lifecycle_test.py -v
Events force interleavings instead of timing sleeps. Working directories are real;
processes are fake. Windows mocks alias publication (directory symlinks require
privileges); Linux also exercises real atomic symlink replacement.
"""
import ast
import json
from email.message import Message
import contextlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
REAL_POPEN = subprocess.Popen


def prepare_handler(handler):
    # These are protocol/lifecycle unit fixtures, not socket request fixtures.
    headers = Message()
    for key, value in getattr(handler, "headers", {}).items():
        headers[key] = value
    if 'Host' not in headers:
        headers['Host'] = '127.0.0.1:18108'
    handler.headers = headers
    handler.request_body = {}
    handler._read_body = lambda: True


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.pid = 4242

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake ffmpeg", timeout)
        return self.returncode


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / "tools/test/.work"
        work.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=work, prefix="lifecycle-")
        self.addCleanup(self.tmp.cleanup)
        spec = importlib.util.spec_from_file_location("lifecycle_server", ROOT / "server/server.py")
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"ROOFTOPTV_CONFIG": str(Path(self.tmp.name) / "missing.json")}):
            spec.loader.exec_module(self.s)
        self.s.cfg["hls_dir"] = self.tmp.name
        self.s.cfg["state_file"] = str(Path(self.tmp.name) / 'fixture-dvr.json')
        self.s.cfg["recordings_dir"] = str(Path(self.tmp.name) / 'recordings')
        self.s.cfg["allowed_hosts"] = ["rooftoptv.local"]
        self.s._local_hosts = {'127.0.0.1', 'localhost'}  # protocol fixture; never inspect host networking
        self.s.cfg["playback_rendition_limit"] = 0  # single-rendition lifecycle baseline
        self.s._cc_flag = []  # avoid probing a host ffmpeg on caption fallback
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.object(self.s, "supervised_group_alive", return_value=False))
        self.processes = []
        self.commands = []

        def spawn(cmd, **kwargs):
            self.commands.append(json.loads(cmd[-1])["command"] if len(cmd) == 3 and cmd[1].endswith("capture.py") else cmd)
            proc = FakeProcess()
            self.processes.append(proc)
            return proc

        self.popen = self.patches.enter_context(patch.object(self.s.subprocess, "Popen", side_effect=spawn))
        self.ready = self.patches.enter_context(patch.object(self.s, "wait_ready", return_value=True))
        self.real_kill = self.s.kill_group
        self.kill = self.patches.enter_context(patch.object(
            self.s, "kill_group", side_effect=lambda p, *a, **kw: setattr(p, "returncode", -15)))
        self.patches.enter_context(patch.object(self.s, "get_lineup", return_value=[
            {"guide": g, "url": "http://fake/" + g, "name": g} for g in ("5.1", "7.1", "9.1", "11.1")]))
        if os.name == "nt":
            self.patches.enter_context(patch.object(self.s.os, "symlink"))
            self.patches.enter_context(patch.object(self.s.os, "replace"))
        self.jobs = []
        self.addCleanup(self.finish_jobs)

    def finish_jobs(self):
        for thread in self.jobs:
            thread.join(5)
            self.assertFalse(thread.is_alive(), "test worker leaked")

    def launch_job(self, fn):
        result = {"errors": []}

        def run():
            try:
                result["value"] = fn()
            except BaseException as ex:
                result["errors"].append(ex)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.jobs.append(thread)
        return thread, result

    def join(self, job, error=None):
        thread, result = job
        thread.join(5)
        self.assertFalse(thread.is_alive(), "worker did not finish (possible deadlock)")
        if error:
            self.assertEqual(len(result["errors"]), 1, result)
            self.assertIsInstance(result["errors"][0], error)
        else:
            self.assertEqual(result["errors"], [])
        return result.get("value")

    def wait(self, event):
        self.assertTrue(event.wait(5), "synchronization point was not reached")

    def pause(self):
        entered, release = threading.Event(), threading.Event()
        # Release barriers even after an assertion failure, before temporary cleanup.
        self.addCleanup(release.set)
        return entered, release

    def start(self, g="5.1", sid="a", mv=False):
        return self.s.start_stream(g, mv=mv, sid=sid, ip=sid)

    def release_request(self, generation, guide="5.1", mv=False, ip="127.0.0.1",
                        route="/api/release-tuner", method="POST", **headers):
        handler = self.s.Handler.__new__(self.s.Handler)
        handler.path = "%s?guide=%s&generation=%s&mv=%d" % (route, guide, generation, mv)
        handler.headers = {"Host": "127.0.0.1:18108", "X-RooftopTV-Admin-Peer": "127.0.0.1",
                           "X-RooftopTV-Action": "release", **headers}
        handler.client_address = (ip, 1)
        handler._json = Mock()
        prepare_handler(handler)
        getattr(handler, "do_" + method)()
        return handler._json.call_args.args

    def status_recording(self, source=None):
        now = time.time()
        storage = tempfile.TemporaryDirectory(dir=ROOT / "tools/test/.work", prefix="status-storage-")
        self.addCleanup(storage.cleanup)
        Path(storage.name, "recordings").mkdir()
        self.s.cfg.update(recordings_dir=str(Path(storage.name) / "recordings"), recordings_require_mount=False,
                          state_file=str(Path(storage.name) / "dvr.json"))
        item = {"id": "status-rec", "guide": "5.1", "name": "Test 5.1", "title": "Program",
                "status": "scheduled", "start": now - 5, "end": now + 300}
        self.s.dvr["items"].append(item)
        if source is not None:
            Path(source["dir"], "index.m3u8").write_text("#EXTM3U\n#EXTINF:4,\nseg_0.ts\n")
        with contextlib.ExitStack() as patches:
            patches.enter_context(patch.object(self.s.shutil, "which", return_value="ffprobe"))
            patches.enter_context(patch.object(self.s.threading, "Thread"))
            patches.enter_context(patch.object(self.s, "dvr_save"))
            patches.enter_context(patch.object(self.s, "disk_info", return_value={"free": 10**12, "total": 10**12}))
            self.s.start_recording(item)
        owner = self.s.recs[item["id"]]
        owner["launched"] = True
        if source is None:
            owner["proc"] = FakeProcess()
            self.s.update_tuner_claim("recording", item["id"], owner["claim"], "active", owner["proc"])
        else:
            self.assertIs(owner["shared_source"], source)
        # The mocked worker must publish recording media before broker admission.
        directory = Path(self.s.rec_dir(item))
        directory.mkdir(exist_ok=True)
        (directory / "index.m3u8").write_text("#EXTM3U\n#EXTINF:6,\nseg_00000.ts\n")
        (directory / "seg_00000.ts").touch()
        return item, owner

    def status_request(self):
        handler = self.s.Handler.__new__(self.s.Handler)
        handler.path = "/api/status"
        handler._json = Mock()
        with patch.object(self.s, "rec_bytes", return_value=1234), patch.object(self.s, "disk_info", return_value={"total": 0, "free": 0}), patch.object(self.s, "drive_problem", return_value=None):
            prepare_handler(handler)
        handler.do_GET()
        return handler._json.call_args.args[0]

    def finish_status_recording(self, item, owner):
        if owner["proc"] is not None:
            owner["proc"].returncode = 0
        with patch.object(self.s, "finish_recording", side_effect=lambda *a, **kw: item.update(status="done")):
            self.assertTrue(self.s.cleanup_recording(item, owner))

    def test_status_shared_dvr_start_orders_and_independent_viewer_departures(self):
        import json
        snapshots = {}
        now = time.time()
        with patch.object(self.s.time, "time", return_value=now):
            # Establish the existing recording-first API convention through real broker admission.
            item, owner = self.status_recording()
            recorded, code = self.broker_call("watch")
            self.assertEqual(code, 200)
            p = self.s.stream_broker.recording_viewers[self.s.channel_key("5.1"), "a"]
            p.update(since=now - 50, last=now - 5)
            snapshots["record_first"] = self.status_request()
            self.assertEqual(snapshots["record_first"]["sessions"], [])
            self.assertIsNone(snapshots["record_first"]["playbacks"][0]["pos"])
            self.broker_call("stop", generation=recorded["generation"])
            self.finish_status_recording(item, owner)
            self.s.dvr["items"].clear()

            live, code = self.broker_call("watch")
            self.assertEqual(code, 200)
            source = self.s.streams["5.1"]
            source["viewers"]["a"].update(since=now - 50, last=now - 5)
            before = dict(source["viewers"]["a"])
            item, owner = self.status_recording(source)
            snapshots["watch_first"] = self.status_request()
            for field in ("sessions", "playbacks", "recordings", "tuners"):
                self.assertEqual(snapshots["watch_first"][field], snapshots["record_first"][field])
            self.assertEqual(source["viewers"]["a"], before, "Status must not transfer or refresh the lease")
            self.assertEqual(self.release_request(source["generation"])[1], 409)
            self.assertTrue(self.broker_call("ping", generation=live["generation"])[0]["alive"])

            second, code = self.broker_call("watch", sid="b")
            self.assertEqual((code, second["generation"]), (200, owner["generation"]))
            recording_viewer = self.s.stream_broker.recording_viewers[self.s.channel_key("5.1"), "b"]
            recording_viewer["ip"] = "192.0.2.22"
            snapshots["two_viewers"] = self.status_request()
            self.assertEqual(len(snapshots["two_viewers"]["playbacks"]), 2)
            self.assertEqual(snapshots["two_viewers"]["sessions"], [])
            self.assertEqual(snapshots["two_viewers"]["tuners"]["used"], 1)

            self.broker_call("stop", generation=live["generation"])
            retuned, code = self.broker_call("watch", guide="7.1")
            self.assertEqual(code, 200)
            snapshots["retuned"] = self.status_request()
            self.assertEqual([p["sid"] for p in snapshots["retuned"]["playbacks"]], ["b"])
            self.assertEqual([s["guide"] for s in snapshots["retuned"]["sessions"]], ["7.1"])
            self.assertEqual(snapshots["retuned"]["tuners"]["used"], 2)

            # Closing b without Stop leaves a stale attachment. DVR progress must not renew it.
            recording_viewer["last"] = now - self.s.cfg["idle_timeout"] - 1
            last = recording_viewer["last"]
            owner["next_sequence"] += 1
            source["last_ping"] = now
            snapshots["expired"] = self.status_request()
            self.assertFalse(snapshots["expired"]["playbacks"])
            self.assertEqual(recording_viewer["last"], last)
            self.s.reap_once()
            self.assertFalse(source["viewers"])
            self.assertIsNone(source["proc"].poll())
            self.assertIn(owner["job_token"], source["recording_dependencies"])
            self.assertFalse(owner["stop"])
            self.broker_call("stop", guide="7.1", generation=retuned["generation"])
            snapshots["recording_only"] = self.status_request()
            self.assertEqual(snapshots["recording_only"]["sessions"], [])
            self.assertEqual(snapshots["recording_only"]["playbacks"], [])
            self.assertEqual(len(snapshots["recording_only"]["recordings"]), 1)
            self.assertEqual(snapshots["recording_only"]["tuners"]["used"], 1)
            self.finish_status_recording(item, owner)
            source["idle_until"] = 0  # normal idle grace has elapsed
            self.s.reap_once()
            snapshots["finished"] = self.status_request()
            self.assertEqual(snapshots["finished"]["tuners"]["used"], 0)
            self.assertEqual(snapshots["finished"]["sessions"], [])
            self.assertEqual(snapshots["finished"]["recordings"], [])
        (ROOT / "tools/test/.work/shared-status-api.json").write_text(json.dumps(snapshots), encoding="utf-8")

    def test_status_shared_dvr_matches_generation_not_channel(self):
        source = self.start()
        separate = self.start("5.1", sid="tile", mv=True)
        item, owner = self.status_recording(source)
        result = self.status_request()
        self.assertEqual([s["generation"] for s in result["sessions"]], [separate["generation"]])
        self.assertEqual([p["sid"] for p in result["playbacks"]], ["a"])
        self.assertEqual(result["tuners"]["used"], 2)
        import json
        (ROOT / "tools/test/.work/shared-status-separate-api.json").write_text(json.dumps(result), encoding="utf-8")
        self.assertTrue(result["sessions"][0]["recording_active"])
        self.assertEqual(self.release_request(separate["generation"], mv=True)[1], 409)
        # A same-channel replacement generation is not the dependency's source object.
        source["recording_dependencies"][owner["job_token"]] = dict(owner, shared_source=separate)
        result = self.status_request()
        self.assertEqual(len(result["sessions"]), 2)
        self.assertFalse(result["playbacks"])

    def test_status_shared_dvr_deduplicates_and_rejects_stale_dependency(self):
        self.broker_call("watch")
        source = self.s.streams["5.1"]
        item, owner = self.status_recording(source)
        self.s.playbacks[item["id"], "a"] = dict(ip="old", pos=30, since=time.time(), last=time.time())
        result = self.status_request()
        self.assertEqual(len(result["playbacks"]), 1)
        self.assertEqual(result["playbacks"][0]["ip"], "127.0.0.1")
        self.assertIsNone(result["playbacks"][0]["pos"])
        # A stale worker must not relabel a replacement job's viewer.
        self.s.dvr_jobs[item["id"]] = dict(owner, job_token=object())
        self.assertEqual(len(self.status_request()["sessions"]), 1)
        source["recording_dependencies"].clear()
        self.assertEqual(len(self.status_request()["sessions"]), 1)

    def test_status_viewer_duration_survives_heartbeat(self):
        with patch.object(self.s.time, "time", return_value=100):
            source = self.start()
        with patch.object(self.s.time, "time", return_value=120):
            self.s.touch(source, "a", "192.0.2.1")
        self.assertEqual(source["viewers"]["a"]["since"], 100)
        self.assertEqual(source["viewers"]["a"]["last"], 120)

    def test_manual_release_confirms_exit_and_releases_shared_live_claim(self):
        self.s.cfg["tuners"] = 1
        s = self.start()
        self.assertIs(self.start(sid="b"), s)
        with patch.object(self.s, "drive_problem"), patch.object(self.s, "disk_info"):
            status = self.s.status_view()["sessions"]
        self.assertEqual(len(status), 1)
        self.assertEqual(status[0]["generation"], s["generation"])
        self.assertEqual(len(status[0]["viewers"]), 2)
        self.assertEqual(self.release_request(s["generation"]), ({"ok": True, "viewers": 2}, 200))
        self.kill.assert_called_once_with(s["proc"])
        self.assertTrue(self.s.process_exited(s["proc"]))
        self.assertNotIn(s["claim"], self.s.tuner_claims)
        self.assertFalse(Path(s["dir"]).exists())
        with self.assertRaisesRegex(RuntimeError, "released"):
            self.start(sid="a")
        hold = self.s.stream_broker.legacy_released[s["channel"]]
        with patch.object(self.s.time, "monotonic", return_value=hold):
            replacement = self.start(sid="fresh")
            self.assertNotEqual(replacement["generation"], s["generation"])
            self.assertIs(self.start(sid="fresh2"), replacement)
        self.assertEqual(set(replacement["viewers"]), {"fresh", "fresh2"})
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_manual_release_targets_only_selected_multiview_generation(self):
        live = self.start()
        target = self.start(mv=True)
        unaffected = self.start("7.1", mv=True)
        self.assertEqual(self.release_request(target["generation"], mv=True)[1], 200)
        self.kill.assert_called_once_with(target["proc"])
        self.assertEqual(set(self.s.streams), {"5.1", "7.1~mv"})
        self.assertIn(live["claim"], self.s.tuner_claims)
        self.assertIn(unaffected["claim"], self.s.tuner_claims)

    def test_duplicate_and_stale_manual_release_cannot_stop_replacement(self):
        old = self.start()
        entered, proceed = self.pause()

        def terminate(proc):
            entered.set()
            self.wait(proceed)
            proc.returncode = -15

        self.kill.side_effect = terminate
        release = self.launch_job(lambda: self.release_request(old["generation"]))
        self.wait(entered)
        self.assertIn(old["claim"], self.s.tuner_claims)
        self.assertIn(old["generation"], self.s.retiring_streams)
        self.assertEqual(self.release_request(old["generation"])[1], 409)
        self.s.leave_stream("5.1", "a")
        self.assertEqual(self.broker_call("watch", sid="b")[0]["reason"], "source_starting")
        proceed.set()
        self.assertEqual(self.join(release)[1], 200)
        replacement, status = self.broker_call("watch", sid="b")
        self.assertEqual(status, 200)
        self.assertEqual(self.release_request(old["generation"])[1], 409)
        new = self.s.streams["5.1"]
        self.assertEqual(new["generation"], replacement["generation"])
        self.kill.assert_called_once_with(old["proc"])
        self.assertIs(self.s.streams["5.1"], new)
        self.assertTrue(Path(new["dir"]).is_dir())
        self.assertIn(new["claim"], self.s.tuner_claims)

    def test_manual_release_retains_unconfirmed_process_until_reaper_confirms_exit(self):
        self.s.cfg["tuners"] = 1
        s = self.start()
        self.kill.side_effect = None
        data, status = self.release_request(s["generation"])
        self.assertEqual(status, 503)
        self.assertIn("remains reserved", data["error"])
        self.assertIn(s["claim"], self.s.tuner_claims)
        with self.assertRaises(RuntimeError):
            self.start("7.1")
        s["proc"].returncode = -9
        self.s.reap_once()
        self.assertNotIn(s["claim"], self.s.tuner_claims)
        self.start("7.1")

    def test_manual_release_leaves_recording_and_its_reservation_untouched(self):
        proc = FakeProcess()
        token = self.s.claim_tuner("recording", "recording-id")
        self.s.update_tuner_claim("recording", "recording-id", token, "active", proc)
        self.s.recs["recording-id"] = {"proc": proc, "claim": token}
        s = self.start()
        self.assertEqual(self.release_request(s["generation"], guide="recording-id")[1], 400)
        self.assertEqual(self.release_request("recording-id")[1], 409)
        self.assertEqual(self.release_request(s["generation"])[1], 200)
        self.kill.assert_called_once_with(s["proc"])
        self.assertIs(self.s.recs["recording-id"]["proc"], proc)
        self.assertIs(self.s.tuner_claims[token]["proc"], proc)
        self.assertIsNone(proc.poll())

    def finalization_fixture(self, shared=False):
        self.s.cfg.update(tuners=1, recordings_dir=self.tmp.name, recordings_require_mount=False)
        source = self.start(sid='keeper') if shared else None
        it = dict(id='finalizing', guide='5.1', name='Fixture', title='Program',
                  status='scheduled', start=time.time()-10, end=time.time()+300, ps=1)
        self.s.dvr['items'].append(it)
        owner = self.s.claim_recording_job(it)
        if shared:
            owner['shared_source'] = source
            source.setdefault('recording_dependencies', {})[owner['job_token']] = owner
            it.update(recording_mode='shared_segments', source_generation=source['generation'])
        else:
            proc = FakeProcess()
            token = self.s.claim_tuner('recording', it['id'])
            owner.update(proc=proc, claim=token)
            self.s.update_tuner_claim('recording', it['id'], token, 'active', proc)
        owner['launched'] = True
        it['status'] = 'recording'
        self.s.recs[it['id']] = owner
        directory = Path(self.s.rec_dir(it)); directory.mkdir()
        (directory/'index.m3u8').write_text('#EXTM3U\n#EXTINF:12,\nseg_00000.ts\n')
        (directory/'seg_00000.ts').write_bytes(b'fixture')
        lease, status = self.broker_call('watch', sid='viewer')
        self.assertEqual((status, lease['source']), (200, 'recording'))
        if not shared:
            owner['proc'].returncode = 0
        return it, owner, directory, lease, source

    def assert_foreground_completes(self, action):
        job = self.launch_job(action)
        job[0].join(1)
        self.assertFalse(job[0].is_alive(), 'foreground action blocked on recording verification')
        return self.join(job)

    def test_slow_shared_verification_keeps_foreground_and_live_handoff_responsive(self):
        it, owner, directory, lease, source = self.finalization_fixture(shared=True)
        entered, proceed = self.pause()
        def verify(*args):
            entered.set(); self.wait(proceed); return []
        with patch.object(self.s, 'recover_shared_recording', side_effect=verify), \
                patch.object(self.s, 'recording_storage_problem', return_value=None), \
                patch.object(self.s, 'finalize_playlist', return_value=None), patch.object(self.s, 'dvr_save'), \
                patch.object(self.s, 'disk_info', return_value=dict(free=10**10,total=10**11)):
            worker = self.launch_job(lambda:self.s.cleanup_recording(it, owner))
            self.wait(entered)
            try:
                health, status = self.assert_foreground_completes(lambda:self.broker_call('ping',sid='viewer',generation=lease['generation']))
                self.assertEqual(status,200); self.assertTrue(health['alive']); self.assertTrue(health['draining'])
                self.assert_foreground_completes(self.s.status_view)
                self.assert_foreground_completes(self.s.dvr_view)
                self.assert_foreground_completes(lambda:self.s.rping(it['id'],'direct','fixture',5))
                live, status = self.assert_foreground_completes(lambda:self.broker_call('watch',sid='viewer',generation=lease['generation']))
                self.assertEqual((status,live['source'],live['generation']), (200,'live',source['generation']))
                self.assertEqual(self.popen.call_count,1) # Same existing capture, no new tuner.
                self.assertIn(it['id'], self.s.dvr_jobs)
            finally: proceed.set()
            self.assertTrue(self.join(worker))
        self.assertEqual(it['status'],'done')

    def test_slow_independent_scan_releases_dead_capture_capacity_before_completion(self):
        it, owner, directory, lease, _ = self.finalization_fixture()
        entered, proceed = self.pause()
        def scan(*args):
            entered.set(); self.wait(proceed); return 100,12
        with patch.object(self.s, 'scan_recording', side_effect=scan), \
                patch.object(self.s, 'recording_storage_problem', return_value=None), \
                patch.object(self.s, 'finalize_playlist', return_value=None), patch.object(self.s, 'dvr_save'):
            worker=self.launch_job(lambda:self.s.cleanup_recording(it,owner)); self.wait(entered)
            try:
                self.assertNotIn(owner['claim'],self.s.tuner_claims)
                def extend():
                    with self.assertRaisesRegex(ValueError,'capture has ended'):
                        self.s.dvr_extend(it['id'],30)
                self.assert_foreground_completes(extend)
                live,status=self.assert_foreground_completes(lambda:self.broker_call('watch',sid='viewer',generation=lease['generation']))
                self.assertEqual((status,live['source']),(200,'live'))
                self.assertFalse(self.s.finish_recording(it,owner=owner)) # No duplicate verification.
            finally: proceed.set()
            self.assertTrue(self.join(worker))
        self.assertEqual(it['status'],'done')

    def test_finalization_refuses_active_writer_or_verifier_without_releasing_capacity(self):
        it,owner,directory,lease,_=self.finalization_fixture()
        with patch.object(self.s,'finalize_playlist') as finalize:
            owner['proc'].returncode=None
            self.assertFalse(self.s.finish_recording(it)) # Infers the live owner.
            owner['proc'].returncode=0
            owner['verification_proc']=FakeProcess()
            self.assertFalse(self.s.finish_recording(it,owner=owner))
            finalize.assert_not_called()
        self.assertNotIn('finalizing',owner)
        self.assertIn(owner['claim'],self.s.tuner_claims)

    def test_delayed_finalization_revalidates_replacement_halt_and_late_cancellation(self):
        for outcome in ('replacement','halt','cancel'):
            with self.subTest(outcome=outcome):
                # Each race uses its own item and directory in a fresh server fixture.
                it,owner,directory,lease,_=self.finalization_fixture()
                entered,proceed=self.pause()
                def scan(*args):
                    entered.set(); self.wait(proceed); return 20,5
                with patch.object(self.s,'scan_recording',side_effect=scan), \
                        patch.object(self.s,'recording_storage_problem',return_value=None), \
                        patch.object(self.s,'finalize_playlist',return_value=None), patch.object(self.s,'dvr_save') as save:
                    worker=self.launch_job(lambda:self.s.finish_recording(it,owner=owner));self.wait(entered)
                    try:
                        with self.s.dvr_lock:
                            if outcome=='replacement':
                                replacement=dict(it)
                                self.s.dvr['items']=[replacement]
                            elif outcome=='halt': owner['halt']=True
                            else: self.s.dvr_cancel(it['id'])
                    finally: proceed.set()
                    published=self.join(worker)
                    self.assertEqual(published,outcome=='cancel')
                    if outcome!='cancel':
                        self.assertFalse((directory/'meta.json').exists());save.assert_not_called()
                    else: self.assertNotIn(it,self.s.dvr['items'])
                self.s.recs.clear(); self.s.dvr_jobs.clear(); self.s.dvr['items']=[]
                if directory.exists(): shutil.rmtree(directory)

    def test_manual_release_protects_same_channel_until_cancelled_writer_cleanup(self):
        self.s.cfg.update(tuners=3, recordings_dir=self.tmp.name, recordings_require_mount=False)
        live = self.start(sid="a")
        self.assertIs(self.start(sid="b"), live)
        other = self.start("7.1")
        it = {"id": "rec", "guide": "5.1", "name": "Test", "title": "Program",
              "status": "scheduled", "start": time.time() - 5, "end": time.time() + 300}
        self.s.dvr["items"].append(it)

        initial = self.s.status_view()
        self.assertFalse(initial["sessions"][0]["recording_active"])
        self.assertEqual(len(initial["recordings"]), 0)
        owner = self.s.claim_recording_job(it)
        pending = self.s.status_view()
        self.assertTrue(pending["sessions"][0]["recording_active"])
        self.assertFalse(pending["sessions"][1]["recording_active"])
        self.assertFalse(pending["recordings"])
        self.assertEqual(self.release_request(live["generation"])[1], 409)
        self.assertEqual(self.release_request(other["generation"], guide="7.1")[1], 200)

        proc = FakeProcess()
        token = self.s.claim_tuner("recording", it["id"])
        owner.update(proc=proc, claim=token, launched=True)
        self.s.update_tuner_claim("recording", it["id"], token, "active", proc)
        self.s.recs[it["id"]] = owner
        it["status"] = "recording"
        active = self.s.status_view()
        self.assertEqual(len(active["sessions"][0]["viewers"]), 2)
        self.assertEqual(len(active["recordings"]), 1)
        with patch.object(self.s, "dvr_save"):
            self.s.dvr_cancel(it["id"])
        with patch.object(self.s, "graceful_stop"):
            self.assertFalse(self.s.cleanup_recording(it, owner))
        self.assertTrue(self.s.status_view()["sessions"][0]["recording_active"])
        self.assertEqual(self.release_request(live["generation"])[1], 409)
        self.assertIn(token, self.s.tuner_claims)
        self.assertIsNone(live["proc"].poll())

        entered, proceed = self.pause()

        def finalize(item, cancelled, note, outdir, owner=None):
            self.assertTrue(cancelled)
            item["status"] = "done"
            entered.set()
            self.wait(proceed)

        proc.returncode = 0
        with patch.object(self.s, "_finish_recording", side_effect=finalize):
            worker = self.launch_job(lambda: self.s.cleanup_recording(it, owner))
            self.wait(entered)
            try:
                release = self.launch_job(lambda: self.release_request(live["generation"]))
                release[0].join(2)
                self.assertFalse(release[0].is_alive(), "release waited on DVR finalization")
                self.assertEqual(self.join(release)[1], 409)
            finally:
                proceed.set()
            self.assertTrue(self.join(worker))

        completed = self.s.status_view()
        self.assertFalse(completed["sessions"][0]["recording_active"])
        self.assertFalse(completed["recordings"])
        self.assertEqual(len(completed["sessions"][0]["viewers"]), 2)
        self.assertEqual(self.release_request(live["generation"]), ({"ok": True, "viewers": 2}, 200))

    def test_manual_release_remains_blocked_after_stale_recording_cleanup(self):
        live = self.start()
        now = time.time()
        it = {"id": "rec", "guide": "5.1", "status": "scheduled", "start": now - 5, "end": now + 300}
        self.s.dvr["items"].append(it)
        stale = self.s.claim_recording_job(it)
        replacement = {**it}
        self.s.dvr["items"][:] = [replacement]
        self.s.dvr_jobs.pop(it["id"])
        current = self.s.claim_recording_job(replacement)
        self.assertTrue(self.s.cleanup_recording(it, stale))
        self.assertIs(self.s.dvr_jobs[it["id"]], current)
        self.assertEqual(self.release_request(live["generation"])[1], 409)

    def test_manual_release_denies_remote_spoofing_and_cross_origin_form(self):
        self.s.cfg["admin_ssh_only"] = True
        s = self.start()
        for kwargs in ({"ip": "192.0.2.1", "X-Real-IP": "127.0.0.1", "X-Forwarded-For": "127.0.0.1",
                        "Forwarded": 'for=127.0.0.1;host="127.0.0.1:18108"'},
                       {"X-RooftopTV-Admin-Peer": "192.0.2.1", "X-Real-IP": "127.0.0.1",
                        "X-Forwarded-For": "127.0.0.1", "Forwarded": "for=127.0.0.1"},
                       {"X-RooftopTV-Admin-Peer": ""}, {"Host": "untrusted.example"},
                       {"X-RooftopTV-Action": ""}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.release_request(s["generation"], **kwargs)[1], 403)
        self.s.begin_shutdown()
        self.assertEqual(self.release_request(s["generation"])[1], 409)
        self.kill.assert_not_called()

    def test_lan_release_is_default_and_requires_nginx_provenance_and_action_header(self):
        self.assertIs(self.s.cfg["admin_ssh_only"], False)
        s = self.start()
        for headers in ({"X-RooftopTV-Admin-Peer": ""}, {"X-RooftopTV-Action": ""},
                        {"ip": "192.0.2.1"}):
            self.assertEqual(self.release_request(s["generation"], **headers)[1], 403)
        self.assertEqual(self.release_request(s["generation"], Host="rooftoptv.local:8108",
                                              **{"X-RooftopTV-Admin-Peer": "192.0.2.1"})[1], 200)

    def test_ssh_only_release_accepts_loopback_and_access_mode_is_file_only(self):
        self.s.cfg["admin_ssh_only"] = True
        self.assertEqual(self.s.config_save({"admin_ssh_only": False})[1], 400)
        self.assertIs(self.s.cfg["admin_ssh_only"], True)
        s = self.start()
        self.assertEqual(self.release_request(s["generation"], Host="localhost:18108")[1], 200)

    def test_manual_release_rejects_alternate_routes_and_get(self):
        s = self.start()
        for route in ("/api/release-tuner/", "/api/release-tuner;parameter", "/api/%72elease-tuner",
                      "/api//release-tuner", "http://127.0.0.1/api/release-tuner"):
            with self.subTest(route=route):
                self.assertEqual(self.release_request(s["generation"], route=route)[1], 404)
        self.assertEqual(self.release_request(s["generation"], method="GET")[1], 404)
        self.kill.assert_not_called()

    def broker_call(self, action, guide="5.1", sid="a", mv=False, generation="", attachment=None,
                    prompt=True, request=None):
        if not hasattr(self, "broker_tokens"):
            self.broker_tokens = {}
        if attachment is None:
            attachment = self.broker_tokens.get((guide, sid, generation), "")
        if request is None:
            request = os.urandom(16).hex() if action == "watch" else ""
        handler = self.s.Handler.__new__(self.s.Handler)
        handler.path = ("/api/%s/%s?broker=1&sid=%s&mv=%d&generation=%s&attachment=%s&prompt=%d&request=%s"
                        % (action, guide, sid, mv, generation, attachment, prompt, request))
        handler.headers = {}
        handler.client_address = ("127.0.0.1", 1)
        handler._json = Mock()
        prepare_handler(handler)
        handler.do_POST()
        body, *status = handler._json.call_args.args
        if action == "watch" and "lease_id" in body:
            self.broker_tokens[guide, sid, body["generation"]] = body["lease_id"]
        return body, status[0] if status else 200

    def legacy_post(self, path):
        handler = self.s.Handler.__new__(self.s.Handler)
        handler.path = path
        handler.headers = {}
        handler.client_address = ("127.0.0.1", 1)
        handler._json = Mock()
        prepare_handler(handler)
        handler.do_POST()
        body, *status = handler._json.call_args.args
        return body, status[0] if status else 200

    def test_pending_recovery_stop_retires_unneeded_replacement_and_frees_tuner(self):
        self.s.cfg["tuners"] = 1
        old, _ = self.broker_call("watch")
        self.s.streams["5.1"]["proc"].returncode = 1
        self.s.reap_once()
        self.ready.return_value = False
        pending, status = self.broker_call("watch", generation=old["generation"], request="recovery")
        self.assertEqual((status, pending["reason"]), (429, "source_starting"))
        replacement = self.s.streams["5.1"]
        self.assertNotEqual(replacement["generation"], old["generation"])
        self.broker_call("stop", generation=old["generation"], request="recovery")
        self.assertTrue(self.s.process_exited(replacement["proc"]))
        self.assertEqual(self.s.tuners_in_use(), 0)
        self.assertEqual(self.broker_call("watch", generation=old["generation"], request="recovery")[1], 409)
        self.ready.return_value = True
        self.assertEqual(self.broker_call("watch", guide="7.1", sid="other")[1], 200)

    def test_cancelled_pending_watch_retains_claim_until_writer_is_reaped(self):
        self.s.cfg["tuners"] = 1
        self.ready.return_value = False
        self.assertEqual(self.broker_call("watch", request="pending")[1], 429)
        source = self.s.streams["5.1"]
        self.kill.side_effect = None
        self.broker_call("stop", request="pending")
        self.assertFalse(self.s.streams)
        self.assertIn(source["generation"], self.s.retiring_streams)
        self.assertIn(source["claim"], self.s.tuner_claims)
        self.assertEqual(self.broker_call("watch", guide="7.1")[0]["reason"], "source_starting")
        source["proc"].returncode = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_pending_watch_cancel_preserves_valid_viewers_and_recording_dependency(self):
        self.ready.return_value = False
        self.assertEqual(self.broker_call("watch", request="pending")[1], 429)
        source = self.s.streams["5.1"]
        (Path(source["dir"]) / "index.m3u8").write_text("#EXTM3U\n")
        keeper, status = self.broker_call("watch", sid="keeper")
        self.assertEqual(status, 200)
        self.broker_call("stop", request="pending")
        self.assertEqual(set(source["viewers"]), {"keeper"})
        self.assertTrue(self.broker_call("ping", sid="keeper", generation=keeper["generation"])[0]["alive"])
        source["recording_dependencies"] = {"active-writer"}
        self.broker_call("stop", sid="keeper", generation=keeper["generation"])
        # Exercise request cancellation as the last viewer, with a dependency.
        _, status = self.broker_call("watch", request="another")
        self.assertEqual(status, 200)
        self.broker_call("stop", request="another")
        self.assertFalse(source["viewers"])
        self.assertIsNone(source["proc"].poll())
        self.assertIn(source["claim"], self.s.tuner_claims)

    def test_stop_before_watch_and_delayed_duplicate_cannot_cancel_new_request(self):
        self.broker_call("stop", request="before-start")
        self.assertEqual(self.broker_call("watch", request="before-start")[1], 409)
        old, _ = self.broker_call("watch", request="old")
        self.broker_call("stop", request="old")
        new, status = self.broker_call("watch", request="new")
        self.assertEqual(status, 200)
        self.assertNotEqual(new["generation"], old["generation"])
        self.broker_call("stop", generation=old["generation"], request="old")
        self.assertTrue(self.broker_call("ping", generation=new["generation"])[0]["alive"])
        # A late cancel cannot remove a newer attachment to the same capture either.
        same, _ = self.broker_call("watch", request="same")
        self.assertEqual(same["generation"], new["generation"])
        self.broker_call("stop", request="new")
        self.assertTrue(self.broker_call("ping", generation=same["generation"])[0]["alive"])

    def test_late_cancelled_watch_cannot_retire_next_capture(self):
        entered, proceed = self.pause()

        def first_playlist(*_):
            entered.set()
            self.wait(proceed)
            return True

        self.ready.side_effect = first_playlist
        old = self.launch_job(lambda: self.broker_call("watch", request="old"))
        self.wait(entered)
        source = self.s.streams["5.1"]
        self.broker_call("stop", request="old")
        self.assertTrue(self.s.process_exited(source["proc"]))
        self.ready.side_effect = None
        new, status = self.broker_call("watch", request="new")
        self.assertEqual(status, 200)
        proceed.set()
        self.assertEqual(self.join(old)[1], 409)
        self.assertEqual(self.s.streams["5.1"]["generation"], new["generation"])
        self.assertTrue(self.broker_call("ping", generation=new["generation"])[0]["alive"])

    def test_stale_legacy_traffic_cannot_extend_grace_or_prevent_tuner_reclaim(self):
        self.s.cfg["tuners"] = 1
        first, _ = self.broker_call("watch")
        source = self.s.streams["5.1"]
        self.assertEqual(self.legacy_post("/api/watch/5.1?sid=legacy")[1], 200)
        self.broker_call("stop", generation=first["generation"])
        with patch.object(self.s.time, "monotonic", return_value=100):
            self.assertTrue(self.legacy_post("/api/ping/5.1?sid=legacy")[0]["alive"])
            self.legacy_post("/api/stop/5.1?sid=legacy")
        self.assertEqual(source["idle_until"], 103)
        with patch.object(self.s.time, "monotonic", return_value=102):
            self.legacy_post("/api/stop/5.1?sid=legacy")
            self.legacy_post("/api/stop/5.1?sid=unattached")
            self.assertEqual(source["idle_until"], 103)
            self.assertFalse(self.legacy_post("/api/ping/5.1?sid=legacy")[0]["alive"])
            self.assertFalse(self.legacy_post("/api/ping/5.1?sid=unattached")[0]["alive"])
            self.assertEqual(source["idle_until"], 103)
            self.assertEqual(self.broker_call("watch", guide="7.1", sid="other")[1], 200)
        self.assertTrue(self.s.process_exited(source["proc"]))

    def test_legacy_release_hold_blocks_rotated_sid_only_on_released_channel(self):
        old = self.start(sid="legacy")
        with patch.object(self.s.time, "monotonic", return_value=100):
            self.assertEqual(self.release_request(old["generation"])[1], 200)
        with patch.object(self.s.time, "monotonic", return_value=101):
            self.assertEqual(self.legacy_post("/api/watch/5.1?sid=rotated")[1], 429)
            self.assertEqual(self.legacy_post("/api/watch/7.1?sid=rotated")[1], 200)
            self.assertEqual(self.broker_call("watch", sid="manual", request="manual")[1], 200)
            self.assertFalse(self.legacy_post("/api/ping/5.1?sid=rotated")[0]["alive"])
        with patch.object(self.s.time, "monotonic", return_value=160):
            self.assertEqual(self.legacy_post("/api/watch/5.1?sid=rotated")[1], 200)

    def test_broker_shares_one_source_and_tracks_layout_and_last_viewer(self):
        self.s.cfg["tuners"] = 1
        full, status = self.broker_call("watch")
        self.assertEqual(status, 200)
        tile, status = self.broker_call("watch", sid="b", mv=True)
        self.assertEqual(status, 200)
        self.assertEqual(full["generation"], tile["generation"])
        self.assertNotEqual(full["lease_id"], tile["lease_id"])
        self.assertEqual(len(self.processes), 1, "FFmpeg children")
        self.assertEqual(sum(cmd[cmd.index("-i") + 1] == "http://fake/5.1" for cmd in self.commands),
                         1, "source input opens requested from FFmpeg")
        self.assertEqual(self.s.tuners_in_use(), 1, "reserved physical tuner slots")
        s = self.s.streams["5.1"]
        self.assertEqual(len(s["viewers"]), 2, "independent viewer leases")
        self.assertFalse(self.s.stream_broker.multiview_only(s))
        self.assertTrue(self.broker_call("ping", mv=True, generation=full["generation"])[0]["alive"])
        self.assertTrue(self.s.stream_broker.multiview_only(s))
        self.broker_call("stop", generation="stale")
        self.assertEqual(len(s["viewers"]), 2)
        self.broker_call("stop", generation=full["generation"])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.broker_call("stop", sid="b", generation=full["generation"])
        self.assertTrue(self.s.process_exited(s["proc"]))
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_broker_cross_profile_concurrent_start_is_single_flight(self):
        entered, resume = self.pause()

        def wait_ready(*_):
            entered.set()
            self.wait(resume)
            return True

        self.ready.side_effect = wait_ready
        first = self.launch_job(lambda: self.broker_call("watch"))
        self.wait(entered)
        body, status = self.broker_call("watch", sid="b", mv=True)
        self.assertEqual((status, body["reason"]), (429, "source_starting"))
        self.assertEqual(len(self.processes), 1)
        resume.set()
        full, status = self.join(first)
        self.assertEqual(status, 200)
        tile, status = self.broker_call("watch", sid="b", mv=True)
        self.assertEqual(status, 200)
        self.assertEqual(tile["generation"], full["generation"])
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_broker_cancellation_during_lineup_lookup_prevents_spawn(self):
        entered, resume = self.pause()

        def lineup():
            entered.set()
            self.wait(resume)
            return [{"guide": "5.1", "url": "http://fake/5.1", "name": "Test"}]

        with patch.object(self.s, "get_lineup", side_effect=lineup):
            pending = self.launch_job(lambda: self.broker_call("watch", request="lineup-request"))
            self.wait(entered)
            self.broker_call("stop", request="lineup-request")
            resume.set()
            self.assertEqual(self.join(pending)[1], 409)
        self.assertEqual(self.popen.call_count, 0)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_broker_retiring_source_is_not_replaced_until_exit_and_respects_shutdown(self):
        stream, _ = self.broker_call("watch")
        old = self.s.streams["5.1"]
        self.kill.side_effect = None
        self.assertEqual(self.release_request(stream["generation"])[1], 503)
        data, status = self.broker_call("watch", mv=True, sid="manual")
        self.assertEqual((status, data["reason"]), (429, "source_starting"))
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.popen.call_count, 1)
        old["proc"].returncode = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)
        self.s.begin_shutdown()
        self.assertEqual(self.broker_call("watch", sid="manual")[1], 409)
        self.assertEqual(self.popen.call_count, 1)

    def test_broker_manual_release_blocks_all_automatic_reacquisition(self):
        stream, _ = self.broker_call("watch")
        gen = stream["generation"]
        self.broker_call("watch", sid="b", mv=True)
        self.assertEqual(self.release_request(gen)[0]["viewers"], 2)
        for sid in ("a", "b", "renewed"):
            self.assertEqual(self.broker_call("ping", sid=sid, generation=gen)[0]["reason"], "released")
            body, code = self.broker_call("watch", sid=sid, generation=gen)
            self.assertEqual((code, body["reason"]), (429, "released"))
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(self.s.tuners_in_use(), 0)
        replacement, status = self.broker_call("watch", sid="manual")
        self.assertEqual(status, 200)
        self.assertNotEqual(replacement["generation"], gen)

    def shared_playback_fixture(self):
        self.s.cfg.update(recordings_dir=self.tmp.name, recordings_require_mount=False)
        live, status = self.broker_call("watch", sid="switching", mv=True)
        self.assertEqual(status, 200)
        source = self.s.streams["5.1~mv"]
        now = time.time()
        it = dict(id="shared-rewind", guide="5.1", status="scheduled", start=now-7200, end=now+300)
        self.s.dvr["items"].append(it)
        r = self.s.claim_recording_job(it)
        it["status"] = "recording"
        r.update(shared_source=source, launched=True)
        self.s.recs[it["id"]] = r
        source.setdefault("recording_dependencies", {})[r["job_token"]] = r
        dest = Path(self.s.rec_dir(it)); dest.mkdir()
        (dest / "index.m3u8").write_text("#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:7200,\nseg_00000.ts\n")
        (dest / "seg_00000.ts").touch()
        return it, r, source, live

    def test_shared_recording_routes_both_layouts_to_full_retained_rewind(self):
        it, r, source, live = self.shared_playback_fixture()
        self.assertIsNone(r["proc"])
        for mv in (False, True):
            reply, status = self.broker_call("watch", sid="switching", mv=mv)
            self.assertEqual(status, 200)
            self.assertEqual((reply["source"], reply["playlist"]), ("recording", "/rec/shared-rewind/index.m3u8"))
            self.assertEqual(reply["generation"], r["generation"])
            self.assertTrue(self.broker_call("ping", sid="switching", generation=reply["generation"], attachment=reply["lease_id"])[0]["alive"])
            self.assertNotIn("switching", source["viewers"])
            self.assertIs(source["recording_dependencies"][r["job_token"]], r)
            self.assertIsNone(source["proc"].poll())
            self.assertEqual(self.popen.call_count, 1)
        self.broker_call("stop", sid="switching", generation=reply["generation"], attachment=reply["lease_id"])
        self.assertFalse(r["stop"])
        self.assertIsNone(source["proc"].poll())

    def test_shared_recording_admission_rechecks_exact_producer_after_playlist_io(self):
        it, r, source, live = self.shared_playback_fixture()
        original = self.s.recording_playlist_ready
        def replaced(*args):
            result = original(*args)
            source["proc"] = FakeProcess()
            return result
        with patch.object(self.s, "recording_playlist_ready", side_effect=replaced):
            reply, status = self.broker_call("watch", sid="fresh")
        self.assertNotEqual(reply.get("source"), "recording")
        self.assertNotIn((r["channel"], "fresh"), self.s.stream_broker.recording_viewers)

    def test_shared_recording_refuses_unhealthy_unmounted_or_unpublished_capture(self):
        it, r, source, live = self.shared_playback_fixture()
        for fault in ("dead", "dependency", "error", "registry", "mount", "playlist", "job"):
            with self.subTest(fault=fault):
                with contextlib.ExitStack() as stack:
                    if fault == "dead": stack.enter_context(patch.object(source["proc"], "poll", return_value=1))
                    if fault == "dependency": stack.enter_context(patch.dict(source, recording_dependencies={}))
                    if fault == "error": stack.enter_context(patch.dict(r, shared_error="retention failed"))
                    if fault == "registry": stack.enter_context(patch.dict(self.s.streams, {source["key"]: dict(source)}))
                    if fault == "mount":
                        stack.enter_context(patch.dict(self.s.cfg, recordings_require_mount=True))
                        stack.enter_context(patch.object(self.s, "recordings_on_mounted_drive", return_value=False))
                    if fault == "playlist": stack.enter_context(patch.object(self.s, "recording_playlist_ready", return_value=False))
                    if fault == "job": stack.enter_context(patch.object(self.s, "owns_recording_job", return_value=False))
                    reply, status = self.broker_call("watch", sid="fresh-" + fault)
                    self.assertNotEqual(reply.get("source"), "recording")
                    self.assertNotIn((r["channel"], "fresh-" + fault), self.s.stream_broker.recording_viewers)

    def test_android_watch_protocol_during_recording_start_and_publication(self):
        self.s.cfg.update(tuners=4, recordings_dir=self.tmp.name, recordings_require_mount=False)
        web, _ = self.broker_call("watch", guide="7.1", sid="web", mv=True)
        android, _ = self.broker_call("watch", guide="7.1", sid="android")
        third, _ = self.broker_call("watch", guide="9.1", sid="third", mv=True)
        self.assertEqual(web["generation"], android["generation"])
        self.assertNotEqual(web["lease_id"], android["lease_id"])
        now = time.time()
        it = {"id": "android-rec", "guide": "5.1", "status": "scheduled",
              "start": now - 5, "end": now + 300, "pos": 23}
        self.s.dvr["items"].append(it)
        r = self.s.claim_recording_job(it)
        token = self.s.claim_tuner("recording", it["id"])
        r["claim"] = token
        it["status"] = "recording"
        self.s.recs[it["id"]] = r
        proc = FakeProcess()
        dest = Path(self.s.rec_dir(it))
        dest.mkdir()
        (dest / "index.m3u8").write_text("#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:6,\nseg_00000.ts\n")

        def legacy(mv):
            return self.legacy_post("/api/watch/5.1?sid=legacy" + ("&mv=1" if mv else ""))

        for mv in (False, True):
            self.assertEqual(legacy(mv), ({"error": "An updated client can play the active recording."}, 429))
            self.assertEqual(self.broker_call("watch", sid="android", mv=mv)[0]["reason"], "source_starting")

        r["proc"] = proc
        self.s.update_tuner_claim("recording", it["id"], token, "active", proc)
        self.assertEqual(self.broker_call("watch", sid="android")[0]["reason"], "source_starting")
        (dest / "seg_00000.ts").touch()
        fourth, status = self.broker_call("watch", guide="11.1", sid="fourth", mv=True)
        self.assertEqual(status, 200)
        for mv in (False, True):
            with self.subTest(multiview=mv):
                self.assertEqual(legacy(mv)[1], 429)
                sid = "android-mv" if mv else "android-full"
                rec, status = self.broker_call("watch", sid=sid, mv=mv)
                self.assertEqual(status, 200)
                self.assertEqual((rec["source"], rec["playlist"], rec["recording_id"]),
                                 ("recording", "/rec/android-rec/index.m3u8", it["id"]))
                self.assertEqual(rec["generation"], r["generation"])
                self.assertTrue(self.broker_call("ping", sid=sid, mv=mv, generation=rec["generation"])[0]["alive"])
                self.broker_call("stop", sid=sid, mv=mv, generation=rec["generation"])
                self.assertFalse(r["stop"])
                self.assertIs(self.s.tuner_claims[token]["proc"], proc)
                self.assertIsNone(proc.poll())
                self.assertEqual(self.s.tuners_in_use(), 4)
                self.assertEqual(self.popen.call_count, 3)
                self.kill.assert_not_called()

        for guide, sid, session in (("7.1", "web", web), ("7.1", "android", android),
                                    ("9.1", "third", third), ("11.1", "fourth", fourth)):
            self.assertTrue(self.broker_call("ping", guide=guide, sid=sid, generation=session["generation"])[0]["alive"])

    def test_replacing_recording_tile_at_capacity_preserves_other_android_tiles(self):
        self.s.cfg.update(tuners=4, recordings_dir=self.tmp.name, recordings_require_mount=False)
        now = time.time()
        item = {"id": "four-tile-rec", "guide": "5.1", "status": "scheduled",
                "start": now - 5, "end": now + 300}
        self.s.dvr["items"].append(item)
        owner = self.s.claim_recording_job(item)
        writer = FakeProcess()
        claim = self.s.claim_tuner("recording", item["id"])
        owner.update(proc=writer, claim=claim, launched=True)
        item["status"] = "recording"
        self.s.recs[item["id"]] = owner
        self.s.update_tuner_claim("recording", item["id"], claim, "active", writer)
        dest = Path(self.s.rec_dir(item))
        dest.mkdir()
        (dest / "index.m3u8").write_text("#EXTM3U\n#EXTINF:6,\nseg_00000.ts\n")
        (dest / "seg_00000.ts").touch()
        # The replacement channel must be in the lineup but outside the four-tile layout.
        self.s.get_lineup.return_value.append({"guide": "13.1", "name": "13.1", "url": "http://fake/13.1"})
        recording, _ = self.broker_call("watch", mv=True, sid="recording-tile")
        self.assertEqual(recording["source"], "recording")
        old, _ = self.broker_call("watch", guide="7.1", mv=True, sid="old")
        keep = [(g, self.broker_call("watch", guide=g, mv=True, sid=g)[0]) for g in ("9.1", "11.1")]
        self.assertEqual(self.s.tuners_in_use(), 4)
        self.broker_call("stop", guide="7.1", sid="old", generation=old["generation"], mv=True)
        changed, status = self.broker_call("watch", guide="13.1", mv=True, sid="changed")
        self.assertEqual(status, 200)
        keep.append(("13.1", changed))
        self.broker_call("stop", mv=True, sid="recording-tile", generation=recording["generation"])
        denied, status = self.broker_call("watch", guide="7.1", mv=True, sid="replacement")
        self.assertEqual((status, denied["reason"]), (429, "no_tuner"))
        for g, session in keep:
            self.assertTrue(self.broker_call("ping", guide=g, mv=True, sid="changed" if g == "13.1" else g,
                                             generation=session["generation"], attachment=session["lease_id"])[0]["alive"])
        self.assertEqual(self.s.tuners_in_use(), 4)
        self.assertEqual(self.popen.call_count, 4)
        self.kill.assert_called_once()
        self.assertIs(self.s.tuner_claims[claim]["proc"], writer)
        self.assertIsNone(writer.poll())
        self.assertFalse(owner["stop"])

    def test_broker_interleaves_tile_stop_recovery_and_unrelated_heartbeats(self):
        self.s.cfg["tuners"] = 3
        healthy, _ = self.broker_call("watch", sid="healthy", mv=True)
        changing, _ = self.broker_call("watch", guide="7.1", sid="changing", mv=True)
        recovering, _ = self.broker_call("watch", guide="9.1", sid="recovering", mv=True)
        old = self.s.streams["9.1~mv"]
        old["proc"].returncode = 1
        self.s.reap_once()
        entered, proceed = self.pause()

        def delayed_ready(*args):
            entered.set()
            self.wait(proceed)
            return True

        with patch.object(self.s, "wait_ready", side_effect=delayed_ready):
            pending = self.launch_job(lambda: self.broker_call(
                "watch", guide="9.1", sid="recovering", mv=True, generation=recovering["generation"]))
            self.wait(entered)
            try:
                self.broker_call("stop", guide="7.1", sid="changing", generation=changing["generation"])
                self.assertTrue(self.broker_call("ping", sid="healthy", mv=True, generation=healthy["generation"])[0]["alive"])
                self.assertEqual(self.broker_call("watch", sid="extra")[0]["generation"], healthy["generation"])
                self.assertEqual(self.s.tuners_in_use(), 2)
            finally:
                proceed.set()
            replacement, status = self.join(pending)
        self.assertEqual(status, 200)
        self.assertNotEqual(replacement["generation"], recovering["generation"])
        self.broker_call("stop", guide="9.1", sid="recovering", generation=recovering["generation"])
        self.assertTrue(self.broker_call("ping", guide="9.1", sid="recovering", generation=replacement["generation"])[0]["alive"])
        self.assertEqual(self.s.streams["5.1~mv"]["generation"], healthy["generation"])
        self.assertEqual(self.popen.call_count, 4)
        self.assertEqual(self.s.tuners_in_use(), 2)

    def test_broker_recording_leases_drain_and_never_control_writer(self):
        self.s.cfg.update(tuners=1, recordings_dir=self.tmp.name, recordings_require_mount=False)
        now = time.time()
        item = {"id": "test-rec", "guide": "5.1", "status": "scheduled", "start": now - 5,
                "end": now + 300, "pos": 50}
        self.s.dvr["items"].append(item)
        r = self.s.claim_recording_job(item)
        token = self.s.claim_tuner("recording", item["id"])
        proc = FakeProcess()
        r.update(proc=proc, claim=token)
        self.s.update_tuner_claim("recording", item["id"], token, "active", proc)
        item["status"] = "recording"
        self.s.recs[item["id"]] = r
        pending, status = self.broker_call("watch", mv=True)
        self.assertEqual((status, pending["reason"]), (429, "source_starting"))
        dest = Path(self.s.rec_dir(item))
        dest.mkdir()
        (dest / "index.m3u8").write_text("#EXTM3U\n#EXTINF:6,\nseg_00000.ts\n")
        (dest / "seg_00000.ts").touch()
        rec, status = self.broker_call("watch", mv=True)
        self.assertEqual(status, 200)
        self.assertEqual(rec["source"], "recording")
        self.assertEqual(rec["playlist"], "/rec/test-rec/index.m3u8")
        second, status = self.broker_call("watch", sid="b")
        self.assertEqual(status, 200)
        self.assertEqual(second["generation"], rec["generation"])
        self.assertNotEqual(second["lease_id"], rec["lease_id"])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.popen.call_count, 0)
        self.assertEqual(self.release_request(rec["generation"])[1], 409)
        self.broker_call("stop", generation=rec["generation"])
        self.assertFalse(r["stop"])
        self.assertIn(token, self.s.tuner_claims)
        self.assertTrue(self.broker_call("ping", sid="b", generation=rec["generation"])[0]["alive"])
        self.assertEqual(item["pos"], 50)
        self.assertEqual(self.broker_call("watch", guide="7.1")[0]["reason"], "no_tuner")
        # Runtime leases vanish at restart. A resumed recording can serve a new lease.
        self.s.stream_broker = self.s.StreamBroker()
        self.s.BOOT_ID = "new-boot"
        health, _ = self.broker_call("ping", sid="b", generation=rec["generation"])
        self.assertFalse(health["alive"])
        self.assertEqual(health["boot_id"], "new-boot")
        self.assertEqual(self.broker_call("watch", sid="b")[0]["source"], "recording")
        self.assertEqual(self.popen.call_count, 0)
        proc.returncode = 0
        self.s.recs.clear()
        self.s.dvr_jobs.clear()
        self.s.release_tuner("recording", item["id"], token)
        item["status"] = "done"
        self.assertTrue(self.broker_call("ping", sid="b", generation=rec["generation"])[0]["draining"])
        live, status = self.broker_call("watch", sid="b", generation=rec["generation"])
        self.assertEqual(status, 200)
        self.assertEqual(live["source"], "live")
        self.broker_call("stop", sid="b", generation=rec["generation"])
        self.assertTrue(self.broker_call("ping", sid="b", generation=live["generation"])[0]["alive"])

    def test_broker_stale_stop_and_ping_after_live_recording_live_on_same_generation(self):
        live, _ = self.broker_call("watch", sid="viewer")
        keeper, _ = self.broker_call("watch", sid="keeper")
        now = time.time()
        self.s.cfg.update(recordings_dir=self.tmp.name, recordings_require_mount=False)
        item = {"id": "rec", "guide": "5.1", "status": "scheduled", "start": now - 5, "end": now + 300}
        self.s.dvr["items"].append(item)
        r = self.s.claim_recording_job(item)
        r["proc"] = FakeProcess()
        item["status"] = "recording"
        self.s.recs["rec"] = r
        dest = Path(self.s.rec_dir(item))
        dest.mkdir()
        (dest / "index.m3u8").write_text("#EXTM3U\n#EXTINF:6,\nseg_00000.ts\n")
        (dest / "seg_00000.ts").touch()
        rec, _ = self.broker_call("watch", sid="viewer", generation=live["generation"])
        self.assertEqual(rec["source"], "recording")
        self.s.recs.clear()
        self.s.dvr_jobs.clear()
        item["status"] = "done"
        new, _ = self.broker_call("watch", sid="viewer", generation=rec["generation"])
        self.assertEqual(new["generation"], live["generation"])
        self.assertNotEqual(new["lease_id"], live["lease_id"])
        self.broker_call("stop", sid="keeper", generation=keeper["generation"])
        self.broker_call("stop", sid="viewer", generation=live["generation"], attachment=live["lease_id"])
        stale, _ = self.broker_call("ping", sid="viewer", generation=live["generation"], attachment=live["lease_id"])
        self.assertFalse(stale["alive"])
        self.assertTrue(self.broker_call("ping", sid="viewer", generation=new["generation"])[0]["alive"])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.kill.assert_not_called()

    def test_live_broker_ping_completes_with_dvr_lock_held(self):
        live, _ = self.broker_call("watch")
        with self.s.dvr_lock:
            thread, result = self.launch_job(lambda: self.broker_call("ping", generation=live["generation"]))
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(result["value"][0]["alive"])

    def test_pending_dvr_admission_is_visible_before_recs_publication(self):
        now = time.time()
        item = {"id": "rec", "guide": "5.1", "status": "scheduled", "start": now - 5, "end": now + 300}
        self.s.dvr["items"].append(item)
        entered, proceed = self.pause()
        ensure = self.s.ensure_tuner

        def reserve(rid):
            token = ensure(rid)
            entered.set()
            self.wait(proceed)
            return token

        with patch.object(self.s, "drive_problem", return_value=None), patch.object(self.s, "dvr_save"), \
                patch.object(self.s, "run_recording"), patch.object(self.s, "ensure_tuner", side_effect=reserve):
            job = self.launch_job(lambda: self.s.start_recording(item))
            self.wait(entered)
            self.assertFalse(self.s.recs)
            self.assertEqual(self.s.tuners_in_use(), 1)
            self.assertEqual(self.broker_call("watch")[0]["reason"], "source_starting")
            self.assertEqual(self.popen.call_count, 0)
            proceed.set()
            self.join(job)
        self.assertFalse(self.s.stream_broker.pending_recordings)

    def test_broker_waits_for_current_live_playlist_and_recording_priority(self):
        self.s.recording_waiters = 1
        self.assertEqual(self.broker_call("watch")[0]["reason"], "recording_priority")
        self.s.recording_waiters = 0
        self.ready.return_value = False
        self.assertEqual(self.broker_call("watch")[0]["reason"], "source_starting")
        self.assertEqual(self.broker_call("watch", sid="b", mv=True)[0]["reason"], "source_starting")
        s = self.s.streams["5.1"]
        (Path(s["dir"]) / "index.m3u8").write_text("#EXTM3U\n")
        self.assertEqual(self.broker_call("watch", sid="b", mv=True)[0]["generation"], s["generation"])
        self.assertEqual(self.popen.call_count, 1)

    def test_recording_readiness_rejects_old_and_finalized_playlists(self):
        directory = Path(self.tmp.name)
        playlist = directory / "index.m3u8"
        (directory / "seg_00000.ts").touch()
        text = "#EXTM3U\n#EXTINF:6,\nseg_00000.ts\n"
        playlist.write_text(text)
        before = self.s.playlist_signature(playlist.stat())
        self.assertFalse(self.s.recording_playlist_ready(directory, before))
        playlist.write_text(text + "#EXT-X-ENDLIST\n")
        self.assertFalse(self.s.recording_playlist_ready(directory, before))
        (directory / "seg_00001.ts").touch()
        playlist.write_text(text + "#EXTINF:6,\nseg_00001.ts\n")
        self.assertTrue(self.s.recording_playlist_ready(directory, before))

    def test_broker_idle_grace_keeps_process_and_claim_then_rechecks_generation(self):
        first, _ = self.broker_call("watch")
        gen = first["generation"]
        s = self.s.streams["5.1"]
        with patch.object(self.s.time, "monotonic", return_value=100):
            self.broker_call("stop", generation=gen, prompt=False)
        self.assertEqual(s["idle_until"], 103)
        with patch.object(self.s.time, "monotonic", return_value=102):
            self.s.reap_once()
            renewed, _ = self.broker_call("watch", sid="b", mv=True)
        self.assertEqual(renewed["generation"], gen)
        self.assertNotIn("idle_until", s)
        self.assertIsNone(s["proc"].poll())
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.popen.call_count, 1)
        with patch.object(self.s.time, "monotonic", return_value=110):
            self.s.reap_once()
            self.broker_call("stop", sid="b", generation=gen, prompt=False)
        with patch.object(self.s.time, "monotonic", return_value=113):
            self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)
        replacement, _ = self.broker_call("watch", sid="new")
        self.assertNotEqual(replacement["generation"], gen)
        self.s.reap_once()
        self.assertEqual(self.s.streams["5.1"]["generation"], replacement["generation"])

    def test_idle_capture_can_be_released_or_reclaimed_without_waiting(self):
        self.s.cfg["tuners"] = 1
        first, _ = self.broker_call("watch")
        self.broker_call("stop", generation=first["generation"], prompt=False)
        self.assertEqual(self.release_request(first["generation"])[1], 200)
        next_source, _ = self.broker_call("watch", sid="b")
        self.broker_call("stop", sid="b", generation=next_source["generation"], prompt=False)
        self.assertIsNotNone(self.s.ensure_tuner("rec"))
        self.assertFalse(self.s.streams)
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_broker_timeout_grace_then_unconfirmed_exit_retains_claim_during_shutdown(self):
        self.broker_call("watch")
        s = self.s.streams["5.1"]
        s["viewers"]["a"]["last"] = 0
        with patch.object(self.s.time, "monotonic", return_value=100):
            self.s.reap_once()
        self.assertEqual(s["idle_until"], 103)
        self.assertFalse(s["viewers"])
        self.assertIsNone(s["proc"].poll())
        self.kill.side_effect = None
        with patch.object(self.s.time, "monotonic", return_value=103):
            self.s.reap_once()
        self.assertIn(s["generation"], self.s.retiring_streams)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.s.begin_shutdown()
        self.assertEqual(self.broker_call("watch", sid="new")[1], 409)
        s["proc"].returncode = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_idle_tuner_pressure_respects_recording_dependencies(self):
        self.s.cfg["tuners"] = 1
        source, _ = self.broker_call("watch")
        self.broker_call("stop", generation=source["generation"], prompt=False)
        s = self.s.streams["5.1"]
        s["recording_dependencies"] = {"recording-job"}
        s["idle_until"] = 0
        self.s.reap_once()
        self.assertEqual(self.release_request(source["generation"])[1], 409)
        self.assertIsNone(self.s.ensure_tuner("another"))
        self.assertEqual(self.broker_call("watch", guide="7.1")[0]["reason"], "no_tuner")
        s["recording_dependencies"].clear()
        self.assertEqual(self.broker_call("watch", guide="7.1")[1], 200)
        self.assertNotIn("5.1", self.s.streams)

    def test_prototype_dependency_is_independent_of_viewer_attachments(self):
        self.s.cfg["tuners"] = 1
        main, _ = self.broker_call("watch", sid="main")
        tile, _ = self.broker_call("watch", sid="tile", mv=True)
        capture = self.s.streams["5.1"]
        self.assertEqual(main["generation"], tile["generation"])
        writer = object()
        # Exercise the broker guards without attaching a real DVR writer.
        with self.s.lock:
            capture["recording_dependencies"] = {writer}
        for sid, session in (("main", main), ("tile", tile)):
            self.broker_call("stop", sid=sid, generation=session["generation"])
        self.s.reap_once()
        self.assertFalse(capture["viewers"])
        self.assertIs(self.s.streams["5.1"], capture)
        self.assertEqual(self.release_request(capture["generation"])[1], 409)
        self.assertIsNone(self.s.ensure_tuner("other-dvr"))
        self.assertEqual(self.broker_call("watch", guide="7.1")[0]["reason"], "no_tuner")
        joined, status = self.broker_call("watch", sid="returned", mv=True)
        self.assertEqual((status, joined["generation"]), (200, capture["generation"]))
        with self.s.lock:
            capture["recording_dependencies"].remove(writer)
        self.s.reap_once()
        self.assertTrue(self.broker_call("ping", sid="returned", generation=joined["generation"])[0]["alive"])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.popen.call_count, 1)
        self.kill.assert_not_called()

    def test_preemption_rechecks_layout_before_detaching(self):
        self.s.cfg["tuners"] = 2
        first, _ = self.broker_call("watch", mv=True)
        second, _ = self.broker_call("watch", guide="7.1")
        stop = self.s.stop_stream

        def update_layout(key, **kwargs):
            if key == "5.1~mv":
                self.broker_call("ping", generation=first["generation"])
                self.broker_call("ping", guide="7.1", mv=True, generation=second["generation"])
            return stop(key, **kwargs)

        with patch.object(self.s, "stop_stream", side_effect=update_layout):
            self.assertIsNotNone(self.s.ensure_tuner("rec"))
        self.assertIn("5.1~mv", self.s.streams)
        self.assertNotIn("7.1", self.s.streams)

    def test_mixed_legacy_cannot_duplicate_broker_capture_or_immediately_reacquire(self):
        first, _ = self.broker_call("watch")
        self.assertIs(self.start(sid="legacy"), self.s.streams["5.1"])
        with self.assertRaisesRegex(RuntimeError, "another profile"):
            self.start(sid="legacy", mv=True)
        self.assertEqual(self.release_request(first["generation"])[1], 200)
        with self.assertRaisesRegex(RuntimeError, "released"):
            self.start(sid="legacy")
        self.assertEqual(self.popen.call_count, 1)

    def test_shared_viewers_reuse_one_generation(self):
        s = self.start()
        self.assertIs(self.start(sid="b"), s)
        self.assertEqual(set(s["viewers"]), {"a", "b"})
        self.assertEqual(self.popen.call_count, 1)
        self.s.leave_stream("5.1", "a")
        self.assertIs(self.s.streams["5.1"], s)
        self.s.leave_stream("5.1", "b")
        self.assertFalse(self.s.streams)
        self.assertFalse(Path(s["dir"]).exists())

    def test_exit_after_readiness_retries_before_returning(self):
        def ready_then_exit(s, timeout):
            if len(self.processes) == 1:
                s["proc"].returncode = 1
            return True

        self.ready.side_effect = ready_then_exit
        s = self.start()
        self.assertEqual(self.popen.call_count, 2)
        self.assertIsNone(s["proc"].poll())
        self.assertIs(self.s.streams["5.1"], s)
        self.assertEqual(set(s["viewers"]), {"a"})

    def test_last_leave_rechecks_new_attachment(self):
        s = self.start()
        entered, release = self.pause()
        stop = self.s.stop_stream

        def paused_stop(*args, **kwargs):
            entered.set()
            self.wait(release)
            return stop(*args, **kwargs)

        with patch.object(self.s, "stop_stream", side_effect=paused_stop):
            job = self.launch_job(lambda: self.s.leave_stream("5.1", "a"))
            self.wait(entered)
            self.assertIs(self.start(sid="b"), s)
            release.set()
            self.join(job)
        self.assertIs(self.s.streams["5.1"], s)
        self.assertEqual(set(s["viewers"]), {"b"})
        self.kill.assert_not_called()

    def test_old_cleanup_cannot_remove_replacement_files(self):
        old = self.start()
        entered, release = self.pause()

        def delayed_kill(proc):
            if proc is old["proc"]:
                entered.set()
                self.wait(release)
            proc.returncode = -15

        self.kill.side_effect = delayed_kill
        job = self.launch_job(lambda: self.s.stop_stream("5.1", expected=old))
        self.wait(entered)
        new = self.start(sid="b")
        marker = Path(new["dir"]) / "new-segment.ts"
        marker.write_text("new generation")
        release.set()
        self.join(job)
        self.assertNotEqual(old["generation"], new["generation"])
        self.assertNotEqual(old["dir"], new["dir"])
        self.assertTrue(marker.exists())
        self.assertFalse(Path(old["dir"]).exists())
        self.assertIs(self.s.streams["5.1"], new)

    def test_stale_stop_and_duplicate_cleanup_are_harmless(self):
        old = self.start()
        old["proc"].returncode = 1
        new = self.start(sid="b")
        self.s.stop_stream("5.1", expected=old)
        self.s.cleanup_stream(old, "duplicate cleanup")
        self.assertIs(self.s.streams["5.1"], new)
        self.assertIsNone(new["proc"].poll())
        self.assertEqual(self.kill.call_count, 1)

    def test_cancelled_start_cannot_return_success_or_retry(self):
        for ready in (True, False):
            with self.subTest(ready=ready):
                entered, release = self.pause()

                def paused_ready(s, timeout):
                    entered.set()
                    self.wait(release)
                    return ready

                self.ready.side_effect = paused_ready
                before = self.popen.call_count
                job = self.launch_job(self.start)
                self.wait(entered)
                s = self.s.streams["5.1"]
                self.s.stop_stream("5.1", expected=s)
                release.set()
                self.join(job, self.s.Cancelled)
                self.assertFalse(self.s.streams)
                self.assertEqual(self.popen.call_count, before + 1)

    def test_cancelled_start_cannot_retire_a_new_owner(self):
        entered, release = self.pause()
        first = []

        def paused_ready(s, timeout):
            if not first:
                first.append(s)
                entered.set()
                self.wait(release)
            return True

        self.ready.side_effect = paused_ready
        job = self.launch_job(self.start)
        self.wait(entered)
        self.s.stop_stream("5.1", expected=first[0])
        new = self.start(sid="b")
        release.set()
        self.join(job, self.s.Cancelled)
        self.assertIs(self.s.streams["5.1"], new)
        self.assertTrue(Path(new["dir"]).exists())

    def test_startup_retries_preserve_viewers_profiles_and_caption_fallback(self):
        generations = []

        def readiness(s, timeout):
            generations.append(s)
            if len(generations) < 3:
                self.s.touch(s, "b", "b")
                s["proc"].returncode = 1
                return False
            return True

        self.ready.side_effect = readiness
        current = self.start(mv=True)
        self.assertEqual(len({s["generation"] for s in generations}), 3)
        self.assertEqual(set(current["viewers"]), {"a", "b"})
        self.assertTrue(all(s["mv"] for s in generations))
        self.assertTrue(all("2500k" in cmd for cmd in self.commands))
        filters = [cmd[cmd.index("-vf") + 1] for cmd in self.commands]
        self.assertEqual(["trim=start_frame=4" in f for f in filters], [True, True, False])
        self.assertTrue(all(not Path(s["dir"]).exists() for s in generations[:-1]))
        self.assertTrue(Path(current["dir"]).exists())
        self.assertTrue((Path(self.tmp.name) / "last-5_1_mv.log").exists())

    def test_cancel_during_retry_spawn_leaves_no_untracked_process(self):
        spawning, allow_spawn = self.pause()
        waiting, allow_ready = self.pause()
        original_spawn = self.popen.side_effect

        def spawn(cmd, **kwargs):
            if self.processes:
                spawning.set()
                self.wait(allow_spawn)
            return original_spawn(cmd, **kwargs)

        def readiness(s, timeout):
            if len(self.processes) == 1:
                s["proc"].returncode = 1
                return False
            waiting.set()
            self.wait(allow_ready)
            return True

        self.popen.side_effect = spawn
        self.ready.side_effect = readiness
        starter = self.launch_job(self.start)
        self.wait(spawning)
        attempted = threading.Event()

        def cancel():
            attempted.set()
            self.s.leave_stream("5.1", "a")

        canceller = self.launch_job(cancel)
        self.wait(attempted)
        allow_spawn.set()
        self.wait(waiting)
        self.join(canceller)
        allow_ready.set()
        self.join(starter, self.s.Cancelled)
        self.assertFalse(self.s.streams)
        self.assertTrue(all(p.poll() is not None for p in self.processes))

    def test_exhausted_startup_retries_clean_registry_and_directories(self):
        def failure(s, timeout):
            s["proc"].returncode = 1
            return False

        self.ready.side_effect = failure
        with self.assertRaisesRegex(self.s.WatchUnavailable, "server could not start") as caught:
            self.start()
        self.assertEqual(caught.exception.reason, "capture_failed")
        self.assertEqual(self.popen.call_count, 3)
        self.assertFalse(self.s.streams)
        self.assertEqual(list((Path(self.tmp.name) / ".streams").iterdir()), [])

    def test_reaper_rechecks_attachment_before_retirement(self):
        old = self.start()
        old["viewers"]["a"]["last"] = time.time() - 100
        entered, release = self.pause()
        stop = self.s.stop_stream

        def paused_stop(*args, **kwargs):
            entered.set()
            self.wait(release)
            return stop(*args, **kwargs)

        with patch.object(self.s, "stop_stream", side_effect=paused_stop):
            job = self.launch_job(self.s.reap_once)
            self.wait(entered)
            self.start(sid="b")
            release.set()
            self.join(job)
        self.assertIs(self.s.streams["5.1"], old)
        self.assertEqual(set(old["viewers"]), {"b"})

    def test_reaper_cannot_retire_replacement_from_stale_snapshot(self):
        old = self.start()
        old["proc"].returncode = 1
        entered, release = self.pause()
        stop = self.s.stop_stream

        def paused_stop(*args, **kwargs):
            entered.set()
            self.wait(release)
            return stop(*args, **kwargs)

        with patch.object(self.s, "stop_stream", side_effect=paused_stop):
            job = self.launch_job(self.s.reap_once)
            self.wait(entered)
            new = self.start(sid="b")
            release.set()
            self.join(job)
        self.assertIs(self.s.streams["5.1"], new)
        self.assertIsNone(new["proc"].poll())

    def test_reaper_viewer_iteration_excludes_concurrent_mutation(self):
        s = self.start()
        entered, release = self.pause()

        class PausedViewers(dict):
            def items(inner):
                entered.set()
                self.wait(release)
                return super().items()

        s["viewers"] = PausedViewers(s["viewers"])
        reaping = self.launch_job(self.s.reap_once)
        self.wait(entered)
        attempted = threading.Event()

        def attach():
            attempted.set()
            self.s.touch(s, "b", "b")

        attaching = self.launch_job(attach)
        self.wait(attempted)
        release.set()
        self.join(reaping)
        self.join(attaching)
        self.assertEqual(set(s["viewers"]), {"a", "b"})

    def test_reaper_isolates_item_failure_and_keeps_other_work(self):
        broken = self.start()
        healthy = self.start("7.1")
        healthy["viewers"]["a"]["last"] = time.time() - 100
        broken["proc"].poll = Mock(side_effect=OSError("injected poll failure"))
        self.s.reap_once()
        self.assertNotIn("7.1", self.s.streams)
        broken["proc"].poll = lambda: 1
        self.s.reap_once()
        self.assertFalse(self.s.streams)

    def test_reaper_continues_after_pass_exception(self):
        class EndLoop(BaseException):
            pass

        with patch.object(self.s, "reap_once", side_effect=[RuntimeError("injected"), None]) as once, \
                patch.object(self.s.time, "sleep", side_effect=[None, None, EndLoop]):
            with self.assertRaises(EndLoop):
                self.s.reaper()
        self.assertEqual(once.call_count, 2)

    def test_live_multiview_sharing_and_four_stream_limit(self):
        for mv in (False, True):
            s = self.start(mv=mv)
            self.assertIs(self.start(sid="b", mv=mv), s)
        self.start("7.1", mv=True)
        self.start("9.1", mv=True)
        self.assertEqual(len(self.s.streams), 4)
        with self.assertRaisesRegex(RuntimeError, "all streams in use"):
            self.start("11.1")

    def test_recording_preemption_still_prefers_multiview(self):
        self.s.cfg["tuners"] = 2
        live = self.start()
        multi = self.start("7.1", mv=True)
        self.assertTrue(self.s.ensure_tuner("priority-test"))
        self.assertIs(self.s.streams["5.1"], live)
        self.assertNotIn("7.1~mv", self.s.streams)
        self.assertIsNotNone(multi["proc"].poll())

    def test_two_three_and_four_multiview_streams(self):
        channels = ("5.1", "7.1", "9.1", "11.1")
        for count in (2, 3, 4):
            with self.subTest(tiles=count):
                for g in channels[:count]:
                    self.start(g, mv=True)
                self.assertEqual(len(self.s.alive_streams()), count)
                self.assertTrue(all(s["mv"] for s in self.s.streams.values()))
                for key, s in list(self.s.streams.items()):
                    self.s.stop_stream(key, expected=s)

    def test_no_viewer_expiry_while_generation_is_starting(self):
        s = self.start()
        s["starting"] = True
        s["viewers"]["a"]["last"] = time.time() - 100
        self.s.reap_once()
        self.assertIs(self.s.streams["5.1"], s)
        self.assertIn("a", s["viewers"])

    def test_fresh_heartbeat_survives_expiry_pass(self):
        s = self.start()
        s["viewers"]["a"]["last"] = time.time() - 100
        self.s.touch(s, "a", "a")
        self.s.reap_once()
        self.assertIn("a", s["viewers"])
        self.assertIs(self.s.streams["5.1"], s)

    def test_watch_api_playlist_and_diagnostic_urls_are_unchanged(self):
        for suffix, expected in (("", "/hls/5_1/index.m3u8"), ("&mv=1", "/hls/5_1_mv/index.m3u8")):
            handler = self.s.Handler.__new__(self.s.Handler)
            handler.path = "/api/watch/5.1?sid=a" + suffix
            handler.headers = {}
            handler.client_address = ("127.0.0.1", 1)
            handler._json = Mock()
            prepare_handler(handler)
            handler.do_POST()
            s = self.s.streams["5.1~mv" if suffix else "5.1"]
            handler._json.assert_called_once_with({"playlist": expected, "boot_id": self.s.BOOT_ID,
                                                  "generation": s["generation"]})
            handler._json.reset_mock()
            handler.path = "/api/ping/5.1?sid=a" + suffix
            prepare_handler(handler)
            handler.do_POST()
            handler._json.assert_called_once_with({"ok": True, "alive": True, "boot_id": self.s.BOOT_ID,
                                                  "generation": s["generation"]})
        self.s.stop_stream("5.1")
        self.s.stop_stream("5.1~mv")
        self.assertTrue((Path(self.tmp.name) / "last-5_1.log").exists())
        self.assertTrue((Path(self.tmp.name) / "last-5_1_mv.log").exists())

    def test_lease_ping_does_not_restore_an_expired_viewer(self):
        s = self.start(sid="healthy")
        handler = self.s.Handler.__new__(self.s.Handler)
        handler.path = "/api/ping/5.1?sid=expired&lease=1"
        handler.headers = {}
        handler.client_address = ("127.0.0.1", 1)
        handler._json = Mock()
        prepare_handler(handler)
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[0], {
            "ok": True, "alive": False, "boot_id": self.s.BOOT_ID, "generation": s["generation"]})
        self.assertEqual(set(s["viewers"]), {"healthy"})
        handler.path = "/api/ping/5.1?sid=legacy"
        prepare_handler(handler)
        handler.do_POST()
        self.assertTrue(handler._json.call_args.args[0]["alive"])
        self.assertIn("legacy", s["viewers"])

    def test_new_backend_has_a_distinct_boot_marker(self):
        spec = importlib.util.spec_from_file_location("restarted_server", ROOT / "server/server.py")
        restarted = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"ROOFTOPTV_CONFIG": str(Path(self.tmp.name) / "missing.json")}):
            spec.loader.exec_module(restarted)
        self.assertNotEqual(self.s.BOOT_ID, restarted.BOOT_ID)

    def test_launch_failure_removes_only_its_own_working_directory(self):
        self.popen.side_effect = OSError("injected spawn failure")
        with self.assertRaises(OSError):
            self.start()
        self.assertFalse(self.s.streams)
        self.assertEqual(list((Path(self.tmp.name) / ".streams").iterdir()), [])

    def test_publication_failure_terminates_and_cleans_unpublished_process(self):
        with patch.object(self.s.os, "symlink", side_effect=OSError("injected alias failure")):
            with self.assertRaises(OSError):
                self.start()
        self.assertTrue(all(p.poll() is not None for p in self.processes))
        self.assertFalse(self.s.streams)
        self.assertEqual(list((Path(self.tmp.name) / ".streams").iterdir()), [])

    def test_publication_failure_still_cleans_process_if_temporary_unlink_fails(self):
        with patch.object(self.s.os, "replace", side_effect=OSError("injected rename failure")), \
                patch.object(self.s.os.path, "lexists", return_value=True), \
                patch.object(self.s.os, "unlink", side_effect=OSError("injected unlink failure")):
            with self.assertRaises(OSError):
                self.start()
        self.assertTrue(all(p.poll() is not None for p in self.processes))
        self.assertFalse(self.s.streams)

    @unittest.skipIf(os.name == "nt", "real directory symlinks require Linux or Windows privileges")
    def test_real_alias_replacement_preserves_stable_url(self):
        old = self.start()
        alias = Path(self.s.stream_dir("5.1"))
        self.assertEqual(alias.resolve(), Path(old["dir"]).resolve())
        old["proc"].returncode = 1
        new = self.start(sid="b")
        self.s.stop_stream("5.1", expected=old)
        self.assertEqual(alias.resolve(), Path(new["dir"]).resolve())
        self.s.stop_stream("5.1", expected=new)
        self.assertFalse(alias.is_symlink())


class TunerReservationTests(unittest.TestCase):
    setUp = LifecycleTests.setUp
    finish_jobs = LifecycleTests.finish_jobs
    launch_job = LifecycleTests.launch_job
    join = LifecycleTests.join
    wait = LifecycleTests.wait
    pause = LifecycleTests.pause
    start = LifecycleTests.start
    broker_call = LifecycleTests.broker_call

    def recording(self):
        self.s.drive_problem = Mock(return_value=None)
        self.s.dvr_save = Mock()
        # Replace the module reference, not threading.Thread used by test workers.
        self.s.threading = SimpleNamespace(Thread=Mock())
        it = {"id": "test-rec", "guide": "9.1", "status": "scheduled", "end": time.time() + 120}
        self.s.dvr["items"].append(it)
        return it

    def test_dvr_claim_blocks_live_before_worker_starts(self):
        self.s.cfg["tuners"] = 1
        it = self.recording()
        entered, release = self.pause()
        ensure = self.s.ensure_tuner

        def pause_after_admission(*args):
            token = ensure(*args)
            entered.set()
            self.wait(release)
            return token

        self.s.ensure_tuner = pause_after_admission
        job = self.launch_job(lambda: self.s.start_recording(it))
        self.wait(entered)
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.popen.assert_not_called()
        release.set()
        self.join(job)
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_live_start_is_preempted_by_dvr_without_overallocation(self):
        self.s.cfg["tuners"] = 1
        entered, release = self.pause()

        def readiness(s, timeout):
            entered.set()
            self.wait(release)
            return True

        self.ready.side_effect = readiness
        job = self.launch_job(self.start)
        self.wait(entered)
        it = self.recording()
        self.s.start_recording(it)
        self.assertFalse(self.s.streams)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertTrue(all(p.poll() is not None for p in self.processes))
        release.set()
        self.join(job, self.s.Cancelled)
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_dvr_preemption_blocks_viewer_reclaim_until_recording_claimed(self):
        self.s.cfg["tuners"] = 1
        old = self.start()
        it = self.recording()
        entered, release = self.pause()
        stop = self.s.stop_stream

        def pause_after_stop(*args, **kwargs):
            stop(*args, **kwargs)
            entered.set()
            self.wait(release)

        with patch.object(self.s, "stop_stream", side_effect=pause_after_stop):
            job = self.launch_job(lambda: self.s.start_recording(it))
            self.wait(entered)
            self.assertIsNotNone(old["proc"].poll())
            with self.assertRaises(RuntimeError):
                self.start("7.1")
            release.set()
            self.join(job)
        self.assertEqual(self.popen.call_count, 1)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.s.recording_waiters, 0)

    def test_retiring_live_process_keeps_capacity_until_exit(self):
        self.s.cfg["tuners"] = 1
        old = self.start()
        self.kill.side_effect = None  # signal delivery has not produced process exit
        self.s.stop_stream("5.1", expected=old)
        self.assertEqual(self.s.tuners_in_use(), 1)
        with self.assertRaises(RuntimeError):
            self.start("7.1")
        old["proc"].returncode = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)
        self.start("7.1")

    def test_retry_transfers_claim_and_old_owner_cannot_release_it(self):
        tokens = []

        def readiness(s, timeout):
            tokens.append(s["claim"])
            self.assertEqual(self.s.tuners_in_use(), 1)
            if len(tokens) == 1:
                s["proc"].returncode = 1
                return False
            self.s.release_tuner("live", "5.1", tokens[0])
            return True

        self.s.cfg["tuners"] = 1
        self.ready.side_effect = readiness
        s = self.start()
        self.assertIsNot(tokens[0], tokens[1])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertIn(s["claim"], self.s.tuner_claims)

    def test_fast_success_snapshots_analysis_and_reuses_existing_capture(self):
        self.s.cfg.update(fast_start=True)
        source = self.start()
        self.assertEqual(source['startup_policy'], {'mode': 'fast', 'analysis_seconds': 2, 'fallback': False})
        self.assertIn('2000000', self.commands[0])
        self.s.cfg.update(fast_start=False)
        self.assertIs(self.start(sid='second'), source)
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(source['startup_policy']['analysis_seconds'], 2)

    def test_failed_fast_retries_compatible_without_losing_captions_or_adaptive_quality(self):
        self.s.cfg.update(fast_start=True, tuners=1, playback_rendition_limit=1)
        policies, claims = [], []
        def ready(source, timeout):
            policies.append(dict(source['startup_policy']))
            claims.append(source['claim'])
            self.assertEqual(self.s.tuners_in_use(), 1)
            if len(policies) == 1:
                source['proc'].returncode = 1
                # A settings edit does not change the launch policy already in use.
                self.s.cfg['fast_start'] = False
                return False
            return True
        self.ready.side_effect = ready
        with patch.object(self.s, 'initial_quality_manifest'):
            source = self.start()
        self.assertEqual([p['mode'] for p in policies], ['fast', 'compatible'])
        self.assertTrue(source['startup_policy']['fallback'])
        self.assertIsNot(claims[0], claims[1])
        self.assertTrue(source['adaptive'])
        self.assertTrue(source['capture_policy']['captions'])
        self.assertNotIn('-analyzeduration', self.commands[1])
        self.assertIn('-filter_complex', self.commands[1])
        self.assertNotIn(claims[0], self.s.tuner_claims)

    def test_fast_readiness_timeout_stops_old_capture_before_compatible_spawn(self):
        self.s.cfg.update(fast_start=True, tuners=1)
        self.ready.side_effect = [False, True]
        spawn = self.popen.side_effect
        def checked_spawn(*args, **kwargs):
            if self.processes:
                self.assertIsNotNone(self.processes[0].poll(), 'retry opened a second tuner before exit')
            return spawn(*args, **kwargs)
        self.popen.side_effect = checked_spawn
        source = self.start()
        self.assertTrue(source['ready'])
        self.assertEqual(source['startup_policy']['mode'], 'compatible')
        self.assertEqual(len(self.commands), 2)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertTrue(source['capture_policy']['captions'])

    def test_compatible_readiness_timeout_preserves_existing_slow_start_behavior(self):
        self.ready.return_value = False
        source = self.start()
        self.assertFalse(source['ready'])
        self.assertEqual(len(self.commands), 1)
        self.assertIsNone(source['proc'].poll())

    def test_fast_retry_waits_for_confirmed_exit_and_retains_capacity_if_stop_fails(self):
        self.s.cfg.update(fast_start=True, tuners=1)
        self.ready.return_value = False
        with patch.object(self.s, 'kill_group', return_value=False):
            with self.assertRaises(self.s.WatchUnavailable) as failure:
                self.start()
            self.assertEqual(failure.exception.reason, 'capture_failed')
            self.assertEqual(len(self.commands), 1)
            self.assertEqual(self.s.tuners_in_use(), 1)

    def test_cancelling_during_fast_stop_cannot_resurrect_a_compatible_capture(self):
        self.s.cfg.update(fast_start=True, tuners=1)
        self.ready.return_value = False
        entered, resume = self.pause()
        first = [True]
        def stop(proc, *args, **kwargs):
            if first[0]:
                first[0] = False
                entered.set()
                self.wait(resume)
            proc.returncode = -15
            return True
        with patch.object(self.s, 'kill_group', side_effect=stop):
            job = self.launch_job(lambda: self.start())
            self.wait(entered)
            source = self.s.streams['5.1']
            self.assertTrue(self.s.stop_stream('5.1', 'cancel during fallback', expected=source))
            resume.set()
            self.join(job, self.s.Cancelled)
        self.assertEqual(len(self.commands), 1)
        self.assertFalse(self.s.streams)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_broker_watch_attaches_only_to_the_compatible_fallback_generation(self):
        self.s.cfg.update(fast_start=True, tuners=1)
        initial = []
        def ready(source, timeout):
            if not initial:
                initial.append(source['generation'])
                source['proc'].returncode = 1
                return False
            return True
        self.ready.side_effect = ready
        reply, status = self.broker_call('watch')
        self.assertEqual(status, 200)
        self.assertNotEqual(reply['generation'], initial[0])
        self.assertEqual(reply['generation'], self.s.streams['5.1']['generation'])
        self.assertTrue(self.broker_call('ping', generation=reply['generation'])[0]['alive'])
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.broker_call('stop', generation=reply['generation'])
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_fast_capacity_failure_does_not_retry_a_busy_tuner(self):
        self.s.cfg['fast_start'] = True
        def ready(source, timeout):
            (Path(source['dir']) / 'ffmpeg.log').write_text('HTTP error 805 All Tuners In Use')
            source['proc'].returncode = 1
            return False
        self.ready.side_effect = ready
        with self.assertRaises(self.s.WatchUnavailable) as failure:
            self.start()
        self.assertEqual(failure.exception.reason, 'no_tuner')
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_fast_fallback_is_once_and_total_start_attempts_stay_bounded(self):
        self.s.cfg['fast_start'] = True
        modes, captions = [], []
        def ready(source, timeout):
            modes.append(source['startup_policy']['mode'])
            captions.append(source['capture_policy']['captions'])
            source['proc'].returncode = 1
            return False
        self.ready.side_effect = ready
        with self.assertRaises(self.s.WatchUnavailable):
            self.start()
        self.assertEqual(modes, ['fast', 'compatible', 'compatible'])
        self.assertEqual(captions, [True, True, False])
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_failed_live_spawn_and_publication_roll_back_claims(self):
        with patch.object(self.s, "launch", side_effect=OSError("spawn failed")):
            with self.assertRaises(OSError):
                self.start()
        self.assertEqual(self.s.tuners_in_use(), 0)
        with patch.object(self.s.os, "symlink", side_effect=OSError("publication failed")):
            with self.assertRaises(OSError):
                self.start()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_failed_recording_thread_start_rolls_back_and_admits_live(self):
        self.s.cfg["tuners"] = 1
        it = self.recording()
        self.s.threading.Thread.return_value.start.side_effect = RuntimeError("thread failed")
        self.s.start_recording(it)
        self.assertEqual(it["status"], "failed")
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)
        self.start()

    def test_recording_claims_are_unique_and_never_preempt_recordings(self):
        self.s.cfg["tuners"] = 1
        old = self.s.ensure_tuner("r")
        self.assertIsNotNone(old)
        self.assertIsNone(self.s.ensure_tuner("other"))
        self.s.release_tuner("recording", "r", old)
        new = self.s.ensure_tuner("r")
        self.assertIsNot(old, new)
        self.s.release_tuner("recording", "r", old)
        self.s.update_tuner_claim("recording", "r", old, "active", FakeProcess())
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(self.s.tuner_claims[new]["state"], "starting")

    def test_shutdown_closes_admission_and_retains_claim_until_cleanup(self):
        old = self.start()
        it = self.recording()
        self.s.start_recording(it)
        self.s.begin_shutdown()
        self.assertTrue(self.s.recs[it["id"]]["halt"])
        self.assertEqual(self.s.tuners_in_use(), 2)
        with self.assertRaises(self.s.Cancelled):
            self.start("7.1")
        self.assertIsNone(self.s.ensure_tuner("new-recording"))
        self.s.stop_stream("5.1", expected=old)
        self.assertEqual(self.s.tuners_in_use(), 1)


class DVRJobTests(unittest.TestCase):
    setUp = LifecycleTests.setUp
    finish_jobs = LifecycleTests.finish_jobs
    launch_job = LifecycleTests.launch_job
    join = LifecycleTests.join
    wait = LifecycleTests.wait
    pause = LifecycleTests.pause
    recording = TunerReservationTests.recording

    def test_cancelled_scheduler_selection_cannot_start(self):
        it = self.recording()
        self.s.dvr_cancel(it["id"])
        self.s.start_recording(it)
        self.s.threading.Thread.assert_not_called()
        self.s.drive_problem.assert_not_called()
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_scheduler_revalidates_changed_selection(self):
        it = self.recording()
        it["start"] = time.time() - 1
        start = self.s.start_recording

        def changed(item, **kwargs):
            item["guide"] = "7.1"  # selected airing superseded before startup
            start(item, **kwargs)

        with patch.object(self.s, "start_recording", side_effect=changed):
            self.s.dvr_scheduler_once()
        self.s.threading.Thread.assert_not_called()
        self.assertEqual(it["status"], "scheduled")
        self.assertFalse(self.s.dvr_jobs)

    def paused_start(self, it):
        entered, release = self.pause()

        def storage_check():
            entered.set()
            self.wait(release)
            return self.s.drive_problem.return_value

        self.s.drive_problem.side_effect = storage_check
        job = self.launch_job(lambda: self.s.start_recording(it))
        self.wait(entered)
        return job, release

    def test_cancel_during_storage_check_releases_job_without_tuner(self):
        it = self.recording()
        job, release = self.paused_start(it)
        self.s.dvr_cancel(it["id"])
        release.set()
        self.join(job)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_deleted_series_cancels_pending_job(self):
        it = self.recording()
        it["rule"] = "rule"
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        job, release = self.paused_start(it)
        self.s.series_delete("rule")
        release.set()
        self.join(job)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)
        self.assertNotIn(it, self.s.dvr["items"])

    def test_disabled_series_cancels_pending_job(self):
        it = self.recording()
        it["rule"] = "rule"
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        self.s.series_scan = Mock()
        job, release = self.paused_start(it)
        self.s.series_toggle("rule")
        release.set()
        self.join(job)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)

    def test_duplicate_scheduler_pass_cannot_start_second_worker(self):
        it = self.recording()
        it["start"] = time.time() - 1
        job, release = self.paused_start(it)
        owner = self.s.dvr_jobs[it["id"]]
        self.s.dvr_scheduler_once()
        self.assertIs(self.s.dvr_jobs[it["id"]], owner)
        release.set()
        self.join(job)
        self.s.threading.Thread.assert_called_once()
        self.s.threading.Thread.return_value.start.assert_called_once()
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_deadline_expiring_during_startup_prevents_worker(self):
        it = self.recording()
        job, release = self.paused_start(it)
        it["end"] = time.time() - 1
        release.set()
        self.join(job)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_superseded_job_cannot_overwrite_new_plan_on_storage_failure(self):
        it = self.recording()
        job, release = self.paused_start(it)
        it["guide"] = "7.1"
        self.s.drive_problem.return_value = "irrelevant failure"
        release.set()
        self.join(job)
        self.assertEqual(it["status"], "scheduled")
        self.assertEqual(it["guide"], "7.1")
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)

    def test_thread_start_failure_releases_job_and_scheduler_continues(self):
        it = self.recording()
        it["start"] = time.time() - 1
        other = dict(it, id="other", guide="7.1")
        self.s.dvr["items"].append(other)
        self.s.threading.Thread.return_value.start.side_effect = [RuntimeError("thread failed"), None]
        self.s.dvr_scheduler_once()
        self.assertEqual(it["status"], "failed")
        self.assertEqual(other["status"], "recording")
        self.assertNotIn(it["id"], self.s.dvr_jobs)
        self.assertIn(other["id"], self.s.dvr_jobs)
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_unexpected_job_exception_does_not_skip_next_job(self):
        it = self.recording()
        it["start"] = time.time() - 1
        self.s.dvr["items"].append(dict(it, id="other"))
        with patch.object(self.s, "start_recording", side_effect=[OSError("injected"), None]) as start:
            self.s.dvr_scheduler_once()
        self.assertEqual(start.call_count, 2)

    def test_series_deleted_after_tuner_claim_prevents_thread_start(self):
        it = self.recording()
        it["rule"] = "rule"
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        def saved(rollback=False):
            if self.s.dvr["series"]:
                self.s.series_delete("rule")
        self.s.dvr_save.side_effect = saved
        self.s.start_recording(it)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)
        self.assertFalse(self.s.recs)
        self.assertNotIn(it, self.s.dvr["items"])
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_resume_recording_survives_deleted_series_rule(self):
        it = self.recording()
        it.update(status="recording", rule="deleted", started=123)
        self.s.start_recording(it, resume=True)
        self.s.threading.Thread.assert_called_once()
        self.assertEqual(it["started"], 123)
        self.assertTrue(self.s.dvr_jobs[it["id"]]["resume"])

    def test_persisted_cancellation_cannot_be_resumed(self):
        it = self.recording()
        it.update(status="recording", cancel_requested=True)
        self.s.start_recording(it, resume=True)
        self.s.threading.Thread.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_deleting_series_keeps_launched_recording_running(self):
        it = self.recording()
        it["rule"] = "rule"
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        self.s.start_recording(it)
        owner = self.s.dvr_jobs[it["id"]]
        owner["launched"] = True
        self.s.series_delete("rule")
        self.assertFalse(owner["stop"])
        self.assertFalse(owner["cancelled"])
        with self.s.dvr_lock:
            self.assertTrue(self.s.recording_job_valid(it, owner))
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_extension_during_pending_admission_preserves_owner(self):
        it = self.recording()
        it["start"] = time.time() - 1
        end = it["end"]
        job, release = self.paused_start(it)
        owner = self.s.dvr_jobs[it["id"]]
        self.s.dvr_extend(it["id"], 1)
        release.set()
        self.join(job)
        self.assertIs(self.s.dvr_jobs[it["id"]], owner)
        self.assertEqual(it["end"], end + 60)
        self.s.threading.Thread.assert_called_once()

    def test_cancelled_episode_cannot_be_rebooked_by_stale_series_scan(self):
        it = self.recording()
        now = time.time()
        it.update(rule="rule", title="Show", sub="Episode", desc="", ps=now, pe=now + 120)
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        entered, release = self.pause()
        lineup = self.s.get_lineup.return_value
        def lookup():
            entered.set()
            self.wait(release)
            return lineup
        self.s.get_lineup.side_effect = lookup
        job = self.launch_job(lambda: self.s.dvr_record({
            "guide": it["guide"], "rule": "rule", "t": "Show", "st": "Episode", "ps": now, "pe": now + 120}))
        self.wait(entered)
        self.s.dvr_cancel(it["id"])
        release.set()
        self.join(job, ValueError)
        self.assertFalse(self.s.dvr["items"])


class ProcessLifecycleTests(unittest.TestCase):
    setUp = LifecycleTests.setUp
    finish_jobs = LifecycleTests.finish_jobs
    launch_job = LifecycleTests.launch_job
    join = LifecycleTests.join
    wait = LifecycleTests.wait
    pause = LifecycleTests.pause
    start = LifecycleTests.start

    def clock(self):
        tick = [0]
        def advance():
            tick[0] += 0.25
            return tick[0]
        return patch.object(self.s.time, "monotonic", side_effect=advance)

    def sigkill(self):
        return patch.object(self.s.signal, "SIGKILL", 9, create=True)

    def test_graceful_termination_confirms_and_reaps(self):
        proc = FakeProcess()
        with self.sigkill(), patch.object(self.s.os, "killpg", create=True,
                side_effect=lambda pid, sig: setattr(proc, "returncode", -sig)) as send:
            self.assertTrue(self.real_kill(proc))
        send.assert_called_once_with(proc.pid, self.s.signal.SIGTERM)
        self.assertTrue(self.s.process_exited(proc))

    def test_timeout_escalates_to_sigkill(self):
        proc = FakeProcess()
        def send(pid, sig):
            if sig == 9:
                proc.returncode = -9
        with self.sigkill(), self.clock(), patch.object(self.s.os, "killpg", create=True, side_effect=send) as signals:
            self.assertTrue(self.real_kill(proc, wait=1))
        self.assertEqual([c.args[1] for c in signals.call_args_list], [self.s.signal.SIGTERM, 9])

    def test_unconfirmed_exit_is_failure_with_bounded_waits(self):
        proc = FakeProcess()
        with self.sigkill(), self.clock(), patch.object(self.s.os, "killpg", create=True) as send:
            self.assertFalse(self.real_kill(proc, wait=1))
        self.assertEqual(send.call_count, 2)
        self.assertIsNone(proc.poll())

    def test_signal_error_still_attempts_force_and_confirms_exit(self):
        proc = FakeProcess()
        def send(pid, sig):
            if sig != 9:
                raise PermissionError("injected signal failure")
            proc.returncode = -9
        with self.sigkill(), self.clock(), patch.object(self.s.os, "killpg", create=True, side_effect=send):
            self.assertTrue(self.real_kill(proc, wait=0))

    def test_already_exited_child_is_reaped_without_signalling(self):
        proc = FakeProcess()
        proc.returncode = 0
        proc.wait = Mock(return_value=0)
        with patch.object(self.s.os, "killpg", create=True) as send:
            self.assertTrue(self.real_kill(proc))
        send.assert_not_called()
        proc.wait.assert_called_once_with(timeout=0)

    def test_missing_process_signal_requires_exit_confirmation(self):
        proc = FakeProcess()
        with self.sigkill(), self.clock(), patch.object(self.s.os, "killpg", create=True, side_effect=ProcessLookupError):
            self.assertFalse(self.real_kill(proc, wait=0))

    def test_wait_error_does_not_confirm_exit(self):
        proc = FakeProcess()
        proc.wait = Mock(side_effect=OSError("injected wait failure"))
        with self.sigkill(), patch.object(self.s.os, "killpg", create=True):
            self.assertFalse(self.real_kill(proc, wait=0))

    def test_reap_failure_after_observed_exit_never_signals_the_pid(self):
        proc = FakeProcess()
        proc.returncode = 0
        proc.wait = Mock(side_effect=OSError("reap failed"))
        with self.sigkill(), patch.object(self.s.os, "killpg", create=True) as send:
            self.assertFalse(self.real_kill(proc, wait=0))
        send.assert_not_called()

    def test_competing_stop_obeys_deadline(self):
        proc = FakeProcess()
        guard = proc._rooftoptv_stop_lock = threading.Lock()
        guard.acquire()
        try:
            with patch.object(self.s.os, "killpg", create=True) as send:
                self.assertFalse(self.real_kill(proc, deadline=0))
            send.assert_not_called()
        finally:
            guard.release()

    def test_shutdown_deadline_shortens_an_existing_stop(self):
        proc = FakeProcess()
        original_wait = proc.wait
        def waiting(timeout=None):
            self.s.shutdown_deadline = 1.5
            return original_wait(timeout)
        proc.wait = waiting
        def send(pid, sig):
            if sig == 9:
                proc.returncode = -9
        with self.sigkill(), self.clock(), patch.object(self.s.os, "killpg", create=True, side_effect=send) as signals:
            self.assertTrue(self.real_kill(proc, wait=15))
        self.assertEqual(signals.call_count, 2)

    def test_live_files_survive_until_writer_exit_then_cleanup_recovers(self):
        s = self.start()
        marker = Path(s["dir"]) / "segment.ts"
        marker.write_text("partial")
        self.kill.side_effect = None
        self.assertFalse(self.s.stop_stream("5.1", expected=s))
        self.assertTrue(marker.exists())
        self.assertIn(s["generation"], self.s.retiring_streams)
        self.assertEqual(self.s.tuners_in_use(), 1)
        s["proc"].returncode = -9
        self.s.reap_once()
        self.assertFalse(Path(s["dir"]).exists())
        self.assertFalse(self.s.retiring_streams)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_post_spawn_log_failure_keeps_process_owned(self):
        log = Mock()
        log.__enter__ = Mock(return_value=log)
        log.__exit__ = Mock(side_effect=OSError("log close failed"))
        self.kill.side_effect = None
        with patch("builtins.open", return_value=log):
            with self.assertRaises(OSError):
                self.start()
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertTrue(self.s.retiring_streams)
        self.processes[0].returncode = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_failed_retirement_cannot_release_replacement_generation(self):
        old = self.start()
        self.kill.side_effect = None
        self.s.stop_stream("5.1", expected=old)
        new = self.start(sid="new")
        self.assertFalse(self.s.stop_stream("5.1", expected=old))
        old["proc"].returncode = -9
        self.s.reap_once()
        self.assertTrue(self.s.stop_stream("5.1", expected=old))
        self.assertIs(self.s.streams["5.1"], new)
        self.assertTrue(Path(new["dir"]).exists())
        self.assertEqual(self.s.tuners_in_use(), 1)

    def test_unexpected_live_exit_releases_tuner_and_allows_replacement(self):
        self.s.cfg["tuners"] = 1
        old = self.start()
        old["proc"].returncode = 1
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)
        new = self.start()
        self.assertIsNot(new["claim"], old["claim"])

    def test_shutdown_with_live_and_recording_preserves_restart_state(self):
        live = self.start()
        it = {"id": "shutdown-rec", "guide": "7.1", "status": "scheduled", "end": time.time() + 120}
        self.s.dvr["items"].append(it)
        r = self.s.claim_recording_job(it)
        r["claim"] = self.s.claim_tuner("recording", it["id"])
        proc = r["proc"] = FakeProcess()
        r["launched"] = True
        it["status"] = "recording"
        self.s.recs[it["id"]] = r
        self.s.update_tuner_claim("recording", it["id"], r["claim"], "active", proc)
        entered, release = self.pause()
        def worker():
            entered.set()
            self.wait(release)
            self.s.cleanup_recording(it, r)
        job = self.launch_job(worker)
        self.wait(entered)
        def stopped(p, *args, **kwargs):
            p.returncode = -15
            if p is proc:
                release.set()
        self.kill.side_effect = stopped
        self.assertTrue(self.s.shutdown_processes(timeout=2))
        self.join(job)
        self.assertTrue(self.s.shutting_down)
        self.assertIsNotNone(live["proc"].poll())
        self.assertIsNotNone(proc.poll())
        self.assertEqual(it["status"], "recording")
        self.assertEqual(self.s.tuners_in_use(), 0)
        with self.assertRaises(self.s.Cancelled):
            self.start("9.1")

    def test_shutdown_cannot_report_success_for_running_child(self):
        s = self.start()
        self.kill.side_effect = None
        with self.sigkill():
            self.assertFalse(self.s.shutdown_processes(timeout=0.1))
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertTrue(Path(s["dir"]).exists())

    def test_shutdown_stops_exports_and_blocks_queued_exports(self):
        proc = FakeProcess()
        self.s.exports["export"] = {"proc": proc, "cancel": False}
        self.assertTrue(self.s.shutdown_processes(timeout=1))
        self.assertTrue(self.s.exports["export"]["cancel"])
        self.assertIsNotNone(proc.poll())
        with self.assertRaises(self.s.Cancelled):
            self.s.export_start("export")
        self.s.export_run({"id": "queued"}, {"cancel": False})
        self.popen.assert_not_called()

    def test_shutdown_dispatch_failure_still_attempts_child_termination(self):
        s = self.start()
        self.s.threading = SimpleNamespace(Thread=Mock(side_effect=RuntimeError("thread failed")), Lock=threading.Lock)
        with self.sigkill():
            self.assertFalse(self.s.shutdown_processes(timeout=0.1))
        self.assertIsNotNone(s["proc"].poll())

    def test_shutdown_dvr_lock_failure_is_bounded_and_reported(self):
        self.s.dvr_lock = SimpleNamespace(acquire=Mock(return_value=False), release=Mock())
        with self.clock():
            self.assertFalse(self.s.shutdown_processes(timeout=1))
        self.assertTrue(self.s.shutting_down)
        self.s.dvr_lock.release.assert_not_called()

    def test_server_bind_failure_stops_previously_started_children(self):
        s = self.start()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(self.s.os, "makedirs"))
            stack.enter_context(patch.object(self.s.os, "listdir", return_value=[]))
            stack.enter_context(patch.object(self.s, "drive_problem", return_value=None))
            stack.enter_context(patch.object(self.s, "dvr_load"))
            stack.enter_context(patch.object(self.s.signal, "signal"))
            for name in ("series_worker", "reaper", "guide_worker", "dvr_scheduler"):
                stack.enter_context(patch.object(self.s, name, return_value=None))
            stack.enter_context(patch.object(self.s, "BoundedHTTPServer", side_effect=OSError("bind failed")))
            with self.assertRaisesRegex(OSError, "bind failed"):
                self.s.main()
        self.assertIsNotNone(s["proc"].poll())
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_export_cancel_retains_files_when_exit_is_unconfirmed(self):
        it = {"id": "export", "status": "done"}
        proc = FakeProcess()
        job = {"proc": proc, "cancel": False}
        self.s.dvr["items"].append(it)
        self.s.exports[it["id"]] = job
        self.kill.side_effect = None
        with patch.object(self.s.os, "remove") as remove:
            with self.assertRaises(RuntimeError):
                self.s.export_remove(it["id"])
            remove.assert_not_called()
            self.assertIs(self.s.exports[it["id"]], job)
            proc.returncode = -9
            self.s.export_remove(it["id"])
            self.assertEqual(remove.call_count, 2)
        self.assertFalse(self.s.exports)

    def test_export_communication_error_stops_child(self):
        it = {"id": "export", "status": "done"}
        job = {"state": "queued", "proc": None, "cancel": False}
        proc = FakeProcess()
        proc.communicate = Mock(side_effect=OSError("pipe failed"))
        self.popen.side_effect = None
        self.popen.return_value = proc
        self.s.exports[it["id"]] = job
        with patch.object(self.s.os, "remove"):
            self.s.export_run(it, job)
        self.assertIsNotNone(proc.poll())
        self.assertIsNone(job["proc"])
        self.assertEqual(job["state"], "failed")

    def test_export_spawn_failure_is_reported_without_a_phantom_process(self):
        job = {"state": "queued", "proc": None, "cancel": False}
        self.popen.side_effect = OSError("spawn failed")
        self.s.export_run({"id": "export"}, job)
        self.assertEqual(job["state"], "failed")
        self.assertIsNone(job["proc"])
        self.assertIn("spawn failed", job["note"])

    def test_alias_unlink_failure_does_not_skip_process_cleanup(self):
        s = self.start()
        alias = self.s.stream_dir("5.1")
        realpath, unlink = self.s.os.path.realpath, self.s.os.unlink
        def resolved(path):
            return s["dir"] if path == alias else realpath(path)
        def unlinked(path, *args, **kwargs):
            if path == alias:
                raise PermissionError("alias locked")
            return unlink(path, *args, **kwargs)
        with patch.object(self.s.os.path, "islink", return_value=True), \
                patch.object(self.s.os.path, "realpath", side_effect=resolved), \
                patch.object(self.s.os, "unlink", side_effect=unlinked):
            self.assertFalse(self.s.stop_stream("5.1", expected=s))
        self.assertIsNotNone(s["proc"].poll())
        self.assertEqual(self.s.tuners_in_use(), 0)

    @unittest.skipIf(os.name == "nt", "real POSIX process groups require Linux")
    def test_real_isolated_child_graceful_and_forced_exit(self):
        for ignore in (False, True):
            with self.subTest(ignore_sigterm=ignore):
                script = "import signal\n"
                if ignore:
                    script += "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                script += "print('ready', flush=True)\nsignal.pause()\n"
                proc = REAL_POPEN([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, start_new_session=True)
                try:
                    import select
                    self.assertTrue(select.select([proc.stdout], [], [], 5)[0], "child readiness timed out")
                    self.assertEqual(proc.stdout.readline().strip(), "ready")
                    self.assertTrue(self.real_kill(proc, wait=0.1))
                    self.assertIsNotNone(proc.returncode)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=2)
                    proc.stdout.close()
                    proc.stderr.close()


class TestHarnessTests(unittest.TestCase):
    def test_series_failed_check_exits_nonzero(self):
        tree = ast.parse((ROOT / "tools/test/series_test.py").read_text())
        check = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "ok")
        source = 'import sys\nfails = 0\n' + ast.unparse(check)
        source += '\nok(False, "injected failure")\n' + ast.unparse(tree.body[-1])
        result = subprocess.run([sys.executable, "-c", source], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL injected failure", result.stdout)

    def test_export_failed_check_exits_nonzero(self):
        tree = ast.parse((ROOT / "tools/test/export_test.py").read_text())
        check = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "check")
        source = ast.unparse(check) + '\ncheck(False, "injected failure")\n'
        result = subprocess.run([sys.executable, "-c", source], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AssertionError", result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node required for the existing UI harness exit check")
    def test_ui_failed_check_exits_nonzero(self):
        source = (ROOT / "tools/test/ui.js").read_text()
        prefix = source.split("(async () => {")[0].replace("require('playwright')", "({})")
        trailer = source[source.index("  console.log(fails ?"):]
        # Exercise the actual check helper and completion path without Playwright/browser work.
        for body in ('ok(false, "injected failure");', 'throw new Error("injected failure");'):
            with self.subTest(body=body):
                script = prefix + '(async () => {\n' + body + '\n' + trailer
                result = subprocess.run([shutil.which("node"), "-e", script], text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("injected failure", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
