"""Synthetic alignment ownership, signal-loss recovery and cleanup checks."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('antenna_fixture', ROOT / 'server/hdhr_web.py')
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)
TOKEN = 'a' * 32
OTHER = 'b' * 32


class Device:
    def discover(self):
        return {'ModelNumber': 'HDFX-4K'}

    def lineup(self):
        return [{'GuideNumber': '1.1', 'GuideName': 'Synthetic One'},
                {'GuideNumber': '2.1', 'GuideName': 'Synthetic Two', 'DRM': 1}]

    def summary(self):
        return {0: 'busy', 1: 'not in use'}

    def stream_target(self, channel, tuner):
        return 'http', 5004, f'/tuner{tuner}/v{channel["GuideNumber"]}'

    def status(self, tuner, timeout):
        return {'Virtual Channel': '1.1 Synthetic One', 'Signal Strength': '80%',
                'Signal Quality': '0%', 'Symbol Quality': 'none', 'Target IP': 'private-value'}


class Process:
    code = None

    def poll(self):
        return self.code


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / 'tools/test/.work'
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(self.temp.cleanup)
        self.device = Device()
        self.tools = web.Tools(lambda: 'fixture.invalid')
        self.tools.device = lambda: self.device
        self.reserve, self.update, self.release = Mock(return_value=object()), Mock(), Mock()
        self.children = []
        def launch(target, nextgen):
            self.assertEqual(target, ('http', 5004, '/tuner1/v1.1'))
            self.assertFalse(nextgen)
            p = Process()
            folder = Path(self.temp.name) / str(len(self.children))
            folder.mkdir()
            self.children.append((p, folder))
            return p, str(folder)
        def kill(proc):
            proc.code = 0
        self.launch = Mock(side_effect=launch)
        self.kill = Mock(side_effect=kill)
        self.manager = web.Alignment(self.tools, self.reserve, self.update, self.release,
                                     self.launch, self.kill, lambda p: p.code is not None)

    def start(self):
        with patch.object(threading.Thread, 'start'):
            self.manager.start({'token': TOKEN, 'channel': '1.1'})
        return self.manager.session

    def test_signal_loss_retries_same_tuner_without_releasing_capacity(self):
        s = self.start()
        for _ in range(8):
            self.manager.step(s)
            s['proc'].code = 1
        self.assertEqual(s['attempts'], 8)
        self.assertEqual(self.launch.call_count, 8)
        self.release.assert_not_called()
        self.assertEqual(s['values']['Signal Quality'], '0%')
        self.assertNotIn('Target IP', s['values'])
        self.assertNotIn('token', self.manager.view(TOKEN))
        self.assertNotIn('private-value', str(self.manager.view(TOKEN)))

    def test_preview_watchdog_and_playlist_generation(self):
        s = self.start()
        self.manager.step(s)
        first = self.children[-1][1]
        (first / 'index.m3u8').write_text('#EXTM3U')
        self.manager.step(s)
        self.assertEqual(s['state'], 'Receiving')
        self.assertTrue(s['playlist'].endswith('/0/index.m3u8'))
        s['preview_at'] = time.monotonic()-21
        self.manager.step(s)
        self.assertEqual(s['attempts'], 2)
        self.assertFalse(first.exists())
        self.assertIsNone(s['playlist'])

    def test_failed_cleanup_keeps_claim_and_prevents_replacement(self):
        s = self.start()
        self.manager.step(s)
        s['preview_at'] -= 21
        self.kill.side_effect = None
        self.manager.step(s)
        self.assertEqual(self.launch.call_count, 1)
        self.release.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'another page'):
            self.manager.start({'token': OTHER, 'channel': '1.1'})
        self.assertTrue(self.manager.busy())

    def test_orphan_and_host_change_end_session(self):
        s = self.start()
        s['last_ping'] -= 31
        self.manager.step(s)
        self.assertTrue(s['stop'].is_set())
        self.launch.assert_not_called()
        s['stop'].clear()
        s['last_ping'] = time.monotonic()
        self.tools.host = lambda: 'different.invalid'
        self.manager.step(s)
        self.assertTrue(s['stop'].is_set())

    def test_unavailable_status_is_marked_stale_then_recovers(self):
        s = self.start()
        self.manager.step(s)
        s['sampled'] -= 5
        with patch.object(self.device, 'status', side_effect=OSError('synthetic')):
            self.manager.step(s)
        self.assertTrue(self.manager.view(TOKEN)['stale'])
        self.manager.step(s)
        self.assertFalse(self.manager.view(TOKEN)['stale'])

    def test_busy_tuner_not_retuned_and_other_station_not_attributed(self):
        s = self.start()
        with patch.object(self.device, 'summary', return_value={1: 'busy'}), \
                patch.object(self.device, 'status', return_value={'Virtual Channel': '9.1 Synthetic Other', 'Signal Strength': '90%'}):
            self.manager.step(s)
        self.launch.assert_not_called()
        self.assertEqual(s['values'], {})
        self.assertTrue(self.manager.view(TOKEN)['stale'])

    def test_close_before_start_and_wrong_owner(self):
        self.manager.stop(TOKEN)
        with self.assertRaisesRegex(ValueError, 'stopped'):
            self.manager.start({'token': TOKEN, 'channel': '1.1'})
        self.manager.cancelled.clear()
        s = self.start()
        self.manager.stop(OTHER)
        self.assertFalse(s['stop'].is_set())
        with self.assertRaises(ValueError):
            self.manager.ping(OTHER)
        self.manager.ping(TOKEN)
        with self.assertRaisesRegex(ValueError, 'alignment'):
            self.tools.start({'channels': ['1.1']})

    def test_invalid_encrypted_and_capacity_rejected(self):
        for body in ({'channel': '1.1', 'token': 'bad'}, {'channel': '../', 'token': TOKEN},
                     {'channel': '9.1', 'token': TOKEN}, {'channel': '2.1', 'token': TOKEN}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.manager.start(body)
        self.reserve.return_value = None
        with self.assertRaisesRegex(ValueError, 'capacity'):
            self.start()
        self.assertFalse(self.manager.busy())

    def test_stop_during_launch_waits_for_cleanup(self):
        entered, resume = threading.Event(), threading.Event()
        original = self.launch.side_effect
        def launch(target, nextgen):
            entered.set()
            self.assertTrue(resume.wait(3))
            return original(target, nextgen)
        self.launch.side_effect = launch
        self.manager.start({'token': TOKEN, 'channel': '1.1'})
        self.assertTrue(entered.wait(2))
        stopping = threading.Thread(target=self.manager.stop, args=(TOKEN,))
        stopping.start()
        deadline = time.monotonic()+2
        while not self.manager.session['stop'].is_set() and time.monotonic() < deadline:
            time.sleep(.01)
        resume.set()
        stopping.join(3)
        self.assertFalse(stopping.is_alive())
        self.assertFalse(self.manager.busy())
        self.assertIsNotNone(self.children[0][0].code)
        self.release.assert_called_once()
        self.assertFalse(self.children[0][1].exists())

    def test_shutdown_cleans_owned_capture(self):
        self.manager.start({'token': TOKEN, 'channel': '1.1'})
        self.assertTrue(self.manager.close())
        self.assertFalse(self.manager.busy())
        self.release.assert_called_once()

    def test_classification_snapshot_and_unknown_nextgen_hardware(self):
        self.manager.classify = lambda channel: True
        with patch.object(self.device, 'discover', return_value={'ModelNumber': 'UNKNOWN'}):
            with self.assertRaisesRegex(ValueError, 'capable'):
                self.start()
        s = self.start()
        self.assertTrue(s['nextgen'])


class CommandTests(unittest.TestCase):
    def test_alignment_snapshots_nextgen_and_bounds_preview_retention(self):
        work = ROOT / 'tools/test/.work'
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as folder:
            spec = importlib.util.spec_from_file_location('antenna_commands', ROOT / 'server/server.py')
            server = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(Path(folder) / 'missing.json')):
                spec.loader.exec_module(server)
            server.cfg.update(hls_dir=folder, tuner_host='fixture.invalid',
                              nextgen_tools_dir='/opt/rooftoptv-nextgen', use_vaapi=True)
            server._cc_flag = []
            # The guide can replace its own URL-classification cache during a
            # retry. Alignment passes its admission snapshot explicitly.
            server.nextgen_source_urls.clear()
            with patch.object(server, 'check_nextgen_tools'), patch.object(server.subprocess, 'Popen') as spawn:
                server.launch_alignment(('http', 5004, '/tuner1/v1.1'), True)
            argv = spawn.call_args.args[0]
            self.assertTrue(argv[1].endswith('nextgen.py'))
            command = json.loads(argv[2])['command']
            self.assertEqual(command[command.index('-hls_list_size')+1], '6')
            self.assertIn('delete_segments', command[command.index('-hls_flags')+1])
            self.assertEqual(command[command.index('-ar')+1], '48000')
            self.assertEqual(command[command.index('-i')+1], 'http://fixture.invalid:5004/tuner1/v1.1')
            self.assertTrue(spawn.call_args.kwargs['start_new_session'])
            server.recording_waiters = 1
            self.assertIsNone(server.reserve_alignment(('http', 5004, '/tuner1/v1.1'), {'GuideNumber': '1.1'}))


if __name__ == '__main__':
    unittest.main()
