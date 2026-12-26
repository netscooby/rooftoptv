"""Real FFmpeg startup/fallback on disposable loopback MPEG-TS; no tuner/service."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == 'posix' and shutil.which('ffmpeg'), 'requires POSIX process groups and FFmpeg')
class StartupMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='rooftoptv-startup-fixture-')
        cls.root = Path(cls.temp.name)
        cls.media = cls.root / 'source.ts'
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x240:rate=30', '-f', 'lavfi', '-i',
                        'sine=frequency=440:sample_rate=48000', '-t', '12',
                        '-c:v', 'mpeg2video', '-g', '15', '-c:a', 'ac3',
                        '-f', 'mpegts', str(cls.media)], check=True, timeout=30)
        data = cls.media.read_bytes()
        class Source(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp2t')
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), Source)
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join(5)
        cls.temp.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(self.work.cleanup)
        spec = importlib.util.spec_from_file_location('startup_media_runtime', ROOT / 'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(Path(self.work.name) / 'config.json')):
            spec.loader.exec_module(self.s)
        self.s.cfg.update(hls_dir=self.work.name, tuner_host='127.0.0.1', use_vaapi=False,
                          playback_rendition_limit=0, tuners=1, fast_start=True)
        self.url = 'http://127.0.0.1:%d/source.ts' % self.http.server_port
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.object(self.s, 'get_lineup', return_value=[
            {'guide': '1.1', 'name': 'Synthetic', 'url': self.url}]))
        original = self.s.build_ffmpeg
        self.commands = []
        self.fail_fast = False
        def command(*args, **kwargs):
            cmd = original(*args, **kwargs)
            policy = kwargs.get('startup_policy')
            if self.fail_fast and policy and policy['mode'] == 'fast':
                cmd[cmd.index('-vf') + 1] = 'rooftoptv_missing_fixture_filter'
            # Keep a finite synthetic input alive through the normal 300 ms
            # readiness health check, like a broadcast arriving in real time.
            cmd[cmd.index('-i'):cmd.index('-i')] = ['-re']
            self.commands.append(cmd)
            return cmd
        self.patches.enter_context(patch.object(self.s, 'build_ffmpeg', side_effect=command))
        self.addCleanup(self.stop)

    def stop(self):
        for source in list(self.s.streams.values()):
            self.assertTrue(self.s.stop_stream(source['key'], 'synthetic fixture cleanup', expected=source))
        for source in list(self.s.retiring_streams.values()):
            self.assertTrue(self.s.cleanup_stream(source, 'synthetic fixture retirement'))
        self.assertEqual(self.s.tuners_in_use(), 0)

    def verify_output(self, source):
        self.assertTrue(source['ready'])
        self.assertIsNone(source['proc'].poll())
        playlist = Path(source['dir']) / 'index.m3u8'
        segment = next(line for line in playlist.read_text().splitlines() if line and not line.startswith('#'))
        result = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json',
                                 str(playlist.parent / segment)], capture_output=True, check=True, timeout=10)
        self.assertEqual([s['codec_name'] for s in json.loads(result.stdout)['streams']], ['h264', 'aac'])
        decoded = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(playlist.parent / segment),
                                   '-f', 'null', '-'], capture_output=True, timeout=15)
        self.assertEqual(decoded.returncode, 0, decoded.stderr)
        self.assertEqual(decoded.stderr, b'')

    def test_real_fast_capture(self):
        source = self.s.start_stream('1.1', sid='fixture', ip='127.0.0.1')
        self.assertEqual(source['startup_policy']['mode'], 'fast')
        self.assertEqual(len(self.commands), 1)
        self.verify_output(source)

    def test_real_failed_fast_capture_recovers_with_compatible_analysis(self):
        self.fail_fast = True
        source = self.s.start_stream('1.1', sid='fixture', ip='127.0.0.1')
        self.assertEqual(source['startup_policy'], {'mode': 'compatible', 'analysis_seconds': None, 'fallback': True})
        self.assertEqual(len(self.commands), 2)
        self.assertIn('-analyzeduration', self.commands[0])
        self.assertNotIn('-analyzeduration', self.commands[1])
        self.assertTrue(source['capture_policy']['captions'])
        self.verify_output(source)

    def test_real_timed_out_fast_child_is_stopped_before_compatible_recovery(self):
        wait_ready = self.s.wait_ready
        old = []
        def readiness(source, timeout):
            if not old:
                old.append(source['proc'])
                until = time.monotonic() + 5
                children = Path('/proc/%d/task/%d/children' % (old[0].pid, old[0].pid))
                while time.monotonic() < until and not children.read_text().strip():
                    time.sleep(.02)
                self.assertTrue(children.read_text().strip(), 'fixture encoder did not spawn')
                return False  # simulate the existing readiness window expiring
            self.assertTrue(self.s.process_exited(old[0]))
            return wait_ready(source, timeout)
        with patch.object(self.s, 'wait_ready', side_effect=readiness):
            source = self.s.start_stream('1.1', sid='fixture', ip='127.0.0.1')
        self.assertTrue(source['startup_policy']['fallback'])
        self.assertEqual(len(self.commands), 2)
        self.verify_output(source)


if __name__ == '__main__':
    unittest.main()
