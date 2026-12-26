"""Synthetic web diagnostics lifecycle; no real tuner, files or deployment."""
import importlib.util
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('hdhr_web_fixture', ROOT / 'server/hdhr_web.py')
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


class Device:
    info = {'ModelNumber': 'HDFX-4K'}

    def discover(self):
        return self.info

    def lineup(self):
        return [{'GuideNumber': '1.1', 'GuideName': 'Synthetic One'},
                {'GuideNumber': '2.1', 'GuideName': 'Synthetic Two'}]

    def summary(self):
        return {0: 'not in use', 1: 'busy'}

    def status(self, index):
        return {'Virtual Channel': 'none', 'Signal Strength': '80%'}


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tools = web.Tools(lambda: 'fixture.invalid')
        self.device_patch = patch.object(self.tools, 'device', side_effect=Device)
        self.device_patch.start()
        self.addCleanup(self.device_patch.stop)

    def test_cancel_before_start_never_contacts_the_tuner(self):
        token = 'a' * 32
        self.tools.cancel(token)
        with patch.object(self.tools, 'device') as device:
            result = self.tools.start({'token': token, 'channels': ['1.1']})
        self.assertTrue(result['cancelled'])
        self.assertFalse(result['running'])
        device.assert_not_called()

    def test_cancel_during_slow_discovery_prevents_scanner_launch(self):
        entered, release = threading.Event(), threading.Event()
        device = Device()
        def discover():
            entered.set()
            self.assertTrue(release.wait(3))
            return device.info
        device.discover = discover
        token, results = 'b' * 32, []
        with patch.object(self.tools, 'device', return_value=device), patch.object(web.scan, 'Scanner') as scanner:
            start = threading.Thread(target=lambda: results.append(self.tools.start({'token':token, 'channels':['1.1']})))
            stop = threading.Thread(target=lambda: self.tools.cancel(token))
            start.start()
            self.assertTrue(entered.wait(1))
            stop.start()
            deadline = time.monotonic()+1
            while not self.tools.was_cancelled(token) and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertTrue(self.tools.was_cancelled(token))
            release.set(); start.join(3); stop.join(3)
            self.assertFalse(start.is_alive() or stop.is_alive())
            scanner.assert_not_called()
        self.assertTrue(results[0]['cancelled'])

    def test_selected_scan_is_memory_only_and_preserves_rows(self):
        def measure(device, job, tuner, args, scanner):
            self.assertIsNone(scanner.output)
            row = job.blank()
            row.update(transport_status='ok', status='ok', tuner=tuner)
            return row
        with patch.object(web.scan, 'measure', side_effect=measure):
            result = self.tools.start({'channels': ['2.1'], 'workers': 1})
            deadline = time.monotonic() + 3
            while self.tools.running and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertFalse(self.tools.running)
        result = self.tools.view(result['token'])
        self.assertEqual([r['channel'] for r in result['rows']], ['2.1'])
        self.assertEqual(result['rows'][0]['transport_status'], 'ok')
        self.assertEqual(result['rows'][0]['tuner'], 0)

    def test_duplicate_scan_and_wrong_owner_rejected_cancel_releases(self):
        entered, released = threading.Event(), threading.Event()
        def run(scanner):
            entered.set()
            scanner.stopped.wait(3)
            released.set()
        with patch.object(web.scan.Scanner, 'run', run):
            result = self.tools.start({'channels': ['1.1']})
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(ValueError, 'already running'):
                self.tools.start({'channels': ['1.1']})
            with self.assertRaisesRegex(ValueError, 'another page'):
                self.tools.view('wrong', stop=True)
            self.assertFalse(self.tools.scanner.stopped.is_set())
            self.tools.view(result['token'], stop=True)
            self.assertTrue(released.wait(1))

    def test_orphaned_scan_cancels(self):
        with patch.object(threading.Thread, 'start'):
            result = self.tools.start({'channels': ['1.1']})
        self.tools.last_poll = time.monotonic() - 31
        with patch.object(web.time, 'sleep'):
            self.tools.expire(result['token'])
        self.assertTrue(self.tools.scanner.stopped.is_set())

    def test_invalid_selection_and_workers(self):
        for body in ({'channels': []}, {'channels': ['8.1']}, {'channels': [None]},
                     {'channels': ['1.1'], 'workers': True}, {'channels': ['1.1'], 'workers': 5}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.tools.start(body)

    def test_monitor_retains_stale_values_and_recovers(self):
        first = self.tools.tuners()
        self.assertEqual(len(first['tuners']), 2)
        with patch.object(Device, 'status', side_effect=OSError('Synthetic outage')):
            stale = self.tools.tuners()
        self.assertIn('STALE', stale['tuners'][0]['state'])
        self.assertEqual(stale['tuners'][0]['values'], first['tuners'][0]['values'])
        self.assertNotIn('STALE', self.tools.tuners()['tuners'][0]['state'])

    def test_unknown_nextgen_hardware_skips_without_tuning(self):
        with patch.object(Device, 'discover', return_value={'ModelNumber': 'UNKNOWN'}), \
                patch.object(Device, 'lineup', return_value=[{'GuideNumber': '1.1', 'VideoCodec': 'HEVC'}]), \
                patch.object(web.scan, 'measure') as measure:
            result = self.tools.start({'channels': ['1.1']})
            deadline = time.monotonic() + 2
            while self.tools.running and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.tools.running)
            self.assertIn('no free capable tuner', self.tools.view(result['token'])['rows'][0]['status'])
            measure.assert_not_called()


if __name__ == '__main__':
    unittest.main()
