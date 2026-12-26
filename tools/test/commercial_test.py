"""Commercial queue, process ownership, publication and detector contract tests."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT/'server'/filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


c = module('commercial_fixture', 'commercials.py')


class CommercialTests(unittest.TestCase):
    def test_unreadable_accounting_disables_analysis_capability(self):
        with patch.object(c.sys, 'platform', 'linux'), patch.object(c.shutil, 'which', return_value='/fixture/bin'), \
                patch.object(c.os, 'getpgrp', return_value=101, create=True), \
                patch.object(c, 'group_resources', side_effect=RuntimeError('unavailable')):
            self.assertFalse(c.available())

    def test_group_accounting_counts_descendants_without_children_interface(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            for pid, group, ticks, pages in ((101, 101, 40, 3), (102, 101, 60, 5), (103, 103, 80, 7)):
                item = proc/str(pid); item.mkdir()
                fields = ['0']*22
                fields[0], fields[2], fields[11], fields[21] = 'R', str(group), str(ticks), str(pages)
                (item/'stat').write_text(str(pid)+' (fixture decoder) '+' '.join(fields))
            original = c.Path
            with patch.object(c, 'Path', side_effect=lambda path: proc if path == '/proc' else original(path)), \
                    patch.object(c.os, 'geteuid', return_value=(proc/'101').stat().st_uid, create=True), \
                    patch.object(c.os, 'sysconf', side_effect=lambda name: 100 if name == 'SC_CLK_TCK' else 4096, create=True):
                self.assertEqual(c.group_resources(101), (1., 8*4096))
                (proc/'102'/'stat').write_text('invalid')
                with self.assertRaisesRegex(RuntimeError, 'accounting is unavailable'):
                    c.group_resources(101)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = dict(state_file=str(self.root/'dvr.json'), commercial_enabled=True,
                             commercial_speed='quiet', commercial_activity='continue')
        self.recording = self.root/'recordings'/'fixture'
        self.recording.mkdir(parents=True)
        (self.recording/'seg_00000.ts').write_bytes(b'fixture media')
        self.manifest = '#EXTM3U\n#EXTINF:12,\nseg_00000.ts\n#EXT-X-ENDLIST\n'
        (self.recording/'index.m3u8').write_text(self.manifest)
        self.catalog = dict(fixture=dict(status='done', directory=str(self.recording)))
        self.busy = False
        self.queue = c.Queue(lambda: dict(self.settings), lambda: dict(self.catalog), lambda: self.busy)
        self.addCleanup(self.queue.close)

    def enqueue(self):
        with patch.object(c, 'available', return_value=True):
            return self.queue.enqueue('fixture')

    def test_unexpected_job_error_does_not_stop_next_job(self):
        self.queue.root.mkdir(exist_ok=True)
        first = dict(id='first', state='queued', queued=1, retry_after=0)
        second = dict(id='second', state='queued', queued=2, retry_after=0)
        self.queue.jobs = {'first': first, 'second': second}
        executed = []
        waits = [0]
        def wait(*args):
            waits[0] += 1
            if waits[0] >= 4:
                self.queue.halt.set()
        def execute(job):
            executed.append(job['id'])
            if job is first:
                raise RuntimeError('fixture worker failure')
            job['state'] = 'ready'
            self.queue.halt.set()
        with patch.object(self.queue, 'lease_available', return_value=True), \
                patch.object(self.queue, 'execute', side_effect=execute), \
                patch.object(self.queue.wake, 'wait', side_effect=wait):
            self.queue.run()
        self.assertEqual(executed, ['first', 'second'])
        self.assertEqual(first['state'], 'failed')
        self.assertEqual(second['state'], 'ready')
        self.assertEqual(self.queue.problem, '')
        self.assertEqual(json.loads((self.queue.root/'queue.json').read_text())['jobs']['first']['state'], 'failed')

    def test_worker_storage_failure_stops_admission(self):
        self.queue.root.mkdir(exist_ok=True)
        job = dict(id='fixture', state='queued', queued=1, retry_after=0)
        self.queue.jobs = {'fixture': job}
        def stop_wait(*args):
            self.queue.halt.set()
        with patch.object(self.queue, 'lease_available', return_value=True), \
                patch.object(self.queue, 'execute', side_effect=RuntimeError('fixture failure')), \
                patch.object(self.queue, 'save', side_effect=OSError('fixture storage failure')), \
                patch.object(self.queue.wake, 'wait', side_effect=stop_wait):
            self.queue.run()
        self.assertIn('could not be saved', self.queue.problem)

    def test_transient_settings_error_recovers_on_next_pass(self):
        self.queue.root.mkdir(exist_ok=True)
        settings = self.queue.settings
        calls = [0]
        def read_settings():
            calls[0] += 1
            if calls[0] == 1:
                raise RuntimeError('fixture settings failure')
            self.queue.halt.set()
            return settings()
        with patch.object(self.queue, 'settings', side_effect=read_settings), patch.object(self.queue.wake, 'wait'):
            self.queue.run()
        self.assertEqual(calls[0], 2)
        self.assertEqual(self.queue.problem, '')

    def old_result(self):
        c.atomic(self.queue.root/'fixture.json', dict(schema_version=1, source=c.playlist(self.recording)[2],
                 duration_seconds=12, recommended_markers=[dict(start=3, end=8)], detector='previous'))

    def test_default_offsets_and_clamping_preserve_recommended_boundaries(self):
        self.old_result()
        self.assertEqual(self.queue.result('fixture')['markers'], [dict(start=3, end=8)])
        self.settings.update(commercial_start_offset=-10, commercial_end_offset=10)
        result = self.queue.result('fixture')
        self.assertEqual(result['markers'], [dict(start=0, end=12)])
        self.assertEqual(result['recommended_markers'], [dict(start=3, end=8)])
        self.settings.update(commercial_start_offset=10, commercial_end_offset=-10)
        self.assertEqual(self.queue.result('fixture')['markers'], [])

    def test_offsets_merge_overlaps_and_drop_inverted_ranges(self):
        blocks = [dict(start=10, end=20), dict(start=25, end=30)]
        self.assertEqual(c.adjusted(blocks, 40, -4, 4), [dict(start=6, end=34)])
        self.assertEqual(c.adjusted(blocks, 40, 10, -10), [])

    def test_disabled_does_not_enqueue_or_backfill(self):
        self.settings['commercial_enabled'] = False
        with self.assertRaises(ValueError):
            self.enqueue()
        self.queue.start()
        time.sleep(.1)
        self.assertEqual(self.queue.jobs, {})

    def test_persistent_queue_deduplicates_and_recovers_interruption(self):
        first = self.enqueue()
        self.assertEqual(self.enqueue()['token'], first['token'])
        self.queue.jobs['fixture'].update(state='running', attempts=1)
        self.queue.save()
        restored = c.Queue(lambda: self.settings, lambda: self.catalog, lambda: False)
        self.assertEqual(restored.jobs['fixture']['state'], 'queued')
        restored.jobs['fixture'].update(state='running', attempts=2)
        restored.save()
        restored = c.Queue(lambda: self.settings, lambda: self.catalog, lambda: False)
        self.assertEqual(restored.jobs['fixture']['state'], 'failed')

    def test_cancel_retains_old_result_and_delete_forgets(self):
        self.old_result()
        with patch.object(c, 'available', return_value=True):
            self.queue.enqueue('fixture', force=True)
        self.queue.cancel('fixture')
        self.assertEqual(self.queue.jobs['fixture']['state'], 'cancelled')
        self.assertEqual(self.queue.result('fixture')['detector'], 'previous')
        self.queue.forget('fixture')
        self.assertIsNone(self.queue.result('fixture'))

    def test_failed_reanalysis_retains_previous_good_markers(self):
        self.old_result()
        with patch.object(c, 'available', return_value=True):
            job = self.queue.enqueue('fixture', force=True)
        owned = self.queue.jobs['fixture']
        owned['attempts'] = 2
        self.catalog['fixture']['status'] = 'failed'
        self.queue.execute(owned)
        self.assertEqual(owned['state'], 'failed')
        self.assertEqual(self.queue.result('fixture')['detector'], 'previous')

    def test_corrupt_queue_is_not_silently_overwritten(self):
        self.queue.root.mkdir()
        target = self.queue.root/'queue.json'
        target.write_text('{broken')
        restored = c.Queue(lambda: self.settings, lambda: self.catalog, lambda: False)
        self.assertTrue(restored.problem)
        with patch.object(c, 'available', return_value=True), self.assertRaises(ValueError):
            restored.enqueue('fixture')
        self.assertEqual(target.read_text(), '{broken')

    def test_queue_admission_is_bounded(self):
        self.queue.jobs = {str(i):dict(id=str(i), state='queued', token='x') for i in range(c.MAX_PENDING)}
        with self.assertRaisesRegex(ValueError, 'full'):
            self.enqueue()

    def test_completion_and_source_identity_required(self):
        self.catalog['fixture']['status'] = 'recording'
        with self.assertRaisesRegex(ValueError, 'completed'):
            self.enqueue()
        self.catalog['fixture']['status'] = 'done'
        self.enqueue()
        (self.recording/'seg_00000.ts').write_bytes(b'changed')
        self.queue.execute(self.queue.jobs['fixture'])
        self.assertEqual(self.queue.jobs['fixture']['state'], 'failed')
        self.assertIsNone(self.queue.result('fixture'))

    def test_rejects_incomplete_network_nested_and_key_playlists(self):
        for text in (self.manifest.replace('#EXT-X-ENDLIST', ''),
                     self.manifest.replace('seg_00000.ts', 'https://example.invalid/stream.ts'),
                     self.manifest.replace('seg_00000.ts', '../seg_00000.ts'),
                     self.manifest.replace('#EXTINF', '#EXT-X-KEY:METHOD=AES-128,URI="secret"\n#EXTINF')):
            (self.recording/'index.m3u8').write_text(text)
            with self.assertRaises(ValueError):
                c.playlist(self.recording)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux symlink fixture')
    def test_rejects_symlink_segments(self):
        (self.recording/'seg_00000.ts').unlink()
        (self.recording/'seg_00000.ts').symlink_to('/etc/passwd')
        with self.assertRaises(ValueError):
            c.playlist(self.recording)

    def test_missing_boundaries_fail_closed_without_channel_lookup(self):
        rows = [dict(second=i, logo=1 if i < 100 or i >= 200 else 0) for i in range(300)]
        native = dict(native_blocks=[], raw_ranges=[])
        result = c.detector.detect({'rows':rows, 'channel':'arbitrary'}, {'dark_frames':[]}, native, 300, c.detector.PARAMETERS)
        self.assertEqual(result['ranges'], [])

    def test_logo_verification_abstains_without_stable_examples(self):
        sample = Mock(side_effect=AssertionError('Must not decode without examples'))
        result = c.detector.verify_logo({'rows':[dict(second=i, logo=0) for i in range(300)]}, sample)
        self.assertIsNone(result['model'])
        sample.assert_not_called()

    def test_native_no_ad_table_accepts_single_class_and_missing_edl_only_when_confirmed(self):
        log = self.root/'native.log'
        log.write_text('Block list after weighing\n0:+ 0 0 0 1 3599 0.00s 119.90s 119.90s 1.00 0 0 0 0 0 0 NONE\n')
        result = c.detector.read_native(log, self.root/'absent.edl', allow_empty=True)
        self.assertEqual(result['raw_ranges'], [])
        self.assertEqual(len(result['native_blocks']), 1)
        with self.assertRaises(FileNotFoundError):
            c.detector.read_native(log, self.root/'absent.edl')

    def test_config_defaults_choices_auth_and_padding(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_server_fixture', 'server.py')
        self.assertEqual((server.DEFAULTS['dvr_pad_start'], server.DEFAULTS['dvr_pad_end']), (0, 0))
        self.assertFalse(server.DEFAULTS['commercial_enabled'])
        self.assertEqual(server.DEFAULTS['commercial_speed'], 'quiet')
        self.assertEqual(server.DEFAULTS['commercial_mode'], 'comskip')
        self.assertEqual(server.cfg['commercial_mode'], 'comskip')
        self.assertEqual(json.loads((ROOT/'server/config.json').read_text())['commercial_mode'], 'comskip')
        self.assertIn('/api/commercials', server.admin_auth.PROTECTED_PATHS)
        for mode in ('aggressive', 'balanced', 'unknown'):
            self.assertEqual(server.config_save({'commercial_mode':mode})[1], 400)
        self.assertEqual(server.config_save({'commercial_mode':'moderate'})[1], 200)
        self.assertEqual(server.config_save({'commercial_mode':'comskip'})[1], 200)
        for offset in (11, -11, 1.5, True, float('nan')):
            self.assertEqual(server.config_save({'commercial_start_offset':offset})[1], 400)
        self.assertEqual(server.config_save({'commercial_end_offset':-3, 'commercial_speed':'fast'})[1], 200)
        self.assertEqual(server.cfg['commercial_end_offset'], -3)
        self.assertEqual(server.commercial_action({'action':'analyze', 'ids':['../bad']})[1], 400)
        self.assertEqual(server.commercial_action({'action':'analyze', 'ids':['fixture']})[1], 503)

    def test_queued_job_retains_its_profile_when_settings_change(self):
        self.settings['commercial_mode'] = 'moderate'
        with patch.object(c, 'available', return_value=True):
            job = self.queue.enqueue('fixture')
        self.settings['commercial_mode'] = 'conservative'
        self.assertEqual(job['mode'], 'moderate')
        restored = c.Queue(lambda:self.settings, lambda:self.catalog, lambda:False)
        self.assertEqual(restored.jobs['fixture']['mode'], 'moderate')

    def test_missing_mode_defaults_to_comskip_but_saved_modes_are_honored(self):
        self.assertEqual(self.queue.view()['mode'], 'comskip')
        self.assertEqual(self.queue.view()['detector'], 'comskip-direct-1')
        self.assertEqual(self.enqueue()['mode'], 'comskip')
        for mode in ('conservative', 'moderate'):
            self.queue.cancel('fixture')
            self.settings['commercial_mode'] = mode
            self.assertEqual(self.queue.view()['mode'], mode)
            self.assertEqual(self.enqueue()['mode'], mode)

    def test_selecting_comskip_retains_existing_markers_without_queuing(self):
        self.old_result()
        path = self.queue.root/'fixture.json'
        before = path.read_bytes()
        self.settings['commercial_mode'] = 'comskip'
        self.assertEqual(self.queue.view()['mode'], 'comskip')
        self.assertEqual(self.enqueue()['state'], 'ready')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.queue.jobs, {})
        restored = c.Queue(lambda:self.settings, lambda:self.catalog, lambda:False)
        self.assertEqual(restored.result('fixture')['detector'], 'previous')
        self.assertEqual(restored.jobs, {})

    def test_comskip_direct_preserves_edges_and_bypasses_custom_detection(self):
        native = dict(raw_ranges=[dict(start=0., end=14.85), dict(start=532.88, end=705.17),
                                 dict(start=2985.28, end=3044.66)])
        sample = Mock(side_effect=AssertionError('Direct mode must not sample logos'))
        with patch.object(c.detector, 'verify_logo', side_effect=AssertionError('Custom logo detection')), \
             patch.object(c.detector, 'detect', side_effect=AssertionError('Custom boundaries')):
            result, logo = c.analyze_features({}, {}, native, 3044.742581, 'comskip', sample, Mock())
        self.assertEqual(result['ranges'], native['raw_ranges'])
        self.assertFalse(logo['verified'])
        sample.assert_not_called()

    def test_comskip_direct_normalizes_only_overlaps_and_recording_bounds(self):
        native = dict(raw_ranges=[dict(start=9., end=13.), dict(start=-2., end=3.),
                                 dict(start=2., end=4.), dict(start=4., end=5.)])
        self.assertEqual(c.detector.direct(native, 12)['ranges'],
                         [dict(start=0., end=5.), dict(start=9., end=12.)])
        self.assertEqual(c.detector.direct(dict(raw_ranges=[]), 12)['ranges'], [])
        for start, end in ((float('nan'), 2), (1, float('inf')), (4, 2)):
            with self.assertRaises(ValueError):
                c.detector.direct(dict(raw_ranges=[dict(start=start, end=end)]), 12)

    def test_playback_metadata_is_read_only_adjusted_and_rejects_stale_sources(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_playback_fixture', 'server.py')
        self.old_result()
        server.commercial_queue = self.queue
        with patch.object(server, 'commercial_catalog', return_value=self.catalog):
            initial = server.commercial_playback('fixture')
            self.assertEqual(initial['state'], 'ready')
            self.assertEqual([(b['start'], b['end']) for b in initial['markers']], [(3, 8)])
            self.settings.update(commercial_start_offset=1, commercial_end_offset=-1)
            changed = server.commercial_playback('fixture')
            self.assertEqual([(b['start'], b['end']) for b in changed['markers']], [(4, 7)])
            self.assertEqual(changed['markers'][0]['id'], initial['markers'][0]['id'])
            self.assertEqual(self.queue.result('fixture')['recommended_markers'], [dict(start=3, end=8)])
            self.assertEqual(self.queue.jobs, {})
            self.assertEqual(server.playbacks, {})
            (self.recording/'seg_00000.ts').write_bytes(b'changed source')
            stale = server.commercial_playback('fixture')
            self.assertEqual((stale['state'], stale['markers']), ('unavailable', []))
            with self.assertRaises(ValueError):
                server.commercial_playback('../fixture')

    def test_playback_summary_retains_good_markers_during_failed_reanalysis(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_summary_fixture', 'server.py')
        server.commercial_queue = self.queue
        self.old_result()
        self.queue.jobs['fixture'] = dict(state='failed', note='Test failure')
        summary = server.commercial_summary('fixture')
        self.assertEqual((summary['state'], summary['analysis_state'], summary['marker_count']), ('ready', 'failed', 1))

    def test_playback_marker_identity_survives_offset_removing_an_earlier_block(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_identity_fixture', 'server.py')
        self.old_result()
        saved = self.queue.result('fixture')
        saved['recommended_markers'] = [dict(start=3, end=4), dict(start=5, end=10)]
        c.atomic(self.queue.root/'fixture.json', saved)
        server.commercial_queue = self.queue
        with patch.object(server, 'commercial_catalog', return_value=self.catalog):
            before = server.commercial_playback('fixture')['markers']
            self.settings['commercial_start_offset'] = 2
            after = server.commercial_playback('fixture')['markers']
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]['id'], before[1]['id'])

    def test_only_newly_finalized_enabled_recordings_are_queued(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_finish_fixture', 'server.py')
        server.commercial_queue = Mock()
        item = dict(id='fixture', status='recording')
        server.dvr['items'] = [item]
        for enabled in (True, False):
            item['status'] = 'recording'
            server.cfg['commercial_enabled'] = enabled
            server.commercial_queue.reset_mock()
            with patch.object(server, 'recording_storage_problem', return_value=None), patch.object(server, 'finalize_playlist', return_value=None), patch.object(server, 'scan_recording', return_value=(100, 12)), patch.object(server, 'dvr_save'):
                server._finish_recording(item, outdir=str(self.recording))
            self.assertEqual(server.commercial_queue.enqueue.call_count, int(enabled))
            self.assertEqual(item['commercial_skipped'], not enabled)

    def test_analysis_log_is_bounded_sorted_and_recording_linked(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_log_fixture', 'server.py')
        server.commercial_queue = self.queue
        server.dvr['items'] = [dict(id='entry_%02d' % i, title='Synthetic recording',
                                    status='done', ended=i, commercial_skipped=True) for i in range(60)]
        jobs = [dict(id='entry_59', state='running', progress=42, updated=100),
                dict(id='deleted', state='ready', marker_count=5, updated=200)]
        log = server.commercial_log(jobs)
        self.assertEqual(len(log), 50)
        self.assertEqual(log[0]['id'], 'entry_59')
        self.assertEqual(log[0]['progress'], 42)
        self.assertEqual(log[-1]['id'], 'entry_10')
        self.assertEqual(log[1]['state'], 'skipped')
        self.assertNotIn('deleted', [entry['id'] for entry in log])
        server.dvr['items'].pop()
        self.assertNotIn('entry_59', [entry['id'] for entry in server.commercial_log(jobs)])

    def test_analysis_log_recovers_results_and_does_not_guess_legacy_skips(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_log_result_fixture', 'server.py')
        server.commercial_queue = self.queue
        server.dvr['items'] = [dict(id='fixture', status='done', ended=10)]
        self.assertEqual(server.commercial_log([])[0]['state'], 'unknown')
        self.old_result()
        entry = server.commercial_log([])[0]
        self.assertEqual((entry['state'], entry['marker_count']), ('ready', 1))
        server.dvr['items'][0]['status'] = 'recording'
        self.assertEqual(server.commercial_log([]), [])

    def test_activity_probe_does_not_block_governor_on_a_busy_registry(self):
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            server = module('commercial_activity_fixture', 'server.py')
        unavailable = Mock()
        unavailable.acquire.return_value = False
        with patch.object(server, 'lock', unavailable):
            self.assertTrue(server.commercial_busy())
            unavailable.acquire.assert_called_once_with(timeout=.01)

    def test_disable_running_finishes_but_stale_or_cancelled_output_never_publishes(self):
        for outcome in ('disabled', 'changed', 'cancelled'):
            self.settings['commercial_enabled'] = True
            (self.recording/'seg_00000.ts').write_bytes(b'fixture media')
            self.old_result()
            with patch.object(c, 'available', return_value=True):
                self.queue.enqueue('fixture', force=True)
            job = self.queue.jobs['fixture']
            def complete(proc, owned, work):
                c.atomic(work/'result.json', dict(schema_version=1, source=owned['source'], duration_seconds=12,
                                                 detector='new', recommended_markers=[]))
                if outcome == 'disabled':
                    self.settings['commercial_enabled'] = False
                elif outcome == 'changed':
                    (self.recording/'seg_00000.ts').write_bytes(b'changed source')
                else:
                    owned['state'] = 'cancelled'
            with patch.object(c.subprocess, 'Popen', return_value=Mock(returncode=0)), patch.object(self.queue, 'control', side_effect=complete):
                self.queue.execute(job)
            self.assertEqual(self.queue.result('fixture')['detector'], 'new' if outcome == 'disabled' else 'previous')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux parent-death ownership')
    def test_parent_death_does_not_strand_a_paused_decoder_group(self):
        bindir = self.root/'orphan-bin'; bindir.mkdir()
        fake = bindir/'comskip'; fake.write_text('#!'+sys.executable+'\nimport time\ntime.sleep(20)\n'); fake.chmod(0o755)
        work = self.queue.root/'work'/('a'*32); work.mkdir(parents=True)
        c.atomic(work/'job.json', dict(directory=str(self.recording), source=c.playlist(self.recording)[2], work=str(work)))
        script = '''import os,sys,subprocess,time,pathlib,json,signal
work=pathlib.Path(sys.argv[2])
p=subprocess.Popen([sys.executable,sys.argv[1],'--job',str(work/'job.json')],start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
deadline=time.monotonic()+5
children=[]
while time.monotonic()<deadline:
 if (work/'worker.ready').exists():
  children=[]
  for item in pathlib.Path('/proc').iterdir():
   if not item.name.isdecimal() or int(item.name)==p.pid:continue
   try:
    fields=(item/'stat').read_text().rsplit(') ',1)[1].split()
    if int(fields[2])==p.pid:children.append(int(item.name))
   except (FileNotFoundError,ProcessLookupError,PermissionError):pass
  if children:break
 time.sleep(.02)
if not children:
 os.killpg(p.pid,signal.SIGKILL);p.wait();raise SystemExit('Decoder did not start')
os.killpg(p.pid,signal.SIGSTOP)
print(json.dumps([p.pid]+children),flush=True)
os._exit(0)
'''
        result = subprocess.run([sys.executable, '-c', script, str(ROOT/'server/commercials.py'), str(work)],
                                env={**os.environ, 'PATH':str(bindir)+os.pathsep+os.environ['PATH']}, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        pids = json.loads(result.stdout)
        def live(pid):
            try:
                return (Path('/proc')/str(pid)/'stat').read_text().rsplit(') ', 1)[1].split()[0] != 'Z'
            except FileNotFoundError:
                return False
        deadline = time.monotonic()+3
        while time.monotonic() < deadline and any(live(pid) for pid in pids):
            time.sleep(.05)
        remaining = [pid for pid in pids if live(pid)]
        if remaining:
            os.killpg(pids[0], signal.SIGCONT)
            os.killpg(pids[0], signal.SIGKILL)
        self.assertEqual(remaining, [])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux process-group control')
    def test_cpu_budget_includes_decoder_child(self):
        script = ('import subprocess,sys,time,resource; '
                  'p=subprocess.Popen([sys.executable,"-c","import time; s=time.process_time(); exec(\'while time.process_time()-s<.6: pass\')"]); '
                  's=time.process_time(); exec("while time.process_time()-s<.6: pass"); p.wait(); '
                  'a=resource.getrusage(resource.RUSAGE_SELF); b=resource.getrusage(resource.RUSAGE_CHILDREN); print(a.ru_utime+a.ru_stime+b.ru_utime+b.ru_stime)')
        with tempfile.TemporaryFile() as output:
            proc = subprocess.Popen([sys.executable, '-c', script], stdout=output, start_new_session=True)
            job = dict(id='budget', state='running')
            work = self.root/'budget'; work.mkdir()
            (work/'worker.ready').write_text('ready')
            began = time.monotonic()
            try:
                self.queue.control(proc, job, work)
            finally:
                if proc.returncode is None:
                    c.stop_group(proc)
            elapsed = time.monotonic()-began
            output.seek(0); cpu = float(output.read().strip())
            self.assertLess(cpu/elapsed, .70)
            self.assertGreater(cpu, 1.0)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux process-group control')
    def test_pause_cancel_stops_group_and_resumes_for_termination(self):
        self.settings['commercial_activity'] = 'pause'; self.busy = True
        proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], start_new_session=True)
        job = dict(id='pause', state='running')
        work = self.root/'pause'; work.mkdir()
        (work/'worker.ready').write_text('ready')
        thread = threading.Thread(target=self.queue.control, args=(proc, job, work))
        thread.start()
        try:
            time.sleep(.2)
            self.assertEqual((Path('/proc')/str(proc.pid)/'stat').read_text().rsplit(') ', 1)[1].split()[0], 'T')
            job['state'] = 'cancelled'; self.queue.wake.set()
            thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertIsNotNone(proc.returncode)
        finally:
            if proc.returncode is None:
                c.stop_group(proc)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux worker lifecycle')
    def test_end_to_end_worker_publishes_sidecar_without_media_changes(self):
        bindir = self.root/'bin'; bindir.mkdir()
        fake = bindir/'comskip'
        fake.write_text('#!'+sys.executable+'\n'
            'import pathlib,sys\n'
            'out=pathlib.Path(next(x[9:] for x in sys.argv if x.startswith("--output=")))\n'
            '(out/"input.csv").write_text("sep=,\\nframe,brightness,scene_change,logo,uniform,sound,minY,MaxY,ar_ratio,goodEdge,isblack,cutscene,MinX,MaxX,hasBright,Dimcount,PTS,29.970030\\n"+"".join(f"{n+1},100,0,0,0,-1,0,0,1,0,0,0,0,0,0,0,{n/30}\\n" for n in range(360)))\n'
            '(out/"input.log").write_text("Block list after weighing\\n0:++ 0 0 0 0 0 0.00s 12.00s 12.00s 0.00 0 0 0 0 0 0 NONE\\n")\n'
            '(out/"input.edl").write_text("0 2 3\\n5 8 3\\n11 12 3\\n")\n')
        fake.chmod(0o755)
        before = c.playlist(self.recording)[2]
        with patch.dict(os.environ, PATH=str(bindir)+os.pathsep+os.environ['PATH']), patch.object(c, 'available', return_value=True):
            self.queue.start(); self.enqueue()
            deadline = time.monotonic()+10
            while time.monotonic() < deadline and self.queue.jobs['fixture']['state'] not in ('ready', 'failed'):
                time.sleep(.1)
            self.assertEqual(self.queue.jobs['fixture']['state'], 'ready', self.queue.jobs['fixture'])
        self.assertTrue(self.queue.close())
        self.assertEqual(c.playlist(self.recording)[2], before)
        result = self.queue.result('fixture')
        self.assertEqual(result['recommended_markers'], [dict(start=0., end=2.), dict(start=5., end=8.), dict(start=11., end=12.)])
        self.assertEqual((result['mode'], result['detector']), ('comskip', 'comskip-direct-1'))
        self.assertFalse(result['playback_integration'])
        self.assertEqual(list((self.queue.root/'work').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
