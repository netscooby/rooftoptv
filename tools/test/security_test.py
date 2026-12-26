"""Adversarial tests against real handlers and disposable HTTP fixtures only.

Never points at a tuner, installed service, or physical client.
"""
import errno
import base64
import http.client
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


class SecurityTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tools/test/.work').mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root/'config.json'
        self.config.write_text(json.dumps({'state_file': str(self.root/'dvr.json'), 'recordings_dir': str(self.root/'recordings')}))
        (self.root/'recordings').mkdir()
        spec = importlib.util.spec_from_file_location('security_server', ROOT/'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.config)):
            spec.loader.exec_module(self.s)
        # Handlers may schedule a restart after sending the HTTP response. Keep
        # timers mocked until all handler threads have closed, even on failure.
        restart_timer = patch.object(self.s.threading, 'Timer')
        self.restart_timer = restart_timer.start()
        self.addCleanup(restart_timer.stop)
        self.server = self.s.BoundedHTTPServer(('127.0.0.1', 0), self.s.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.authority = '127.0.0.1:%d' % self.server.server_port

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def request(self, path='/api/config', body=None, headers=None, method='POST', with_headers=False):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            return (response.status, data, dict(response.getheaders())) if with_headers else (response.status, data)
        finally:
            connection.close()

    def admin_header(self, password='fixture admin password'):
        return {'Authorization': 'Basic ' + base64.b64encode(('admin:' + password).encode()).decode()}

    def test_commercial_playback_read_does_not_require_admin_or_create_activity(self):
        self.s.admin_access.set_password('fixture admin password')
        directory = self.root/'recordings'/'fixture'
        directory.mkdir()
        (directory/'seg_00000.ts').write_bytes(b'fixture')
        (directory/'index.m3u8').write_text('#EXTM3U\n#EXTINF:12,\nseg_00000.ts\n#EXT-X-ENDLIST\n')
        queue = self.s.commercials.Queue(lambda:self.s.cfg, lambda:{}, lambda:False)
        self.addCleanup(queue.close)
        self.s.commercial_queue = queue
        self.s.commercials.atomic(queue.root/'fixture.json', dict(schema_version=1,
            source=self.s.commercials.playlist(directory)[2], generated=1,
            duration_seconds=12, recommended_markers=[dict(start=3, end=8)]))
        with patch.object(self.s, 'commercial_catalog', return_value={'fixture':dict(directory=str(directory))}):
            code, body = self.request('/api/dvr/commercials/fixture', method='GET')
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)['markers'][0]['end'], 8)
        self.assertEqual(queue.jobs, {})
        self.assertEqual(self.s.playbacks, {})
        self.assertEqual(self.request('/api/commercials', method='GET')[0], 401)

    def test_optional_admin_page_and_direct_apis_require_password(self):
        self.s.admin_access.set_password('fixture admin password')
        before = self.config.read_bytes()
        code, body, headers = self.request('/config.html', method='GET', with_headers=True)
        self.assertEqual(code, 401)
        self.assertIn('Basic realm=', headers['WWW-Authenticate'])
        self.assertEqual(headers['Cache-Control'], 'no-store')
        for path, method in (('/api/config', 'GET'), ('/api/config', 'POST'), ('/api/restart', 'POST'),
                             ('/api/recording-folder/check', 'POST'), ('/api/recording-folder/prepare', 'POST'),
                             ('/api/admin/password', 'POST'), ('/api/commercials', 'GET'), ('/api/commercials', 'POST'),
                             ('/api/hdhr/lineup', 'GET'), ('/api/hdhr/monitor', 'GET'),
                             ('/api/hdhr/scan', 'GET'), ('/api/hdhr/scan', 'POST'), ('/api/hdhr/stop', 'POST'),
                             ('/api/hdhr/alignment/start', 'POST'), ('/api/hdhr/alignment/ping', 'POST'),
                             ('/api/hdhr/alignment/stop', 'POST')):
            self.assertEqual(self.request(path, '{}', method=method)[0], 401, path)
        self.assertEqual(self.request('/api/config', '{}', self.admin_header('wrong'))[0], 401)
        self.assertEqual(self.config.read_bytes(), before)
        auth = self.admin_header()
        self.assertEqual(self.request('/config.html', headers=auth, method='GET')[0], 200)
        code, body = self.request('/api/config', headers=auth, method='GET')
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)['admin_password_enabled'])
        record = json.loads(Path(self.s.admin_access.path).read_text())
        self.assertNotIn(record['hash'].encode(), body)
        self.assertEqual(self.request('/api/config', '{"client_back_buffer_s":17}', auth)[0], 200)
        self.assertEqual(self.request('/api/info', method='GET')[0], 200)
        self.assertEqual(self.request('/api/dvr', method='GET')[0], 200)
        self.assertEqual(self.request('/api/commercials', headers=auth, method='GET')[0], 200)

    def test_hdhr_endpoints_forward_selection_and_owner_without_files(self):
        fixture = {'token': 'synthetic', 'running': False, 'rows': []}
        with patch.object(self.s.hdhr_tools, 'start', return_value=fixture) as start, \
                patch.object(self.s.hdhr_tools, 'view', return_value=fixture) as view, \
                patch.object(self.s.hdhr_tools, 'cancel', return_value=fixture) as cancel, \
                patch.object(self.s.hdhr_tools, 'lineup', return_value=[]) as lineup, \
                patch.object(self.s.hdhr_tools, 'tuners', return_value={'tuners': []}) as tuners:
            code, raw = self.request('/api/hdhr/scan', json.dumps({'channels':['1.1'], 'workers':2}))
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(raw), fixture)
            start.assert_called_once_with({'channels':['1.1'], 'workers':2})
            self.assertEqual(self.request('/api/hdhr/scan', headers={'X-RooftopTV-Scan-Token':'synthetic'}, method='GET')[0], 200)
            view.assert_called_with('synthetic')
            self.assertEqual(self.request('/api/hdhr/stop', json.dumps({'token':'synthetic'}))[0], 200)
            cancel.assert_called_once_with('synthetic')
            self.assertEqual(self.request('/api/hdhr/lineup', method='GET')[0], 200)
            self.assertEqual(self.request('/api/hdhr/monitor', method='GET')[0], 200)
            lineup.assert_called_once_with()
            tuners.assert_called_once_with()

    def test_alignment_routes_and_cross_site_rejection(self):
        token = 'a' * 32
        for action, method in [('start', 'start'), ('ping', 'ping'), ('stop', 'stop')]:
            with self.subTest(action=action), patch.object(self.s.antenna_alignment, method, return_value={'running': True}) as call:
                body = {'token': token, 'channel': '1.1'} if action == 'start' else {'token': token}
                url = '/api/hdhr/alignment/' + action
                self.assertEqual(self.request(url, json.dumps(body), {'Origin': 'https://cross-site.invalid'})[0], 403)
                call.assert_not_called()
                self.assertEqual(self.request(url, json.dumps(body), {'Content-Type': 'application/json'})[0], 200)
                call.assert_called_once_with(body if action == 'start' else token)

    def test_optional_admin_set_later_change_and_old_password_rejected(self):
        first, second = 'fixture first password', 'fixture second password'
        self.assertFalse(self.s.config_view()['admin_password_enabled'])
        before = self.config.read_bytes()
        self.assertEqual(self.request('/api/admin/password', json.dumps({'password': first, 'confirm': 'other'}))[0], 400)
        self.assertFalse(Path(self.s.admin_access.path).exists())
        self.assertEqual(self.request('/api/admin/password', json.dumps({'password': first, 'confirm': first}))[0], 200)
        self.assertEqual(self.request('/api/config', method='GET')[0], 401)
        self.assertEqual(self.request('/api/config', headers=self.admin_header(first), method='GET')[0], 200)
        body = json.dumps({'password': second, 'confirm': second})
        self.assertEqual(self.request('/api/admin/password', body)[0], 401)
        self.assertEqual(self.request('/api/admin/password', body, self.admin_header(first))[0], 200)
        self.assertEqual(self.request('/api/config', headers=self.admin_header(first), method='GET')[0], 401)
        self.assertEqual(self.request('/api/config', headers=self.admin_header(second), method='GET')[0], 200)
        self.assertEqual(self.config.read_bytes(), before)

    def test_optional_admin_preserves_origin_and_folder_privilege_boundaries(self):
        self.s.admin_access.set_password('fixture admin password')
        auth = self.admin_header()
        self.assertEqual(self.request('/api/config', '{}', {**auth, 'Origin': 'http://attacker.invalid'})[0], 403)
        self.assertEqual(self.request('/api/config', '{}', {**auth, 'Host': 'attacker.invalid'})[0], 403)
        self.assertEqual(self.request('/api/recording-folder/prepare', '{}', auth)[0], 403)
        scheduled = threading.Event()
        with patch.dict(self.s.os.environ, INVOCATION_ID='fixture'), patch.object(self.s.threading, 'Timer') as timer:
            timer.return_value.start.side_effect = scheduled.set
            self.assertEqual(self.request('/api/restart')[0], 401)
            timer.assert_not_called()
            restart_code, restart_body = self.request('/api/restart', headers=auth)
            self.assertEqual(restart_code, 200)
            self.assertEqual(json.loads(restart_body)['boot_id'], self.s.BOOT_ID)
            self.assertEqual(json.loads(self.request('/api/info', method='GET')[1])['boot_id'], self.s.BOOT_ID)
            self.assertTrue(scheduled.wait(5), 'restart was not scheduled after the response')
            timer.assert_called_once()
            timer.return_value.start.assert_called_once()

    def test_optional_admin_invalid_storage_fails_closed_without_blocking_viewing(self):
        path = Path(self.s.admin_access.path)
        path.write_text('{'); path.chmod(0o600)
        self.assertEqual(self.request('/config.html', method='GET')[0], 503)
        self.assertEqual(self.request('/api/config', '{}')[0], 503)
        self.assertEqual(self.request('/api/admin/password', '{}')[0], 503)
        self.assertEqual(self.request('/api/info', method='GET')[0], 200)

    def test_cross_site_body_and_bodyless_actions_cannot_mutate(self):
        before = self.config.read_bytes()
        for origin in ('http://attacker.invalid', 'null', 'http://localhost:1'):
            for path, body in (('/api/config', '{"client_back_buffer_s":17}'), ('/api/restart', None), ('/api/stop/5.1', None)):
                with self.subTest(origin=origin, path=path):
                    self.assertEqual(self.request(path, body, {'Origin': origin, 'Content-Type': 'text/plain'})[0], 403)
        self.assertEqual(self.request(headers={'Sec-Fetch-Site': 'cross-site'})[0], 403)
        self.assertEqual(self.config.read_bytes(), before)

    def test_native_same_origin_and_explicit_proxy_aliases_work(self):
        for headers in ({}, {'Origin': 'http://'+self.authority, 'Sec-Fetch-Site': 'same-origin'}):
            self.assertEqual(self.request(body='{"client_back_buffer_s":17}', headers=headers)[0], 200)
        self.s.cfg['allowed_hosts'] = ['tv.example.test']
        self.assertEqual(self.request(body='{}', headers={'Host': 'tv.example.test:8108', 'Origin': 'https://tv.example.test:8108'})[0], 200)
        self.assertEqual(self.request(body='{}', headers={'Host': 'tv.example.test:8108', 'Origin': 'https://evil.test'})[0], 403)
        self.s.cfg['allowed_hosts'] = ['TV.EXAMPLE.TEST']
        self.assertEqual(self.request(body='{}', headers={'Host': 'TV.EXAMPLE.TEST:8108', 'Origin': 'https://tv.example.test:8108'})[0], 200)

    def test_host_is_independent_of_origin_and_cannot_be_rebound(self):
        for host in ('attacker.invalid', '127.0.0.1.attacker.invalid', 'localhost@evil.test', 'localhost:99999', 'localhost/evil', 'localhost?evil'):
            self.assertEqual(self.request(method='GET', headers={'Host': host})[0], 403, host)
        self.assertEqual(self.request(headers={'Host': 'evil.test', 'Origin': 'http://evil.test'})[0], 403)
        with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=3) as sock:
            sock.sendall(b'GET /api/info HTTP/1.0\r\nHost: localhost\r\nHost: evil.test\r\n\r\n')
            self.assertIn(b'403', sock.recv(2048))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux interface discovery')
    def test_denied_interface_discovery_preserves_host_validation(self):
        self.s._local_hosts = None
        self.s.cfg['allowed_hosts'] = ['tv.example.test']
        with patch.object(self.s.socket, 'if_nameindex', side_effect=OSError('Synthetic discovery denial')), \
                patch.object(self.s.media_security, 'addresses', return_value=['192.0.2.50']):
            self.assertEqual(self.request('/api/info', method='GET')[0], 200)
            self.assertTrue(self.s.valid_host('192.0.2.50:8108'))
            self.assertEqual(self.request('/api/info', method='GET', headers={'Host':'tv.example.test'})[0], 200)
            self.assertEqual(self.request('/api/info', method='GET', headers={'Host':'attacker.invalid'})[0], 403)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux interface discovery')
    def test_denied_discovery_socket_retains_loopback_and_explicit_hosts(self):
        self.s._local_hosts = None
        self.s.cfg['allowed_hosts'] = ['tv.example.test']
        with patch.object(self.s.socket, 'socket', side_effect=OSError('Synthetic socket denial')), \
                patch.object(self.s.media_security, 'addresses', side_effect=OSError('Synthetic resolution denial')):
            self.assertTrue(self.s.valid_host('localhost:8108'))
            self.assertTrue(self.s.valid_host('127.0.0.1:8108'))
            self.assertTrue(self.s.valid_host('tv.example.test'))
            self.assertFalse(self.s.valid_host('attacker.invalid'))

    def test_body_limits_framing_and_json_types(self):
        before = self.config.read_bytes()
        for body in ('[]', 'null', '"text"', '{', '{"tuners":NaN}', '{"tuners":Infinity}', '{"tuners":1e9999}'):
            self.assertEqual(self.request(body=body)[0], 400, body)
        for length in ('-1', '65537', '999999999999999999999'):
            self.assertEqual(self.request(headers={'Content-Length': length})[0], 413)
        self.assertEqual(self.request(headers={'Transfer-Encoding': 'chunked'})[0], 400)
        self.assertEqual(self.config.read_bytes(), before)

    def test_nonfinite_and_out_of_range_progress_preserves_dvr(self):
        self.s.dvr['items'] = [{'id': 'clip', 'status': 'done', 'pos': 0}]
        self.s.dvr_save()
        before = (self.root/'dvr.json').read_bytes()
        for pos in ('Infinity', '-Infinity', 'NaN', '1e999', '-1', '43201', 'bad'):
            self.assertEqual(self.request('/api/rping/clip?pos='+pos)[0], 400, pos)
        self.assertEqual((self.root/'dvr.json').read_bytes(), before)
        self.assertEqual(self.request('/api/rping/clip?pos=43200')[0], 200)

    def test_scheduling_bounds_before_library_mutation(self):
        with patch.object(self.s, 'get_lineup', return_value=[{'guide': '5.1', 'name': 'Fixture'}]):
            for field in ('ps', 'pe', 'post'):
                for value in ('Infinity', 'NaN', '-1', '1e999', True):
                    body = {'guide': '5.1', field: value}
                    with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                        self.s.dvr_record(body)
            self.assertEqual(self.s.dvr['items'], [])

    def test_disk_full_and_replace_failure_preserve_config_and_running_values(self):
        before = self.config.read_bytes()
        def broken(value, f, **kwargs):
            f.write('{"partial":')
            raise OSError(errno.ENOSPC, 'fixture disk full')
        for target, failure in ((self.s.json, 'dump'), (self.s.os, 'replace')):
            side = broken if failure == 'dump' else OSError(errno.ENOSPC, 'fixture replace failure')
            with patch.object(target, failure, side_effect=side):
                self.assertEqual(self.s.config_save({'client_back_buffer_s': 17})[1], 500)
            self.assertEqual(self.config.read_bytes(), before)
            self.assertEqual(self.s.cfg['client_back_buffer_s'], 0)
            self.assertFalse(list(self.root.glob('.config-*')))

    def test_legacy_poison_repaired_without_losing_library_or_media(self):
        clip = self.root/'recordings/clip'
        clip.mkdir()
        (clip/'seg_0.ts').write_bytes(b'keep recording')
        item = {'id': 'clip', 'status': 'done', 'pos': math.inf, 'start': 1, 'end': 2,
                'ps': 1, 'pe': 2, 'guide': '2.1', 'name': 'Fixture channel', 'title': 'Fixture program'}
        (self.root/'dvr.json').write_text(json.dumps({'items': [item], 'series': [{'id': 'rule', 'tkey': 'fixture', 'skip': []}]}))
        self.s.dvr_load()
        saved = json.loads((self.root/'dvr.json').read_text(), parse_constant=lambda value: self.fail(value))
        self.assertEqual(saved['items'][0]['pos'], 0)
        self.assertEqual(saved['series'][0]['id'], 'rule')
        self.assertEqual((clip/'seg_0.ts').read_bytes(), b'keep recording')

    def test_untrusted_nextgen_path_never_executes(self):
        with patch.object(self.s.subprocess, 'run') as run:
            for path in (str(self.root), '/tmp', '/usr/bin', '/opt/rooftoptv-nextgen/../../tmp'):
                self.assertEqual(self.s.config_save({'nextgen_tools_dir': path})[1], 400)
            run.assert_not_called()

    def test_export_queue_is_bounded(self):
        self.s.dvr['items'] = [{'id': 'clip', 'status': 'done'}]
        self.s.exports.update({str(n): {'state': 'queued'} for n in range(4)})
        with patch.object(self.s.threading, 'Thread') as thread:
            with self.assertRaisesRegex(RuntimeError, 'queue is full'):
                self.s.export_start('clip')
            thread.assert_not_called()

    @unittest.skipUnless(os.name == 'posix' and hasattr(os, 'getuid') and os.getuid() == 0, 'root-owned POSIX trust fixture')
    def test_nextgen_checks_libraries_drivers_and_writable_ancestors(self):
        base = self.root/'tools'
        (base/'lib/dri').mkdir(parents=True)
        for name in ('ffmpeg', 'ffprobe'):
            (base/name).write_text('fixture, never executed')
            (base/name).chmod(0o755)
        library = base/'lib/dri/driver.so'
        library.write_bytes(b'fixture')
        security = self.s.media_security
        with patch.object(security, 'TRUSTED_TOOL_ROOTS', (base,)):
            self.assertEqual(security.trusted_tools(str(base)), base)
            for path in (base, base/'lib', library):
                old = path.stat().st_mode & 0o777
                path.chmod(old | 0o020)
                try:
                    with self.assertRaises(ValueError):
                        security.trusted_tools(str(base))
                finally:
                    path.chmod(old)
            os.chown(library, 65534, 65534)
            with self.assertRaises(ValueError):
                security.trusted_tools(str(base))

    def test_worker_saturation_returns_503_and_recovers(self):
        for _ in range(64):
            self.assertTrue(self.server.workers.acquire(False))
        try:
            # Rejection happens before reading: do not race an unread request
            # against close (some kernels reset instead of delivering the 503).
            with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=3) as sock:
                self.assertIn(b'503', sock.recv(2048))
        finally:
            for _ in range(64):
                self.server.workers.release()
        self.assertEqual(self.request('/api/info', method='GET')[0], 200)

    def test_partial_body_timeout_releases_worker(self):
        class ShortRead(self.s.Handler):
            def setup(handler):
                super().setup()
                handler.connection.settimeout(.1)
        server = self.s.BoundedHTTPServer(('127.0.0.1', 0), ShortRead)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with socket.create_connection(('127.0.0.1', server.server_port), timeout=3) as sock:
                sock.sendall(b'POST /api/config HTTP/1.0\r\nHost: localhost\r\nContent-Length: 10\r\n\r\n{')
                self.assertIn(b'408', sock.recv(2048))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_nextgen_rejects_loader_path_separators_and_expansions(self):
        for path in ('/opt/rooftoptv-nextgen/tools:', '/opt/rooftoptv-nextgen/$ORIGIN', '/opt/rooftoptv-nextgen/line\nbreak'):
            with self.assertRaisesRegex(ValueError, 'loader separators'):
                self.s.media_security.trusted_tools(path)

    def test_export_thread_failure_does_not_occupy_queue_slot(self):
        self.s.dvr['items'] = [{'id': 'clip', 'status': 'done'}]
        with patch.object(self.s, 'disk_info', return_value={'free': 100*10**9}), \
                patch.object(self.s.threading, 'Thread', return_value=Mock(start=Mock(side_effect=RuntimeError('fixture')))):
            with self.assertRaisesRegex(RuntimeError, 'Could not start'):
                self.s.export_start('clip')
        self.assertEqual(self.s.exports['clip']['state'], 'failed')
        for _ in range(self.s.MAX_EXPORTS):
            self.assertTrue(self.s.export_slots.acquire(False))
        self.assertFalse(self.s.export_slots.acquire(False))
        for _ in range(self.s.MAX_EXPORTS):
            self.s.export_slots.release()

    def test_cancel_storm_cannot_create_unbounded_waiting_export_threads(self):
        threads = []
        real_thread = threading.Thread
        def create(*args, **kwargs):
            thread = real_thread(*args, **kwargs)
            threads.append(thread)
            return thread
        self.s.dvr['items'] = [{'id': 'clip'+str(i), 'status': 'done'} for i in range(5)]
        self.s.export_gate.acquire()
        try:
            with patch.object(self.s, 'disk_info', return_value={'free': 100*10**9}), \
                    patch.object(self.s.threading, 'Thread', side_effect=create):
                for i in range(4):
                    self.s.export_start('clip'+str(i))
                    self.s.export_remove('clip'+str(i))
                self.assertEqual(self.s.exports, {})
                with self.assertRaisesRegex(RuntimeError, 'queue is full'):
                    self.s.export_start('clip4')
                self.assertEqual(len(threads), 4)
        finally:
            self.s.export_gate.release()
            for thread in threads:
                thread.join(5)
                self.assertFalse(thread.is_alive())
        for _ in range(self.s.MAX_EXPORTS):
            self.assertTrue(self.s.export_slots.acquire(False))
        for _ in range(self.s.MAX_EXPORTS):
            self.s.export_slots.release()

    def test_deterministic_malformed_input_fuzz_does_not_corrupt_config(self):
        rng = random.Random(20261209)
        before = self.config.read_bytes()
        for _ in range(100):
            body = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 128)))
            self.assertEqual(self.request(body=body)[0], 400)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.request('/api/info', method='GET')[0], 200)

    def test_verified_device_alias_uses_configured_host_without_alias_dns(self):
        security = self.s.media_security
        seen = []
        class Source(self.s.Handler):
            def do_GET(handler):
                seen.append(handler.path)
                body = json.dumps({'DeviceID': 'A1B2C3D4'}).encode() if handler.path == '/discover.json' else b'tuner bytes'
                handler.send_response(200); handler.end_headers(); handler.wfile.write(body)
        source = self.s.ThreadingHTTPServer(('127.0.0.1', 0), Source)
        thread = threading.Thread(target=source.serve_forever, daemon=True); thread.start()
        try:
            port = source.server_port
            original = socket.getaddrinfo
            def resolve(host, *args, **kwargs):
                if host != '127.0.0.1':
                    raise AssertionError('unexpected DNS lookup: ' + host)
                return original(host, *args, **kwargs)
            url = 'http://hdhr-a1b2c3d4.local:%d/auto/v4.1?duration=2&x=a%%2Fb' % port
            with patch.object(security.socket, 'getaddrinfo', side_effect=resolve):
                with security.open_source(url, '127.0.0.1:%d' % port) as response:
                    self.assertEqual(response.read(), b'tuner bytes')
            self.assertEqual(seen, ['/discover.json', '/auto/v4.1?duration=2&x=a%2Fb'])
            with self.assertRaises(ValueError):
                security.open_source(url.replace('a1b2c3d4', '12345678'), '127.0.0.1:%d' % port)
            self.assertEqual(seen[-1], '/discover.json')
        finally:
            source.shutdown(); source.server_close(); thread.join(5)

    def test_stream_rewrite_preserves_scheme_port_path_query_and_rejects_wrong_device(self):
        security = self.s.media_security
        with patch.object(security, 'addresses', side_effect=AssertionError('no DNS for verified identity')):
            self.assertEqual(security.rewrite_tuner_source(
                'https://HDHR-A1B2C3D4.local:5004/auto/v4.1?x=a%2Fb&duration=2', '192.0.2.10:8080', 'A1B2C3D4'),
                'https://192.0.2.10:5004/auto/v4.1?x=a%2Fb&duration=2')
            self.assertEqual(security.rewrite_tuner_source('http://192.0.2.10/auto/v1', '192.0.2.10:8080'),
                             'http://192.0.2.10/auto/v1')
            with self.assertRaises(ValueError):
                security.rewrite_tuner_source('http://hdhr-12345678.local:5004/auto/v1', '192.0.2.10', 'A1B2C3D4')

    def test_http_only_tuner_aliases_redirects_and_destination_pinning(self):
        security = self.s.media_security
        for url in ('file:///etc/passwd', 'concat:http://localhost', 'ftp://localhost/a', 'http://user:pass@localhost/', 'http://localhost/#fragment', 'http://localhost/\nfile'):
            with self.assertRaises(ValueError):
                security.source_url(url)
        observed = []
        class Source(self.s.Handler):
            def do_GET(handler):
                observed.append(handler.path)
                if handler.path.startswith('/redirect'):
                    handler.send_response(302)
                    handler.send_header('Location', {'/redirect-file': 'file:///etc/passwd', '/redirect-other': 'http://127.0.0.2:1/private'}.get(handler.path, '/media'))
                    handler.end_headers()
                else:
                    handler.send_response(200)
                    handler.end_headers()
                    handler.wfile.write(b'tuner bytes')
        source = self.s.ThreadingHTTPServer(('127.0.0.1', 0), Source)
        worker = threading.Thread(target=source.serve_forever, daemon=True)
        worker.start()
        try:
            base = 'http://127.0.0.1:%d' % source.server_port
            for suffix in ('/media', '/redirect-good'):
                with security.open_source(base+suffix, 'localhost') as response:
                    self.assertEqual(response.read(), b'tuner bytes')
            for suffix in ('/redirect-file', '/redirect-other'):
                with self.assertRaises((ValueError, urllib.error.HTTPError)):
                    security.open_source(base+suffix, '127.0.0.1')
            with self.assertRaises(ValueError):
                security.open_source('http://127.0.0.2:1/private', '127.0.0.1')
            self.assertNotIn('/private', observed)
        finally:
            source.shutdown()
            source.server_close()
            worker.join(5)


if __name__ == '__main__':
    unittest.main()
