"""Real FFmpeg relay shutdown regression using generated media and loopback HTTP.

No tuner or installed configuration changes. Requires Linux and FFmpeg.
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == 'posix' and shutil.which('ffmpeg'), 'POSIX process groups and FFmpeg required')
class CaptureTests(unittest.TestCase):
    def test_group_interrupt_retains_published_recording_playlist(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as temporary:
            root = Path(temporary)
            media = root/'source.ts'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '24',
                            '-c:v', 'mpeg2video', '-g', '10', '-c:a', 'mp2', '-f', 'mpegts', str(media)],
                           check=True, timeout=30)
            class Source(http.server.BaseHTTPRequestHandler):
                def do_GET(handler):
                    handler.send_response(200)
                    handler.end_headers()
                    try:
                        with media.open('rb') as f:
                            while True:
                                chunk = f.read(188*64)
                                if not chunk:
                                    break
                                handler.wfile.write(chunk)
                                handler.wfile.flush()
                                time.sleep(.15)
                    except (ConnectionError, BrokenPipeError):
                        pass
                def log_message(self, *args):
                    pass
            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Source)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            worker = os.environ.get('CAPTURE_WORKER', str(ROOT/'server/capture.py'))
            command = ['ffmpeg', '-hide_banner', '-v', 'error', '-nostdin', '-i',
                       'http://127.0.0.1:%d/media' % server.server_port, '-map', '0', '-c', 'copy',
                       '-f', 'hls', '-hls_time', '1', '-hls_list_size', '0', '-hls_playlist_type', 'event',
                       '-hls_flags', 'independent_segments+temp_file', str(root/'index.m3u8')]
            proc = subprocess.Popen([sys.executable, worker, json.dumps({'command': command, 'tuner': '127.0.0.1'})],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            try:
                deadline = time.monotonic()+20
                while time.monotonic() < deadline:
                    try:
                        before = (root/'index.m3u8').read_text()
                    except FileNotFoundError:
                        before = ''
                    if before.count('#EXTINF:') >= 3:
                        break
                    self.assertIsNone(proc.poll(), proc.communicate() if proc.poll() is not None else '')
                    time.sleep(.1)
                self.assertGreaterEqual(before.count('#EXTINF:'), 3)
                os.killpg(proc.pid, signal.SIGINT)
                stdout, stderr = proc.communicate(timeout=20)
                self.assertEqual(proc.returncode, 0, stderr.decode())
                after = (root/'index.m3u8').read_text()
                self.assertGreaterEqual(after.count('#EXTINF:'), before.count('#EXTINF:'), after)
                self.assertIn('#EXT-X-ENDLIST', after)
                decoded = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(root/'index.m3u8'), '-t', '2', '-f', 'null', '-'],
                                         capture_output=True, timeout=20)
                self.assertEqual(decoded.returncode, 0, decoded.stderr.decode())
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.communicate(timeout=5)
                server.shutdown()
                server.server_close()
                thread.join(5)


if __name__ == '__main__':
    unittest.main()
