"""Isolated checks for memory-investigation tools; no app or production service is contacted."""
from collections import Counter, deque
from http.client import HTTPConnection, RemoteDisconnected
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

from heap_census import census
from network_fault_proxy import FaultProxy
from playback_fixture import Handler


class MemoryToolsTest(unittest.TestCase):
    def test_default_fixture_has_no_expiry(self):
        handler = Handler.__new__(Handler)
        handler.server = SimpleNamespace(viewer_ttl=0, viewers={'old': 'lease'})
        handler.expire_viewers()
        self.assertEqual(handler.server.viewers, {'old': 'lease'})

    def test_optional_fixture_expiry_keeps_only_current_lease(self):
        handler = Handler.__new__(Handler)
        handler.server = SimpleNamespace(viewer_ttl=45, lock=threading.Lock(), viewers={'old': 'l1', 'new': 'l2'},
                                         viewer_last_seen={'old': time.monotonic() - 46, 'new': time.monotonic(), 'gone': 0})
        handler.expire_viewers()
        self.assertEqual(handler.server.viewers, {'new': 'l2'})
        self.assertEqual(set(handler.server.viewer_last_seen), {'new'})

    def proxy(self, mode='online'):
        server = ThreadingHTTPServer(('127.0.0.1', 0), FaultProxy)
        server.daemon_threads = True
        server.mode = mode
        server.started = time.monotonic() - 80
        server.segments = [('#EXTINF:2.000000,', f'index{i}.ts') for i in range(40)]
        server.upstream = 1
        server.back_buffer = 60
        server.hang_seconds = .12
        server.lock = threading.Lock()
        server.active = server.peak = 0
        server.counters = Counter()
        server.events = deque(maxlen=20000)
        server.transitions = []
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def request(self, server, path):
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=2)
        try:
            connection.request('GET', path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_rolling_playlist_is_bounded_and_wraps_with_discontinuity(self):
        server = self.proxy()
        status, body = self.request(server, '/phone-video.m3u8')
        lines = body.decode().splitlines()
        self.assertEqual(status, 200)
        self.assertEqual(sum(line.startswith('#EXTINF:') for line in lines), 30)
        self.assertNotIn('#EXT-X-ENDLIST', lines)
        self.assertIn('#EXT-X-DISCONTINUITY', lines)
        self.assertTrue(any('synthetic_sequence=' in line for line in lines))

    def test_http_failure_and_control_bypass(self):
        server = self.proxy('http503')
        status, body = self.request(server, '/api/watch/8.1')
        self.assertEqual(status, 503)
        self.assertIn('outage', json.loads(body)['error'])
        self.assertEqual(self.request(server, '/__fault?mode=online')[0], 200)
        self.assertEqual(server.mode, 'online')

    def test_transport_disconnect_is_not_an_http_error(self):
        server = self.proxy('disconnect')
        with self.assertRaises((RemoteDisconnected, ConnectionResetError)):
            self.request(server, '/api/watch/8.1')

    def test_old_hung_socket_stays_hung_after_restoration(self):
        server = self.proxy('hang')
        result = []
        started = time.monotonic()
        worker = threading.Thread(target=lambda: result.append(self.request(server, '/api/watch/8.1')))
        worker.start()
        end = time.monotonic() + 1
        while server.active == 0 and time.monotonic() < end:
            time.sleep(.001)
        self.request(server, '/__fault?mode=online')
        worker.join(2)
        self.assertEqual(result[0][0], 503)
        self.assertGreaterEqual(time.monotonic() - started, .1)
        self.assertEqual(server.active, 0)

    def test_hprof_census_counts_known_instances_and_byte_payload(self):
        def record(tag, payload):
            return struct.pack('>BII', tag, 0, len(payload)) + payload
        u4 = lambda value: struct.pack('>I', value)
        header = b'JAVA PROFILE 1.0.2\0' + u4(4) + bytes(8)
        string = record(1, u4(1) + b'com.test.Example')
        loaded = record(2, u4(1) + u4(0x100) + u4(0) + u4(1))
        class_dump = b'\x20' + u4(0x100) + u4(0) + bytes(24) + u4(16) + bytes(6)
        instance = b'\x21' + u4(0x400) + u4(0) + u4(0x100) + u4(0)
        array = b'\x23' + u4(0x800) + u4(0) + u4(3) + b'\x08abc'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'known.hprof'
            path.write_bytes(header + string + loaded + record(0x1c, class_dump + instance + array))
            result = census(path)
        self.assertEqual(result['top_instance_counts'][0]['class'], 'com.test.Example')
        self.assertEqual(result['top_instance_counts'][0]['count'], 1)
        self.assertEqual(result['primitive_array_payload_bytes'][8], 3)


if __name__ == '__main__':
    unittest.main()
