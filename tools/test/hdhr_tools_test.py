"""RooftopTV diagnostic tool fixtures; synthetic data/loopback only, no real tuner."""

import contextlib
import csv
import importlib.util
import io
import http.server
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'tools/hdhr'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


common = load('hdhr_common', TOOLS / 'hdhr_common.py')
with patch.dict(sys.modules, {'hdhr_common': common}):
    scan = load('hdhr_scan_fixture', TOOLS / 'hdhr_signal_scan.py')
    monitor = load('hdhr_monitor_fixture', TOOLS / 'hdhr_tuner_monitor.py')


def args(*extra):
    return scan.arguments(['fixture.invalid', '--dwell', '0.08', '--interval', '0.02',
                           '--timeout', '0.3', '--retry-attempts', '1', *extra])


def job(number='1.1', nextgen=False, drm=False):
    return scan.Job(dict(GuideNumber=number, GuideName='Fixture', VideoCodec='HEVC' if nextgen else 'MPEG2', DRM=drm))


class FakeDevice:
    def __init__(self):
        self.info = dict(ModelNumber='HDFX-4K', FriendlyName='Fixture', TunerCount=4)
        self.busy = set()

    def summary(self):
        return {i: 'busy' if i in self.busy else 'not in use' for i in range(4)}

    def status(self, index, timeout=None):
        return {'Virtual Channel': '1.1 Fixture', 'Signal Strength': '80%', 'Signal Quality': '75%',
                'Symbol Quality': '100%', 'Modulation Lock': '8vsb'}


class SchedulerTests(unittest.TestCase):
    def run_scan(self, jobs, measure, device=None, options=None, output=None):
        device = device or FakeDevice()
        scanner = scan.Scanner(device, jobs, range(4), {0, 1}, options or args(), output)
        with patch.object(scan, 'measure', side_effect=measure), patch.object(scanner.stopped, 'wait', return_value=False), \
                contextlib.redirect_stderr(io.StringIO()):
            rows = scanner.run()
        return scanner, rows

    def good(self, device, current, tuner, options, scanner):
        row = current.blank()
        row.update(tuner=tuner, signal_status='good', signal_quality_pct=80, status='ok',
                   transport_status='ok', bytes_received=188, samples=1)
        return row

    def test_phases_do_not_overlap_and_nextgen_retry_are_serial(self):
        jobs = [job(f'{i}.1') for i in range(1, 9)] + [job('101.1', True), job('102.1', True)]
        guard = threading.Lock()
        active = [0]
        maximum = [0]
        calls = []
        def measure(device, current, tuner, options, scanner):
            with guard:
                active[0] += 1
                maximum[0] = max(maximum[0], active[0])
                calls.append((current.number, tuner, current.attempts, active[0]))
                if current.nextgen:
                    self.assertEqual(active[0], 1)
                    self.assertIn(tuner, {0, 1})
            time.sleep(0.02)
            row = self.good(device, current, tuner, options, scanner)
            if current.number == '1.1' and current.attempts == 1:
                row.update(status='failed', transport_status='failed', device_error='807', error='807 No Video Data')
            with guard:
                active[0] -= 1
            return row
        _, rows = self.run_scan(jobs, measure)
        self.assertGreater(maximum[0], 1)
        self.assertLessEqual(maximum[0], 4)
        self.assertTrue(all(int(number.split('.')[0]) < 100 for number, *_ in calls[:8]))
        self.assertEqual([number for number, *_ in calls[8:10]], ['101.1', '102.1'])
        self.assertEqual(calls[-1][0], '1.1')
        self.assertEqual(calls[-1][3], 1)
        self.assertEqual(rows[0]['phase'], 'retry')
        self.assertEqual(rows[0]['first_error'], '807 No Video Data')

    def test_worker_cap(self):
        current = [0]
        maximum = [0]
        lock = threading.Lock()
        def measure(*values):
            with lock:
                current[0] += 1
                maximum[0] = max(maximum[0], current[0])
            time.sleep(0.015)
            row = self.good(*values)
            with lock:
                current[0] -= 1
            return row
        self.run_scan([job(str(i)) for i in range(10)], measure, options=args('--workers', '2'))
        self.assertEqual(maximum[0], 2)

    def test_806_does_not_remove_capable_tuner(self):
        calls = []
        def measure(device, current, tuner, options, scanner):
            calls.append(tuner)
            row = self.good(device, current, tuner, options, scanner)
            if current.attempts == 1:
                row.update(status='failed', transport_status='failed', error='806 Tune Failed', device_error='806')
            return row
        scanner, rows = self.run_scan([job('101.1', True)], measure)
        self.assertEqual(calls, [0, 0])
        self.assertEqual(scanner.nextgen, {0, 1})
        self.assertEqual(rows[0]['transport_status'], 'ok')

    def test_occupied_nextgen_tuners_are_never_replaced_by_atsc1_only_tuners(self):
        device = FakeDevice()
        device.busy = {0, 1}
        with patch.object(scan, 'measure') as measure:
            _, rows = self.run_scan([job('101.1', True)], measure, device)
        measure.assert_not_called()
        self.assertIn('no free capable tuner', rows[0]['status'])

    def test_tuner_becoming_busy_is_rechecked(self):
        device = FakeDevice()
        device.busy = {0}
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        with patch.object(scan, 'measure') as measure:
            self.assertFalse(scanner.attempt(scanner.jobs[0], 0, 'atsc1'))
        measure.assert_not_called()
        self.assertEqual(scanner.jobs[0].attempts, 0)

    def test_retry_limits_and_drm(self):
        for quality, drm, expected in [('good', False, 4), ('weak', False, 2), ('good', True, 1)]:
            def measure(device, current, tuner, options, scanner):
                row = self.good(device, current, tuner, options, scanner)
                row.update(transport_status='failed', status='failed', signal_status=quality, error='fixture')
                return row
            _, rows = self.run_scan([job(drm=drm)], measure, options=args('--retry-attempts', '3'))
            self.assertEqual(rows[0]['attempts'], expected)

    def test_busy_transport_retires_tuner_without_forced_release(self):
        device = FakeDevice()
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        def measure(*values):
            row = values[1].blank()
            row.update(status='busy', transport_status='busy', error='804 Tuner In Use', device_error='804')
            return row
        with patch.object(scan, 'measure', side_effect=measure), patch.object(scanner.stopped, 'wait'), \
                contextlib.redirect_stderr(io.StringIO()):
            scanner.attempt(scanner.jobs[0], 0, 'atsc1')
        self.assertNotIn(0, scanner.available(range(4)))

    def test_partial_csv_survives_cancellation_and_is_one_row_per_channel(self):
        work = ROOT / 'tools/test/.work/hdhr-fixtures'
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            output = Path(directory) / 'report.csv'
            def measure(device, current, tuner, options, scanner):
                row = self.good(device, current, tuner, options, scanner)
                scanner.cancel()
                return row
            _, rows = self.run_scan([job('1.1'), job('2.1')], measure,
                                    options=args('--workers', '1'), output=output)
            with output.open(newline='', encoding='utf-8') as stream:
                stored = list(csv.DictReader(stream))
            self.assertEqual(len(stored), 2)
            self.assertEqual(stored[0]['transport_status'], 'ok')
            self.assertEqual(stored[1]['status'], 'cancelled')
            self.assertEqual(list(Path(directory).glob('.report.csv.*')), [])


class StreamTests(unittest.TestCase):
    def device(self, early_eof=False, blocked=False):
        device = FakeDevice()
        shutdown = threading.Event()
        device.stream_target = lambda *args: ('http', 80, '/fixture')
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read1(self, count):
                if early_eof:
                    value, self.read1 = b'x', lambda count: b''
                    return value
                if blocked:
                    shutdown.wait(2)
                    return b''
                time.sleep(0.002)
                return b'' if shutdown.is_set() else b'x' * 188
        def open_response(*args, **kwargs):
            kwargs['on_socket'](SimpleNamespace(shutdown=lambda flags: shutdown.set()))
            return Response()
        device.open = open_response
        return device, shutdown

    def test_early_eof_is_failure_not_ok(self):
        device, shutdown = self.device(early_eof=True)
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        row = scan.measure(device, scanner.jobs[0], 0, args(), scanner)
        self.assertEqual(row['transport_status'], 'failed')
        self.assertIn('stream ended', row['error'])
        self.assertEqual(row['bytes_received'], 1)
        self.assertFalse(scanner.streams)

    def test_healthy_stream_reaches_dwell_and_is_closed(self):
        device, shutdown = self.device()
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        row = scan.measure(device, scanner.jobs[0], 0, args(), scanner)
        self.assertEqual(row['transport_status'], 'ok')
        self.assertGreater(row['bytes_received'], 0)
        self.assertTrue(shutdown.is_set())
        self.assertFalse(scanner.streams)

    def test_deadline_closes_blocked_start(self):
        device, shutdown = self.device(blocked=True)
        options = args('--attempt-timeout', '0.2')
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, options)
        start = time.monotonic()
        row = scan.measure(device, scanner.jobs[0], 0, options, scanner)
        self.assertIn('deadline', row['error'])
        self.assertLess(time.monotonic() - start, 1)
        self.assertTrue(shutdown.is_set())
        self.assertFalse(scanner.streams)

    def test_cancellation_closes_owned_socket(self):
        device, shutdown = self.device(blocked=True)
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        timer = threading.Timer(0.05, scanner.cancel)
        timer.start()
        try:
            row = scan.measure(device, scanner.jobs[0], 0, args(), scanner)
        finally:
            timer.join()
        self.assertEqual(row['error'], 'cancelled')
        self.assertTrue(shutdown.is_set())
        self.assertFalse(scanner.streams)

    def test_unconfirmed_cleanup_aborts_instead_of_reusing_tuner(self):
        device, shutdown = self.device()
        scanner = scan.Scanner(device, [job()], range(4), {0, 1}, args())
        original = scan.Stream.close
        def unconfirmed(stream):
            original(stream)
            return False
        with patch.object(scan.Stream, 'close', unconfirmed):
            row = scan.measure(device, scanner.jobs[0], 0, args(), scanner)
        self.assertTrue(scanner.fatal)
        self.assertTrue(scanner.stopped.is_set())
        self.assertIn('cleanup unconfirmed', row['error'])


class MonitorTests(unittest.TestCase):
    def test_partial_failure_retains_only_that_row_and_recovers(self):
        device = FakeDevice()
        snapshot = monitor.Snapshot(device)
        snapshot.poll()
        old = snapshot.rows[0]
        original = device.status
        def status(index, timeout=None):
            if index == 0:
                raise OSError('fixture unavailable')
            return {'Virtual Channel': '2.1 Updated'}
        device.status = status
        snapshot.poll()
        self.assertIs(snapshot.rows[0], old)
        self.assertIn('STALE', snapshot.state(0))
        self.assertEqual(snapshot.rows[1]['Virtual Channel'], '2.1 Updated')
        device.status = original
        snapshot.poll()
        self.assertFalse(snapshot.errors)

    def test_initial_outage_retries_on_next_poll(self):
        device = FakeDevice()
        snapshot = monitor.Snapshot(device)
        with patch.object(device, 'summary', side_effect=OSError('offline')), \
                patch.object(device, 'status', side_effect=OSError('offline')):
            snapshot.poll()
        self.assertIn('NO RESPONSE', snapshot.state(0))
        snapshot.poll()
        self.assertFalse(snapshot.errors)
        self.assertEqual(snapshot.summary_error, '')

    def test_compact_layout_keeps_owner_and_metrics_visible(self):
        snapshot = monitor.Snapshot(FakeDevice())
        snapshot.poll()
        lines = monitor.render(snapshot, width=79)
        self.assertTrue(any('owner' in line for line in lines))
        self.assertTrue(any('symbol' in line for line in lines))
        self.assertTrue(all(len(line) < 80 for line in lines))

    def test_device_text_has_no_terminal_escape(self):
        rows = common.parse_rows('<tr><td>Channel</td><td>7.1\x1b[31m Station</td></tr>')
        self.assertNotIn('\x1b', rows['Channel'])

    def test_plain_count_mode_has_no_ansi(self):
        device = FakeDevice()
        device.discover = lambda: device.info
        with patch.object(monitor, 'Device', return_value=device), patch.object(monitor.time, 'sleep'), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(monitor.main(['fixture', '--count', '2']), 0)
        self.assertEqual(output.getvalue().count('Fixture at fixture'), 2)
        self.assertNotIn('\x1b', output.getvalue())


class ValidationTests(unittest.TestCase):
    def test_bad_numeric_inputs(self):
        for option, value in [('--workers','0'), ('--workers','-1'), ('--dwell','nan'),
                              ('--interval','0'), ('--timeout','inf'), ('--retry-attempts','-1')]:
            with self.subTest(option=option), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                scan.arguments(['fixture', option, value])

    def test_url_credentials_paths_and_protocols_rejected(self):
        for host in ['http://user:secret@host', 'file:///etc/passwd', 'http://host/path',
                     'http://host/?token=x', 'http://host/#fragment', 'http://host\nHeader:x']:
            with self.subTest(host=host), self.assertRaises(ValueError):
                common.Device(host)

    def device(self):
        with patch.object(common, 'addresses', return_value=['192.0.2.1']):
            device = common.Device('192.0.2.1')
        device.info = {'DeviceID':'A1B2C3D4'}
        return device

    def test_matching_device_alias_uses_selected_destination(self):
        device = self.device()
        target = device.stream_target(dict(GuideNumber='7.1', URL='http://hdhr-a1b2c3d4.local:5004/auto/v7.1'), 1)
        self.assertEqual(target, ('http',5004,'/tuner1/v7.1'))

    def test_off_device_and_unsafe_stream_urls_are_rejected(self):
        device = self.device()
        for url in ['http://192.0.2.2:5004/auto/v7.1', 'http://hdhr-deadbeef.local:5004/auto/v7.1',
                    'http://user:secret@192.0.2.1:5004/auto/v7.1',
                    'http://192.0.2.1:5004/auto/v7.1?token=x', 'http://192.0.2.1:5004/other/v7.1']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                device.stream_target(dict(GuideNumber='7.1', URL=url), 0)

    def test_known_capability_and_explicit_override(self):
        self.assertEqual(scan.KNOWN_NEXTGEN['HDFX-4K'], {0,1})
        self.assertEqual(scan.arguments(['fixture','--nextgen-tuners','1,3']).nextgen_tuners, {1,3})
        self.assertEqual(scan.arguments(['fixture','--nextgen-tuners','none']).nextgen_tuners, set())


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.closed = threading.Event()
        self.requests = []
        owner = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                owner.requests.append(self.path)
                if self.path == '/redirect':
                    self.send_response(302)
                    self.send_header('Location', 'http://192.0.2.1/must-not-follow')
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                try:
                    if self.path == '/discover.json':
                        self.wfile.write(json.dumps(dict(FriendlyName='Fixture', DeviceAuth='synthetic-secret', TunerCount=1)).encode())
                    elif self.path == '/lineup.json':
                        self.wfile.write(json.dumps([dict(GuideNumber='2.1', GuideName='Fixture',
                            URL=f'http://127.0.0.1:{owner.server.server_port}/auto/v2.1')]).encode())
                    elif self.path == '/tuners.html':
                        self.wfile.write(b'<tr><td>Tuner 0 Channel</td><td>not in use</td></tr>')
                    elif self.path.startswith('/tuners.html?'):
                        self.wfile.write(b'<tr><td>Virtual Channel</td><td>1.1 Fixture</td></tr>'
                                         b'<tr><td>Signal Quality</td><td>80%</td></tr>')
                    elif self.path == '/tuner0/v1.1':
                        self.wfile.write(b'x')
                    elif self.path == '/tuner0/v2.1':
                        end = time.monotonic() + 3
                        while time.monotonic() < end:
                            self.wfile.write(b'x' * 1316)
                            self.wfile.flush()
                            time.sleep(0.003)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    if self.path.startswith('/tuner0/'):
                        owner.closed.set()
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)
        self.device = common.Device(f'127.0.0.1:{self.server.server_port}', 1)

    def cleanup(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def test_real_http_discovery_filters_auth_and_redirect_is_not_followed(self):
        self.device.discover()
        self.assertNotIn('DeviceAuth', self.device.info)
        self.assertNotIn('synthetic-secret', repr(self.device.info))
        with self.assertRaises(common.DeviceError):
            self.device.get('/redirect')
        self.assertEqual(self.requests, ['/discover.json', '/redirect'])

    def test_real_http_early_eof_is_failure(self):
        current = job('1.1')
        current.channel['URL'] = f'http://127.0.0.1:{self.server.server_port}/auto/v1.1'
        scanner = scan.Scanner(self.device, [current], [0], set(), args())
        row = scan.measure(self.device, current, 0, args(), scanner)
        self.assertEqual(row['transport_status'], 'failed')
        self.assertIn('stream ended', row['error'])

    def test_real_http_cancellation_releases_connection(self):
        current = job('2.1')
        current.channel['URL'] = f'http://127.0.0.1:{self.server.server_port}/auto/v2.1'
        scanner = scan.Scanner(self.device, [current], [0], set(), args('--dwell', '2'))
        timer = threading.Timer(0.1, scanner.cancel)
        timer.start()
        try:
            row = scan.measure(self.device, current, 0, scanner.args, scanner)
        finally:
            timer.join()
        self.assertEqual(row['error'], 'cancelled')
        self.assertFalse(scanner.streams)
        self.assertTrue(self.closed.wait(1))

    @unittest.skipUnless(os.name == 'posix', 'POSIX subprocess SIGINT fixture; Windows uses direct cancellation fixtures')
    def test_cli_sigint_preserves_report_and_exits_130(self):
        work = ROOT / 'tools/test/.work/hdhr-fixtures'
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            output = Path(directory) / 'cancelled.csv'
            process = subprocess.Popen([sys.executable, '-B', str(TOOLS/'hdhr_signal_scan.py'),
                f'127.0.0.1:{self.server.server_port}', '--workers', '1', '--dwell', '10',
                '--interval', '0.05', '--timeout', '1', '-o', str(output)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                end = time.monotonic() + 5
                while '/tuner0/v2.1' not in self.requests and process.poll() is None and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertIn('/tuner0/v2.1', self.requests)
                process.send_signal(signal.SIGINT)
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130, stderr.decode())
                with output.open(newline='', encoding='utf-8') as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['error'], 'cancelled')
                self.assertTrue(self.closed.wait(1))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)


if __name__ == '__main__':
    unittest.main()
